"""The shift correction: atoms of the simulated peaks, the fit, and corrected references in the ranking."""

import inspect
import json

import numpy as np
import pandas as pd
import pytest
from rdkit import Chem

from hsqc_atlas.model import chem, paths
from hsqc_atlas.model.baseline import Reference, load_reference, reference_spectra
from hsqc_atlas.model.cli import build_parser
from hsqc_atlas.model.constants import SOLVENT_CLASSES, SOLVENT_TO_ID, UNKNOWN_SOLVENT_ID
from hsqc_atlas.model.correction import (
    SLOTS,
    ShiftCorrection,
    build_shift_correction,
    environment_index,
    load_shift_correction,
    matched_pairs,
    peaks_identity,
    residual_table,
)
from hsqc_atlas.model.data import atoms
from hsqc_atlas.model.data.arrays import Ragged
from hsqc_atlas.model.data.peaks import C_COST_SCALE
from hsqc_atlas.model.data.store import MissingTableError, SpectrumSet
from hsqc_atlas.model.dereplicate import dereplication_report, report_stem
from hsqc_atlas.model.inference import DEFAULT_PEAK_WEIGHT, Predictor
from tests.model.test_formula import ASPIRIN, ISOMER, OTHERS, _library, _predictor, _spectra

DMSO = SOLVENT_TO_ID["dmso"]


def _spectrum_set(smiles: list[str], spectra: list[np.ndarray], **columns: object) -> SpectrumSet:
    offsets = np.array([0, *np.cumsum([len(s) for s in spectra])])
    meta = pd.DataFrame({"ik14": [chem.ik14_of_smiles(s) for s in smiles], "smiles": smiles, **columns})
    flat = np.concatenate(spectra).astype(np.float32).reshape(-1, 2)
    return SpectrumSet(
        meta=meta, peaks_c=Ragged(flat[:, 0].copy(), offsets), peaks_h=Ragged(flat[:, 1].copy(), offsets)
    )


def test_describe_lists_the_c_h_atoms_with_their_index_and_environments():
    atom, n_h, guess, hashes = atoms.describe("OCC")  # the oxygen is atom 0
    assert atom.tolist() == [1, 2] and n_h.tolist() == [2, 3]
    assert guess[0, 0] > guess[1, 0] and guess[0, 1] > guess[1, 1]  # the carbon next to oxygen is further downfield
    assert hashes.shape == (2, atoms.RADII)
    assert len(set(hashes[0])) > 1 and (hashes[0] != hashes[1]).all()
    assert (hashes % atoms.RADII == np.arange(atoms.RADII)).all()  # a hash says which radius it is of
    assert atoms.describe("O") is None and atoms.describe("not a smiles") is None and atoms.describe("") is None


def test_assign_gives_each_atom_its_closest_peak_and_a_ch2_both_peaks_of_its_carbon():
    predicted = np.array([[20.0, 1.0], [60.0, 3.5]])
    peaks = np.array([[21.0, 1.1], [60.0, 3.4], [60.0, 3.8]])
    assert atoms.assign(predicted, np.array([3, 2]), peaks).tolist() == [[0, -1], [1, 2]]
    assert atoms.assign(predicted, np.array([3, 1]), peaks[:2]).tolist() == [[0, -1], [1, -1]]


def test_a_peak_without_an_atom_takes_the_atom_that_loses_least():
    predicted = np.array([[30.0, 1.5], [31.0, 1.6]])  # both closest to the first peak
    peaks = np.array([[30.0, 1.5], [45.0, 2.5]])
    assert atoms.assign(predicted, np.array([1, 1]), peaks).tolist() == [[0, -1], [1, -1]]
    # With a single atom on the shared peak nothing can move, and the second peak stays without an atom.
    assert atoms.assign(predicted[:1], np.array([1]), peaks).tolist() == [[0, -1]]


