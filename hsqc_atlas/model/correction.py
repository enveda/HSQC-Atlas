"""Correction of the simulated reference shifts towards measured ones.

A simulated spectrum is not what is measured for its structure. Here a small network learns measured minus simulated
for one simulated peak from its position, the solvent of the measured spectrum, the simulated peaks around it and
the atoms it belongs to (``data.atoms``). It is fitted on the matched peaks of the open training spectra and then
run once for every simulated peak of the reference set and every solvent class. Only the resulting array is needed
at query time (``ShiftCorrection``): peak matching adds it to the simulated spectrum of each candidate.

Nothing here reads a ``test_*`` split. ``val_scaffold`` is only scored, never fitted on.
"""

import hashlib
import json
import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import torch
from torch import nn

from hsqc_atlas.model import paths
from hsqc_atlas.model.constants import SEED, SOLVENT_CLASSES, SPLIT_TRAIN, SPLIT_VAL_SCAFFOLD, UNKNOWN_SOLVENT_ID
from hsqc_atlas.model.data.atoms import HASH_COLUMNS, RADII
from hsqc_atlas.model.data.peaks import C_COST_SCALE, assign_peaks
from hsqc_atlas.model.data.splits import known_compound_holdout, measured_subset
from hsqc_atlas.model.data.store import MissingTableError, SpectrumSet

LOGGER = logging.getLogger(__name__)

#: Atoms of one peak whose environments the network reads; more are rare (several atoms on one peak).
SLOTS = 4
EPOCHS = 30
#: Networks that differ only in their seed; the stored shift is the mean of their predictions.
FITS = 5
BATCH_SIZE = 2048
PREDICT_BATCH = 65536
#: Share of the training scaffolds held out of the fit to choose the epoch.
HELD_OUT_SHARE = 0.1
#: Simulated neighbours further than this (in matching cost) all count the same.
NEAREST_CAP = 5.0
_C_PERIODS = (100.0, 50.0, 20.0, 10.0, 5.0)
_H_PERIODS = (5.0, 2.0, 1.0, 0.5)
N_POSITION = 2 + 2 * (len(_C_PERIODS) + len(_H_PERIODS))
N_CONTEXT = 10

#: Predicts measured minus simulated, (n, 2) in ppm, for simulated peaks (flat index) and solvent class ids.
ShiftModel = Callable[[np.ndarray, np.ndarray], np.ndarray]


def matching_cost(residual: np.ndarray) -> np.ndarray:
    """Matching cost of a (13C, 1H) difference in ppm, as ``data.peaks.match_cost`` counts it."""
    return np.sqrt((residual[:, 0] / C_COST_SCALE) ** 2 + residual[:, 1] ** 2)


def peaks_identity(lengths: np.ndarray, peaks_c: np.ndarray, peaks_h: np.ndarray) -> str:
    """A checksum of the simulated peak lists a correction belongs to."""
    digest = hashlib.sha256()
    for array, dtype in ((lengths, np.int64), (peaks_c, np.float32), (peaks_h, np.float32)):
        digest.update(np.ascontiguousarray(array, dtype=dtype).tobytes())
    return digest.hexdigest()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 22), b""):
            digest.update(chunk)
    return digest.hexdigest()


