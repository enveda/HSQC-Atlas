"""Training loop for pretraining, fine-tuning and the retrieval-only run."""

import json
import logging
import math
import subprocess
import time
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np
import pandas as pd
import torch
import yaml
from pydantic import BaseModel, Field, model_validator
from torch.nn import functional as F
from torch.utils.data import DataLoader

from hsqc_atlas.model import chem, paths
from hsqc_atlas.model.constants import (
    ALL_BUT_EXCLUDED,
    MAX_HEAVY_ATOMS,
    MAX_TOKENS,
    MIN_PEAKS,
    SIM_TRAIN,
    SIM_VAL,
    SPLIT_EXCLUDED,
    SPLIT_TRAIN,
)
from hsqc_atlas.model.data.dataset import (
    BatchConfig,
    BatchStream,
    build_train_arrays,
    collate_spectra,
    collate_tokens,
    dense_fingerprint,
)
from hsqc_atlas.model.data.noise import NoiseModel
from hsqc_atlas.model.data.splits import known_compound_holdout, measured_subset
from hsqc_atlas.model.data.store import (
    Library,
    SpectrumSet,
    load_experimental,
    load_library,
    load_simulated,
    load_simulated_subset,
)
from hsqc_atlas.model.data.tokenizer import PAD_ID, SmilesTokenizer
from hsqc_atlas.model.inference import load_model, resolve_checkpoint, resolve_device
from hsqc_atlas.model.model.network import (
    HSQCModel,
    ModelConfig,
    count_parameters,
    refuse_removed_options,
)
from hsqc_atlas.model.model.search import beam_search

LOGGER = logging.getLogger(__name__)


class DataSelection(BaseModel):
    """Which spectra a run trains on. ``"*"`` in experimental_splits means every split except the excluded spectra."""

    simulated_splits: list[str] = [SIM_TRAIN]
    experimental_splits: list[str] = [SPLIT_TRAIN]
    open_only: bool = True
    min_coverage: float = 0.5
    #: Share of the selected simulated molecules a run trains on, for a data-size curve. The choice depends only on
    #: the molecule (a hash of its ``ik14``), so a smaller share is always a subset of a larger one.
    simulated_fraction: float = Field(default=1.0, gt=0.0, le=1.0)
    #: Name of a list of molecules (``hsqc-model add-simulated-subset``) the simulated spectra are limited to, for a
    #: model whose pretraining data has to be releasable as a whole. The monitor on
    #: ``sim_val`` is limited to the same list. None trains on every simulated spectrum of the splits.
    simulated_subset: str | None = Field(default=None, pattern=r"^[a-z0-9_]+$")
    #: Share of the training molecules with several spectra that give up one of them
    #: (``splits.known_compound_holdout``), to measure the ranking on a compound the model knows.
    #: 0 trains on everything.
    known_holdout_fraction: float = Field(default=0.0, ge=0.0, lt=1.0)
    #: Sources whose measured spectra the run does not train on, and the share of the measured molecules it keeps
    #: (``splits.measured_subset``), for the ablations of the paper. The measured reference spectra of the run
    #: follow both. The defaults train on everything.
    exclude_sources: list[str] = []
    measured_fraction: float = Field(default=1.0, gt=0.0, le=1.0)


class TrainConfig(BaseModel):
    run_name: str
    init_from: str | None = None
    steps: int | None = None
    epochs: float | None = None
    learning_rate: float = 3e-4
    warmup_steps: int = 4000
    weight_decay: float = 0.01
    grad_clip: float = 1.0
    fp_weight: float = 10.0
    decoder_weight: float = 1.0
    batch: BatchConfig = BatchConfig()
    data: DataSelection = DataSelection()
    model: dict = {}
    monitor: Literal["sim_val", "val_scaffold"] = "sim_val"
    # Stop when the validation loss has not improved by `early_stopping_min_delta` (relative) for this
    # many consecutive checkpoints. None trains for the full length.
    early_stopping_patience: int | None = None
    early_stopping_min_delta: float = 0.002
    eval_every: int = 5000
    eval_spectra: int = 1000
    log_every: int = 100
    num_workers: int = 8
    seed: int = 0
    device: str = "auto"
    precision: Literal["bf16", "fp32"] = "bf16"

    @model_validator(mode="after")
    def _one_length(self) -> "TrainConfig":
        if (self.steps is None) == (self.epochs is None):
            raise ValueError("set exactly one of steps and epochs")
        if self.epochs is not None and self.batch.experimental_fraction <= 0:
            raise ValueError("epochs are counted over experimental molecules; set steps for simulated-only runs")
        return self


