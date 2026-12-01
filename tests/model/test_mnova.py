"""Predicted HSQC spectra of the MestReNova export become rows of the simulated library."""

import json
import zipfile

import numpy as np
import pytest
from rdkit import Chem

from hsqc_atlas.model import chem
from hsqc_atlas.model.data import ingest, licence, mnova


def _prediction(smiles: str, peaks: list[tuple[float, float]]) -> str:
    """One ``mol-N-hsqc.json`` as the export writes it; ``peaks`` are (13C, 1H)."""
    return json.dumps(
        {
            "title": "Predicted HSQC",
            "molecule": {"name": "x", "formula": "x", "molfile": Chem.MolToMolBlock(Chem.MolFromSmiles(smiles))},
            "peaks": [{"f2_ppm": c, "f1_ppm": h, "intensity": 0.1, "type": "Compound"} for c, h in peaks],
        }
    )


def test_a_prediction_gives_the_structure_and_the_peaks_carbon_first():
    smiles, peaks = mnova.read_prediction(_prediction("CCO", [(18.1, 1.2), (57.9, 3.6)]))
    assert chem.ik14_of_smiles(smiles) == chem.ik14_of_smiles("CCO")
    assert peaks == pytest.approx(np.array([[18.1, 1.2], [57.9, 3.6]]), abs=1e-4)
    with pytest.raises(mnova.MnovaExportError):
        mnova.read_prediction(json.dumps({"peaks": []}))


def test_archives_are_read_in_place_and_written_like_the_main_library(tmp_path):
    with zipfile.ZipFile(tmp_path / "v1.zip", "w") as archive:
        archive.writestr("v1/Output/Tables/mol-1-hsqc.json", _prediction("CCO", [(18.1, 1.2), (57.9, 3.6)]))
        archive.writestr("v1/Output/Tables/mol-2-hsqc.json", _prediction("CCO", [(18.5, 1.3), (58.2, 3.7)]))
        archive.writestr("v1/Output/Tables/mol-3-hsqc.json", _prediction("CC(C)O", [(25.2, 1.2), (64.0, 4.0)]))
        archive.writestr("v1/Output/Tables/mol-4-hsqc.json", _prediction("CCN", []))
        archive.writestr("v1/Output/Tables/mol-1-hsqc.csv", "not read")
        archive.writestr("v1/Output/Tables/_parallel_tmp/mol-9-hsqc.json", "a leftover, not a result")
    predictions = mnova.read_archives(tmp_path)
    assert len(predictions) == 4
    rows, counts = mnova.library_rows(predictions, "mnova_test")
    assert counts["molecules"] == 2 and counts["without a peak"] == 1
    assert counts["further predictions of a molecule that has one"] == 1

    mnova.write_library_rows(rows, tmp_path / "extra.parquet")
    scalars, carbon, proton = ingest.read_simulated_parquets([tmp_path / "extra.parquet", tmp_path / "extra.parquet"])
    assert len(scalars) == 4 and set(scalars["source"]) == {"mnova_test"}
    # The first prediction of ethanol is the one that is kept, and 13C and 1H are not swapped.
    assert carbon.row(0) == pytest.approx([18.1, 57.9], abs=1e-4) and proton.row(0) == pytest.approx(
        [1.2, 3.6], abs=1e-4
    )
    table, _ = ingest.build_simulated_table(scalars, carbon, proton)
    assert len(table) == 2  # one row per molecule; the first file wins


def test_for_the_paper_an_atlas_spectrum_needs_an_open_licence_and_every_other_source_is_open():
    assert licence.paper_open("HSQC-Atlas", "A") and licence.paper_open("HSQC-Atlas", " a ")
    assert not any(licence.paper_open("HSQC-Atlas", value) for value in ("", "none", None, float("nan")))
    assert (
        licence.paper_open("2DNMRGym", "")
        and licence.paper_open("NMReDATA", "none")
        and licence.paper_open("BMRB", None)
    )


def test_an_unzipped_export_is_read_in_the_order_of_its_numbers(tmp_path):
    (tmp_path / "mol-10-hsqc.json").write_text(_prediction("CC(C)O", [(25.2, 1.2), (64.0, 4.0)]))
    (tmp_path / "mol-2-hsqc.json").write_text(_prediction("CCO", [(18.1, 1.2), (57.9, 3.6)]))
    (tmp_path / "mol-2-hsqc.csv").write_text("not read")
    (tmp_path / "_parallel_tmp").mkdir()
    (tmp_path / "_parallel_tmp" / "mol-9-hsqc.json").write_text("a leftover, not a result")
    predictions = mnova.read_folder(tmp_path)
    assert predictions["member"].tolist() == ["mol-2-hsqc.json", "mol-10-hsqc.json"]
    rows, counts = mnova.library_rows(predictions, "mnova_inhouse")
    assert counts["molecules"] == 2 and set(rows["source"]) == {"mnova_inhouse"}
    with pytest.raises(FileNotFoundError):
        mnova.read_folder(tmp_path / "_parallel_tmp" / "nothing")
