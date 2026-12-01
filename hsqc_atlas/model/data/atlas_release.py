"""The released HSQC-Atlas (``spectra.csv``, ``hsqc_peaks.csv``, ``structures.csv`` and ``papers.csv`` of the
Zenodo archive ``HSQC-Atlas_v1``) as rows of the measured table the model is built from.

One row per peak list with a structure, in the columns ``ingest.read_experimental_csv`` reads, so that every later
step runs unchanged. Every article of the release has a licence that permits commercial use, so every row gets
the licence code ``licence.paper_open`` accepts and its article's licence in ``notes``, where
``licence.classify_atlas_paper_licence`` reads it. When the measured table of the other collections is given, its
rows are kept as they are and any HSQC-Atlas row in it is replaced by the release.
"""

import logging
from pathlib import Path

import pandas as pd

from hsqc_atlas.model.data.ingest import EXPERIMENTAL_RAW_COLUMNS, LICENCE_COLUMN, describe_many

LOGGER = logging.getLogger(__name__)

ATLAS_SOURCE = "HSQC-Atlas"
#: The licence code of a row the paper model may use (``licence.paper_open``).
RELEASE_LICENCE_CODE = "A"
#: Licences of the release, all with commercial use permitted (its README). Another value stops the conversion.
RELEASE_LICENCES = frozenset({"CC BY", "CC BY-SA", "CC BY-ND", "CC0 / public domain"})
#: ``pair_source`` values of a pair that was built by joining a 1H and a 13C list by atom position.
POSITION_JOINED = frozenset({"cross_table_by_position", "positional_join_prose_lists"})
_ATLAS_LICENCE_TEXT = "HSQC-Atlas; paper licence in notes"
_IMAGE_ROUTE = "Image"


class AtlasReleaseError(ValueError):
    """The release folder does not have the shape this conversion was written for."""


def _read(folder: Path, name: str, columns: list[str]) -> pd.DataFrame:
    path = folder / name
    if not path.exists():
        raise AtlasReleaseError(f"{path} does not exist; {folder} is not an HSQC-Atlas release")
    table = pd.read_csv(path, dtype=str, keep_default_na=False)
    missing = [column for column in columns if column not in table.columns]
    if missing:
        raise AtlasReleaseError(f"{path} lacks the columns {missing}")
    return table


def _most_common(values: pd.Series) -> str | None:
    """The most frequent non-empty value; ties go to the first in alphabetical order."""
    filled = values[values != ""]
    if filled.empty:
        return None
    counts = filled.value_counts()
    return sorted(counts[counts == counts.iloc[0]].index)[0]