def test_the_table_reads_the_deepest_environment_that_enough_other_atoms_share():
    key = np.array([[0, 2], [0, 2], [0, 2], [0, 3], [1, 4]])  # column 0: radius 0, column 1: radius 1
    target = np.array([[10.0, 1.0], [20.0, 2.0], [30.0, 3.0], [40.0, 4.0], [99.0, 9.0]])
    fallback = np.full((5, 2), -1.0)
    expected, depth = atoms.environment_means(key, target, fallback)
    assert depth.tolist() == [1, 1, 1, 0, -1]
    assert expected[0].tolist() == [25.0, 2.5]  # the two others of its radius-1 environment, itself left out
    assert expected[3].tolist() == [20.0, 2.0]  # alone at radius 1, so the three others at radius 0
    assert expected[4].tolist() == [-1.0, -1.0]  # no environment shared: the fallback


def _toy_structures() -> list[str]:
    ends = ("O", "N", "Cl", "C(=O)O", "c1ccccc1")
    return ["C" * n + end for end in ends for n in range(2, 10)]


def _toy_simulated(smiles: list[str]) -> SpectrumSet:
    """One peak per distinct first-guess shift of each structure; the last structure has no peaks."""
    spectra = []
    for s in smiles[:-1]:
        mol = Chem.MolFromSmiles(s)
        guess = [atoms.first_guess(a) for a in mol.GetAtoms() if a.GetSymbol() == "C" and a.GetTotalNumHs() > 0]
        spectra.append(np.unique(np.array(guess, dtype=np.float32), axis=0))
    spectra.append(np.zeros((0, 2), dtype=np.float32))
    heavy = [Chem.MolFromSmiles(s).GetNumHeavyAtoms() for s in smiles]
    return _spectrum_set(smiles, spectra, n_peaks=[len(s) for s in spectra], n_heavy=heavy, scaffold=smiles)


def test_assign_atoms_covers_every_structure_with_peaks_and_does_not_depend_on_the_workers():
    simulated = _toy_simulated(_toy_structures())
    table = atoms.assign_atoms(simulated, rounds=3, workers=1)
    assert list(table.columns) == list(atoms.ATOM_COLUMNS)
    assert table[["sim_row", "peak", "atom"]].apply(tuple, axis=1).is_monotonic_increasing
    assert set(table["sim_row"]) == set(range(len(simulated) - 1))  # the structure without peaks is left out
    n_peaks = simulated.meta["n_peaks"].to_numpy()
    assert (table["peak"] < n_peaks[table["sim_row"]]).all()
    # Every peak has an atom here: there are at least as many C-H atoms as distinct shifts.
    assert len(table.drop_duplicates(["sim_row", "peak"])) == n_peaks.sum()
    carbon = [Chem.MolFromSmiles(s).GetAtomWithIdx(int(a)).GetSymbol() for s, a in zip(
        simulated.meta["smiles"].to_numpy()[table["sim_row"]], table["atom"], strict=True)]  # fmt: skip
    assert set(carbon) == {"C"}
    pd.testing.assert_frame_equal(table, atoms.assign_atoms(simulated, rounds=3, workers=2))
    with pytest.raises(ValueError, match="rounds"):
        atoms.assign_atoms(simulated, rounds=-1)


def test_the_atoms_table_round_trips_and_says_how_to_build_it(tmp_path):
    with pytest.raises(MissingTableError, match="assign-atoms"):
        atoms.load_atoms(tmp_path)
    table = atoms.assign_atoms(_toy_simulated(_toy_structures()[:6]), rounds=1)
    atoms.save_atoms(table, tmp_path)
    pd.testing.assert_frame_equal(atoms.load_atoms(tmp_path), table)