def load_config(path: Path, overrides: list[str] | None = None) -> TrainConfig:
    """Read a YAML config and apply ``a.b.c=value`` overrides (values are parsed as YAML).

    Raises:
        ValueError: for a malformed override, or when the config switches on an unsupported option.
    """
    raw = yaml.safe_load(path.read_text())
    for item in overrides or []:
        key, sep, value = item.partition("=")
        if not sep:
            raise ValueError(f"override {item!r} is not of the form key=value")
        node = raw
        parts = key.split(".")
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = yaml.safe_load(value)
    refuse_removed_options(raw)
    refuse_other_modalities(raw)
    return TrainConfig(**raw)


def refuse_other_modalities(config: dict) -> None:
    """Refuse a configuration whose samples show a spectrum other than the HSQC (``batch.modalities``).

    This package trains and reads HSQC peak lists only. A stored configuration may still carry the share of each
    modality; it is fine as long as only the HSQC has a share above 0.

    Raises:
        ValueError: when another modality has a share above 0.
    """
    modalities = (config.get("batch") or {}).get("modalities") or {}
    others = {name: share for name, share in modalities.items() if name != "hsqc" and share}
    if others:
        raise ValueError(f"`batch.modalities` shows {sorted(others)}; this package trains on HSQC peak lists only")


def get_tokenizer(simulated: SpectrumSet, experimental: SpectrumSet) -> SmilesTokenizer:
    """Load the vocabulary, building it from the training structures on first use."""
    vocab_path = paths.processed_dir() / paths.VOCAB
    if vocab_path.exists():
        return SmilesTokenizer.load(vocab_path)
    sim_smiles = simulated.meta.loc[simulated.meta["sim_split"] == SIM_TRAIN, "smiles"]
    exp_smiles = experimental.meta.loc[experimental.meta["split"] == SPLIT_TRAIN, "smiles"].drop_duplicates()
    tokenizer = SmilesTokenizer.build([*sim_smiles, *exp_smiles], min_count=20)
    tokenizer.save(vocab_path)
    LOGGER.info("built vocabulary of %s tokens at %s", len(tokenizer), vocab_path)
    return tokenizer


def experimental_mask(experimental: SpectrumSet, selection: DataSelection) -> np.ndarray:
    meta = experimental.meta
    if ALL_BUT_EXCLUDED in selection.experimental_splits:
        in_split = meta["split"] != SPLIT_EXCLUDED
    else:
        in_split = meta["split"].isin(selection.experimental_splits)
    usable = (
        (meta["n_peaks"] >= MIN_PEAKS)
        & (meta["n_heavy"] <= MAX_HEAVY_ATOMS)
        & (meta["coverage"] >= selection.min_coverage)
    )
    licence_ok = meta["is_open"] if selection.open_only else True
    mask = (in_split & usable & licence_ok).to_numpy(copy=True)
    mask &= measured_subset(meta, selection.exclude_sources, selection.measured_fraction)
    return mask & ~known_compound_holdout(meta, selection.known_holdout_fraction)


def _unit_hash(ik14: pd.Series) -> np.ndarray:
    """A fixed pseudo-random number in [0, 1) per molecule, the same in every run and on every machine."""
    return np.fromiter((zlib.crc32(key.encode()) for key in ik14), dtype=np.uint32, count=len(ik14)) / 2**32


def simulated_subset_of(selection: DataSelection) -> frozenset[str] | None:
    """The molecules of the run's simulated subset, read from the processed tables; None for a run without one."""
    return load_simulated_subset(selection.simulated_subset) if selection.simulated_subset else None


