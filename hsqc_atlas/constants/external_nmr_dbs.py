"""External NMR databases for the InChIKey overlap (UpSet) comparison.

The databases are those of Table 1 of the NMRExtractor paper (Wang et al., Chem. Sci. 2025, 16, 11548,
doi 10.1039/d4sc08802f) plus HMDB, NP-MRD, NMRShiftDB2 and the DEPT-135 benchmark. Each is read from a local copy
under ``data/external_nmr_dbs/<source>/`` (:data:`EXTERNAL_DIR`); the pinned versions are:

- HMDB 5.0 and NP-MRD (2026-10 bulk files): parsed tables in ``hmdb_npmrd_tables/`` (:data:`NMR_REFERENCE_TABLES`).
- NMRShiftDB2: ``nmrshiftdb2withsignals.sd``, release 2026-03-15 (https://sourceforge.net/projects/nmrshiftdb2/).
- BMRB metabolomics relational tables: https://bmrb.io/ftp/pub/bmrb/relational_tables/metabolomics/.
- nmrXiv public samples: every page of https://nmrxiv.org/api/v1/list/samples.
- NMRBank: Hugging Face ``sweetssweets/NMRBank`` @ ``d9b8309cb1b27e0c2268007bfae0dd6d891d2aaf``.
- NMRExtractor: GitHub ``eat-sugar/NMRExtractor`` @ ``998cb3d44e136de465ff7c08aadfec3192830b3b`` (``data/``).
- NMRViT: GitHub ``ChaoNyu/NMRViT`` @ ``9478fb5a781026c980e0a9605b92e7fc6c67157d``.
- Ilm-NMR-P31: GitHub ``clacor/Ilm-NMR-P31`` @ ``ead6f914d2bdfb60e4befea72ea503d32978d358``.
- Spektraris: http://langelabtools.wsu.edu/nmr/static/downloads/database_flatfiles.zip.
- DEPT-135 benchmark (Gadiya et al., Digital Discovery 2026, doi 10.1039/D6DD00553E): Zenodo 21373988
  (``data_directory.zip``).
"""

from __future__ import annotations

EXTERNAL_DIR = "external_nmr_dbs"  # under data/: one folder per source
NMRBANK_STRUCTURES_ZIP = "NMRBank/NMRBank_data_with_unique_SMILES_149135_in_156621.zip"  # one row per unique SMILES
NMRSHIFTDB2_FILE = "nmrshiftdb2/nmrshiftdb2withsignals.sd"

# ===========================================================================
# Structure sets (notebook 2_external_nmr_dbs/1): one full-InChIKey list per source and kind
# ===========================================================================
STRUCTURE_SETS_NAME = "inchikey_by_source.tsv"  # source, inchikey, kind, hsqc, n_records
STRUCTURE_FUNNEL_NAME = "inchikey_funnel.tsv"  # counts in and out per source and kind

# Display order and labels (source key -> label)
SET_SOURCES = {
    "hsqc_atlas": "HSQC-Atlas",  # name used in the 1_overview figures
    "hmdb": "HMDB",
    "npmrd": "NP-MRD",
    "nmrshiftdb2": "NMRShiftDB2",
    "bmrb": "BMRB",
    "nmrxiv": "nmrXiv",
    "nmrbank": "NMRBank",
    "spektraris": "Spektraris",
    "ilm_nmr_p31": "Ilm-NMR-P31",
    "nmrvit": "NMRViT",
    "dept_coconut": "DEPT-135 (COCONUT)",  # the DEPT-135 paper's predicted library
}

# hsqc = the source holds 1H-13C HSQC data for the structure (a peak list or the raw
# spectrum) under its own label. Nothing is derived from 1D lists. HMQC and HSQC-TOCSY
# are other experiments and do not count.
HSQC_PATTERN = r"HSQC(?![-_ ]?TOCSY)"  # matched case-insensitively on the source's experiment name

# HMDB and NP-MRD: parsed tables (compounds, 1D and 2D spectra, NP-MRD depositions)
NMR_REFERENCE_TABLES = "hmdb_npmrd_tables"
HMDB_PREDICTED_TRUE = "true"  # nmr_one_d_spectra.predicted; empty = measured (HMDB XML field)

# NMRShiftDB2: a spectrum index listed in any of these SD fields is a computed spectrum
NMRSHIFTDB2_PREDICTED_FIELDS = (
    "Program",
    "NMRProgram",
    "NMRMethod",
    "GeomMethod",
    "NMRBasisSet",
    "GeomBasisSet",
    "NMRLocalis",
    "NMRStandard",
)
NMRSHIFTDB2_HSQC_EXPERIMENTS = ("H,C-HSQC", "H,C-ed. HSQC")

# DEPT-135 paper (Gadiya et al. 2026): Mnova-predicted DEPT-135 for COCONUT, after the
# paper's own clean-up
DEPT_LIBRARY_MEMBER = "data/processed/library_data.parquet"

# NMRViT (ChaoNyu/NMRViT) datasets with structures
NMRVIT_TEACHING_CSV = "nmrvit/datasets/chem_edu_compounds.csv"  # 251 compounds, teaching-lab spectra
NMRVIT_HMDB_HSQC_INDEX = "nmrvit/datasets/hmdb_hsqc/full_index.parquet"  # 781 HMDB measured HSQC

# NMRExtractor train / test sets (checked against NMRBank, not a separate source)
NMREXTRACTOR_DATA_PREFIX = "nmrextractor/data/"

RDKIT_WORKERS = 32  # processes for SMILES -> InChIKey

# ===========================================================================
# UpSet plots (notebook 2_external_nmr_dbs/2)
# ===========================================================================
# Sources kept out of every UpSet plot. They stay in the structure sets and the funnel; the plot notes name them.
UPSET_EXCLUDED_SOURCES = ("ilm_nmr_p31", "spektraris", "dept_coconut", "bmrb")

# Stacked UpSet (notebook 2): one structure counts once, in the best kind of data the sources other
# than HSQC-Atlas hold for it, checked in this order. The set-size bars use the same order within
# one source. A structure only in HSQC-Atlas has no category (drawn pink, as in the other plots).
UPSET_STACK_CATEGORIES = ("HSQC", "other NMR, experimental", "predicted only")
