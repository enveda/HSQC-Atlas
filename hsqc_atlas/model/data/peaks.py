"""Peak-list parsing and the shared peak-matching cost. Peak order is always (13C, 1H)."""

import numpy as np
from scipy.optimize import linear_sum_assignment

from hsqc_atlas.model.constants import C_MAX_PPM, C_MIN_PPM, H_MAX_PPM, H_MIN_PPM

# One unit of matching cost is 10 ppm of 13C or 1 ppm of 1H.
C_COST_SCALE = 10.0
MATCH_COST_THRESHOLD = 1.0
#: Largest ``assignment_distance``: two lists of the same length without one accepted pair.
MAX_ASSIGNMENT_DISTANCE = 2 * MATCH_COST_THRESHOLD


def parse_peak_string(text: object) -> np.ndarray:
    """Parse ``"13C:1H|13C:1H|..."`` into an (n, 2) float32 array of (13C, 1H). Malformed pairs are skipped."""
    if not isinstance(text, str) or not text:
        return np.zeros((0, 2), dtype=np.float32)
    pairs = []
    for token in text.split("|"):
        carbon, sep, proton = token.partition(":")
        if not sep:
            continue
        try:
            pairs.append((float(carbon), float(proton)))
        except ValueError:
            continue
    return np.asarray(pairs, dtype=np.float32).reshape(-1, 2)


def in_range_mask(peaks: np.ndarray) -> np.ndarray:
    carbon, proton = peaks[:, 0], peaks[:, 1]
    return (
        np.isfinite(carbon)
        & np.isfinite(proton)
        & (carbon >= C_MIN_PPM)
        & (carbon <= C_MAX_PPM)
        & (proton >= H_MIN_PPM)
        & (proton <= H_MAX_PPM)
    )


def clean_peaks(peaks: np.ndarray) -> np.ndarray:
    """Drop peaks that are not finite or fall outside the accepted ppm ranges."""
    return peaks[in_range_mask(peaks)]


def coverage(peaks: np.ndarray, n_c_with_h: int) -> float:
    """Distinct 13C shifts in the list divided by the number of hydrogen-bearing carbons.

    A symmetric molecule with a complete spectrum scores below 1; that bias is accepted.
    """
    if n_c_with_h <= 0:
        return float("nan")
    return len(np.unique(np.round(peaks[:, 0], 2))) / n_c_with_h


def peak_key(peaks: np.ndarray) -> str:
    """Order-independent text key of a peak list, for exact-duplicate detection."""
    rounded = np.round(peaks, 3)
    order = np.lexsort((rounded[:, 1], rounded[:, 0]))
    return "|".join(f"{c:.3f}:{h:.3f}" for c, h in rounded[order])


def match_cost(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Pairwise matching cost between two peak lists, shape (len(a), len(b))."""
    d_c = (a[:, None, 0] - b[None, :, 0]) / C_COST_SCALE
    d_h = a[:, None, 1] - b[None, :, 1]
    return np.sqrt(d_c * d_c + d_h * d_h)


def assign_peaks(a: np.ndarray, b: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """One-to-one assignment of peaks of ``a`` to peaks of ``b``.

    Returns:
        (rows, cols, costs) of the accepted pairs, i.e. those with cost below ``MATCH_COST_THRESHOLD``.
    """
    if len(a) == 0 or len(b) == 0:
        empty = np.zeros(0, dtype=np.int64)
        return empty, empty, np.zeros(0, dtype=np.float32)
    cost = match_cost(a, b)
    rows, cols = linear_sum_assignment(cost)
    pair_cost = cost[rows, cols]
    accepted = pair_cost < MATCH_COST_THRESHOLD
    return rows[accepted], cols[accepted], pair_cost[accepted]


def assignment_distance(a: np.ndarray, b: np.ndarray) -> float:
    """Baseline spectrum distance: matched cost plus 1.0 per unmatched peak, over the larger peak count."""
    n = max(len(a), len(b))
    if n == 0:
        return 0.0
    rows, _, costs = assign_peaks(a, b)
    unmatched = (len(a) - len(rows)) + (len(b) - len(rows))
    return float(costs.sum() + unmatched * MATCH_COST_THRESHOLD) / n


#: Parameters of the modified Hungarian distance of NMR molecular networking (Stienstra et al., Communications
#: Chemistry 2026, 9: 28; defaults of its published code): the uncertainty of a shift and the largest
#: difference that still counts as the same functional group, in ppm.
PUBLISHED_SIGMA_C, PUBLISHED_SIGMA_H = 0.2, 0.01
PUBLISHED_RANGE_C, PUBLISHED_RANGE_H = 2.5, 0.5
PUBLISHED_PENALTY = 1.0


def published_hungarian_distance(a: np.ndarray, b: np.ndarray) -> float:
    """The modified Hungarian distance of NMR molecular networking between two (13C, 1H) peak lists.

    A baseline: the published distance with its published parameters, not our
    ``assignment_distance``. Shifts are divided by their uncertainty, a pair further apart than the
    functional-group range costs its distance plus a penalty, the shorter list is padded with peaks that cost
    the range, one assignment is solved over the padded square, and the result is the mean cost per peak of the
    longer list (the ``zero`` matching of ``nmr_networking.similarity.modified_hungarian_distance``).
    Lower is better; it is not on the 0 to 2 scale of ``assignment_distance``.
    """
    limit = float(np.hypot(PUBLISHED_RANGE_H / PUBLISHED_SIGMA_H, PUBLISHED_RANGE_C / PUBLISHED_SIGMA_C))
    if len(a) == 0 or len(b) == 0:
        return limit
    d_c = (a[:, None, 0].astype(np.float64) - b[None, :, 0]) / PUBLISHED_SIGMA_C
    d_h = (a[:, None, 1].astype(np.float64) - b[None, :, 1]) / PUBLISHED_SIGMA_H
    distance = np.sqrt(d_c * d_c + d_h * d_h)
    cost = np.where(distance <= limit, distance, distance + PUBLISHED_PENALTY)
    n = max(len(a), len(b))
    padded = np.full((n, n), limit)
    padded[: len(a), : len(b)] = cost
    rows, cols = linear_sum_assignment(padded)
    return float(padded[rows, cols].sum() / n)


#: The peak-matching distances a reference set can use, by the name of ``hsqc-model dereplicate --peak-distance``.
PEAK_DISTANCES = {"assignment": assignment_distance, "published": published_hungarian_distance}


def similarity_of_distance(distance: float) -> float:
    """A peak-matching distance as a similarity from 0 to 1: 1 when every peak sits exactly on a partner.

    It is 1 minus the distance over the largest distance there is, so 0 is two lists of the same length without
    one accepted pair; lists of different lengths without a pair stay above 0 (two peaks against one give 0.25).
    Linear in the distance, so it orders candidates exactly as the distance does. It is not a probability.
    """
    rounding = 1e-6  # distances are computed in float32
    if not -rounding <= distance <= MAX_ASSIGNMENT_DISTANCE + rounding:
        raise ValueError(f"a peak-matching distance is between 0 and {MAX_ASSIGNMENT_DISTANCE}, not {distance}")
    return min(1.0, max(0.0, 1.0 - distance / MAX_ASSIGNMENT_DISTANCE))