def simulated_mask(
    simulated: SpectrumSet, selection: DataSelection, subset: frozenset[str] | None = None
) -> np.ndarray:
    """Simulated spectra a run trains on. ``subset`` is ``simulated_subset_of(selection)``."""
    meta = simulated.meta
    mask = (meta["sim_split"].isin(selection.simulated_splits) & meta["decoder_grade"]).to_numpy(copy=True)
    if selection.simulated_subset is not None:
        if subset is None:
            raise ValueError(f"the run is limited to the simulated subset {selection.simulated_subset!r}; pass it")
        mask &= meta["ik14"].isin(subset).to_numpy()
    if selection.simulated_fraction < 1:
        mask &= _unit_hash(meta["ik14"]) < selection.simulated_fraction
    return mask


def learning_rate_at(step: int, config: TrainConfig, total_steps: int) -> float:
    """Linear warm-up then cosine decay to zero."""
    if step < config.warmup_steps:
        return config.learning_rate * (step + 1) / config.warmup_steps
    progress = (step - config.warmup_steps) / max(1, total_steps - config.warmup_steps)
    return config.learning_rate * 0.5 * (1.0 + math.cos(math.pi * min(progress, 1.0)))


def compute_losses(model: HSQCModel, batch: dict[str, torch.Tensor], config: TrainConfig) -> dict[str, torch.Tensor]:
    use_decoder = config.decoder_weight > 0
    tokens = batch["tokens"]
    token_logits, fp_logits = model(
        batch["peaks"],
        batch["peak_mask"],
        batch["solvent"],
        tokens[:, :-1] if use_decoder else None,
    )
    target = dense_fingerprint(batch["fingerprint_index"], fp_logits.size(0))
    fp_loss = F.binary_cross_entropy_with_logits(fp_logits.float(), target)
    if use_decoder:
        token_loss = F.cross_entropy(
            token_logits.float().reshape(-1, token_logits.size(-1)), tokens[:, 1:].reshape(-1), ignore_index=PAD_ID
        )
    else:
        token_loss = torch.zeros((), device=fp_loss.device)
    total = config.decoder_weight * token_loss + config.fp_weight * fp_loss
    losses = {"loss": total, "loss_tokens": token_loss, "loss_fp": fp_loss}
    return losses


@dataclass
class EarlyStopping:
    """Counts checkpoints without a meaningful drop of the validation loss.

    The validation loss is the signal because the training loss is computed on freshly augmented
    spectra and keeps wobbling, and because the exact-match score stays at zero for the first
    checkpoints of pretraining, which would look like a plateau.
    """

    patience: int | None
    min_delta: float = 0.002
    best_loss: float = float("inf")
    checkpoints_without_improvement: int = 0
    stopped: bool = False

    def update(self, validation_loss: float) -> bool:
        """Record one checkpoint's validation loss; returns True when training should stop."""
        if validation_loss < self.best_loss * (1.0 - self.min_delta):
            self.best_loss = validation_loss
            self.checkpoints_without_improvement = 0
        else:
            self.checkpoints_without_improvement += 1
        if self.patience is not None and self.checkpoints_without_improvement >= self.patience:
            self.stopped = True
        return self.stopped

    def state(self) -> dict:
        return {
            "best_loss": self.best_loss,
            "checkpoints_without_improvement": self.checkpoints_without_improvement,
            "stopped": self.stopped,
        }


#: Monitored spectra shown with their predictions at every checkpoint.
N_EXAMPLES = 10


