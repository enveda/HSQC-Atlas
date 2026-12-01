"""Training batches: augmented spectra, SMILES tokens and fingerprint targets."""

import logging
from dataclasses import dataclass

import numpy as np
import torch
from pydantic import BaseModel
from torch.utils.data import IterableDataset, get_worker_info

from hsqc_atlas.model import chem
from hsqc_atlas.model.constants import FP_BITS, MAX_PEAKS, MAX_TOKENS, UNKNOWN_SOLVENT_ID
from hsqc_atlas.model.data.arrays import Ragged
from hsqc_atlas.model.data.noise import (
    AugmentConfig,
    NoiseModel,
    augment_experimental,
    augment_simulated,
)
from hsqc_atlas.model.data.store import Library, SpectrumSet
from hsqc_atlas.model.data.tokenizer import PAD_ID, SmilesTokenizer

LOGGER = logging.getLogger(__name__)


class BatchConfig(BaseModel):
    batch_size: int = 256
    experimental_fraction: float = 0.0
    solvent_dropout: float = 0.15
    use_solvent: bool = True
    randomize_smiles: bool = False
    augment_experimental: bool = True
    simulated_augmentation: AugmentConfig = AugmentConfig()
    seed: int = 0


@dataclass
class TrainArrays:
    """Decoder-ready spectra: every row has peaks, tokens and a fingerprint row in the library."""

    peaks_c: Ragged
    peaks_h: Ragged
    tokens: Ragged
    smiles: np.ndarray
    library_row: np.ndarray
    solvent_id: np.ndarray
    group_offsets: np.ndarray  # rows are sorted by molecule; group g is rows group_offsets[g]:group_offsets[g + 1]

    def __len__(self) -> int:
        return len(self.library_row)

    @property
    def n_groups(self) -> int:
        return len(self.group_offsets) - 1

    def peaks(self, i: int) -> np.ndarray:
        return np.stack([self.peaks_c.row(i), self.peaks_h.row(i)], axis=1)


def build_train_arrays(
    spectra: SpectrumSet,
    mask: np.ndarray,
    tokenizer: SmilesTokenizer,
    library: Library,
) -> tuple[TrainArrays, dict[str, int]]:
    """Select spectra by ``mask`` and keep those the decoder can be trained on.

    Returns:
        The arrays and a count of rows dropped for each reason.
    """
    selected = np.flatnonzero(np.asarray(mask))
    meta = spectra.meta.iloc[selected]
    library_row = library.rows_for(meta["ik14"].to_numpy())
    encoded = {smiles: tokenizer.encode(smiles) for smiles in meta["smiles"].unique()}
    token_lists = [encoded[smiles] for smiles in meta["smiles"]]
    tokenizable = np.array([ids is not None for ids in token_lists])
    short_enough = np.array([ids is not None and len(ids) <= MAX_TOKENS for ids in token_lists])
    in_library = library_row >= 0
    keep = short_enough & in_library
    dropped = {
        "selected": len(selected),
        "dropped_untokenizable": int((~tokenizable).sum()),
        "dropped_too_long": int((tokenizable & ~short_enough).sum()),
        "dropped_not_in_library": int((~in_library).sum()),
        "kept": int(keep.sum()),
    }

    kept_rows = selected[keep]
    kept_ik14 = meta["ik14"].to_numpy()[keep]
    order = np.argsort(kept_ik14, kind="stable")
    rows = kept_rows[order]
    _, first_of_group = np.unique(kept_ik14[order], return_index=True)
    group_offsets = np.concatenate([first_of_group, [len(rows)]]).astype(np.int64)
    tokens = [np.asarray(ids, dtype=np.int16) for ids, k in zip(token_lists, keep, strict=True) if k]
    arrays = TrainArrays(
        peaks_c=spectra.peaks_c.take(rows),
        peaks_h=spectra.peaks_h.take(rows),
        tokens=Ragged.from_rows([tokens[i] for i in order], dtype=np.int16),
        smiles=spectra.meta["smiles"].to_numpy()[rows],
        library_row=library_row[keep][order],
        solvent_id=spectra.meta["solvent_id"].to_numpy()[rows].astype(np.int64),
        group_offsets=group_offsets,
    )
    return arrays, dropped


def collate_spectra(peak_lists: list[np.ndarray], solvent_ids: np.ndarray) -> dict[str, torch.Tensor]:
    """Pad peak lists, (n, 2) of (13C, 1H) per spectrum, into model inputs; longer than MAX_PEAKS is truncated."""
    n_max = max(1, min(MAX_PEAKS, max(len(points) for points in peak_lists)))
    padded = np.zeros((len(peak_lists), n_max, 2), dtype=np.float32)
    mask = np.zeros((len(peak_lists), n_max), dtype=bool)
    for i, points in enumerate(peak_lists):
        n = min(len(points), n_max)
        padded[i, :n] = points[:n]
        mask[i, :n] = True
    return {
        "peaks": torch.from_numpy(padded),
        "peak_mask": torch.from_numpy(mask),
        "solvent": torch.from_numpy(np.array(solvent_ids, dtype=np.int64)),
    }


