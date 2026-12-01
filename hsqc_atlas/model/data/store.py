"""Load the processed tables into aligned in-memory arrays for training, evaluation and the baseline."""

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import sparse

from hsqc_atlas.model import paths
from hsqc_atlas.model.constants import FP_BITS, SOLVENT_TO_ID, UNKNOWN_SOLVENT_ID
from hsqc_atlas.model.data.arrays import Ragged
from hsqc_atlas.model.data.ingest import read_table
from hsqc_atlas.model.mass import MassWindows, monoisotopic_mass

LOGGER = logging.getLogger(__name__)


class MissingTableError(FileNotFoundError):
    """A processed table has not been built yet."""


def _require(path: Path, command: str) -> Path:
    if not path.exists():
        raise MissingTableError(f"{path} does not exist; run `hsqc-model {command}` first")
    return path


@dataclass
class Library:
    """The retrieval library: one row per connectivity with its fingerprint on-bits."""

    table: pd.DataFrame
    fingerprints: Ragged

    def __len__(self) -> int:
        return len(self.table)

    @cached_property
    def row_of_ik14(self) -> dict[str, int]:
        return {ik14: i for i, ik14 in enumerate(self.table["ik14"])}

    @cached_property
    def _rows_of_formula(self) -> dict[str, np.ndarray]:
        if "formula" not in self.table:
            raise MissingTableError("the library has no molecular formulas; run `hsqc-model build-formulas` first")
        groups = self.table.groupby("formula", sort=False).indices
        return {formula: np.sort(np.asarray(rows, dtype=np.int64)) for formula, rows in groups.items()}

    def rows_with_formula(self, formulas: Iterable[str]) -> np.ndarray:
        """Library rows whose molecular formula is one of ``formulas``, in row order."""
        found = [self._rows_of_formula[formula] for formula in set(formulas) if formula in self._rows_of_formula]
        return np.sort(np.concatenate(found)) if found else np.zeros(0, dtype=np.int64)

    @cached_property
    def _rows_by_mass(self) -> tuple[np.ndarray, np.ndarray]:
        """Monoisotopic mass of every row that has a formula, ascending, and the rows in that order."""
        if "formula" not in self.table:
            raise MissingTableError("the library has no molecular formulas; run `hsqc-model build-formulas` first")
        formulas = self.table["formula"].to_numpy()
        mass_of = {formula: monoisotopic_mass(formula) for formula in pd.unique(formulas) if isinstance(formula, str)}
        masses = np.array([mass_of.get(formula, np.nan) for formula in formulas])
        rows = np.flatnonzero(np.isfinite(masses))
        order = rows[np.argsort(masses[rows], kind="stable")]
        return masses[order], order

    def rows_in_mass_windows(self, windows: MassWindows) -> np.ndarray:
        """Library rows whose monoisotopic mass falls in one of the windows, in row order."""
        masses, rows = self._rows_by_mass
        found = [
            rows[np.searchsorted(masses, low, side="left") : np.searchsorted(masses, high, side="right")]
            for low, high in windows.intervals
        ]
        return np.unique(np.concatenate(found)) if found else np.zeros(0, dtype=np.int64)

    def rows_matching(self, accepted: "Iterable[str] | MassWindows") -> np.ndarray:
        """Library rows a query's mass information allows: a set of formulas, or neutral-mass windows."""
        if isinstance(accepted, MassWindows):
            return self.rows_in_mass_windows(accepted)
        return self.rows_with_formula(accepted)

    def rows_for(self, ik14: np.ndarray) -> np.ndarray:
        """Library row of each connectivity; -1 when it is not in the library."""
        lookup = self.row_of_ik14
        return np.fromiter((lookup.get(key, -1) for key in ik14), dtype=np.int64, count=len(ik14))

    @cached_property
    def csr(self) -> sparse.csr_matrix:
        """Binary fingerprint matrix, shape (n_structures, FP_BITS)."""
        indices = self.fingerprints.flat.astype(np.int32)
        return sparse.csr_matrix(
            (np.ones(len(indices), dtype=np.float32), indices, self.fingerprints.offsets),
            shape=(len(self), FP_BITS),
        )


def save_simulated_subset(name: str, ik14: Iterable[str], processed: Path | None = None) -> Path:
    """Store a named list of simulated molecules (``data.simulated_subset``) as one sorted ``ik14`` column."""
    path = (processed or paths.processed_dir()) / paths.simulated_subset_table(name)
    pd.DataFrame({"ik14": sorted(set(ik14))}).to_parquet(path, index=False)
    return path


def load_simulated_subset(name: str, processed: Path | None = None) -> frozenset[str]:
    """The molecules (``ik14``) of a named simulated subset."""
    path = (processed or paths.processed_dir()) / paths.simulated_subset_table(name)
    return frozenset(pd.read_parquet(_require(path, f"add-simulated-subset --name {name}"))["ik14"])