class Monitor:
    """A fixed set of unaugmented spectra scored during training."""

    def __init__(self, spectra: SpectrumSet, rows: np.ndarray, library: Library, tokenizer: SmilesTokenizer) -> None:
        self.peak_lists = [spectra.peaks(int(i)) for i in rows]
        self.solvent = spectra.meta["solvent_id"].to_numpy()[rows]
        self.ik14 = spectra.meta["ik14"].to_numpy()[rows]
        self.library = library
        self.library_ik14 = library.table["ik14"].to_numpy()
        self.library_rows = library.rows_for(self.ik14)
        self.smiles = spectra.meta["smiles"].to_numpy()[rows]
        self.library_smiles = library.table["smiles"].to_numpy()
        self.tokens = [tokenizer.encode(smiles) for smiles in self.smiles]

    def _inputs(self, spectra: list[int]) -> dict[str, torch.Tensor]:
        return collate_spectra([self.peak_lists[i] for i in spectra], self.solvent[spectra])

    @torch.no_grad()
    def validation_loss(self, model: HSQCModel, device: torch.device, config: TrainConfig) -> dict:
        """The training objective on the monitored spectra, without augmentation or dropout.

        Spectra whose structure cannot be tokenised or is not in the library are left out.
        """
        model.eval()
        names = ("loss", "loss_tokens", "loss_fp")
        usable = [
            i
            for i in range(len(self.peak_lists))
            if self.tokens[i] is not None and len(self.tokens[i]) <= MAX_TOKENS and self.library_rows[i] >= 0
        ]
        totals = dict.fromkeys(names, 0.0)
        for start in range(0, len(usable), 64):
            rows = usable[start : start + 64]
            batch = self._inputs(rows)
            batch["tokens"] = collate_tokens([np.asarray(self.tokens[i], dtype=np.int64) for i in rows])
            bits = [self.library.fingerprints.row(int(self.library_rows[i])) for i in rows]
            batch_rows = np.repeat(np.arange(len(bits)), [len(b) for b in bits])
            batch["fingerprint_index"] = torch.from_numpy(np.stack([batch_rows, np.concatenate(bits)]).astype(np.int64))
            losses = compute_losses(model, {k: v.to(device) for k, v in batch.items()}, config)
            for name in names:
                totals[name] += losses[name].item() * len(rows)
        model.train()
        return {f"val_{name}": float(value / max(len(usable), 1)) for name, value in totals.items()}

    @torch.no_grad()
    def score(self, model: HSQCModel, tokenizer: SmilesTokenizer, device: torch.device, *, use_decoder: bool) -> dict:
        """Greedy-decoding exact match and fingerprint-retrieval top-1 over the full library.

        ``examples`` holds the first few monitored spectra with what the model said for each, so a
        person can see what the predictions look like and not only how many are exactly right.
        """
        model.eval()
        chem.silence_rdkit()
        n_decoded = n_retrieved = 0
        examples: list[dict] = []
        spectra = list(range(len(self.peak_lists)))
        for start in range(0, len(spectra), 64):
            rows = spectra[start : start + 64]
            batch = {k: v.to(device) for k, v in self._inputs(rows).items()}
            memory, memory_padding = model.encode(batch["peaks"], batch["peak_mask"], batch["solvent"])
            z = model.fingerprint_logits(memory).float().cpu().numpy()
            best_row = np.asarray(self.library.csr.dot(z.T)).argmax(axis=0)
            retrieved_right = self.library_ik14[best_row] == self.ik14[rows]
            n_retrieved += int(retrieved_right.sum())
            decoded: list[str | None] = [None] * len(rows)
            decoded_right: list[bool | None] = [None] * len(rows)
            decoded_valid: list[bool | None] = [None] * len(rows)
            if use_decoder:
                tokens, _, _ = beam_search(model, memory, memory_padding, beam_size=1, max_tokens=MAX_TOKENS)
                for i, sequence in enumerate(tokens[:, 0].cpu().numpy()):
                    decoded[i] = tokenizer.decode(sequence.tolist())
                    predicted = chem.ik14_of_smiles(decoded[i])
                    decoded_valid[i] = predicted is not None
                    decoded_right[i] = predicted is not None and predicted == self.ik14[rows[i]]
                    n_decoded += int(decoded_right[i])
            for i, row in enumerate(rows):
                if len(examples) == N_EXAMPLES:
                    break
                examples.append(
                    {
                        "true": str(self.smiles[row]),
                        "decoded": decoded[i],
                        "decoded_valid": decoded_valid[i],
                        "decoded_right": decoded_right[i],
                        "retrieved": str(self.library_smiles[best_row[i]]),
                        "retrieved_right": bool(retrieved_right[i]),
                    }
                )
        model.train()
        n = len(spectra)
        return {
            "n": n,
            "decoder_top1": n_decoded / max(n, 1) if use_decoder else None,
            "retrieval_top1": n_retrieved / max(n, 1),
            "examples": examples,
        }


