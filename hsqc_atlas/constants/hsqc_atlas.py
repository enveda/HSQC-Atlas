"""HSQC-Atlas v1 and the rules for counting it.

One database per extraction route (Tables = route B, Images = route A, Text = route C), never mixed.
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# The release: HSQC-Atlas v1, read from data/hsqc_atlas/<ATLAS_SNAPSHOT>/ (paths.ATLAS_LOCAL).
# One CSV folder per route; Licenses.csv holds the licence of each paper.
# ---------------------------------------------------------------------------
ATLAS_SNAPSHOT = "frozen_v1-2026-11-10/db"

# ---------------------------------------------------------------------------
# Routes, always shown in the order Table, Text, Image
# ---------------------------------------------------------------------------
ROUTES = ("B", "C", "A")
SMILES_ROUTE_ORDER = ("B", "A", "C")  # structures.tsv takes the first SMILES in this order
ROUTE_LABEL = {"B": "Table", "A": "Image", "C": "Text"}
ROUTE_DIR = {
    "B": "HSQC-Atlas-Tables_csv",
    "A": "HSQC-Atlas-Images_csv",
    "C": "HSQC-Atlas-Text_csv",
}
PAIR_SHEET = {"B": "HSQC_pairs.csv", "A": "HSQC_peaks.csv", "C": "HSQC_pairs.csv"}
NOT_LEVEL_SHEET = {
    "B": "HSQC_pairs_not_hsqc_level.csv",
    "A": "HSQC_peaks_not_hsqc_level.csv",
    "C": "HSQC_pairs_not_hsqc_level.csv",
}

# Every sheet is read as text with nothing turned into NaN
READ_CSV_KW = dict(dtype=str, keep_default_na=False, low_memory=False)

# ---------------------------------------------------------------------------
# Papers read: one rule for the three routes. A paper is read when that route's PDF_accounting.csv holds a
# verdict for it, with or without data.
# ---------------------------------------------------------------------------
B_READ_OUTCOMES = ("extracted", "table_pages_read_no_records")  # PDF_accounting.outcome
A_READ_GATES = ("include", "exclude")  # PDF_accounting.gate
# PDF_accounting.outcome: the four verdicts of the Text route. `not_read` (main text not read), `not_read:*`
# and `pending:*` are not reads. Text Papers.csv lists papers with those outcomes too, so it is not used.
C_READ_OUTCOMES = (
    "hsqc_level_in_text",
    "paired_shifts_no_hsqc_statement",
    "shifts_but_no_pairs",
    "no_nmr_shifts_in_text",
)
READ_RULE = {
    "B": ("outcome", B_READ_OUTCOMES),
    "A": ("gate", A_READ_GATES),
    "C": ("outcome", C_READ_OUTCOMES),
}  # column, values
# A paper with >= 1 HSQC-level pair also counts as read, so papers extracted stay inside papers read
# (route C's accounting gives a few such papers `not_read:<reason>`).

# ---------------------------------------------------------------------------
# HSQC-level pairs (only HSQC-level rows count)
# ---------------------------------------------------------------------------
LEVEL_TRUE = "True"  # hsqc_level column, routes B and C
C_LEVEL_REASON = "ok"  # route C also needs hsqc_level_reason == ok (= Summary.csv pairs_hsqc_level)
A_VERDICT_PREFIX = "hsqc"  # route A: peaks on figures classed as HSQC (hsqc_single/multi/mixture)

# ---------------------------------------------------------------------------
# Compounds with HSQC-level data
#   B: Compounds.n_pairs_hsqc_level >= 1
#   A: Compounds.has_hsqc_figure == true
#   C: distinct compound_id of the HSQC-level pairs
# ---------------------------------------------------------------------------
MIN_PAIRS_HSQC_LEVEL = 1

# ---------------------------------------------------------------------------
# Distinct structures: compounds above with a valid full InChIKey, minus failed structure checks, counted by full
# InChIKey. Route C takes the Tables rule.
# ---------------------------------------------------------------------------
INCHIKEY_FULL_REGEX = r"^[A-Z]{14}-[A-Z]{10}-[A-Z]$"
INCHIKEY_COLUMN = {"B": "inchikey", "A": "final_inchikey", "C": "inchikey"}
EXCLUDE_FORMULA_CHECK = ("mismatch",)  # routes B and C
EXCLUDE_POSITIONS_CHECK = ("positions_exceed_carbons",)  # routes B and C; route A has no positions_check


DB_VERSION = "v1"
