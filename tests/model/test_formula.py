"""The molecular formula: how it is written, and what it does to a ranked list at prediction time."""

import numpy as np
import pandas as pd
import pytest
import torch

from hsqc_atlas.model import chem
from hsqc_atlas.model.data.arrays import Ragged
from hsqc_atlas.model.data.store import Library, MissingTableError, load_library, save_library, save_library_formulas
from hsqc_atlas.model.data.tokenizer import SmilesTokenizer
from hsqc_atlas.model.inference import FORMULA_SUFFIX, Predictor, QueryCandidates
from hsqc_atlas.model.model.network import HSQCModel, ModelConfig

ASPIRIN = "CC(=O)Oc1ccccc1C(=O)O"
ISOMER = "COC(=O)c1ccccc1C(=O)O"  # same formula as aspirin
OTHERS = ["CC(C)CC1NC(=O)C(Cc2ccccc2)NC1=O", "O=C(O)c1cc(Cl)ccc1Br", "C[N+](C)(C)CC(=O)[O-]"]
LIBRARY_SMILES = [ASPIRIN, ISOMER, *OTHERS]


def test_formula_is_hill_notation_without_stereo_isotopes_or_charge():
    assert chem.formula_of_smiles(ASPIRIN) == "C9H8O4"
    assert chem.formula_of_smiles(ISOMER) == "C9H8O4"
    assert chem.formula_of_smiles("O=C(O)c1cc(Cl)ccc1Br") == "C7H4BrClO2"
    assert chem.formula_of_smiles("C[N+](C)(C)CC(=O)[O-]") == "C5H11NO2"
    assert chem.formula_of_smiles("O") == "H2O"
    assert chem.formula_of_smiles("C[C@H](N)C(=O)O") == chem.formula_of_smiles("CC(N)C(=O)O")
    assert chem.formula_of_smiles("[13CH3]O") == chem.formula_of_smiles("CO")
    assert chem.formula_of_smiles("not a smiles") is None
    assert chem.describe(ASPIRIN).formula == "C9H8O4"


def test_a_typed_formula_is_rewritten_like_a_computed_one():
    assert chem.parse_formula("C9H8O4") == "C9H8O4"
    assert chem.parse_formula(" O4 H8 C9 ") == "C9H8O4"
    assert chem.parse_formula("ClBrC7H4O2") == chem.formula_of_smiles("O=C(O)c1cc(Cl)ccc1Br")
    assert chem.parse_formula("H2O") == "H2O"


@pytest.mark.parametrize("text", ["", "c9h8o4", "C9H8O4+", "C9H8Xx4", "C9H0O4", "[M+H]+", "343.25"])
def test_a_text_that_is_not_a_neutral_formula_is_refused(text):
    with pytest.raises(ValueError):
        chem.parse_formula(text)


def _candidates() -> QueryCandidates:
    """Five candidates: 0 and 1 generated, 1 to 3 retrieved, 4 found only by the formula search."""
    return QueryCandidates(
        ik14=list("ABCDE"),
        smiles=list("abcde"),
        logp_per_token=np.array([-0.1, -0.2, -0.3, -0.4, -0.5]),
        ll_fp=np.zeros(5),
        generated=np.array([True, True, False, False, False]),
        in_library=np.array([False, True, True, True, True]),
        fp_bits=[np.array([1], dtype=np.uint16)] * 5,
        retrieval_rank={
            "full": np.array([-1, 2, 0, 1, -1]),
            "full" + FORMULA_SUFFIX: np.array([-1, 1, -1, -1, 0]),
        },
        n_beam=2,
        n_beam_valid=2,
        formula=["X", "F", "X", "X", "F"],
        formula_match=np.array([False, True, False, False, True]),
    )


def test_ignoring_the_formula_leaves_every_read_out_as_it_was():
    candidates = _candidates()
    assert candidates.decoder_order().tolist() == [0, 1]
    assert candidates.retrieval_order("full").tolist() == [2, 3, 1]
    assert candidates.combined_order("full", 10.0).tolist() == [0, 1, 2, 3]


def test_filter_keeps_only_candidates_of_the_formula():
    candidates = _candidates()
    assert candidates.decoder_order("filter").tolist() == [1]
    assert candidates.retrieval_order("full", "filter").tolist() == [4, 1]
    assert candidates.combined_order("full", 10.0, "filter").tolist() == [1, 4]


def test_prefer_lists_candidates_of_the_formula_first_and_drops_none():
    candidates = _candidates()
    assert candidates.decoder_order("prefer").tolist() == [1, 0]
    assert candidates.retrieval_order("full", "prefer").tolist() == [4, 1, 2, 3]
    assert candidates.combined_order("full", 10.0, "prefer").tolist() == [1, 4, 0, 2, 3]


def test_a_formula_mode_without_a_formula_is_an_error():
    candidates = _candidates()
    candidates.formula_match = None
    with pytest.raises(ValueError, match="needs a molecular formula"):
        candidates.combined_order("full", 10.0, "filter")
    with pytest.raises(ValueError, match="formula_mode must be one of"):
        candidates.decoder_order("strict")