def release_rows(folder: Path, *, processes: int = 1) -> pd.DataFrame:
    """One row per peak list of the release that has a structure, in the columns of the measured CSV.

    Raises:
        AtlasReleaseError: when a file or column is missing, a peak has no shift, a peak list has no article or
            structure record, or an article has a licence the release does not name.
    """
    spectra = _read(folder, "spectra.csv", ["spectrum_id", "inchikey", "route", "paper_id"])
    peaks = _read(folder, "hsqc_peaks.csv", ["spectrum_id", "dC_ppm", "dH_ppm", "pair_source", "solvent"])
    structures = _read(folder, "structures.csv", ["inchikey", "smiles_final", "npclassifier_pathway"])
    papers = _read(folder, "papers.csv", ["paper_id", "doi", "license_category"])

    unknown = sorted(set(papers["license_category"]) - RELEASE_LICENCES)
    if unknown:
        raise AtlasReleaseError(f"papers.csv has licences the release does not name: {unknown}")
    if ((peaks["dC_ppm"] == "") | (peaks["dH_ppm"] == "")).any():
        raise AtlasReleaseError("hsqc_peaks.csv has a cross-peak without a 13C or a 1H shift")
    for table, key in ((spectra, "spectrum_id"), (structures, "inchikey"), (papers, "paper_id")):
        if table[key].duplicated().any():
            raise AtlasReleaseError(f"{key} is not unique in its table")

    kept = spectra[spectra["inchikey"] != ""]
    kept = kept.merge(structures, on="inchikey", how="left", validate="many_to_one")
    kept = kept.merge(papers, on="paper_id", how="left", validate="many_to_one")
    if kept["smiles_final"].isna().any() or kept["doi"].isna().any():
        raise AtlasReleaseError("a peak list names a structure or an article that its table does not have")

    of_list = peaks.groupby("spectrum_id", sort=False)
    peak_text = (peaks["dC_ppm"] + ":" + peaks["dH_ppm"]).groupby(peaks["spectrum_id"], sort=False).agg("|".join)
    n_peaks = of_list.size()
    solvent = of_list["solvent"].agg(_most_common)
    all_joined = peaks["pair_source"].isin(POSITION_JOINED).groupby(peaks["spectrum_id"], sort=False).all()
    if not kept["spectrum_id"].isin(n_peaks.index).all():
        raise AtlasReleaseError("a peak list of spectra.csv has no cross-peak in hsqc_peaks.csv")

    smiles = kept["smiles_final"].tolist()
    unique = sorted(set(smiles))
    described = dict(zip(unique, describe_many(unique, processes=processes), strict=True))
    position_joined = kept["spectrum_id"].map(all_joined).map({True: "yes", False: "no"})
    rows = pd.DataFrame(
        {
            "source": ATLAS_SOURCE,
            "spectrum_uid": f"{ATLAS_SOURCE}::v1|" + kept["spectrum_id"],
            "smiles_standardised": smiles,
            "inchikey_standardised": kept["inchikey"],
            "inchikey14": kept["inchikey"].str[:14],
            "peaks_13C_ppm:1H_ppm": kept["spectrum_id"].map(peak_text),
            "n_peaks": kept["spectrum_id"].map(n_peaks),
            "n_heavy": [described[s].n_heavy if described[s] else None for s in smiles],
            "n_c_with_h": [described[s].n_c_with_h if described[s] else None for s in smiles],
            "solvent": kept["spectrum_id"].map(solvent),
            "licence": _ATLAS_LICENCE_TEXT,
            "notes": "paper_license=" + kept["license_category"] + ";route=" + kept["route"] + ";release=v1;",
            "npc_pathway": kept["npclassifier_pathway"].replace("", None),
            "reference_doi": kept["doi"],
            # A digitised figure has no table rows to join.
            "atlas_all_pairs_position_joined": position_joined.where(kept["route"] != _IMAGE_ROUTE, None),
            "has_phase_sign": "no",
            "has_intensity": "no",
            LICENCE_COLUMN: RELEASE_LICENCE_CODE,
        }
    ).reset_index(drop=True)
    LOGGER.info(
        "HSQC-Atlas release %s: %s peak lists, %s with a structure, %s articles",
        folder,
        len(spectra),
        len(rows),
        rows["reference_doi"].nunique(),
    )
    return rows[[*EXPERIMENTAL_RAW_COLUMNS, LICENCE_COLUMN]]


def replace_atlas_rows(base_csv: Path, release: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, int]]:
    """A measured CSV with its HSQC-Atlas rows replaced by those of the release.

    Returns:
        The table in the columns the ingestion reads, and the row counts of the exchange.
    """
    columns = [*EXPERIMENTAL_RAW_COLUMNS, LICENCE_COLUMN]
    base = pd.read_csv(base_csv, usecols=columns, low_memory=False)[columns]
    is_atlas = base["source"] == ATLAS_SOURCE
    others = base[~is_atlas]
    if set(others["spectrum_uid"]) & set(release["spectrum_uid"]):
        raise AtlasReleaseError("a spectrum of the release has the identifier of a row of another source")
    counts = {
        "rows of the base CSV": len(base),
        "of them HSQC-Atlas, removed": int(is_atlas.sum()),
        "rows of other sources, kept": len(others),
        "rows of the release, added": len(release),
        "rows written": len(others) + len(release),
    }
    return pd.concat([others, release], ignore_index=True), counts
