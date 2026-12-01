"""A measured m/z with a list of possible adducts: the masses, and what it does to a ranked list."""

import numpy as np
import pandas as pd
import pytest

from hsqc_atlas.model import chem
from hsqc_atlas.model.data.arrays import Ragged
from hsqc_atlas.model.data.store import MissingTableError, SpectrumSet
from hsqc_atlas.model.evaluate import experimental_queries
from hsqc_atlas.model.mass import (
    ADDUCTS,
    MassWindows,
    adducts_of,
    known_adducts,
    monoisotopic_mass,
    mz_of,
    resolve_adducts,
)
from tests.model.test_formula import ASPIRIN, ISOMER, OTHERS, _library, _predictor, _spectra

ASPIRIN_MASS = 180.04226  # C9H8O4
ISOMERS = {chem.ik14_of_smiles(ASPIRIN), chem.ik14_of_smiles(ISOMER)}


def test_monoisotopic_masses_and_ions_match_the_literature():
    assert monoisotopic_mass("C9H8O4") == pytest.approx(ASPIRIN_MASS, abs=1e-4)
    assert monoisotopic_mass("H2O") == pytest.approx(18.01056, abs=1e-4)
    expected = {
        "[M+H]+": 181.0495,
        "[M+Na]+": 203.0315,
        "[M+NH4]+": 198.0761,
        "[M-H2O+H]+": 163.0390,
        "[2M+H]+": 361.0918,
        "[2M+Na]+": 383.0737,
        "[2M+NH4]+": 378.1183,
        "[M+K]+": 219.0054,
        "[M-H]-": 179.0350,
        "[M+HCOOH-H]-": 225.0405,
        "[2M-H]-": 359.0772,
        "[M+Cl]-": 215.0117,
        "[M+CH3COOH-H]-": 239.0561,
        "[M-H2O-H]-": 161.0244,
    }
    assert set(expected) == set(ADDUCTS)
    for adduct, mz in expected.items():
        assert mz_of(monoisotopic_mass("C9H8O4"), adduct) == pytest.approx(mz, abs=2e-4), adduct


def test_an_ion_mode_allows_the_most_common_ions_and_the_others_can_be_named():
    assert adducts_of("positive") == (
        "[M+H]+",
        "[M+Na]+",
        "[M+NH4]+",
        "[M-H2O+H]+",
        "[2M+H]+",
        "[2M+Na]+",
        "[2M+NH4]+",
    )
    assert adducts_of("negative") == ("[M-H]-", "[M+HCOOH-H]-", "[2M-H]-")
    for mode in ("positive", "negative"):
        assert set(adducts_of(mode)) < set(known_adducts(mode))
        assert all(name.endswith("+" if mode == "positive" else "-") for name in known_adducts(mode))
    assert set(known_adducts("positive")) | set(known_adducts("negative")) == set(ADDUCTS)
    with pytest.raises(ValueError, match="ion_mode"):
        adducts_of("neutral")


def test_adducts_are_resolved_from_the_ion_mode_or_named():
    assert resolve_adducts("negative") == adducts_of("negative")
    assert resolve_adducts("negative", ["[M+Cl]-", "[M-H]-"]) == ("[M+Cl]-", "[M-H]-")  # not a default, but known
    assert resolve_adducts(adducts=["[M+H]+", "[M-H]-"]) == ("[M+H]+", "[M-H]-")
    with pytest.raises(ValueError, match="not negative-mode"):
        resolve_adducts("negative", ["[M+H]+"])
    with pytest.raises(ValueError, match="unknown adducts"):
        resolve_adducts("positive", ["[M+Li]+"])
    with pytest.raises(ValueError, match="needs an ion mode"):
        resolve_adducts()


@pytest.mark.parametrize("adduct", list(ADDUCTS))
def test_the_window_of_the_true_adduct_holds_the_formula(adduct):
    mode = "positive" if ADDUCTS[adduct].charge > 0 else "negative"
    mz = mz_of(monoisotopic_mass("C9H8O4"), adduct)
    windows = MassWindows.from_mz(mz, known_adducts(mode), ppm=5)
    assert len(windows.intervals) == len(known_adducts(mode))
    assert "C9H8O4" in windows
    assert "C9H10O4" not in windows and None not in windows
    # Read as another adduct only, the same m/z points at another mass.
    other = next(name for name in known_adducts(mode) if name != adduct)
    assert "C9H8O4" not in MassWindows.from_mz(mz, [other], ppm=5)


def test_a_dimer_ion_points_at_half_the_mass():
    mass = monoisotopic_mass("C9H8O4")
    ((low, high),) = MassWindows.from_mz(mz_of(mass, "[2M-H]-"), ["[2M-H]-"], ppm=5).intervals
    assert low < mass < high
    assert high - low == pytest.approx(mz_of(mass, "[2M-H]-") * 5e-6, rel=1e-6)  # half the m/z tolerance each side
    # An ion mode alone also covers the dimer: both ions of one molecule lead to the same structure.
    for adduct in ("[M-H]-", "[2M-H]-"):
        assert "C9H8O4" in MassWindows.from_mz(mz_of(mass, adduct), adducts_of("negative"))


