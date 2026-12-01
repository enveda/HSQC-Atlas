"""Peak matching against reference spectra, and the reference set itself.

With a mass the candidates are few, so every reference spectrum of every candidate is compared with the query by a
one-to-one peak assignment (``Reference.distances``).
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from functools import cached_property

import numpy as np
import pandas as pd

from hsqc_atlas.model.constants import ALL_BUT_EXCLUDED, SPLIT_EXCLUDED, SPLIT_TRAIN
from hsqc_atlas.model.correction import ShiftCorrection, peaks_identity
from hsqc_atlas.model.data.peaks import assignment_distance
from hsqc_atlas.model.data.splits import known_compound_holdout, measured_subset
from hsqc_atlas.model.data.store import Library, SpectrumSet, load_experimental, load_simulated

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class MeasuredSelection:
    """The measured spectra a run knows: the splits and licences it trained on.

    They join the simulated spectra in the reference set. The default is the open training spectra.
    """

    splits: tuple[str, ...] = (SPLIT_TRAIN,)
    open_only: bool = True
    #: The ablations of the paper (``splits.measured_subset``): sources left out, share of molecules kept.
    exclude_sources: tuple[str, ...] = ()
    measured_fraction: float = 1.0
    #: The run held out one spectrum of this share of its multi-spectrum training molecules
    #: (``splits.known_compound_holdout``); they are queries and never references.
    known_holdout_fraction: float = 0.0

    def covers(self, split: str) -> bool:
        return split in self.splits or (ALL_BUT_EXCLUDED in self.splits and split != SPLIT_EXCLUDED)

    def mask(self, meta: pd.DataFrame) -> np.ndarray:
        """Rows of the experimental table that are reference spectra."""
        mask = meta["split"].map(self.covers).to_numpy(dtype=bool) & meta["train_grade"].to_numpy(dtype=bool)
        if self.exclude_sources or self.measured_fraction < 1:
            mask &= measured_subset(meta, self.exclude_sources, self.measured_fraction)
        if self.known_holdout_fraction > 0:
            mask &= ~known_compound_holdout(meta, self.known_holdout_fraction)
        return mask & meta["is_open"].to_numpy(dtype=bool) if self.open_only else mask

    def check_held_out(self, split: str) -> None:
        """Raise when ``split`` is a held-out split the run trained on.

        Its spectra are then training data and their own reference spectra, so a score on it measures nothing.
        ``train`` is let through: a score on it is read as a score on training data.
        """
        if split != SPLIT_TRAIN and self.covers(split):
            raise ValueError(
                f"this run trained on the split {split!r} ({self.describe()}), so that split cannot score it"
            )

    def describe(self) -> str:
        if not self.splits:
            return "no measured spectrum"
        if self == OPEN_TRAINING:
            return "the open training spectra"
        splits = "every split but the excluded spectra" if ALL_BUT_EXCLUDED in self.splits else ", ".join(self.splits)
        subset = (f", without {', '.join(self.exclude_sources)}" if self.exclude_sources else "") + (
            f", {self.measured_fraction:.0%} of the molecules" if self.measured_fraction < 1 else ""
        )
        if self.known_holdout_fraction > 0:
            subset += ", without the spectra held out as known-compound queries"
        return (
            f"the {'open ' if self.open_only else ''}measured spectra of {splits}"
            + ("" if self.open_only else ", every licence")
            + subset
        )


#: The open model's measured references, and the default everywhere.
OPEN_TRAINING = MeasuredSelection()
#: No measured reference at all: the simulated spectra alone (``Predictor.load(measured_references=False)``).
NO_MEASURED = MeasuredSelection(splits=())


def _reference_masks(
    experimental: SpectrumSet, simulated: SpectrumSet, measured: MeasuredSelection
) -> tuple[np.ndarray, np.ndarray]:
    """Which simulated and which measured spectra are reference spectra, as masks over the two tables."""
    return (simulated.meta["n_peaks"] > 0).to_numpy(), measured.mask(experimental.meta)


def reference_spectra(
    experimental: SpectrumSet, simulated: SpectrumSet, measured: MeasuredSelection = OPEN_TRAINING
) -> tuple[SpectrumSet, int, int]:
    """The spectra candidates are compared with: every simulated spectrum, then the measured ones of ``measured``.

    By default those are the open training spectra, so a held-out query is never matched against itself. A run
    that trained on held-out splits takes their spectra too and cannot be scored on them
    (``MeasuredSelection.check_held_out``).

    Returns:
        (spectra with an ``ik14`` column, number of simulated spectra, number of measured spectra)
    """
    simulated_mask, measured_mask = _reference_masks(experimental, simulated, measured)
    known = experimental.subset(measured_mask)
    has_peaks = simulated.subset(simulated_mask)
    spectra = SpectrumSet(
        meta=pd.concat([has_peaks.meta[["ik14"]], known.meta[["ik14"]]], ignore_index=True),
        peaks_c=has_peaks.peaks_c.concat(known.peaks_c),
        peaks_h=has_peaks.peaks_h.concat(known.peaks_h),
    )
    return spectra, len(has_peaks), len(known)


@dataclass
class Reference:
    """Reference spectra indexed by library row, for scoring the candidates of one query by peak matching."""

    spectra: SpectrumSet
    library_row: np.ndarray  # library row of each spectrum's structure; -1 when the library does not hold it
    # The first ``n_simulated`` spectra are simulated; only those are moved by ``correction``.
    n_simulated: int = 0
    correction: ShiftCorrection | None = None
    #: Distance between a query and one reference spectrum; ``peaks.published_hungarian_distance`` for the
    #: published baseline.
    distance: Callable[[np.ndarray, np.ndarray], float] = assignment_distance
    #: Added to the distance of a measured reference before the closest reference of a candidate is taken
    #: (``combine_reference_kinds``). 0, the default, treats both kinds alike.
    measured_offset: float = 0.0

    def __post_init__(self) -> None:
        if self.measured_offset < 0:
            raise ValueError(f"measured_offset must be 0 or more, not {self.measured_offset!r}")
        if self.correction is None:
            return
        offsets = self.spectra.peaks_c.offsets
        n_peaks = int(offsets[self.n_simulated])
        if self.correction.n_peaks != n_peaks:
            raise ValueError(
                f"the shift correction holds {self.correction.n_peaks} peaks but the reference set has {n_peaks} "
                "simulated peaks; run `hsqc-model fit-shift-correction` again"
            )
        identity = peaks_identity(
            np.diff(offsets[: self.n_simulated + 1]),
            self.spectra.peaks_c.flat[:n_peaks],
            self.spectra.peaks_h.flat[:n_peaks],
        )
        if identity != self.correction.identity:
            raise ValueError(
                "the shift correction was fitted for other simulated spectra; "
                "run `hsqc-model fit-shift-correction` again"
            )

    @cached_property
    def _spectra_of_row(self) -> dict[int, np.ndarray]:
        known = np.flatnonzero(self.library_row >= 0)
        groups = pd.Series(known).groupby(self.library_row[known]).indices
        return {int(row): known[positions] for row, positions in groups.items()}

    def has_spectrum(self, rows: np.ndarray) -> np.ndarray:
        """Whether each library row has at least one reference spectrum."""
        return np.fromiter((int(row) in self._spectra_of_row for row in rows), dtype=bool, count=len(rows))

    def reference_peaks(self, spectrum: int, solvent_id: int | None = None) -> np.ndarray:
        """Peak list of one reference spectrum as it is compared with a query.

        With a correction loaded and a solvent class, a simulated spectrum is moved by the shift the correction
        holds for that solvent. A measured reference spectrum is never moved.
        """
        peaks = self.spectra.peaks(spectrum)
        if self.correction is None or solvent_id is None or spectrum >= self.n_simulated:
            return peaks
        offsets = self.spectra.peaks_c.offsets
        return peaks + self.correction.shift(int(offsets[spectrum]), int(offsets[spectrum + 1]), solvent_id)

    def distances_by_kind(
        self, peaks: np.ndarray, rows: np.ndarray, solvent_id: int | None = None
    ) -> tuple[np.ndarray, np.ndarray]:
        """Smallest distance from ``peaks`` to a simulated and to a measured reference spectrum of each row.

        Returns:
            (simulated, measured); NaN where a row has no reference spectrum of that kind.
        """
        simulated, measured = np.full(len(rows), np.nan), np.full(len(rows), np.nan)
        for i, row in enumerate(rows):
            spectra = self._spectra_of_row.get(int(row))
            if spectra is None:
                continue
            for out, kind in (
                (simulated, spectra[spectra < self.n_simulated]),
                (measured, spectra[spectra >= self.n_simulated]),
            ):
                if len(kind):
                    out[i] = min(self.distance(peaks, self.reference_peaks(int(s), solvent_id)) for s in kind)
        return simulated, measured

    def distances(self, peaks: np.ndarray, rows: np.ndarray, solvent_id: int | None = None) -> np.ndarray:
        """Smallest assignment distance from ``peaks`` to a reference spectrum of each library row.

        0 is a perfect match. A peak without a partner costs 1 on either side, so two spectra of the same
        size with nothing in common score 2. NaN marks a row without a reference spectrum. A measured
        reference counts with ``measured_offset`` added to its distance.

        Args:
            solvent_id: solvent class of the query; only used when a shift correction is loaded.
        """
        simulated, measured = self.distances_by_kind(peaks, rows, solvent_id)
        return combine_reference_kinds(simulated, measured, self.measured_offset)


def combine_reference_kinds(simulated: np.ndarray, measured: np.ndarray, measured_offset: float = 0.0) -> np.ndarray:
    """One distance per candidate from its simulated and its measured references: the smaller of the simulated
    distance and the measured distance plus ``measured_offset``. NaN where a candidate has neither.

    With an offset of 0 this is the distance to the closest reference of any kind. A query is a measured spectrum,
    so it sits closer to a measured reference than to a simulated one of the same structure; the offset is what a
    measured reference has to make up for that.
    """
    stacked = np.stack([simulated, measured + measured_offset])
    out = np.full(stacked.shape[1], np.nan)
    has_any = np.isfinite(stacked).any(axis=0)
    out[has_any] = np.nanmin(stacked[:, has_any], axis=0)
    return out


def load_reference(
    library: Library,
    *,
    experimental: SpectrumSet | None = None,
    simulated: SpectrumSet | None = None,
    correction: ShiftCorrection | None = None,
    measured: MeasuredSelection = OPEN_TRAINING,
    distance: Callable[[np.ndarray, np.ndarray], float] = assignment_distance,
    measured_offset: float = 0.0,
) -> Reference:
    """Build the reference set from the processed tables.

    Args:
        correction: shifts for the simulated spectra (``correction.load_shift_correction``); None compares
            the simulated spectra as they are.
        measured: which measured spectra join the simulated ones; by default the open training spectra.
    """
    experimental = experimental if experimental is not None else load_experimental()
    simulated = simulated if simulated is not None else load_simulated(with_splits=False)
    spectra, n_simulated, n_measured = reference_spectra(experimental, simulated, measured)
    LOGGER.info("reference spectra: %s simulated and %s measured (%s)", n_simulated, n_measured, measured.describe())
    return Reference(
        spectra=spectra,
        library_row=library.rows_for(spectra.meta["ik14"].to_numpy()),
        n_simulated=n_simulated,
        correction=correction,
        distance=distance,
        measured_offset=measured_offset,
    )
