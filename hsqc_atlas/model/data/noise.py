"""Simulated-to-experimental noise model and the augmentations built on it.

The model is fitted on molecules that have both a simulated and an experimental training spectrum.
It answers three questions about a simulated peak list: how far each shift is from the measured
one, how many peaks the experiment lacks, and how many peaks the experiment has that simulation
does not.
"""

import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from hsqc_atlas.model.constants import C_MAX_PPM, C_MIN_PPM, H_MAX_PPM, H_MIN_PPM, MAX_PEAKS, MIN_PEAKS
from hsqc_atlas.model.data.peaks import assign_peaks

LOGGER = logging.getLogger(__name__)

N_QUANTILES = 101
_QUANTILE_GRID = np.linspace(0.0, 1.0, N_QUANTILES)
# Used on experimental spectra during fine-tuning: they already carry real noise, so stay mild.
EXPERIMENTAL_JITTER_C = 0.3
EXPERIMENTAL_JITTER_H = 0.03
EXPERIMENTAL_MAX_DROP = 0.15


def _half_zero_then_uniform(upper: float) -> list[float]:
    """Quantiles of a variable that is 0 half of the time and uniform on [0, upper] otherwise."""
    return [float(max(0.0, (q - 0.5) / 0.5) * upper) for q in _QUANTILE_GRID]


@dataclass(frozen=True)
class NoiseModel:
    """Fitted noise parameters. Quantile lists have ``N_QUANTILES`` entries from the 0th to the 100th percentile."""

    laplace_scale_c: float = 1.4
    laplace_scale_h: float = 0.14
    p_merge: float = 0.3
    missing_quantiles: list[float] = field(default_factory=lambda: _half_zero_then_uniform(0.3))
    extra_quantiles: list[float] = field(default_factory=lambda: _half_zero_then_uniform(0.25))
    n_spectra: int = 0
    is_fallback: bool = True

    def save(self, path: Path) -> None:
        path.write_text(json.dumps(asdict(self), indent=1))

    @classmethod
    def load(cls, path: Path) -> "NoiseModel":
        return cls(**json.loads(path.read_text()))


@dataclass(frozen=True)
class PairStatistics:
    """Comparison of one experimental spectrum with the simulated spectrum of the same molecule."""

    residual_c: np.ndarray
    residual_h: np.ndarray
    missing_fraction: float
    extra_fraction: float
    n_ch2_pairs_kept: int
    n_ch2_pairs_merged: int


def _ch2_pairs(peaks: np.ndarray) -> list[tuple[int, int]]:
    """Index pairs of peaks that share a 13C shift and differ in 1H shift (diastereotopic CH2)."""
    carbon = np.round(peaks[:, 0], 2)
    _, inverse, counts = np.unique(carbon, return_inverse=True, return_counts=True)
    pairs = []
    for group in np.flatnonzero(counts == 2):
        first, second = np.flatnonzero(inverse == group)
        if peaks[first, 1] != peaks[second, 1]:
            pairs.append((int(first), int(second)))
    return pairs


def pair_statistics(experimental: np.ndarray, simulated: np.ndarray) -> PairStatistics | None:
    """Compare an experimental peak list with its simulated counterpart; None if either is empty."""
    if len(experimental) == 0 or len(simulated) == 0:
        return None
    rows, cols, _ = assign_peaks(experimental, simulated)
    matched_sim = set(cols.tolist())
    n_kept = n_merged = 0
    for first, second in _ch2_pairs(simulated):
        n_matched = (first in matched_sim) + (second in matched_sim)
        if n_matched == 2:
            n_kept += 1
        elif n_matched == 1:
            # The experiment reports one proton shift for this carbon: a merge, not a missing peak.
            n_merged += 1
    n_sim_effective = len(simulated) - n_merged
    missing = (n_sim_effective - len(cols)) / n_sim_effective if n_sim_effective > 0 else 0.0
    return PairStatistics(
        residual_c=experimental[rows, 0] - simulated[cols, 0],
        residual_h=experimental[rows, 1] - simulated[cols, 1],
        missing_fraction=float(max(missing, 0.0)),
        extra_fraction=float((len(experimental) - len(rows)) / len(experimental)),
        n_ch2_pairs_kept=n_kept,
        n_ch2_pairs_merged=n_merged,
    )


def laplace_scale(values: np.ndarray) -> float:
    """Maximum-likelihood scale of a Laplace distribution: mean absolute deviation from the median."""
    return float(np.mean(np.abs(values - np.median(values))))


def fit_noise_model(statistics: list[PairStatistics]) -> NoiseModel:
    """Fit the pooled noise model. Raises ValueError when there is nothing to fit on."""
    if not statistics:
        raise ValueError("no paired spectra to fit the noise model on")
    residual_c = np.concatenate([s.residual_c for s in statistics])
    residual_h = np.concatenate([s.residual_h for s in statistics])
    if len(residual_c) == 0:
        raise ValueError("no matched peaks to fit the noise model on")
    kept = sum(s.n_ch2_pairs_kept for s in statistics)
    merged = sum(s.n_ch2_pairs_merged for s in statistics)
    return NoiseModel(
        laplace_scale_c=laplace_scale(residual_c),
        laplace_scale_h=laplace_scale(residual_h),
        p_merge=merged / (kept + merged) if kept + merged else 0.0,
        missing_quantiles=np.quantile([s.missing_fraction for s in statistics], _QUANTILE_GRID).tolist(),
        extra_quantiles=np.quantile([s.extra_fraction for s in statistics], _QUANTILE_GRID).tolist(),
        n_spectra=len(statistics),
        is_fallback=False,
    )


