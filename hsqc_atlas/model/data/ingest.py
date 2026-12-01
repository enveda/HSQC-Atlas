"""Build the canonical experimental, simulated and library tables.

Internal peak order is (13C, 1H). The experimental CSV already has carbon first; the simulated
library stores [1H, 13C] and is converted here.
"""

import logging
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from hsqc_atlas.model import chem
from hsqc_atlas.model.constants import (
    LITERATURE_SOURCES,
    MAX_HEAVY_ATOMS,
    MAX_PEAKS,
    MIN_PEAKS,
    TEST_MAX_COVERAGE,
    TEST_MIN_COVERAGE,
    TRAIN_MIN_COVERAGE,
)
from hsqc_atlas.model.data import licence, peaks
from hsqc_atlas.model.data.arrays import Ragged
from hsqc_atlas.model.data.solvent import classify_solvent

LOGGER = logging.getLogger(__name__)

EXPERIMENTAL_RAW_COLUMNS = [
    "source",
    "spectrum_uid",
    "smiles_standardised",
    "inchikey_standardised",
    "inchikey14",
    "peaks_13C_ppm:1H_ppm",
    "n_peaks",
    "n_heavy",
    "n_c_with_h",
    "solvent",
    "licence",
    "notes",
    "npc_pathway",
    "reference_doi",
    "atlas_all_pairs_position_joined",
    "has_phase_sign",
    "has_intensity",
]
#: Licence of the source article per row (read by ``licence.paper_open``).
LICENCE_COLUMN = "license_tier"
# When two rows carry the same structure and the same peak list, the first source in this order wins.
_DEDUP_PRIORITY = ("HMDB", "BMRB", "NP-MRD", "HSQC-Atlas", "2DNMRGym")


class IngestionError(RuntimeError):
    """The raw input does not have the shape this pipeline was written for."""


def _describe_task(task: tuple[str, str | None]) -> chem.MolRecord | None:
    smiles, fallback_ik14 = task
    try:
        return chem.describe(smiles, fallback_ik14=fallback_ik14)
    except (RuntimeError, ValueError, TypeError):
        # RDKit raises these for the rare structure it parses but cannot canonicalise or scaffold.
        return None


def describe_many(
    smiles: list[str], fallback_ik14: list[str | None] | None = None, *, processes: int = 1
) -> list[chem.MolRecord | None]:
    """Describe many structures, in parallel when ``processes`` is above 1."""
    tasks = list(zip(smiles, fallback_ik14 or [None] * len(smiles), strict=True))
    if processes <= 1 or len(tasks) < 2000:
        chem.silence_rdkit()
        return [_describe_task(task) for task in tasks]
    with Pool(processes, initializer=chem.silence_rdkit) as pool:
        return pool.map(_describe_task, tasks, chunksize=1000)


def read_experimental_csv(csv_path: Path) -> pd.DataFrame:
    header = pd.read_csv(csv_path, nrows=0).columns
    columns = [*EXPERIMENTAL_RAW_COLUMNS, *([LICENCE_COLUMN] if LICENCE_COLUMN in header else [])]
    try:
        raw = pd.read_csv(csv_path, usecols=columns, low_memory=False)
    except ValueError as e:
        raise IngestionError(f"{csv_path} lacks one of the expected columns {EXPERIMENTAL_RAW_COLUMNS}") from e
    if LICENCE_COLUMN not in raw:
        LOGGER.warning("%s has no %s column: no HSQC-Atlas spectrum is open for the paper", csv_path, LICENCE_COLUMN)
        raw[LICENCE_COLUMN] = None
    return raw.rename(columns={"peaks_13C_ppm:1H_ppm": "peaks_raw"})