def test_environment_ids_are_zero_for_what_no_fitted_peak_has():
    table = pd.DataFrame(
        {"sim_row": [0, 0, 0, 1], "peak": [0, 0, 1, 0], "atom": [0, 1, 2, 0], "n_h": 1}
        | {name: [7, 8, 7, 9] for name in atoms.HASH_COLUMNS}
    )
    offsets = np.array([0, 2, 3])
    ids, n_ids = environment_index(table, offsets, fit_peaks=np.array([0]))
    assert ids.shape == (3, SLOTS, atoms.RADII) and n_ids == 1 + 2 * atoms.RADII
    assert (ids[0, :2] > 0).all() and (ids[0, 2:] == 0).all()  # two atoms on the fitted peak, the other slots empty
    assert (ids[1, 0] == ids[0, 0]).all()  # same environment as an atom of the fitted peak
    assert (ids[2] == 0).all()  # an environment the fit never saw
    with pytest.raises(ValueError, match="not sorted"):
        environment_index(table.iloc[::-1], offsets, fit_peaks=np.array([0]))


def _corrected_reference(library, solvent_shift: tuple[float, float]) -> tuple[Reference, list[np.ndarray]]:
    """Aspirin and its isomer simulated, one other structure measured; DMSO moves every simulated peak."""
    spectra = _spectra(3)
    spectrum_set = _spectrum_set([ASPIRIN, ISOMER, OTHERS[0]], spectra)
    n_peaks = len(spectra[0]) + len(spectra[1])
    shifts = np.zeros((2, n_peaks, 2), dtype=np.float16)
    shifts[1] = (solvent_shift[0] / C_COST_SCALE, solvent_shift[1])
    solvent_row = np.zeros(len(SOLVENT_CLASSES), dtype=np.int64)
    solvent_row[DMSO] = 1
    identity = peaks_identity(
        np.array([len(spectra[0]), len(spectra[1])]),
        spectrum_set.peaks_c.flat[:n_peaks],
        spectrum_set.peaks_h.flat[:n_peaks],
    )
    reference = Reference(
        spectra=spectrum_set,
        library_row=library.rows_for(spectrum_set.meta["ik14"].to_numpy()),
        n_simulated=2,
        correction=ShiftCorrection(shifts=shifts, solvent_row=solvent_row, identity=identity),
    )
    return reference, spectra


def test_a_simulated_reference_is_moved_for_the_solvent_of_the_query_and_a_measured_one_never():
    library = _library()
    reference, spectra = _corrected_reference(library, (2.0, 0.25))
    rows = library.rows_for(np.array([chem.ik14_of_smiles(s) for s in (ASPIRIN, ISOMER, OTHERS[0], OTHERS[1])]))
    query = spectra[0] + np.array([2.0, 0.25], dtype=np.float32)  # aspirin as it is measured in DMSO

    plain = reference.distances(query, rows)
    assert plain[0] > 0.05 and np.isnan(plain[3])
    corrected = reference.distances(query, rows, solvent_id=DMSO)
    assert corrected[0] == pytest.approx(0.0, abs=1e-3)
    # The other simulated spectrum moved too.
    assert reference.reference_peaks(1, DMSO) == pytest.approx(spectra[1] + np.array([2.0, 0.25]), abs=2e-3)
    assert corrected[2] == pytest.approx(plain[2])  # the measured reference spectrum did not
    # A solvent class without fitted pairs reads the correction for an unknown solvent, here zero.
    for solvent_id in (UNKNOWN_SOLVENT_ID, SOLVENT_TO_ID["water"]):
        assert reference.distances(query, rows, solvent_id=solvent_id) == pytest.approx(plain, nan_ok=True)
    assert np.allclose(reference.reference_peaks(2, DMSO), spectra[2])
    with pytest.raises(ValueError, match="solvent class"):
        reference.distances(query, rows, solvent_id=len(SOLVENT_CLASSES))


def test_a_correction_for_other_simulated_spectra_is_refused():
    library = _library()
    reference, _ = _corrected_reference(library, (2.0, 0.25))
    correction = reference.correction
    with pytest.raises(ValueError, match="holds 12 peaks but the reference set has 6"):
        Reference(reference.spectra, reference.library_row, n_simulated=1, correction=correction)
    other = ShiftCorrection(correction.shifts, correction.solvent_row, identity="0" * 64)
    with pytest.raises(ValueError, match="other simulated spectra"):
        Reference(reference.spectra, reference.library_row, n_simulated=2, correction=other)
    with pytest.raises(ValueError, match="solvent_row"):
        ShiftCorrection(correction.shifts, correction.solvent_row[:3], identity=correction.identity)
    # Without a correction nothing is checked and nothing moves, whatever solvent is given.
    plain = Reference(reference.spectra, reference.library_row)
    query = _spectra(1)[0]
    rows = np.arange(len(library))
    assert plain.distances(query, rows, solvent_id=DMSO) == pytest.approx(plain.distances(query, rows), nan_ok=True)