def _build_monitor(
    config: TrainConfig,
    simulated: SpectrumSet,
    experimental: SpectrumSet,
    library: Library,
    tokenizer: SmilesTokenizer,
    subset: frozenset[str] | None = None,
) -> Monitor:
    """The spectra a run is monitored on. With ``subset`` the simulated ones are limited to those molecules."""
    rng = np.random.default_rng(config.seed)
    if config.monitor == "sim_val":
        in_val = (simulated.meta["sim_split"] == SIM_VAL).to_numpy(copy=True)
        if subset is not None:
            in_val &= simulated.meta["ik14"].isin(subset).to_numpy()
        candidates = np.flatnonzero(in_val)
        spectra = simulated
    else:
        candidates = np.flatnonzero((experimental.meta["split"] == "val_scaffold").to_numpy())
        spectra = experimental
    if len(candidates) == 0:
        raise ValueError(f"no spectra to monitor for {config.monitor!r}")
    rows = np.sort(rng.choice(candidates, size=min(config.eval_spectra, len(candidates)), replace=False))
    return Monitor(spectra, rows, library, tokenizer)


def _save_checkpoint(
    path: Path,
    model: HSQCModel,
    optimizer,
    step: int,
    config: TrainConfig,
    tokenizer,
    best: float,
    early_stopping: dict,
) -> None:
    torch.save(
        {
            "model": model.state_dict(),
            "model_config": model.config.model_dump(),
            "vocabulary": tokenizer.vocabulary,
            "train_config": config.model_dump(),
            "optimizer": optimizer.state_dict(),
            "step": step,
            "best_monitor": best,
            "early_stopping": early_stopping,
        },
        path,
    )


def gpu_usage(device: torch.device) -> dict[str, float]:
    """How busy the GPU is right now and how much of its memory is in use, read from ``nvidia-smi``.

    A point sample, so single values are noisy; the average over a run's log is what to read.
    Returns an empty dict on CPU or when ``nvidia-smi`` gives no answer: this is a diagnostic,
    so training carries on without it.
    """
    if device.type != "cuda":
        return {}
    query = ["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total", "--format=csv,noheader,nounits"]
    try:
        answer = subprocess.run(query, capture_output=True, text=True, timeout=20, check=True).stdout
        utilization, used_mb, total_mb = (float(value) for value in answer.strip().splitlines()[0].split(","))
    except (OSError, subprocess.SubprocessError, ValueError, IndexError) as error:
        LOGGER.warning("could not read GPU usage from nvidia-smi: %s", error)
        return {}
    return {
        "gpu_utilization": utilization,
        "gpu_memory_gb": round(used_mb / 1024, 2),
        "gpu_memory_total_gb": round(total_mb / 1024, 2),
    }