def summarise(statistics: list[PairStatistics]) -> dict[str, float]:
    """Headline numbers of a group of pair statistics, for the noise report."""
    if not statistics:
        return {"n_spectra": 0}
    residual_c = np.concatenate([s.residual_c for s in statistics])
    residual_h = np.concatenate([s.residual_h for s in statistics])
    missing = np.array([s.missing_fraction for s in statistics])
    extra = np.array([s.extra_fraction for s in statistics])
    return {
        "n_spectra": len(statistics),
        "missing_mean": float(missing.mean()),
        "missing_p90": float(np.quantile(missing, 0.9)),
        "extra_mean": float(extra.mean()),
        "extra_p90": float(np.quantile(extra, 0.9)),
        "share_any_extra": float((extra > 0).mean()),
        "median_abs_residual_c": float(np.median(np.abs(residual_c))) if len(residual_c) else float("nan"),
        "median_abs_residual_h": float(np.median(np.abs(residual_h))) if len(residual_h) else float("nan"),
        "laplace_scale_c": laplace_scale(residual_c) if len(residual_c) else float("nan"),
        "laplace_scale_h": laplace_scale(residual_h) if len(residual_h) else float("nan"),
    }


@dataclass(frozen=True)
class AugmentConfig:
    """Switches for the simulated-spectrum augmentation; all off gives rounding only ("clean simulation")."""

    merge: bool = True
    jitter: bool = True
    drop: bool = True
    extra: bool = True
    extra_peak_scale: float = 1.0
    jitter_scale: float = 1.0
    # One 13C offset per carbon instead of one per peak; off, the two peaks of a CH2 can be pulled apart in 13C.
    jitter_per_carbon: bool = False


def _sample_quantile(quantiles: list[float], rng: np.random.Generator) -> float:
    return float(np.interp(rng.random(), _QUANTILE_GRID, quantiles))


def _drop_peaks(peaks: np.ndarray, rate: float, rng: np.random.Generator) -> np.ndarray:
    """Drop each peak with probability ``rate`` but keep at least MIN_PEAKS (or all, if fewer)."""
    if rate <= 0 or len(peaks) <= MIN_PEAKS:
        return peaks
    keep = rng.random(len(peaks)) >= rate
    if keep.sum() < MIN_PEAKS:
        keep[:] = False
        keep[rng.choice(len(peaks), size=MIN_PEAKS, replace=False)] = True
    return peaks[keep]


def _finish(peaks: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Clip to the accepted ppm ranges, round to reported precision and cap the peak count."""
    peaks = peaks.astype(np.float32, copy=True)
    peaks[:, 0] = np.round(np.clip(peaks[:, 0], C_MIN_PPM, C_MAX_PPM), 1)
    peaks[:, 1] = np.round(np.clip(peaks[:, 1], H_MIN_PPM, H_MAX_PPM), 2)
    if len(peaks) > MAX_PEAKS:
        peaks = peaks[rng.choice(len(peaks), size=MAX_PEAKS, replace=False)]
    return peaks


def augment_simulated(
    peaks: np.ndarray,
    rng: np.random.Generator,
    model: NoiseModel,
    config: AugmentConfig | None = None,
    donor: np.ndarray | None = None,
) -> np.ndarray:
    """Make a simulated peak list look like a measured one.

    Args:
        peaks: (n, 2) array of (13C, 1H).
        donor: another spectrum to copy stray peaks from; without it no stray peaks are added.
    """
    config = config or AugmentConfig()
    peaks = peaks.astype(np.float32, copy=True)
    if config.merge and model.p_merge > 0:
        drop_index = []
        for first, second in _ch2_pairs(peaks):
            if rng.random() < model.p_merge:
                peaks[first, 1] = (peaks[first, 1] + peaks[second, 1]) / 2
                drop_index.append(second)
        if drop_index:
            peaks = np.delete(peaks, drop_index, axis=0)
    if config.jitter and config.jitter_per_carbon:
        # Both protons of a CH2 sit on one carbon, so peaks that share a 13C shift move together.
        _, carbon = np.unique(np.round(peaks[:, 0], 2), return_inverse=True)
        peaks[:, 0] += rng.laplace(0.0, model.laplace_scale_c * config.jitter_scale, size=carbon.max() + 1)[carbon]
        peaks[:, 1] += rng.laplace(0.0, model.laplace_scale_h * config.jitter_scale, size=len(peaks))
    elif config.jitter:
        peaks[:, 0] += rng.laplace(0.0, model.laplace_scale_c * config.jitter_scale, size=len(peaks))
        peaks[:, 1] += rng.laplace(0.0, model.laplace_scale_h * config.jitter_scale, size=len(peaks))
    if config.drop:
        peaks = _drop_peaks(peaks, _sample_quantile(model.missing_quantiles, rng), rng)
    if config.extra and donor is not None and len(donor):
        expected = _sample_quantile(model.extra_quantiles, rng) * config.extra_peak_scale * len(peaks)
        n_extra = min(int(np.floor(expected + rng.random())), len(donor))
        if n_extra > 0:
            peaks = np.concatenate([peaks, donor[rng.choice(len(donor), size=n_extra, replace=False)]])
    return _finish(peaks, rng)


def augment_experimental(peaks: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Mild jitter and peak dropout for experimental spectra during fine-tuning."""
    peaks = peaks.astype(np.float32, copy=True)
    peaks[:, 0] += rng.laplace(0.0, EXPERIMENTAL_JITTER_C, size=len(peaks))
    peaks[:, 1] += rng.laplace(0.0, EXPERIMENTAL_JITTER_H, size=len(peaks))
    peaks = _drop_peaks(peaks, rng.uniform(0.0, EXPERIMENTAL_MAX_DROP), rng)
    return _finish(peaks, rng)