def load_library(processed: Path | None = None) -> Library:
    processed = processed or paths.processed_dir()
    table = pd.read_parquet(_require(processed / paths.LIBRARY_TABLE, "build-library"))
    indices = np.load(processed / paths.LIBRARY_FP_INDICES)
    indptr = np.load(processed / paths.LIBRARY_FP_INDPTR)
    formula_path = processed / paths.LIBRARY_FORMULA
    if formula_path.exists():
        formulas = pd.read_parquet(formula_path)
        if len(formulas) != len(table) or not (formulas["ik14"].to_numpy() == table["ik14"].to_numpy()).all():
            raise MissingTableError(
                f"{formula_path} does not match the library; rebuild it with `hsqc-model build-formulas`"
            )
        table["formula"] = formulas["formula"].to_numpy()
    return Library(table=table, fingerprints=Ragged(indices, indptr))


def save_library_formulas(ik14: np.ndarray, formulas: list[str | None], processed: Path | None = None) -> Path:
    """Store the molecular formula of every library row, in library order, next to the library."""
    processed = processed or paths.processed_dir()
    path = processed / paths.LIBRARY_FORMULA
    pd.DataFrame({"ik14": ik14, "formula": formulas}).to_parquet(path, index=False)
    return path


def save_library(table: pd.DataFrame, fingerprints: Ragged, processed: Path | None = None) -> None:
    processed = processed or paths.processed_dir()
    table.to_parquet(processed / paths.LIBRARY_TABLE, index=False)
    np.save(processed / paths.LIBRARY_FP_INDICES, fingerprints.flat.astype(np.uint16))
    np.save(processed / paths.LIBRARY_FP_INDPTR, fingerprints.offsets.astype(np.int64))


@dataclass
class SpectrumSet:
    """Spectra with their structures. ``meta`` row ``i`` describes spectrum ``i``."""

    meta: pd.DataFrame
    peaks_c: Ragged
    peaks_h: Ragged

    def __len__(self) -> int:
        return len(self.meta)

    def peaks(self, i: int) -> np.ndarray:
        """Peak list of spectrum ``i`` as an (n, 2) array of (13C, 1H)."""
        return np.stack([self.peaks_c.row(i), self.peaks_h.row(i)], axis=1)

    def subset(self, mask: np.ndarray) -> "SpectrumSet":
        rows = np.flatnonzero(np.asarray(mask))
        return SpectrumSet(
            meta=self.meta.iloc[rows].reset_index(drop=True),
            peaks_c=self.peaks_c.take(rows),
            peaks_h=self.peaks_h.take(rows),
        )


def load_experimental(processed: Path | None = None, *, with_splits: bool = True) -> SpectrumSet:
    """Experimental spectra; with ``with_splits`` the meta table gains split, heldout_group and solvent_id."""
    processed = processed or paths.processed_dir()
    meta, ragged = read_table(_require(processed / paths.EXPERIMENTAL_TABLE, "ingest-experimental"))
    meta = meta.drop(columns=[c for c in ("fp_bits",) if c in meta.columns])
    meta["solvent_id"] = meta["solvent_class"].map(SOLVENT_TO_ID).fillna(UNKNOWN_SOLVENT_ID).astype(np.int64)
    if with_splits:
        splits = pd.read_parquet(_require(processed / paths.SPLITS_TABLE, "split"))
        meta = meta.merge(
            splits.drop(columns=[c for c in splits.columns if c in meta.columns and c != "spectrum_uid"]),
            on="spectrum_uid",
            how="left",
            validate="one_to_one",
        )
        if meta["split"].isna().any():
            raise MissingTableError("splits.parquet does not cover every spectrum; rebuild it with `hsqc-model split`")
    return SpectrumSet(meta=meta, peaks_c=ragged["peaks_c"], peaks_h=ragged["peaks_h"])


def load_simulated(processed: Path | None = None, *, with_splits: bool = True) -> SpectrumSet:
    """Simulated spectra; with ``with_splits`` the meta table gains sim_split. Solvent is always unknown."""
    processed = processed or paths.processed_dir()
    meta, ragged = read_table(
        _require(processed / paths.SIMULATED_TABLE, "ingest-simulated"),
        columns=["ik14", "smiles", "scaffold", "n_heavy", "n_peaks", "source", "decoder_grade", "peaks_c", "peaks_h"],
    )
    meta["solvent_id"] = UNKNOWN_SOLVENT_ID
    if with_splits:
        sim_splits = pd.read_parquet(_require(processed / paths.SIM_SPLITS_TABLE, "split"))
        meta = meta.merge(sim_splits, on="ik14", how="left", validate="one_to_one")
        if meta["sim_split"].isna().any():
            raise MissingTableError("sim_splits.parquet does not cover every row; rebuild it with `hsqc-model split`")
    return SpectrumSet(meta=meta, peaks_c=ragged["peaks_c"], peaks_h=ragged["peaks_h"])
