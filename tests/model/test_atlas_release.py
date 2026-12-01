"""The released HSQC-Atlas as rows of the measured table."""

from pathlib import Path

import pandas as pd
import pytest

from hsqc_atlas.model.data import atlas_release, ingest, licence

ETHANOL = "LFQSCWFLJHTTHZ-UHFFFAOYSA-N"
TOLUENE = "YXFVVABEGXRONW-UHFFFAOYSA-N"


def missing_as_none(values: pd.Series) -> list:
    """The values of a column with every missing cell as None, whatever marker the dtype uses."""
    return [None if pd.isna(value) else value for value in values]


def write_release(folder: Path, *, licences: tuple[str, str] = ("CC BY", "CC0 / public domain")) -> Path:
    folder.mkdir()
    pd.DataFrame(
        {
            "spectrum_id": ["S1", "S2", "S3", "S4"],
            "inchikey": [ETHANOL, "", TOLUENE, ETHANOL],
            "route": ["Table", "Table", "Image", "Text"],
            "paper_id": ["p1", "p1", "p2", "p2"],
        }
    ).to_csv(folder / "spectra.csv", index=False)
    pd.DataFrame(
        {
            "spectrum_id": ["S1", "S1", "S2", "S3", "S3", "S4", "S4"],
            "dC_ppm": ["18.1", "57.8", "30.0", "21.4", "128.2", "18.3", "58.0"],
            "dH_ppm": ["1.17", "3.60", "1.2", "2.34", "7.17", "1.19", "3.65"],
            "pair_source": ["cross_table_by_position", "cross_table_by_position", "", "", "", "same_table_row", ""],
            "solvent": ["CDCl3", "CD3OD", "CDCl3", "", "", "DMSO-d6", "DMSO-d6"],
        }
    ).to_csv(folder / "hsqc_peaks.csv", index=False)
    pd.DataFrame(
        {
            "inchikey": [ETHANOL, TOLUENE],
            "smiles_final": ["CCO", "Cc1ccccc1"],
            "npclassifier_pathway": ["Fatty acids", ""],
        }
    ).to_csv(folder / "structures.csv", index=False)
    pd.DataFrame({"paper_id": ["p1", "p2"], "doi": ["10.1/a", "10.1/b"], "license_category": list(licences)}).to_csv(
        folder / "papers.csv", index=False
    )
    return folder


def test_one_row_per_peak_list_with_a_structure(tmp_path: Path) -> None:
    rows = atlas_release.release_rows(write_release(tmp_path / "release"))

    assert rows["spectrum_uid"].tolist() == ["HSQC-Atlas::v1|S1", "HSQC-Atlas::v1|S3", "HSQC-Atlas::v1|S4"]
    assert rows.columns.tolist() == [*ingest.EXPERIMENTAL_RAW_COLUMNS, ingest.LICENCE_COLUMN]
    assert rows["peaks_13C_ppm:1H_ppm"].tolist() == [
        "18.1:1.17|57.8:3.60",
        "21.4:2.34|128.2:7.17",
        "18.3:1.19|58.0:3.65",
    ]
    assert rows["n_peaks"].tolist() == [2, 2, 2]
    assert rows["inchikey14"].tolist() == [ETHANOL[:14], TOLUENE[:14], ETHANOL[:14]]
    assert rows["reference_doi"].tolist() == ["10.1/a", "10.1/b", "10.1/b"]
    # CDCl3 and CD3OD once each: the first in alphabetical order; a figure without a solvent has none.
    assert missing_as_none(rows["solvent"]) == ["CD3OD", None, "DMSO-d6"]
    # Every pair joined by position, a digitised figure, one pair read from a table row.
    assert missing_as_none(rows["atlas_all_pairs_position_joined"]) == ["yes", None, "no"]
    assert rows["n_heavy"].tolist() == [3, 7, 3]


def test_every_row_is_open_for_the_paper_with_a_recorded_licence(tmp_path: Path) -> None:
    rows = atlas_release.release_rows(write_release(tmp_path / "release"))

    for row in rows.itertuples():
        assert licence.paper_open(row.source, row.license_tier)
        assert licence.is_open_recorded(licence.classify_licence(row.source, row.licence, row.notes))


def test_the_rows_go_through_the_ingestion(tmp_path: Path) -> None:
    rows = atlas_release.release_rows(write_release(tmp_path / "release"))
    csv = tmp_path / "measured.csv"
    rows.to_csv(csv, index=False)

    table, counts = ingest.build_experimental_table(ingest.read_experimental_csv(csv))

    assert counts["rows_after_dedup"] == 3
    assert table["paper_open"].all() and table["is_open_recorded"].all()
    assert set(table["lic_class"]) == {"permissive"}


def test_an_unnamed_licence_stops_the_conversion(tmp_path: Path) -> None:
    folder = write_release(tmp_path / "release", licences=("CC BY", "CC BY-NC"))

    with pytest.raises(atlas_release.AtlasReleaseError, match="CC BY-NC"):
        atlas_release.release_rows(folder)


def test_the_release_replaces_the_atlas_rows_only(tmp_path: Path) -> None:
    release = atlas_release.release_rows(write_release(tmp_path / "release"))
    base = release.iloc[:2].copy()
    base["spectrum_uid"] = ["HSQC-Atlas::old", "BMRB::1"]
    base["source"] = ["HSQC-Atlas", "BMRB"]
    base_csv = tmp_path / "base.csv"
    base.to_csv(base_csv, index=False)

    table, counts = atlas_release.replace_atlas_rows(base_csv, release)

    assert table["spectrum_uid"].tolist() == ["BMRB::1", *release["spectrum_uid"]]
    assert counts["of them HSQC-Atlas, removed"] == 1
    assert counts["rows written"] == 4