def test_the_tolerance_is_in_ppm_of_the_measured_mz():
    mz = mz_of(monoisotopic_mass("C9H8O4"), "[M-H]-")
    assert "C9H8O4" in MassWindows.from_mz(mz * (1 + 4e-6), ["[M-H]-"], ppm=5)
    assert "C9H8O4" not in MassWindows.from_mz(mz * (1 + 6e-6), ["[M-H]-"], ppm=5)
    assert "C9H8O4" in MassWindows.from_mz(mz * (1 + 6e-6), ["[M-H]-"], ppm=10)
    for bad in ({"mz": 0.0}, {"mz": -5.0}, {"mz": 100.0, "ppm": 0.0}):
        with pytest.raises(ValueError):
            MassWindows.from_mz(bad["mz"], ["[M-H]-"], ppm=bad.get("ppm", 5.0))


def test_the_library_is_searched_by_mass_window():
    library = _library()
    mz = mz_of(monoisotopic_mass("C9H8O4"), "[M-H]-")
    rows = library.rows_in_mass_windows(MassWindows.from_mz(mz, adducts_of("negative")))
    assert set(library.table["ik14"].to_numpy()[rows]) == ISOMERS
    assert (library.rows_matching(MassWindows.from_mz(mz, adducts_of("negative"))) == rows).all()
    assert (library.rows_matching(frozenset(["C9H8O4"])) == rows).all()
    assert len(library.rows_in_mass_windows(MassWindows.from_mz(1000.0, adducts_of("negative")))) == 0
    with pytest.raises(MissingTableError, match="build-formulas"):
        _library(with_formula=False).rows_in_mass_windows(MassWindows.from_mz(mz, ["[M-H]-"]))


@pytest.mark.parametrize(("ion_mode", "adduct"), [("positive", "[2M+Na]+"), ("negative", "[M+HCOOH-H]-")])
def test_predict_takes_an_mz_with_an_ion_mode(ion_mode, adduct):
    predictor = _predictor(_library())
    peaks = _spectra(1)[0]
    mz = mz_of(monoisotopic_mass("C9H8O4"), adduct)
    filtered = predictor.predict(peaks, mz=mz, ion_mode=ion_mode, formula_mode="filter")
    assert {p.ik14 for p in filtered if p.in_library} == ISOMERS  # the adduct was not named, only the ion mode
    assert all(p.formula_match and p.formula == "C9H8O4" for p in filtered)
    preferred = predictor.predict(peaks, mz=mz, ion_mode=ion_mode, k=5)
    matches = [p.formula_match for p in preferred]
    assert matches == sorted(matches, reverse=True) and any(matches) and not all(matches)
    # Naming an adduct the ion is not gives other masses, so nothing in the library matches.
    wrong = "[M+H]+" if ion_mode == "positive" else "[M-H]-"
    assert not any(p.formula_match for p in predictor.predict(peaks, mz=mz, adducts=[wrong]))


def test_predict_refuses_contradictory_mass_input():
    predictor = _predictor(_library())
    peaks = _spectra(1)[0]
    with pytest.raises(ValueError, match="not both"):
        predictor.predict(peaks, formula="C9H8O4", mz=181.0495, ion_mode="positive")
    with pytest.raises(ValueError, match="needs an ion mode"):
        predictor.predict(peaks, mz=181.0495)
    with pytest.raises(ValueError, match="without an m/z"):
        predictor.predict(peaks, ion_mode="negative")
    with pytest.raises(ValueError, match="not positive-mode"):
        predictor.predict(peaks, mz=181.0495, ion_mode="positive", adducts=["[M-H]-"])


@pytest.mark.parametrize("source", ["mz_positive", "mz_negative"])
def test_evaluation_can_know_the_mz_in_place_of_the_formula(source):
    library = _library()
    truth = [ASPIRIN, OTHERS[0]]
    meta = pd.DataFrame({"ik14": [chem.ik14_of_smiles(s) for s in truth], "split": "val_scaffold", "solvent_id": 0})
    spectra = _spectra(2)
    lengths = np.array([0, *np.cumsum([len(s) for s in spectra])])
    experimental = SpectrumSet(
        meta=meta,
        peaks_c=Ragged(np.concatenate([s[:, 0] for s in spectra]), lengths),
        peaks_h=Ragged(np.concatenate([s[:, 1] for s in spectra]), lengths),
    )
    queries = experimental_queries(
        experimental, "val_scaffold", library, None, with_formula=True, formula_source=source
    )
    assert all(isinstance(windows, MassWindows) for windows in queries.formulas)
    for windows, smiles in zip(queries.formulas, truth, strict=True):
        assert chem.formula_of_smiles(smiles) in windows
    rows = library.rows_matching(queries.formulas[0])
    assert set(library.table["ik14"].to_numpy()[rows]) == ISOMERS
    with pytest.raises(ValueError, match="formula_source"):
        experimental_queries(experimental, "val_scaffold", library, None, with_formula=True, formula_source="mz")