def flat_simulated_peaks(simulated: SpectrumSet) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(13C, 1H, offsets) of every simulated peak, in the order of the reference set.

    ``baseline.reference_spectra`` keeps the simulated rows with ``n_peaks`` above 0, in table order. Rows it
    drops must be empty, so that the flat arrays of the whole table are the flat arrays of the reference set.
    """
    lengths = simulated.peaks_c.lengths()
    if (lengths != simulated.meta["n_peaks"].to_numpy()).any():
        raise ValueError("simulated.parquet: n_peaks does not match the stored peak lists; ingest it again")
    return simulated.peaks_c.flat, simulated.peaks_h.flat, simulated.peaks_c.offsets


def peak_context(simulated: SpectrumSet) -> np.ndarray:
    """What describes a simulated peak besides its position, shape (n_peaks, N_CONTEXT).

    Per peak: the matching cost to the nearest other simulated peak of the structure and how many lie within
    0.5 and 1.0. Per structure: heavy atoms, peak count, mean 13C and 1H, and the share of peaks above
    100 ppm, between 60 and 100 ppm and below 40 ppm in 13C.
    """
    peaks_c, peaks_h, offsets = flat_simulated_peaks(simulated)
    context = np.zeros((len(peaks_c), N_CONTEXT), dtype=np.float32)
    n_heavy = simulated.meta["n_heavy"].to_numpy()
    for row in np.flatnonzero(np.diff(offsets) > 0):
        a, b = offsets[row], offsets[row + 1]
        c, h = peaks_c[a:b].astype(np.float64), peaks_h[a:b].astype(np.float64)
        d_c = (c[:, None] - c[None, :]) / C_COST_SCALE
        between = np.sqrt(d_c * d_c + (h[:, None] - h[None, :]) ** 2)
        np.fill_diagonal(between, np.inf)
        context[a:b, 0] = np.minimum(between.min(axis=1), NEAREST_CAP) if b - a > 1 else NEAREST_CAP
        context[a:b, 1] = (between < 0.5).sum(axis=1)
        context[a:b, 2] = (between < 1.0).sum(axis=1)
        context[a:b, 3:] = (
            n_heavy[row], b - a, c.mean(), h.mean(), (c > 100).mean(), ((c > 60) & (c <= 100)).mean(), (c < 40).mean()
        )  # fmt: skip
    return context


def matched_pairs(
    experimental: SpectrumSet,
    simulated: SpectrumSet,
    *,
    exclude_sources: tuple[str, ...] = (),
    measured_fraction: float = 1.0,
    known_holdout_fraction: float = 0.0,
) -> pd.DataFrame:
    """The matched peaks of measured spectra and the simulated spectrum of their structure.

    Spectra: the open training spectra and ``val_scaffold``, when the structure has a simulated spectrum.
    ``exclude_sources`` and ``measured_fraction`` limit the training spectra only (``splits.measured_subset``,
    the ablations); ``val_scaffold`` is never fitted and stays whole.
    ``known_holdout_fraction`` leaves out the training spectra a run holds out as known-compound queries
    (``splits.known_compound_holdout``), so that a correction used to score them has not seen them.

    Returns:
        One row per matched peak: ``peak`` (flat index of the simulated peak), ``d_c`` and ``d_h`` (measured
        minus simulated, ppm), ``solvent_id``, ``scaffold`` and ``is_val``.
    """
    meta = experimental.meta
    _, _, offsets = flat_simulated_peaks(simulated)
    sim_row = {ik14: i for i, ik14 in enumerate(simulated.meta["ik14"])}
    train = (meta["split"] == SPLIT_TRAIN) & meta["train_grade"] & meta["is_open"]
    train &= measured_subset(meta, exclude_sources, measured_fraction)
    if known_holdout_fraction > 0:
        train &= ~known_compound_holdout(meta, known_holdout_fraction)
    val = meta["split"] == SPLIT_VAL_SCAFFOLD
    wanted = ((train | val) & meta["ik14"].isin(sim_row)).to_numpy()
    scaffold, solvent, split = meta["scaffold"].to_numpy(), meta["solvent_id"].to_numpy(), meta["split"].to_numpy()
    frames = []
    for i in np.flatnonzero(wanted):
        row = sim_row[meta["ik14"].iat[i]]
        measured = experimental.peaks(int(i)).astype(np.float64)
        sim = simulated.peaks(row).astype(np.float64)
        a, b, _ = assign_peaks(measured, sim)
        if len(a) == 0:
            continue
        frames.append(
            pd.DataFrame(
                {
                    "peak": offsets[row] + b,
                    "d_c": measured[a, 0] - sim[b, 0],
                    "d_h": measured[a, 1] - sim[b, 1],
                    "solvent_id": solvent[i],
                    "scaffold": scaffold[i],
                    "is_val": split[i] == SPLIT_VAL_SCAFFOLD,
                }
            )
        )
    if not frames:
        raise ValueError("no measured spectrum has a matched peak in its simulated spectrum")
    return pd.concat(frames, ignore_index=True)


def held_out_scaffolds(pairs: pd.DataFrame, seed: int = SEED) -> set[str]:
    """A tenth of the training scaffolds, kept out of the fit to choose the epoch."""
    scaffolds = np.array(sorted(set(pairs.loc[~pairs["is_val"], "scaffold"])))
    n_held = int(len(scaffolds) * HELD_OUT_SHARE)
    return set(np.random.default_rng(seed).choice(scaffolds, size=n_held, replace=False).tolist())


def environment_index(atoms: pd.DataFrame, offsets: np.ndarray, fit_peaks: np.ndarray) -> tuple[np.ndarray, int]:
    """Environment ids of the atoms of every simulated peak, for the network's embedding.

    Args:
        atoms: the table of ``data.atoms.assign_atoms``.
        offsets: offsets of the simulated peak lists (``flat_simulated_peaks``).
        fit_peaks: flat indices of the simulated peaks the network is fitted on.

    Returns:
        (ids of shape (n_peaks, SLOTS, RADII), number of ids). Id 0 means no atom in that slot or an
        environment that no atom of a fitted peak has; the network gives it a zero vector.
    """
    peak = offsets[atoms["sim_row"].to_numpy()] + atoms["peak"].to_numpy()
    if len(peak) and (np.diff(peak) < 0).any():
        raise ValueError("the atoms table is not sorted by simulated row and peak")
    starts = np.flatnonzero(np.r_[True, np.diff(peak) != 0]) if len(peak) else np.zeros(0, dtype=np.int64)
    slot = np.arange(len(peak)) - np.repeat(starts, np.diff(np.r_[starts, len(peak)]))
    keep = slot < SLOTS
    peak, slot = peak[keep], slot[keep]
    in_fit = np.isin(peak, fit_peaks)
    ids = np.zeros((int(offsets[-1]), SLOTS, RADII), dtype=np.int32)
    n_ids = 1
    for radius, name in enumerate(HASH_COLUMNS):
        values = atoms[name].to_numpy()[keep]
        known = np.unique(values[in_fit])
        position = np.minimum(np.searchsorted(known, values), max(len(known) - 1, 0))
        seen = known[position] == values if len(known) else np.zeros(len(values), dtype=bool)
        ids[peak, slot, radius] = np.where(seen, position + n_ids, 0)
        n_ids += len(known)
    return ids, n_ids


@dataclass
class PeakFeatures:
    """What the network reads for every simulated peak; row ``i`` is flat peak ``i``."""

    peaks_c: np.ndarray
    peaks_h: np.ndarray
    context: np.ndarray  # standardised with the fitted peaks
    environments: np.ndarray  # (n_peaks, SLOTS, RADII) ids from ``environment_index``
    n_environments: int

    def batch(self, peak: np.ndarray, solvent: np.ndarray) -> tuple[torch.Tensor, ...]:
        return (
            torch.from_numpy(self.peaks_c[peak].astype(np.float32)),
            torch.from_numpy(self.peaks_h[peak].astype(np.float32)),
            torch.from_numpy(np.asarray(solvent, dtype=np.int64)),
            torch.from_numpy(self.context[peak]),
            torch.from_numpy(self.environments[peak].astype(np.int64)),
        )


def _position(c: torch.Tensor, h: torch.Tensor) -> torch.Tensor:
    parts = [c / 100, h / 5]
    for period in _C_PERIODS:
        parts += [torch.sin(2 * torch.pi * c / period), torch.cos(2 * torch.pi * c / period)]
    for period in _H_PERIODS:
        parts += [torch.sin(2 * torch.pi * h / period), torch.cos(2 * torch.pi * h / period)]
    return torch.stack(parts, dim=1)


class CorrectionNetwork(nn.Module):
    """Measured minus simulated for one simulated peak; 13C is predicted divided by ``C_COST_SCALE``."""

    def __init__(self, n_environments: int, n_solvents: int = len(SOLVENT_CLASSES)) -> None:
        super().__init__()
        self.solvent = nn.Embedding(n_solvents, 8)
        self.environment = nn.Embedding(n_environments, 32, padding_idx=0)
        nn.init.normal_(self.environment.weight, std=0.1)
        with torch.no_grad():
            self.environment.weight[0].zero_()
        self.dropout = nn.Dropout(0.1)
        width = N_POSITION + 8 + N_CONTEXT + 32 * RADII + 1
        self.net = nn.Sequential(
            nn.Linear(width, 256), nn.ReLU(), nn.Linear(256, 256), nn.ReLU(), nn.Linear(256, 256), nn.ReLU(),
            nn.Linear(256, 2),
        )  # fmt: skip
        nn.init.zeros_(self.net[-1].weight)
        nn.init.zeros_(self.net[-1].bias)

    def forward(
        self, c: torch.Tensor, h: torch.Tensor, solvent: torch.Tensor, context: torch.Tensor, environments: torch.Tensor
    ) -> torch.Tensor:
        has_atom = (environments[:, :, 0] > 0).float()
        n_atoms = has_atom.sum(dim=1, keepdim=True)
        mean = self.environment(environments).sum(dim=1) / n_atoms.clamp(min=1).unsqueeze(-1)
        parts = [_position(c, h), self.solvent(solvent), context, self.dropout(mean.flatten(1)), (n_atoms > 0).float()]
        return self.net(torch.cat(parts, dim=1))


def _predict(network: CorrectionNetwork, features: PeakFeatures, peak: np.ndarray, solvent: np.ndarray) -> np.ndarray:
    network.eval()
    chunks = []
    with torch.no_grad():
        for start in range(0, len(peak), PREDICT_BATCH):
            stop = start + PREDICT_BATCH
            chunks.append(network(*features.batch(peak[start:stop], solvent[start:stop])).numpy())
    result = np.concatenate(chunks).astype(np.float64) if chunks else np.zeros((0, 2))
    result[:, 0] *= C_COST_SCALE
    return result


def fit_network(
    features: PeakFeatures,
    pairs: pd.DataFrame,
    in_fit: np.ndarray,
    held_out: np.ndarray,
    *,
    epochs: int = EPOCHS,
    seed: int = SEED,
) -> tuple[ShiftModel, int, float]:
    """Fit the network on the pairs of ``in_fit`` and keep the epoch that is best on ``held_out``.

    This is the one place that knows which model corrects the shifts; another model only has to return the
    same three things.

    Returns:
        (the fitted model, the epoch kept counted from 1, mean matching cost left on the held-out pairs)
    """
    torch.manual_seed(seed)
    network = CorrectionNetwork(features.n_environments)
    peak, solvent = pairs["peak"].to_numpy(), pairs["solvent_id"].to_numpy()
    residual = pairs[["d_c", "d_h"]].to_numpy()
    target = torch.tensor(np.stack([residual[:, 0] / C_COST_SCALE, residual[:, 1]], axis=1), dtype=torch.float32)
    fit_index, held_index = np.flatnonzero(in_fit), np.flatnonzero(held_out)
    steps = epochs * (len(fit_index) // BATCH_SIZE + 1)
    optimiser = torch.optim.AdamW(network.parameters(), lr=1e-3, weight_decay=1e-2)
    schedule = torch.optim.lr_scheduler.OneCycleLR(optimiser, max_lr=2e-3, total_steps=steps)
    rng = np.random.default_rng(seed)
    best, best_state, best_epoch = np.inf, None, 0
    for epoch in range(epochs):
        network.train()
        order = rng.permutation(fit_index)
        for start in range(0, len(order), BATCH_SIZE):
            batch = order[start : start + BATCH_SIZE]
            predicted = network(*features.batch(peak[batch], solvent[batch]))
            loss = (predicted - target[torch.from_numpy(batch)]).abs().mean()
            optimiser.zero_grad()
            loss.backward()
            optimiser.step()
            schedule.step()
        left = residual[held_index] - _predict(network, features, peak[held_index], solvent[held_index])
        cost = float(matching_cost(left).mean()) if len(held_index) else 0.0
        LOGGER.info(
            "epoch %s of %s: mean matching cost on the held-out training scaffolds %.4f", epoch + 1, epochs, cost
        )
        if cost < best or best_state is None:
            best, best_epoch = cost, epoch + 1
            best_state = {name: value.clone() for name, value in network.state_dict().items()}
    network.load_state_dict(best_state)

    def model(peaks: np.ndarray, solvents: np.ndarray) -> np.ndarray:
        return _predict(network, features, np.asarray(peaks), np.asarray(solvents))

    return model, best_epoch, best


@dataclass(frozen=True)
class FitNumbers:
    """How well the fitted correction does; costs are mean matching costs of matched peaks.

    The ``*_after`` costs are those of the stored correction, the mean of the fits; the ``single_fit_*``
    tuples hold the same for each fit alone.
    """

    epochs: int
    best_epochs: tuple[int, ...]
    single_fit_held_out_after: tuple[float, ...]
    single_fit_val_scaffold_after: tuple[float, ...]
    n_fit: int
    n_held_out: int
    n_val_scaffold: int
    share_of_pairs_with_an_atom: float
    held_out_before: float
    held_out_after: float
    val_scaffold_before: float
    val_scaffold_after: float

    @property
    def val_scaffold_removed(self) -> float:
        return 1 - self.val_scaffold_after / self.val_scaffold_before

    @property
    def held_out_removed(self) -> float:
        return 1 - self.held_out_after / self.held_out_before

    @property
    def single_fit_val_scaffold_removed(self) -> tuple[float, ...]:
        return tuple(1 - after / self.val_scaffold_before for after in self.single_fit_val_scaffold_after)


@dataclass(frozen=True)
class ShiftCorrection:
    """Measured minus simulated for every simulated peak of the reference set, per solvent class.

    ``shifts`` has shape (stored solvents, peaks, 2) with 13C divided by ``C_COST_SCALE``; ``solvent_row``
    says which stored solvent a solvent class id reads (a class with no training pairs reads ``unknown``).
    """

    shifts: np.ndarray
    solvent_row: np.ndarray
    identity: str  # ``peaks_identity`` of the simulated peak lists it was built for

    def __post_init__(self) -> None:
        if self.shifts.ndim != 3 or self.shifts.shape[2] != 2:
            raise ValueError(f"shifts must have shape (solvents, peaks, 2), not {self.shifts.shape}")
        if len(self.solvent_row) != len(SOLVENT_CLASSES) or self.solvent_row.max() >= self.shifts.shape[0]:
            raise ValueError("solvent_row does not cover the solvent classes or points past the stored solvents")

    @property
    def n_peaks(self) -> int:
        return int(self.shifts.shape[1])

    def shift(self, start: int, stop: int, solvent_id: int) -> np.ndarray:
        """The (13C, 1H) shift in ppm to add to the simulated peaks ``start`` to ``stop`` for one solvent class."""
        if not 0 <= solvent_id < len(self.solvent_row):
            raise ValueError(f"unknown solvent class id {solvent_id}")
        moved = np.asarray(self.shifts[self.solvent_row[solvent_id], start:stop], dtype=np.float64)
        moved[:, 0] *= C_COST_SCALE
        return moved


def residual_table(experimental: SpectrumSet, simulated: SpectrumSet, correction: ShiftCorrection) -> pd.DataFrame:
    """The simulator's error, peak by peak: measured minus simulated shift before and after the correction.

    One row per matched peak of the open training spectra and of ``val_scaffold`` (``matched_pairs``). The
    ``val_scaffold`` rows were never fitted, so they are the ones to plot.

    Returns:
        ``solvent`` (class name), ``is_val``, ``d_c`` and ``d_h`` (measured minus simulated, ppm),
        ``d_c_corrected`` and ``d_h_corrected`` (the same after the stored shift for the spectrum's solvent),
        ``cost`` and ``cost_corrected`` (``matching_cost`` of the two residuals).
    """
    pairs = matched_pairs(experimental, simulated)
    peak, solvent = pairs["peak"].to_numpy(), pairs["solvent_id"].to_numpy()
    stored = np.asarray(correction.shifts[correction.solvent_row[solvent], peak], dtype=np.float64)
    raw = pairs[["d_c", "d_h"]].to_numpy(dtype=np.float64)
    corrected = raw - stored * np.array([C_COST_SCALE, 1.0])
    return pd.DataFrame(
        {
            "solvent": np.asarray(SOLVENT_CLASSES)[solvent],
            "is_val": pairs["is_val"].to_numpy(),
            "d_c": raw[:, 0],
            "d_h": raw[:, 1],
            "d_c_corrected": corrected[:, 0],
            "d_h_corrected": corrected[:, 1],
            "cost": matching_cost(raw),
            "cost_corrected": matching_cost(corrected),
        }
    )


def fit_shift_correction(
    experimental: SpectrumSet,
    simulated: SpectrumSet,
    atoms: pd.DataFrame,
    array_path: Path,
    *,
    epochs: int = EPOCHS,
    fits: int = FITS,
    seed: int = SEED,
    exclude_sources: tuple[str, ...] = (),
    measured_fraction: float = 1.0,
    known_holdout_fraction: float = 0.0,
) -> tuple[ShiftCorrection, FitNumbers, dict[str, int]]:
    """Fit the correction and write the shift of every simulated peak for every solvent class to ``array_path``.

    ``fits`` networks are fitted on the same pairs with the same held-out training scaffolds; fit ``i`` uses
    seed ``seed + i`` for its weights and the order of its batches and keeps its own best epoch. The stored
    shift is the mean of their predictions.

    Returns:
        (the correction, the numbers of the fit, fitted pairs per solvent class)
    """
    if fits < 1:
        raise ValueError(f"fits must be 1 or more, not {fits}")
    peaks_c, peaks_h, offsets = flat_simulated_peaks(simulated)
    pairs = matched_pairs(
        experimental,
        simulated,
        exclude_sources=exclude_sources,
        measured_fraction=measured_fraction,
        known_holdout_fraction=known_holdout_fraction,
    )
    is_val = pairs["is_val"].to_numpy()
    held_out = ~is_val & pairs["scaffold"].isin(held_out_scaffolds(pairs, seed)).to_numpy()
    in_fit = ~is_val & ~held_out
    LOGGER.info("matched peaks: %s to fit, %s held out, %s of val_scaffold", in_fit.sum(), held_out.sum(), is_val.sum())

    peak = pairs["peak"].to_numpy()
    environments, n_environments = environment_index(atoms, offsets, np.unique(peak[in_fit]))
    context = peak_context(simulated)
    mean, spread = context[peak[in_fit]].mean(axis=0), context[peak[in_fit]].std(axis=0)
    features = PeakFeatures(
        peaks_c=peaks_c,
        peaks_h=peaks_h,
        context=((context - mean) / np.where(spread > 0, spread, 1.0)).astype(np.float32),
        environments=environments,
        n_environments=n_environments,
    )
    residual = pairs[["d_c", "d_h"]].to_numpy()
    models, best_epochs, predicted = [], [], []
    for i in range(fits):
        single, best_epoch, _ = fit_network(features, pairs, in_fit, held_out, epochs=epochs, seed=seed + i)
        models.append(single)
        best_epochs.append(best_epoch)
        predicted.append(single(peak, pairs["solvent_id"].to_numpy()))
        LOGGER.info(
            "fit %s of %s: epoch %s kept, val_scaffold matched peaks %.4f",
            i + 1,
            fits,
            best_epoch,
            float(matching_cost((residual - predicted[-1])[is_val]).mean()),
        )

    def model(peaks: np.ndarray, solvents: np.ndarray) -> np.ndarray:
        return np.mean([single(peaks, solvents) for single in models], axis=0)

    left = residual - np.mean(predicted, axis=0)
    numbers = FitNumbers(
        epochs=epochs,
        best_epochs=tuple(best_epochs),
        single_fit_held_out_after=tuple(float(matching_cost((residual - p)[held_out]).mean()) for p in predicted),
        single_fit_val_scaffold_after=tuple(float(matching_cost((residual - p)[is_val]).mean()) for p in predicted),
        n_fit=int(in_fit.sum()),
        n_held_out=int(held_out.sum()),
        n_val_scaffold=int(is_val.sum()),
        share_of_pairs_with_an_atom=float((environments[peak, 0, 0] > 0).mean()),
        held_out_before=float(matching_cost(residual[held_out]).mean()),
        held_out_after=float(matching_cost(left[held_out]).mean()),
        val_scaffold_before=float(matching_cost(residual[is_val]).mean()),
        val_scaffold_after=float(matching_cost(left[is_val]).mean()),
    )
    LOGGER.info(
        "mean of %s fits: val_scaffold matched peaks %.4f to %.4f (%.1f%% removed)",
        fits,
        numbers.val_scaffold_before,
        numbers.val_scaffold_after,
        100 * numbers.val_scaffold_removed,
    )

    # A solvent class the network never saw reads the prediction for an unknown solvent.
    fitted = np.bincount(pairs.loc[in_fit, "solvent_id"].to_numpy(), minlength=len(SOLVENT_CLASSES))
    stored = [i for i in range(len(SOLVENT_CLASSES)) if fitted[i] > 0 or i == UNKNOWN_SOLVENT_ID]
    solvent_row = np.array(
        [stored.index(i if fitted[i] > 0 else UNKNOWN_SOLVENT_ID) for i in range(len(SOLVENT_CLASSES))], dtype=np.int64
    )
    n_peaks = len(peaks_c)
    shifts = np.lib.format.open_memmap(array_path, mode="w+", dtype=np.float16, shape=(len(stored), n_peaks, 2))
    every_peak = np.arange(n_peaks)
    for position, solvent_id in enumerate(stored):
        for start in range(0, n_peaks, 1 << 20):
            chunk = every_peak[start : start + (1 << 20)]
            moved = model(chunk, np.full(len(chunk), solvent_id))
            moved[:, 0] /= C_COST_SCALE
            shifts[position, start : start + len(chunk)] = moved
        LOGGER.info("solvent %s: shifts of %s simulated peaks written", SOLVENT_CLASSES[solvent_id], n_peaks)
    shifts.flush()
    lengths = np.diff(offsets)
    correction = ShiftCorrection(
        shifts=np.load(array_path, mmap_mode="r"),
        solvent_row=solvent_row,
        identity=peaks_identity(lengths[lengths > 0], peaks_c, peaks_h),
    )
    return correction, numbers, {SOLVENT_CLASSES[i]: int(fitted[i]) for i in range(len(SOLVENT_CLASSES))}


def build_shift_correction(
    experimental: SpectrumSet,
    simulated: SpectrumSet,
    atoms: pd.DataFrame,
    processed: Path | None = None,
    *,
    epochs: int = EPOCHS,
    fits: int = FITS,
    seed: int = SEED,
    exclude_sources: tuple[str, ...] = (),
    measured_fraction: float = 1.0,
    known_holdout_fraction: float = 0.0,
) -> tuple[FitNumbers, dict[str, int]]:
    """Fit the correction and write its two files under ``processed``: the array and what it was built from.

    ``exclude_sources`` and ``measured_fraction`` fit it on fewer measured training spectra
    (``splits.measured_subset``); both are stored in the meta file. Such a fit belongs in a data root of its own,
    because a root has one correction and this call replaces it.

    Raises:
        ValueError: when a file to write is a symbolic link, which would replace the correction of another root.
    """
    processed = processed or paths.processed_dir()
    array_path = processed / paths.SHIFT_CORRECTION
    for target in (array_path, processed / paths.SHIFT_CORRECTION_META):
        if target.is_symlink():
            raise ValueError(f"{target} is a symbolic link; fitting would overwrite the file it points to")
    correction, numbers, fitted = fit_shift_correction(
        experimental,
        simulated,
        atoms,
        array_path,
        epochs=epochs,
        fits=fits,
        seed=seed,
        exclude_sources=exclude_sources,
        measured_fraction=measured_fraction,
        known_holdout_fraction=known_holdout_fraction,
    )
    atoms_path = processed / paths.SIMULATED_ATOMS
    meta = {
        "solvent_classes": list(SOLVENT_CLASSES),
        "solvent_row": correction.solvent_row.tolist(),
        "fitted_pairs_per_solvent": fitted,
        "n_peaks": correction.n_peaks,
        "n_simulated_spectra": int((simulated.peaks_c.lengths() > 0).sum()),
        "simulated_peaks_sha256": correction.identity,
        "atoms_rows": len(atoms),
        "atoms_sha256": _file_sha256(atoms_path) if atoms_path.exists() else None,
        "seed": seed,
        "fits": fits,
        "exclude_sources": list(exclude_sources),
        "measured_fraction": measured_fraction,
        "known_holdout_fraction": known_holdout_fraction,
        "fit": asdict(numbers) | {
            "held_out_removed": numbers.held_out_removed,
            "val_scaffold_removed": numbers.val_scaffold_removed,
            "single_fit_val_scaffold_removed": list(numbers.single_fit_val_scaffold_removed),
        },
    }  # fmt: skip
    (processed / paths.SHIFT_CORRECTION_META).write_text(json.dumps(meta, indent=2) + "\n")
    LOGGER.info("wrote %s and %s", array_path, processed / paths.SHIFT_CORRECTION_META)
    return numbers, fitted


def load_shift_correction(processed: Path | None = None) -> ShiftCorrection:
    """The stored correction, memory-mapped."""
    processed = processed or paths.processed_dir()
    array_path, meta_path = processed / paths.SHIFT_CORRECTION, processed / paths.SHIFT_CORRECTION_META
    if not array_path.exists() or not meta_path.exists():
        raise MissingTableError(
            f"{array_path} or {meta_path.name} is missing; build them with `hsqc-model assign-atoms` and "
            "`hsqc-model fit-shift-correction`, or rank with the simulated spectra as they are "
            "(`--no-shift-correction`)"
        )
    meta = json.loads(meta_path.read_text())
    if meta["solvent_classes"] != list(SOLVENT_CLASSES):
        raise ValueError(
            f"{meta_path} was built for other solvent classes; run `hsqc-model fit-shift-correction` again"
        )
    shifts = np.load(array_path, mmap_mode="r")
    if shifts.shape[1] != meta["n_peaks"]:
        raise ValueError(f"{array_path} holds {shifts.shape[1]} peaks but {meta_path.name} says {meta['n_peaks']}")
    return ShiftCorrection(
        shifts=shifts,
        solvent_row=np.asarray(meta["solvent_row"], dtype=np.int64),
        identity=meta["simulated_peaks_sha256"],
    )