def build_experimental_table(raw: pd.DataFrame, *, processes: int = 1) -> tuple[pd.DataFrame, dict[str, int]]:
    """Turn the raw experimental CSV into one clean row per spectrum.

    Returns:
        The table and a dict of row counts at each filtering stage.
    """
    counts = {"raw_rows": len(raw)}
    unique_smiles = [s for s in raw["smiles_standardised"].dropna().unique() if isinstance(s, str)]
    records = dict(zip(unique_smiles, describe_many(unique_smiles, processes=processes), strict=True))

    rows = []
    n_bad_structure = n_no_peaks = 0
    for row in raw.itertuples(index=False):
        record = records.get(row.smiles_standardised)
        if record is None or record.ik14 is None:
            n_bad_structure += 1
            continue
        spectrum = peaks.clean_peaks(peaks.parse_peak_string(row.peaks_raw))
        if len(spectrum) == 0:
            n_no_peaks += 1
            continue
        lic_class = licence.classify_licence(row.source, row.licence, row.notes)
        paper_licence = row.license_tier if isinstance(row.license_tier, str) else None
        rows.append(
            {
                "spectrum_uid": row.spectrum_uid,
                "source": row.source,
                "reference_doi": row.reference_doi,
                "npc_pathway": row.npc_pathway,
                "smiles": record.smiles,
                "ik14": record.ik14,
                "ik14_source": row.inchikey14,
                "scaffold": record.scaffold,
                "n_heavy": record.n_heavy,
                "n_c_with_h": record.n_c_with_h,
                "fp_bits": record.fp_bits,
                "peaks_c": spectrum[:, 0],
                "peaks_h": spectrum[:, 1],
                "n_peaks": len(spectrum),
                "coverage": peaks.coverage(spectrum, record.n_c_with_h),
                "solvent_raw": row.solvent,
                "solvent_class": classify_solvent(row.solvent),
                "lic_class": lic_class,
                "is_open": licence.is_open(lic_class),
                "is_open_recorded": licence.is_open_recorded(lic_class),
                "paper_open": licence.paper_open(row.source, paper_licence),
                "is_picked_list": row.source not in LITERATURE_SOURCES,
                "position_joined": str(row.atlas_all_pairs_position_joined).lower() == "yes",
                "_peak_key": peaks.peak_key(spectrum),
            }
        )
    counts["dropped_unparseable_structure"] = n_bad_structure
    counts["dropped_no_peaks_in_range"] = n_no_peaks
    table = pd.DataFrame(rows)
    counts["rows_before_dedup"] = len(table)
    counts["ik14_differs_from_source"] = int((table["ik14"] != table["ik14_source"]).sum())

    priority = {source: i for i, source in enumerate(_DEDUP_PRIORITY)}
    table["_priority"] = table["source"].map(lambda s: priority.get(s, len(priority)))
    table = (
        table.sort_values(["_priority", "source", "spectrum_uid"], kind="stable")
        .drop_duplicates(["ik14", "_peak_key"], keep="first")
        .drop(columns=["_priority", "_peak_key"])
        .reset_index(drop=True)
    )
    counts["rows_after_dedup"] = len(table)

    usable = (table["n_peaks"] >= MIN_PEAKS) & (table["n_heavy"] <= MAX_HEAVY_ATOMS)
    table["train_grade"] = usable & (table["coverage"] >= TRAIN_MIN_COVERAGE)
    table["test_grade"] = usable & table["coverage"].between(TEST_MIN_COVERAGE, TEST_MAX_COVERAGE)
    counts["train_grade"] = int(table["train_grade"].sum())
    counts["test_grade"] = int(table["test_grade"].sum())
    return table, counts


def read_simulated_parquet(parquet_path: Path) -> tuple[pd.DataFrame, Ragged, Ragged]:
    """Read the simulated library; returns its scalar columns and the peaks as (13C, 1H) raggeds."""
    table = pq.read_table(parquet_path, columns=["inchikey14", "smiles", "source", "hsqc_peaks"])
    spectra = table["hsqc_peaks"].combine_chunks()
    pairs = spectra.flatten()
    pair_lengths = np.diff(pairs.offsets.to_numpy())
    if len(pair_lengths) and not np.all(pair_lengths == 2):
        raise IngestionError("Simulated library: every peak must be a [1H, 13C] pair")
    flat = pairs.flatten().to_numpy(zero_copy_only=False).reshape(-1, 2).astype(np.float32)
    offsets = spectra.offsets.to_numpy().astype(np.int64)
    offsets = offsets - offsets[0]
    scalars = table.drop_columns(["hsqc_peaks"]).to_pandas()
    # The source stores proton first; column 1 is 13C, column 0 is 1H.
    return scalars, Ragged(flat[:, 1].copy(), offsets), Ragged(flat[:, 0].copy(), offsets)


def read_simulated_parquets(parquet_paths: list[Path]) -> tuple[pd.DataFrame, Ragged, Ragged]:
    """Several files in the format of the simulated library, one after the other."""
    parts = [read_simulated_parquet(path) for path in parquet_paths]
    scalars, carbon, proton = parts[0]
    for more_scalars, more_carbon, more_proton in parts[1:]:
        scalars = pd.concat([scalars, more_scalars], ignore_index=True)
        carbon, proton = carbon.concat(more_carbon), proton.concat(more_proton)
    return scalars, carbon, proton