def test_the_ranking_gives_the_reference_the_real_solvent_of_the_query():
    library = _library()
    predictor = _predictor(library)  # use_solvent is off: the model itself reads every query as `unknown`
    reference, spectra = _corrected_reference(library, (2.0, 0.25))
    predictor.reference = reference
    query = spectra[0] + np.array([2.0, 0.25], dtype=np.float32)
    accepted = [frozenset(["C9H8O4"])]
    aspirin = int(library.rows_for(np.array([chem.ik14_of_smiles(ASPIRIN)]))[0])

    in_dmso = predictor.rank_by_mass([query], np.array([DMSO]), accepted, peak_weight=1.0)[0]
    unknown = predictor.rank_by_mass([query], np.array([UNKNOWN_SOLVENT_ID]), accepted, peak_weight=1.0)[0]
    assert in_dmso.rows[0] == aspirin and in_dmso.peak_distance[0] == pytest.approx(0.0, abs=1e-3)
    assert unknown.peak_distance[unknown.rows == aspirin][0] > 0.05
    assert in_dmso.fingerprint_score[np.argsort(in_dmso.rows)] == pytest.approx(
        unknown.fingerprint_score[np.argsort(unknown.rows)]
    )  # the model path does not see the solvent

    by_solvent_name = predictor.predict(query, "DMSO-d6", formula="C9H8O4", formula_mode="filter", peak_weight=1.0)
    assert by_solvent_name[0].ik14 == chem.ik14_of_smiles(ASPIRIN)
    assert by_solvent_name[0].peak_distance == pytest.approx(0.0, abs=1e-3)


def test_the_correction_is_on_unless_switched_off():
    assert DEFAULT_PEAK_WEIGHT == 0.7
    parser = build_parser()
    plain = parser.parse_args(["dereplicate", "--run", "r", "--splits", "val_scaffold"])
    # The weight is left open by the parser; `dereplication_report` reads None as the default.
    assert plain.shift_correction is True and plain.peak_weight is None
    asked = parser.parse_args(
        ["dereplicate", "--run", "r", "--splits", "val_scaffold", "--no-shift-correction", "--peak-weight", "0.5"]
    )
    assert asked.shift_correction is False and asked.peak_weight == 0.5
    predict = parser.parse_args(["predict", "--run", "r", "--peaks", "10:1"])
    assert predict.shift_correction is True and predict.peak_weight == DEFAULT_PEAK_WEIGHT
    assert not parser.parse_args(["predict", "--run", "r", "--peaks", "10:1", "--no-shift-correction"]).shift_correction
    assert inspect.signature(Predictor.load).parameters["shift_correction"].default is True
    assert inspect.signature(dereplication_report).parameters["shift_correction"].default is True
    assert parser.parse_args(["assign-atoms"]).rounds == atoms.DEFAULT_ROUNDS
    fit = parser.parse_args(["fit-shift-correction"])
    assert (fit.epochs, fit.fits) == (30, 5)

    # A report name says what the ranking was; the plain name is uncorrected at a peak weight of 0.5.
    assert report_stem("run", "val_scaffold", 0.5, False) == "dereplication_run_val_scaffold"
    assert report_stem("run", "val_scaffold", 0.5, True) == "dereplication_run_val_scaffold_shift_corrected"
    assert (
        report_stem("run", "val_scaffold", DEFAULT_PEAK_WEIGHT, True)
        == "dereplication_run_val_scaffold_shift_corrected_weight_0.7"
    )
    assert report_stem("run", "val_scaffold", 0.8, False) == "dereplication_run_val_scaffold_weight_0.8"


