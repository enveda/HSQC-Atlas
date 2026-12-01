"""The spectra of a split as scoring queries, with what is known about their mass.

``dereplicate`` scores these queries; with a molecular formula or an m/z per query the library is searched among the
structures that fit it.
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from hsqc_atlas.model.constants import SEED
from hsqc_atlas.model.data.store import Library, MissingTableError, SpectrumSet
from hsqc_atlas.model.mass import DEFAULT_PPM, MassWindows, adducts_of, monoisotopic_mass, mz_of

#: What the mass of a query is known as: the true formula, or the m/z the true structure gives as [M+H]+
#: (positive) or [M-H]- (negative), read with every adduct of that ion mode.
FORMULA_SOURCES = ("exact", "mz_positive", "mz_negative")


@dataclass
class Queries:
    """Spectra to score, with the truth and the columns used for strata."""

    meta: pd.DataFrame  # needs ik14, solvent_id; row i describes query i
    peak_lists: list[np.ndarray]
    truth_bits: list[np.ndarray]
    # The formulas each query may have, or the neutral-mass windows of its m/z; None scores without either.
    formulas: list[frozenset[str] | MassWindows] | None = None


def markdown_table(frame: pd.DataFrame, float_format: str = "{:.3f}") -> str:
    """Render a DataFrame as a GitHub markdown table without extra dependencies."""

    def cell(value: object) -> str:
        if isinstance(value, float | np.floating):
            return "" if np.isnan(value) else float_format.format(value)
        return str(value)

    header = "| " + " | ".join(str(c) for c in frame.columns) + " |"
    rule = "|" + "|".join("---" for _ in frame.columns) + "|"
    body = ["| " + " | ".join(cell(v) for v in row) + " |" for row in frame.itertuples(index=False)]
    return "\n".join([header, rule, *body])


def mass_constraints(
    library: Library, library_rows: np.ndarray, formula_source: str, ppm: float
) -> list[frozenset[str] | MassWindows]:
    """What is known about the mass of each query from its true structure (``FORMULA_SOURCES``)."""
    if formula_source not in FORMULA_SOURCES:
        raise ValueError(f"formula_source must be one of {FORMULA_SOURCES}, not {formula_source!r}")
    if "formula" not in library.table:
        raise MissingTableError("the library has no molecular formulas; run `hsqc-model build-formulas` first")
    true_formulas = library.table["formula"].to_numpy()[library_rows]
    if pd.isna(true_formulas).any():
        raise ValueError(f"{int(pd.isna(true_formulas).sum())} query structures have no molecular formula")
    if formula_source == "exact":
        return [frozenset([formula]) for formula in true_formulas]
    allowed = adducts_of(formula_source.removeprefix("mz_"))
    return [
        MassWindows.from_mz(mz_of(monoisotopic_mass(formula), allowed[0]), allowed, ppm) for formula in true_formulas
    ]


def experimental_queries(
    experimental: SpectrumSet,
    split: str,
    library: Library,
    limit: int | None,
    *,
    with_formula: bool = False,
    formula_source: str = "exact",
    ppm: float = DEFAULT_PPM,
) -> Queries:
    """The spectra of one split as queries.

    With ``with_formula`` each carries mass information from its true structure: the exact formula, or
    (``formula_source`` ``mz_positive`` / ``mz_negative``) the neutral-mass windows of the m/z it gives as
    [M+H]+ / [M-H]-, read with every adduct of that ion mode at ``ppm``.
    """
    if formula_source not in FORMULA_SOURCES:
        raise ValueError(f"formula_source must be one of {FORMULA_SOURCES}, not {formula_source!r}")
    rows = np.flatnonzero((experimental.meta["split"] == split).to_numpy())
    if len(rows) == 0:
        raise ValueError(f"no experimental spectra in split {split!r}")
    if limit is not None and limit < len(rows):
        rows = np.sort(np.random.default_rng(SEED).choice(rows, size=limit, replace=False))
    meta = experimental.meta.iloc[rows].reset_index(drop=True)
    library_rows = library.rows_for(meta["ik14"].to_numpy())
    if (library_rows < 0).any():
        raise ValueError("a query structure is missing from the library; rebuild it with `hsqc-model build-library`")
    formulas = None
    if with_formula:
        formulas = mass_constraints(library, library_rows, formula_source, ppm)
    return Queries(
        meta=meta,
        peak_lists=[experimental.peaks(int(i)) for i in rows],
        truth_bits=[library.fingerprints.row(int(r)) for r in library_rows],
        formulas=formulas,
    )
