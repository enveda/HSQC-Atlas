"""Locations of the raw inputs, processed tables, run outputs and reports of the model.

Everything lives outside git under one data root: ``$HSQC_MODEL_DATA``, by default ``data/model`` of the
repository (git-ignored). Inside it:

- ``raw/``: the inputs, as downloaded (file names below);
- ``processed/``: the tables built from them by ``hsqc-model``;
- ``runs/<run_name>/``: checkpoints and training logs;
- ``reports/``: the report of each step (``$HSQC_MODEL_REPORTS`` puts them elsewhere).

An ablation that fits its own shift correction runs in a data root of its own (``hsqc-model link-data-root``):
point ``$HSQC_MODEL_DATA`` at it.
"""

import os
from pathlib import Path

#: The repository root: hsqc_atlas/model/paths.py -> hsqc_atlas/model -> hsqc_atlas -> <root>.
REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_ENVIRONMENT_VARIABLE = "HSQC_MODEL_DATA"
REPORTS_ENVIRONMENT_VARIABLE = "HSQC_MODEL_REPORTS"

# Raw inputs. The measured table: one row per measured HSQC spectrum (peak list, solvent, structure, source,
# paper licence); the first name that exists is read.
EXPERIMENTAL_CSV_NAMES = (
    "HSQC-EXP-DB_labelled_experimental_HSQC_spectra_with_licence.csv",
    "HSQC-EXP-DB_labelled_experimental_HSQC_spectra.csv.gz",
    "HSQC-EXP-DB_labelled_experimental_HSQC_spectra.csv",
)
# The simulated library: one MestReNova-predicted HSQC peak list per structure.
SIMULATED_PARQUET_NAME = "hsqc_reference_library.parquet"
# Further simulated spectra in the format of the main library, read after it, so a molecule that is in both
# keeps the spectrum of the main library. Written by `hsqc-model extract-mnova` from a MestReNova export: the
# HSQC-Atlas compounds, then the measured compounds of every other source that had no simulated spectrum.
SIMULATED_EXTRA_PARQUET_NAMES = (
    "hsqc_reference_library_mnova_atlas.parquet",
    "hsqc_reference_library_mnova_measured.parquet",
)
# Split tables of a previous build. When both are in the raw folder, `hsqc-model split` keeps every held-out
# molecule and scaffold as it is there and only places what is new.
FROZEN_SPLITS_NAME = "splits_frozen.parquet"
FROZEN_SIM_SPLITS_NAME = "sim_splits_frozen.parquet"
# Optional: structures to keep out of every training and held-out set, one SMILES per row in a column `smiles`.
EXCLUDED_STRUCTURES_NAME = "excluded_structures.csv"


def data_root() -> Path:
    return Path(os.environ.get(DATA_ENVIRONMENT_VARIABLE, REPO_ROOT / "data" / "model")).expanduser()


def raw_dir() -> Path:
    return data_root() / "raw"


def processed_dir() -> Path:
    path = data_root() / "processed"
    path.mkdir(parents=True, exist_ok=True)
    return path


def configs_dir() -> Path:
    """The training configs shipped inside the package."""
    return Path(__file__).parent / "configs"


def resolve_config(name_or_path: str | Path) -> Path:
    """Find a training config from a file path or from the bare name of a packaged config (``fp_only_plants``)."""
    candidate = Path(name_or_path)
    if candidate.is_file():
        return candidate
    packaged = configs_dir() / f"{Path(name_or_path).stem}.yaml"
    if packaged.is_file():
        return packaged
    available = sorted(p.stem for p in configs_dir().glob("*.yaml"))
    raise FileNotFoundError(f"no config {name_or_path!r}; packaged configs are {available}")


def runs_dir() -> Path:
    path = data_root() / "runs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def reports_dir() -> Path:
    path = Path(os.environ.get(REPORTS_ENVIRONMENT_VARIABLE, data_root() / "reports")).expanduser()
    path.mkdir(parents=True, exist_ok=True)
    return path


def find_experimental_csv() -> Path:
    for name in EXPERIMENTAL_CSV_NAMES:
        candidate = raw_dir() / name
        if candidate.exists():
            return candidate
    raise FileNotFoundError(
        f"Experimental table not found in {raw_dir().resolve()}; expected one of {list(EXPERIMENTAL_CSV_NAMES)}."
    )


def find_simulated_parquet() -> Path:
    candidate = raw_dir() / SIMULATED_PARQUET_NAME
    if not candidate.exists():
        raise FileNotFoundError(f"Simulated library not found at {candidate}.")
    return candidate


def find_simulated_parquets() -> list[Path]:
    """The main simulated library, then the further simulated files that are in the raw folder."""
    extra = [raw_dir() / name for name in SIMULATED_EXTRA_PARQUET_NAMES]
    return [find_simulated_parquet(), *(path for path in extra if path.exists())]


EXPERIMENTAL_TABLE = "experimental.parquet"
SIMULATED_TABLE = "simulated.parquet"
LIBRARY_TABLE = "library.parquet"
LIBRARY_FP_INDICES = "library_fp_indices.npy"
LIBRARY_FP_INDPTR = "library_fp_indptr.npy"
LIBRARY_FORMULA = "library_formula.parquet"
SPLITS_TABLE = "splits.parquet"
SIM_SPLITS_TABLE = "sim_splits.parquet"
NOISE_MODEL = "noise_model.json"
VOCAB = "vocab.json"
# The correction of the simulated reference shifts: atoms of the simulated peaks, then the shift of every
# simulated peak per solvent class with the numbers of the fit.
SIMULATED_ATOMS = "simulated_atoms.parquet"
SHIFT_CORRECTION = "shift_correction.npy"
SHIFT_CORRECTION_META = "shift_correction.json"


def simulated_subset_table(name: str) -> str:
    """File name of a named list of simulated molecules a run may be limited to (``data.simulated_subset``)."""
    return f"simulated_subset_{name}.parquet"