def _toy_experimental(simulated: SpectrumSet) -> SpectrumSet:
    """Every simulated structure measured once in DMSO, 3 ppm and 0.2 ppm away from its simulated spectrum."""
    n = len(simulated) - 1
    spectra = [simulated.peaks(i) + np.array([3.0, 0.2], dtype=np.float32) for i in range(n)]
    split = np.where(np.arange(n) % 5 == 0, "val_scaffold", "train")
    split[3] = "test_scaffold"
    return _spectrum_set(
        simulated.meta["smiles"].tolist()[:n],
        spectra,
        split=split,
        is_open=True,
        train_grade=True,
        scaffold=simulated.meta["smiles"].tolist()[:n],
        solvent_id=DMSO,
    )


def test_only_open_training_spectra_and_val_scaffold_are_paired():
    simulated = _toy_simulated(_toy_structures())
    experimental = _toy_experimental(simulated)
    pairs = matched_pairs(experimental, simulated)
    held_out_test = simulated.meta["smiles"].iat[3]
    assert held_out_test not in set(pairs["scaffold"])  # a `test_*` spectrum is never read
    assert pairs["d_c"].to_numpy() == pytest.approx(3.0, abs=1e-4) and pairs["d_h"].to_numpy() == pytest.approx(
        0.2, abs=1e-4
    )
    assert pairs["is_val"].sum() > 0 and (~pairs["is_val"]).sum() > 0
    offsets = simulated.peaks_c.offsets
    assert ((pairs["peak"] >= 0) & (pairs["peak"] < offsets[-1])).all()
    closed = SpectrumSet(experimental.meta.assign(is_open=False), experimental.peaks_c, experimental.peaks_h)
    assert not (~matched_pairs(closed, simulated)["is_val"]).any()


def test_the_fit_writes_a_correction_the_reference_set_accepts(tmp_path, monkeypatch):
    monkeypatch.setenv("HSQC_MODEL_DATA", str(tmp_path))
    simulated = _toy_simulated(_toy_structures())
    experimental = _toy_experimental(simulated)
    table = atoms.assign_atoms(simulated, rounds=2)
    atoms.save_atoms(table)
    with pytest.raises(MissingTableError, match="fit-shift-correction"):
        load_shift_correction()
    with pytest.raises(ValueError, match="fits"):
        build_shift_correction(experimental, simulated, table, epochs=1, fits=0)
    numbers, fitted = build_shift_correction(experimental, simulated, table, epochs=150, fits=2)

    assert fitted["dmso"] == numbers.n_fit and fitted["unknown"] == 0
    assert numbers.val_scaffold_before == pytest.approx(np.hypot(0.3, 0.2), abs=1e-3)
    assert numbers.val_scaffold_after < 0.5 * numbers.val_scaffold_before  # a constant offset is learned
    # Two fits with their own seed and their own best epoch; the stored correction is their mean.
    assert len(numbers.best_epochs) == len(numbers.single_fit_val_scaffold_after) == 2
    assert numbers.single_fit_val_scaffold_after[0] != numbers.single_fit_val_scaffold_after[1]
    assert numbers.val_scaffold_after <= max(numbers.single_fit_val_scaffold_after) + 1e-9
    assert numbers.share_of_pairs_with_an_atom == pytest.approx(1.0)
    meta = json.loads((paths.processed_dir() / paths.SHIFT_CORRECTION_META).read_text())
    assert meta["n_peaks"] == int(simulated.peaks_c.offsets[-1]) and meta["atoms_rows"] == len(table)
    assert meta["fit"]["val_scaffold_removed"] == pytest.approx(numbers.val_scaffold_removed)
    assert meta["fits"] == 2 and len(meta["fit"]["single_fit_val_scaffold_removed"]) == 2

    correction = load_shift_correction()
    assert correction.shifts.shape == (2, meta["n_peaks"], 2)  # `unknown` and DMSO; the other classes read `unknown`
    assert correction.solvent_row[DMSO] == 1 and correction.solvent_row.sum() == 1
    moved = correction.shift(0, 2, DMSO)
    assert moved[:, 0] == pytest.approx(3.0, abs=1.5) and moved[:, 1] == pytest.approx(0.2, abs=0.1)

    # The residual table says the same as the fit: the stored shift removes what the fit reported.
    residuals = residual_table(experimental, simulated, correction)
    held_out = residuals[residuals["is_val"]]
    assert set(residuals["solvent"]) == {"dmso"} and len(held_out) > 0 and (~residuals["is_val"]).sum() > 0
    assert held_out["cost"].mean() == pytest.approx(numbers.val_scaffold_before, abs=1e-6)
    assert held_out["cost_corrected"].mean() == pytest.approx(numbers.val_scaffold_after, abs=5e-3)  # float16
    assert held_out["d_c"].to_numpy() == pytest.approx(3.0, abs=1e-4)
    assert abs(held_out["d_c_corrected"]).mean() < abs(held_out["d_c"]).mean()

    # The reference set built from the same tables takes it; one built from other peaks does not.
    library = _library()
    reference = load_reference(library, experimental=experimental, simulated=simulated, correction=correction)
    assert reference.n_simulated == reference_spectra(experimental, simulated)[1] == len(simulated) - 1
    other = SpectrumSet(
        simulated.meta, Ragged(simulated.peaks_c.flat + 1, simulated.peaks_c.offsets), simulated.peaks_h
    )
    with pytest.raises(ValueError, match="other simulated spectra"):
        load_reference(library, experimental=experimental, simulated=other, correction=correction)