def _library(with_formula: bool = True) -> Library:
    table = pd.DataFrame(
        {"smiles": LIBRARY_SMILES, "ik14": [chem.ik14_of_smiles(s) for s in LIBRARY_SMILES], "source": "test"}
    )
    if with_formula:
        table["formula"] = [chem.formula_of_smiles(s) for s in LIBRARY_SMILES]
    bits = [np.array([1 + i, 50 + i, 900 + i], dtype=np.uint16) for i in range(len(LIBRARY_SMILES))]
    return Library(table=table, fingerprints=Ragged(np.concatenate(bits), np.arange(0, 3 * len(bits) + 1, 3)))


def _predictor(library: Library) -> Predictor:
    tokenizer = SmilesTokenizer.build(LIBRARY_SMILES, min_count=1)
    torch.manual_seed(0)
    config = ModelConfig(
        vocab_size=len(tokenizer.vocabulary),
        d_model=64,
        n_heads=4,
        d_ff=128,
        n_encoder_layers=2,
        n_decoder_layers=2,
        dropout=0.0,
        fp_hidden=64,
    )
    model = HSQCModel(config).eval()
    return Predictor(model, tokenizer, library, torch.device("cpu"), beam_size=3, n_retrieve=2, use_solvent=False)


def _spectra(n: int) -> list[np.ndarray]:
    rng = np.random.default_rng(0)
    return [np.stack([rng.uniform(0, 200, 6), rng.uniform(0, 10, 6)], axis=1).astype(np.float32) for _ in range(n)]


def test_the_library_is_also_searched_among_the_structures_of_the_formula():
    library = _library()
    predictor = _predictor(library)
    spectra, solvent = _spectra(2), np.zeros(2, dtype=np.int64)
    masks = {"full": None, "without_aspirin": (library.table["smiles"] == ASPIRIN).to_numpy()}
    plain = predictor.candidates(spectra, solvent, masks)
    with_formula = predictor.candidates(spectra, solvent, masks, formulas=[frozenset(["C9H8O4"]), None])

    first, second = with_formula
    isomers = {chem.ik14_of_smiles(ASPIRIN), chem.ik14_of_smiles(ISOMER)}
    found = {first.ik14[i] for i in first.retrieval_order("full", "filter")}
    assert found == isomers  # both library structures of the formula, whatever the fingerprint head ranks first
    masked = {first.ik14[i] for i in first.retrieval_order("without_aspirin", "filter")}
    assert masked == {chem.ik14_of_smiles(ISOMER)}
    assert all(first.formula[i] == "C9H8O4" for i in first.combined_order("full", predictor.alpha, "filter"))
    assert second.formula_match is None and "full" + FORMULA_SUFFIX not in second.retrieval_rank

    # A formula adds candidates; it never changes what the read-outs without a formula return.
    for before, after in zip(plain, with_formula, strict=True):
        for order_before, order_after in [
            (before.decoder_order(), after.decoder_order()),
            (before.retrieval_order("full"), after.retrieval_order("full")),
            (before.combined_order("full", 10.0), after.combined_order("full", 10.0)),
        ]:
            assert [before.ik14[i] for i in order_before] == [after.ik14[i] for i in order_after]


def test_predict_parses_the_formula_and_marks_the_matches():
    predictor = _predictor(_library())
    peaks = _spectra(1)[0]
    filtered = predictor.predict(peaks, formula="O4 C9 H8", formula_mode="filter")
    assert filtered and all(p.formula == "C9H8O4" and p.formula_match for p in filtered)
    preferred = predictor.predict(peaks, formula=["C9H8O4", "C5H11NO2"], k=5)
    matches = [p.formula_match for p in preferred]
    assert matches == sorted(matches, reverse=True) and any(matches)
    assert all(p.formula_match is None for p in predictor.predict(peaks))
    with pytest.raises(ValueError, match="not a molecular formula"):
        predictor.predict(peaks, formula="[M+H]+")


def test_a_library_without_formulas_says_how_to_build_them():
    predictor = _predictor(_library(with_formula=False))
    with pytest.raises(MissingTableError, match="build-formulas"):
        predictor.predict(_spectra(1)[0], formula="C9H8O4")


def test_library_formulas_are_stored_next_to_the_library_and_checked_on_load(tmp_path):
    library = _library(with_formula=False)
    save_library(library.table, library.fingerprints, tmp_path)
    assert "formula" not in load_library(tmp_path).table
    formulas = [chem.formula_of_smiles(s) for s in LIBRARY_SMILES]
    save_library_formulas(library.table["ik14"].to_numpy(), formulas, tmp_path)
    loaded = load_library(tmp_path)
    assert loaded.table["formula"].tolist() == formulas
    assert loaded.rows_with_formula(["C9H8O4", "C1000"]).tolist() == [0, 1]
    save_library_formulas(library.table["ik14"].to_numpy()[::-1], formulas, tmp_path)
    with pytest.raises(MissingTableError, match="does not match the library"):
        load_library(tmp_path)