class TrainingSession:
    """One training run that can be advanced in chunks and continued after an interruption.

    Building a session loads the tables, the model and, with ``resume``, the last checkpoint of
    the run. ``run(until_step)`` then trains up to that step, writes a checkpoint and returns, so
    a caller can persist the checkpoint between chunks. ``train`` is the one-shot wrapper.
    """

    def __init__(self, config: TrainConfig, *, resume: bool = False) -> None:
        torch.manual_seed(config.seed)
        self.config = config
        self.device = resolve_device(config.device)
        self.run_dir = paths.runs_dir() / config.run_name
        self.run_dir.mkdir(parents=True, exist_ok=True)
        (self.run_dir / "config.yaml").write_text(yaml.safe_dump(config.model_dump(), sort_keys=False))

        library = load_library()
        simulated = load_simulated()
        experimental = load_experimental()
        self.tokenizer = get_tokenizer(simulated, experimental)
        noise_path = paths.processed_dir() / paths.NOISE_MODEL
        noise = NoiseModel.load(noise_path) if noise_path.exists() else NoiseModel()
        if noise.is_fallback:
            LOGGER.warning("using fallback noise parameters; run `hsqc-model fit-noise` for fitted ones")

        subset = simulated_subset_of(config.data)
        sim_arrays = exp_arrays = None
        counts: dict[str, dict[str, int]] = {}
        if config.batch.experimental_fraction < 1:
            sim_arrays, counts["simulated"] = build_train_arrays(
                simulated, simulated_mask(simulated, config.data, subset), self.tokenizer, library
            )
        if config.batch.experimental_fraction > 0:
            exp_arrays, counts["experimental"] = build_train_arrays(
                experimental, experimental_mask(experimental, config.data), self.tokenizer, library
            )
            counts["experimental"]["molecules"] = exp_arrays.n_groups
        LOGGER.info("training data: %s", counts)
        (self.run_dir / "data_counts.json").write_text(json.dumps(counts, indent=1))

        n_experimental_per_batch = int(round(config.batch.batch_size * config.batch.experimental_fraction))
        if config.steps is not None:
            self.total_steps = config.steps
        else:
            self.total_steps = int(math.ceil(config.epochs * exp_arrays.n_groups / n_experimental_per_batch))

        self.step, self.best = 0, -1.0
        self.early_stopping = EarlyStopping(config.early_stopping_patience, config.early_stopping_min_delta)
        self.last_path, self.best_path = self.run_dir / "last.pt", self.run_dir / "best.pt"
        checkpoint = None
        if resume and self.last_path.exists():
            self.model, _, checkpoint = load_model(self.last_path, self.device)
            # A run started with an option this package does not implement cannot be continued.
            refuse_removed_options(checkpoint.get("train_config", {}))
            refuse_other_modalities(checkpoint.get("train_config", {}))
            self.step, self.best = int(checkpoint["step"]), float(checkpoint.get("best_monitor", -1.0))
            saved = checkpoint.get("early_stopping") or {}
            self.early_stopping.best_loss = float(saved.get("best_loss", float("inf")))
            self.early_stopping.checkpoints_without_improvement = int(saved.get("checkpoints_without_improvement", 0))
            # A run that stopped early stays stopped, unless the patience was removed or raised since.
            self.early_stopping.stopped = bool(saved.get("stopped", False)) and (
                config.early_stopping_patience is not None
                and self.early_stopping.checkpoints_without_improvement >= config.early_stopping_patience
            )
            LOGGER.info("resuming run %s from step %s", config.run_name, self.step)
        elif config.init_from:
            self.model, checkpoint_tokenizer, _ = load_model(resolve_checkpoint(config.init_from), self.device)
            if checkpoint_tokenizer.vocabulary != self.tokenizer.vocabulary:
                raise ValueError("the checkpoint in init_from was trained with a different vocabulary")
        else:
            model_config = ModelConfig(vocab_size=len(self.tokenizer), **config.model)
            self.model = HSQCModel(model_config).to(self.device)
        self.model.train()
        LOGGER.info(
            "run %s: %s steps on %s, %.1fM parameters",
            config.run_name, self.total_steps, self.device, count_parameters(self.model) / 1e6,
        )  # fmt: skip

        decay = [p for p in self.model.parameters() if p.ndim >= 2]
        no_decay = [p for p in self.model.parameters() if p.ndim < 2]
        self.optimizer = torch.optim.AdamW(
            [{"params": decay, "weight_decay": config.weight_decay}, {"params": no_decay, "weight_decay": 0.0}],
            lr=config.learning_rate,
            betas=(0.9, 0.98),
        )
        if checkpoint is not None:
            self.optimizer.load_state_dict(checkpoint["optimizer"])

        stream = BatchStream(
            simulated=sim_arrays,
            experimental=exp_arrays,
            fingerprints=library.fingerprints,
            noise=noise,
            tokenizer=self.tokenizer,
            config=config.batch.model_copy(update={"seed": config.seed + self.step}),
        )
        self._loader = DataLoader(
            stream,
            batch_size=None,
            num_workers=config.num_workers,
            prefetch_factor=2 if config.num_workers else None,
            persistent_workers=bool(config.num_workers),
        )
        self._batches = iter(self._loader)
        self._monitor = _build_monitor(config, simulated, experimental, library, self.tokenizer, subset)
        self._use_amp = self.device.type == "cuda" and config.precision == "bf16"
        if self.device.type == "cuda":
            torch.backends.cuda.matmul.allow_tf32 = True
            torch.backends.cudnn.allow_tf32 = True

    @property
    def done(self) -> bool:
        return self.step >= self.total_steps or self.early_stopping.stopped

    def run(self, until_step: int | None = None) -> int:
        """Train up to ``until_step`` (default: the end), checkpoint, and return the step reached."""
        config, model, device = self.config, self.model, self.device
        target = self.total_steps if until_step is None else min(until_step, self.total_steps)
        if self.early_stopping.stopped:
            return self.step
        window_start, window_step, data_wait = time.time(), self.step, 0.0
        with (self.run_dir / "log.jsonl").open("a") as log:
            for step in range(self.step, target):
                fetch_start = time.time()
                cpu_batch = next(self._batches)
                data_wait += time.time() - fetch_start
                batch = {k: v.to(device, non_blocking=True) for k, v in cpu_batch.items()}
                lr = learning_rate_at(step, config, self.total_steps)
                for group in self.optimizer.param_groups:
                    group["lr"] = lr
                with torch.autocast(device_type=device.type, dtype=torch.bfloat16, enabled=self._use_amp):
                    losses = compute_losses(model, batch, config)
                self.optimizer.zero_grad(set_to_none=True)
                losses["loss"].backward()
                # The norm before clipping: the first thing to read when the loss plateaus or jumps.
                grad_norm = torch.nn.utils.clip_grad_norm_(model.parameters(), config.grad_clip)
                self.optimizer.step()

                done = step + 1
                self.step = done
                if done % config.log_every == 0 or done == self.total_steps:
                    now = time.time()
                    rate = (done - window_step) / max(now - window_start, 1e-9)
                    record = {
                        "step": done,
                        "lr": lr,
                        "steps_per_second": rate,
                        "hours_remaining": (self.total_steps - done) / rate / 3600,
                        # Share of the time the training loop sat waiting for the data loader. Near zero
                        # means the GPU is the limit; a large share means the loader is.
                        "data_wait_fraction": data_wait / max(now - window_start, 1e-9),
                        "grad_norm": float(grad_norm),
                        **gpu_usage(device),
                        **{name: value.item() for name, value in losses.items()},
                    }
                    if not math.isfinite(record["loss"]):
                        raise FloatingPointError(f"loss became {record['loss']} at step {done}")
                    log.write(json.dumps(record) + "\n")
                    log.flush()
                    LOGGER.info(
                        "step %s/%s loss %.4f (tokens %.4f, fp %.5f) %.2f steps/s, %.1f h left, "
                        "data wait %.0f%%, GPU %s%% busy, %s of %s GB",
                        done, self.total_steps, record["loss"], record["loss_tokens"], record["loss_fp"], rate,
                        record["hours_remaining"], 100 * record["data_wait_fraction"],
                        record.get("gpu_utilization", "n/a"), record.get("gpu_memory_gb", "n/a"),
                        record.get("gpu_memory_total_gb", "n/a"),
                    )  # fmt: skip
                    window_start, window_step, data_wait = now, done, 0.0

                if done % config.eval_every == 0 or done == target:
                    scores = self._monitor.score(model, self.tokenizer, device, use_decoder=config.decoder_weight > 0)
                    scores.update(self._monitor.validation_loss(model, device, config))
                    stop = self.early_stopping.update(scores["val_loss"])
                    scores["checkpoints_without_improvement"] = self.early_stopping.checkpoints_without_improvement
                    value = scores["decoder_top1"] if config.decoder_weight > 0 else scores["retrieval_top1"]
                    log.write(json.dumps({"step": done, "monitor": config.monitor, **scores}) + "\n")
                    log.flush()
                    shown = {name: value for name, value in scores.items() if name != "examples"}
                    LOGGER.info("step %s monitor %s: %s", done, config.monitor, shown)
                    is_best = value > self.best
                    self.best = max(self.best, value)
                    _save_checkpoint(
                        self.last_path, model, self.optimizer, done, config, self.tokenizer, self.best,
                        self.early_stopping.state(),
                    )  # fmt: skip
                    if is_best:
                        _save_checkpoint(
                            self.best_path, model, self.optimizer, done, config, self.tokenizer, self.best,
                            self.early_stopping.state(),
                        )  # fmt: skip
                    window_start, window_step = time.time(), done
                    if stop:
                        stopper = self.early_stopping
                        LOGGER.info(
                            "stopping early at step %s: no validation-loss improvement for %s checkpoints (best %.4f)",
                            done,
                            stopper.checkpoints_without_improvement,
                            stopper.best_loss,
                        )
                        break
        return self.step

    def close(self) -> None:
        """Stop the data-loader workers."""
        self._batches = None
        self._loader = None


def train(config: TrainConfig, *, resume: bool = False) -> Path:
    """Run one training job to the end and return its run directory."""
    session = TrainingSession(config, resume=resume)
    session.run()
    session.close()
    return session.run_dir