def test_an_ablation_fits_on_fewer_training_spectra_and_scores_the_same_validation_spectra(tmp_path, monkeypatch):
    simulated = _toy_simulated(_toy_structures())
    experimental = _toy_experimental(simulated)
    source = np.where(np.arange(len(experimental.meta)) % 2 == 0, "HSQC-Atlas", "2DNMRGym")
    experimental = SpectrumSet(experimental.meta.assign(source=source), experimental.peaks_c, experimental.peaks_h)
    everything = matched_pairs(experimental, simulated)
    without = matched_pairs(experimental, simulated, exclude_sources=("HSQC-Atlas",))
    assert (~without["is_val"]).sum() < (~everything["is_val"]).sum()
    assert without["is_val"].sum() == everything["is_val"].sum()  # `val_scaffold` stays whole, Atlas rows included
    atlas_training_scaffolds = set(
        experimental.meta.loc[(experimental.meta["split"] == "train") & (source == "HSQC-Atlas"), "scaffold"]
    )
    assert not atlas_training_scaffolds & set(without.loc[~without["is_val"], "scaffold"])
    with pytest.raises(ValueError, match="no measured spectrum has the source"):
        matched_pairs(experimental, simulated, exclude_sources=("Atlas",))

    # A data root made of links to another root must not have that root's correction replaced.
    monkeypatch.setenv("HSQC_MODEL_DATA", str(tmp_path))
    table = atoms.assign_atoms(simulated, rounds=2)
    atoms.save_atoms(table)
    processed = paths.processed_dir()
    other = tmp_path / "other_root_correction.npy"
    other.write_bytes(b"the correction of another root")
    (processed / paths.SHIFT_CORRECTION).symlink_to(other)
    with pytest.raises(ValueError, match="symbolic link"):
        build_shift_correction(experimental, simulated, table, epochs=1, fits=1, exclude_sources=("HSQC-Atlas",))
    assert other.read_bytes() == b"the correction of another root"
    (processed / paths.SHIFT_CORRECTION).unlink()
    build_shift_correction(experimental, simulated, table, epochs=2, fits=1, exclude_sources=("HSQC-Atlas",))
    stored = json.loads((processed / paths.SHIFT_CORRECTION_META).read_text())
    assert stored["exclude_sources"] == ["HSQC-Atlas"] and stored["measured_fraction"] == 1.0