def build_simulated_table(
    scalars: pd.DataFrame, carbon: Ragged, proton: Ragged, *, processes: int = 1
) -> tuple[pd.DataFrame, dict[str, int]]:
    """One clean row per simulated connectivity, with peaks in (13C, 1H) order.

    The first row of a connectivity wins, so the files are given in order of preference.
    """
    counts = {"raw_rows": len(scalars)}
    records = describe_many(scalars["smiles"].tolist(), scalars["inchikey14"].tolist(), processes=processes)
    rows = []
    n_bad_structure = 0
    for i, (record, source, source_ik14) in enumerate(
        zip(records, scalars["source"], scalars["inchikey14"], strict=True)
    ):
        if record is None or record.ik14 is None:
            n_bad_structure += 1
            continue
        spectrum = peaks.clean_peaks(np.stack([carbon.row(i), proton.row(i)], axis=1))
        rows.append(
            {
                "ik14": record.ik14,
                "ik14_source": source_ik14,
                "smiles": record.smiles,
                "scaffold": record.scaffold,
                "n_heavy": record.n_heavy,
                "source": source,
                "fp_bits": record.fp_bits,
                "peaks_c": spectrum[:, 0],
                "peaks_h": spectrum[:, 1],
                "n_peaks": len(spectrum),
            }
        )
    counts["dropped_unparseable_structure"] = n_bad_structure
    table = pd.DataFrame(rows)
    counts["ik14_differs_from_source"] = int((table["ik14"] != table["ik14_source"]).sum())
    table = table.drop_duplicates("ik14", keep="first").reset_index(drop=True)
    counts["rows_after_dedup"] = len(table)
    table["decoder_grade"] = (
        table["n_peaks"].between(MIN_PEAKS, MAX_PEAKS)
        & (table["n_heavy"] <= MAX_HEAVY_ATOMS)
        & ~table["scaffold"].str.startswith("large:")
    )
    counts["decoder_grade"] = int(table["decoder_grade"].sum())
    return table, counts


def build_library(experimental: pd.DataFrame, simulated: pd.DataFrame) -> tuple[pd.DataFrame, Ragged]:
    """The retrieval library: every simulated structure plus experimental structures absent from it.

    Returns:
        The library table (row index is the library id) and the fingerprint on-bits per row.
    """
    sim_part = simulated[["ik14", "smiles", "n_heavy", "source", "fp_bits"]].assign(origin="sim")
    exp_only = experimental[~experimental["ik14"].isin(set(simulated["ik14"]))]
    exp_part = exp_only.drop_duplicates("ik14", keep="first")[
        ["ik14", "smiles", "n_heavy", "source", "fp_bits"]
    ].assign(origin="exp")
    library = pd.concat([sim_part, exp_part], ignore_index=True)
    fingerprints = Ragged.from_rows([np.asarray(bits, dtype=np.uint16) for bits in library["fp_bits"]], dtype=np.uint16)
    return library.drop(columns=["fp_bits"]), fingerprints


_RAGGED_COLUMNS = {"peaks_c": np.float32, "peaks_h": np.float32, "fp_bits": np.uint16}


def write_table(table: pd.DataFrame, path: Path) -> None:
    """Write a table whose ragged columns are lists of numpy arrays."""
    arrays, names = [], []
    for name in table.columns:
        if name in _RAGGED_COLUMNS:
            dtype = _RAGGED_COLUMNS[name]
            arrays.append(Ragged.from_rows([np.asarray(v, dtype=dtype) for v in table[name]], dtype=dtype).to_arrow())
        else:
            arrays.append(pa.array(table[name], from_pandas=True))
        names.append(name)
    pq.write_table(pa.Table.from_arrays(arrays, names=names), path, compression="zstd")
    LOGGER.info("wrote %s rows to %s", len(table), path)


def read_table(path: Path, columns: list[str] | None = None) -> tuple[pd.DataFrame, dict[str, Ragged]]:
    """Read a table written by ``write_table``; ragged columns come back as ``Ragged`` objects."""
    table = pq.read_table(path, columns=columns)
    ragged = {name: Ragged.from_arrow(table[name]) for name in table.column_names if name in _RAGGED_COLUMNS}
    scalars = table.drop_columns(list(ragged)).to_pandas()
    return scalars, ragged
