"""Set encoder over HSQC peaks, autoregressive SMILES decoder and fingerprint head.

The encoder has no positional encoding of any kind, so its output does not depend on peak order.
"""

import math

import torch
from pydantic import BaseModel
from torch import Tensor, nn
from torch.nn import functional as F

from hsqc_atlas.model.constants import FP_BITS, MAX_TOKENS, SOLVENT_CLASSES
from hsqc_atlas.model.data.tokenizer import PAD_ID

#: Options this package does not implement, as (section of a run's configuration, key). A stored configuration
#: may carry them only switched off.
REMOVED_OPTIONS = (("data", "extra_simulated"), ("model", "formula_token"), ("model", "cosy"))


def refuse_removed_options(config: dict) -> None:
    """Refuse a configuration that switches on an option of ``REMOVED_OPTIONS``.

    Unknown keys are ignored when a configuration is read, so without this check such a run would train or
    predict without the option and say nothing. An option that is switched off is fine.

    Args:
        config: a run's configuration as nested dicts, with the sections ``data`` and ``model``. For the
            ``model_config`` of a checkpoint pass ``{"model": model_config}``.

    Raises:
        ValueError: when a removed option is switched on.
    """
    for section, key in REMOVED_OPTIONS:
        if (config.get(section) or {}).get(key):
            raise ValueError(
                f"`{section}.{key}` is switched on, but that feature is not part of this package, "
                "so this run cannot be trained or loaded with it."
            )


class ModelConfig(BaseModel):
    vocab_size: int
    d_model: int = 512
    n_heads: int = 8
    d_ff: int = 2048
    n_encoder_layers: int = 6
    n_decoder_layers: int = 6
    dropout: float = 0.1
    n_fourier: int = 32
    fp_bits: int = FP_BITS
    fp_hidden: int = 1024
    max_tokens: int = MAX_TOKENS
    n_solvents: int = len(SOLVENT_CLASSES)


class FourierFeatures(nn.Module):
    """sin and cos of a ppm value at geometrically spaced wavelengths."""

    def __init__(self, min_wavelength: float, max_wavelength: float, n_frequencies: int) -> None:
        super().__init__()
        exponents = torch.arange(n_frequencies, dtype=torch.float32) / max(n_frequencies - 1, 1)
        wavelengths = min_wavelength * (max_wavelength / min_wavelength) ** exponents
        self.register_buffer("angular_frequency", 2 * math.pi / wavelengths, persistent=False)

    def forward(self, ppm: Tensor) -> Tensor:
        angle = ppm.unsqueeze(-1) * self.angular_frequency
        return torch.cat([angle.sin(), angle.cos()], dim=-1)


class HSQCModel(nn.Module):
    """Peaks and solvent in; SMILES token logits and fingerprint logits out."""

    def __init__(self, config: ModelConfig) -> None:
        super().__init__()
        self.config = config
        d = config.d_model
        # Wavelengths from well below the measurement precision to beyond the full shift range.
        self.carbon_features = FourierFeatures(0.5, 500.0, config.n_fourier)
        self.proton_features = FourierFeatures(0.02, 30.0, config.n_fourier)
        self.peak_projection = nn.Sequential(nn.Linear(4 * config.n_fourier, d), nn.GELU(), nn.Linear(d, d))
        self.cls_token = nn.Parameter(torch.randn(1, 1, d) * d**-0.5)
        self.solvent_embedding = nn.Embedding(config.n_solvents, d)

        encoder_layer = nn.TransformerEncoderLayer(
            d, config.n_heads, config.d_ff, config.dropout, activation="gelu", batch_first=True, norm_first=True
        )
        self.encoder = nn.TransformerEncoder(
            encoder_layer, config.n_encoder_layers, norm=nn.LayerNorm(d), enable_nested_tensor=False
        )

        self.token_embedding = nn.Embedding(config.vocab_size, d, padding_idx=PAD_ID)
        nn.init.normal_(self.token_embedding.weight, std=d**-0.5)
        self.position_embedding = nn.Embedding(config.max_tokens, d)
        self.embedding_dropout = nn.Dropout(config.dropout)
        decoder_layer = nn.TransformerDecoderLayer(
            d, config.n_heads, config.d_ff, config.dropout, activation="gelu", batch_first=True, norm_first=True
        )
        self.decoder = nn.TransformerDecoder(decoder_layer, config.n_decoder_layers, norm=nn.LayerNorm(d))
        self.output_bias = nn.Parameter(torch.zeros(config.vocab_size))

        self.fingerprint_head = nn.Sequential(
            nn.Linear(d, config.fp_hidden), nn.GELU(), nn.Linear(config.fp_hidden, config.fp_bits)
        )

    def encode(self, peaks: Tensor, peak_mask: Tensor, solvent: Tensor) -> tuple[Tensor, Tensor]:
        """Encode a batch of spectra.

        Args:
            peaks: (batch, n_peaks, 2) of (13C, 1H) in ppm; padded rows can hold anything.
            peak_mask: (batch, n_peaks), True for real peaks.
            solvent: (batch,) solvent class ids.

        Returns:
            memory (batch, 2 + n_peaks, d_model) with the CLS token first and the solvent token second, and its
            padding mask (True where padded).
        """
        features = torch.cat([self.carbon_features(peaks[..., 0]), self.proton_features(peaks[..., 1])], dim=-1)
        peak_tokens = self.peak_projection(features)
        batch = peaks.size(0)
        tokens = torch.cat(
            [self.cls_token.expand(batch, -1, -1), self.solvent_embedding(solvent).unsqueeze(1), peak_tokens], dim=1
        )
        always_real = torch.zeros(batch, 2, dtype=torch.bool, device=peaks.device)
        padding = torch.cat([always_real, ~peak_mask], dim=1)
        return self.encoder(tokens, src_key_padding_mask=padding), padding

    def fingerprint_logits(self, memory: Tensor) -> Tensor:
        return self.fingerprint_head(memory[:, 0])

    def decode(self, memory: Tensor, memory_padding: Tensor, tokens_in: Tensor) -> Tensor:
        """Next-token logits for every position of ``tokens_in`` (batch, length)."""
        length = tokens_in.size(1)
        positions = torch.arange(length, device=tokens_in.device)
        x = self.token_embedding(tokens_in) * math.sqrt(self.config.d_model) + self.position_embedding(positions)
        causal = torch.triu(torch.ones(length, length, dtype=torch.bool, device=tokens_in.device), diagonal=1)
        x = self.decoder(
            self.embedding_dropout(x),
            memory,
            tgt_mask=causal,
            tgt_key_padding_mask=tokens_in == PAD_ID,
            memory_key_padding_mask=memory_padding,
        )
        return F.linear(x, self.token_embedding.weight, self.output_bias)

    def forward(
        self, peaks: Tensor, peak_mask: Tensor, solvent: Tensor, tokens_in: Tensor | None = None
    ) -> tuple[Tensor | None, Tensor]:
        """Returns (token logits or None when ``tokens_in`` is None, fingerprint logits)."""
        memory, memory_padding = self.encode(peaks, peak_mask, solvent)
        token_logits = None if tokens_in is None else self.decode(memory, memory_padding, tokens_in)
        return token_logits, self.fingerprint_logits(memory)


def count_parameters(model: nn.Module) -> int:
    return sum(p.numel() for p in model.parameters() if p.requires_grad)