def dense_fingerprint(fingerprint_index: torch.Tensor, batch_size: int) -> torch.Tensor:
    """Turn (row, bit) pairs into a dense 0/1 matrix of shape (batch_size, FP_BITS) on the same device."""
    target = torch.zeros(batch_size, FP_BITS, device=fingerprint_index.device)
    target[fingerprint_index[0], fingerprint_index[1]] = 1.0
    return target


def collate_tokens(token_lists: list[np.ndarray]) -> torch.Tensor:
    length = max(len(t) for t in token_lists)
    out = np.full((len(token_lists), length), PAD_ID, dtype=np.int64)
    for i, tokens in enumerate(token_lists):
        out[i, : len(tokens)] = tokens
    return torch.from_numpy(out)


class BatchStream(IterableDataset):
    """An endless stream of training batches mixing simulated and experimental spectra.

    Use with ``DataLoader(stream, batch_size=None)``: each item is already a full batch.
    """

    def __init__(
        self,
        *,
        simulated: TrainArrays | None,
        experimental: TrainArrays | None,
        fingerprints: Ragged,
        noise: NoiseModel,
        tokenizer: SmilesTokenizer,
        config: BatchConfig,
    ) -> None:
        super().__init__()
        if simulated is None and experimental is None:
            raise ValueError("at least one of simulated and experimental must be given")
        if experimental is None and config.experimental_fraction > 0:
            raise ValueError("experimental_fraction is above 0 but no experimental spectra were given")
        if simulated is None and config.experimental_fraction < 1:
            raise ValueError("experimental_fraction is below 1 but no simulated spectra were given")
        self.simulated = simulated
        self.experimental = experimental
        self.fingerprints = fingerprints
        self.noise = noise
        self.tokenizer = tokenizer
        self.config = config

    def __iter__(self):
        worker = get_worker_info()
        worker_id = 0 if worker is None else worker.id
        rng = np.random.default_rng([self.config.seed, worker_id])
        chem.silence_rdkit()
        while True:
            yield self.make_batch(rng)

    def _tokens(self, arrays: TrainArrays, row: int) -> np.ndarray:
        if self.config.randomize_smiles:
            ids = self.tokenizer.encode(chem.random_smiles(arrays.smiles[row]))
            if ids is not None and len(ids) <= MAX_TOKENS:
                return np.asarray(ids, dtype=np.int64)
        return arrays.tokens.row(row)

    def make_batch(self, rng: np.random.Generator) -> dict[str, torch.Tensor]:
        config = self.config
        n_experimental = int(round(config.batch_size * config.experimental_fraction))
        n_simulated = config.batch_size - n_experimental
        peak_lists, token_lists, library_rows, solvents = [], [], [], []
        if n_simulated:
            sim = self.simulated
            augmentation = config.simulated_augmentation
            rows = rng.integers(len(sim), size=n_simulated)
            donors = rng.integers(len(sim), size=n_simulated)
            for row, donor in zip(rows, donors, strict=True):
                peak_lists.append(augment_simulated(sim.peaks(row), rng, self.noise, augmentation, sim.peaks(donor)))
                token_lists.append(self._tokens(sim, row))
                library_rows.append(sim.library_row[row])
                solvents.append(UNKNOWN_SOLVENT_ID)

        if n_experimental:
            exp = self.experimental
            # Sample molecules uniformly, then one of their spectra, so repeats do not dominate.
            groups = rng.integers(exp.n_groups, size=n_experimental)
            for group in groups:
                row = int(rng.integers(exp.group_offsets[group], exp.group_offsets[group + 1]))
                spectrum = exp.peaks(row)
                peak_lists.append(augment_experimental(spectrum, rng) if config.augment_experimental else spectrum)
                token_lists.append(self._tokens(exp, row))
                library_rows.append(exp.library_row[row])
                hide = (not config.use_solvent) or rng.random() < config.solvent_dropout
                solvents.append(UNKNOWN_SOLVENT_ID if hide else exp.solvent_id[row])

        # On-bit positions as (row in batch, bit) pairs. A dense batch x 4096 matrix would be 4 MB per
        # batch through the worker queue, which can overflow a small shared-memory mount.
        bits = [self.fingerprints.row(int(library_row)) for library_row in library_rows]
        rows = np.repeat(np.arange(len(bits)), [len(b) for b in bits])
        batch = collate_spectra(peak_lists, np.asarray(solvents))
        batch["tokens"] = collate_tokens(token_lists)
        batch["fingerprint_index"] = torch.from_numpy(np.stack([rows, np.concatenate(bits)]).astype(np.int64))
        return batch
