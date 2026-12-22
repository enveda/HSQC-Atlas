"""The supplementary read-outs of the model section: intervals over scaffolds and accuracy by query source."""

import numpy as np
import pandas as pd
import pytest

from hsqc_atlas.model import paper_readouts


def frame() -> pd.DataFrame:
    hits = {
        "model_1": [True, True, True, False, True, False, True, True],
        "model_no_atlas_1": [False, True, False, False, True, True, True, True],
    }
    table = pd.DataFrame(
        {
            "source": ["HSQC-Atlas"] * 4 + ["BMRB"] * 4,
            "cluster": ["a", "a", "b", "c", "d", "d", "e", "f"],
            **hits,
            "model_seed1_1": hits["model_1"],
            "model_seed2_1": hits["model_no_atlas_1"],
        }
    )
    return table


def test_the_interval_holds_the_mean_and_resamples_scaffolds_not_spectra():
    table = frame()

    mean, low, high = paper_readouts.interval_values(table, "model_1")
    assert mean == pytest.approx(75.0)
    assert low <= mean <= high

    # One scaffold holds every spectrum: each resample is the whole table, so the interval has no width.
    one = table.assign(cluster="a")
    assert paper_readouts.interval_values(one, "model_1") == pytest.approx((75.0, 75.0, 75.0))


def test_a_difference_of_a_column_with_itself_is_zero():
    assert paper_readouts.interval_values(frame(), "model_1", "model_1") == (0.0, 0.0, 0.0)


def test_accuracy_by_query_source_counts_the_queries_only_one_model_ranks_first():
    table = paper_readouts.by_query_source({"test_scaffold": frame()}).set_index("test spectra from")

    atlas, other = table.loc["HSQC-Atlas"], table.loc["Other collections"]
    assert (atlas["n"], other["n"]) == ("4", "4")
    assert atlas["top-1 without HSQC-Atlas (%)"] == "25.0" and atlas["top-1 with HSQC-Atlas (%)"] == "75.0"
    assert atlas["only with / only without"] == "2 / 0" and other["only with / only without"] == "0 / 1"
    assert atlas["p-value"] == "0.5"
    assert atlas["difference in points (95% CI)"].startswith("50.0 (")


def test_accuracy_by_structural_relative_splits_the_queries_at_the_threshold():
    test = frame()
    # The first gain is exactly the threshold, 6/10 to 7/10, which 32-bit floats put just below it.
    without = np.array([6 / 10, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5], dtype=np.float32)
    with_atlas = np.array([7 / 10, 0.8, 0.55, 0.5, 0.7, 0.5, 0.5, 0.5], dtype=np.float32)
    similarity = pd.DataFrame({"without_atlas": without, "with_atlas": with_atlas}, index=test.index)

    table = paper_readouts.by_structural_relative(test, similarity)

    assert table["n"].tolist() == ["2", "2", "1", "1", "3", "3"]
    closer = table.iloc[0]
    assert (closer["top-1 without HSQC-Atlas (%)"], closer["top-1 with HSQC-Atlas (%)"]) == ("50.0", "100.0")
    assert closer["only with / only without"] == "1 / 0"


def test_the_closest_training_compound_ignores_held_out_and_low_grade_spectra(tmp_path):
    processed = tmp_path / "processed"
    processed.mkdir()
    uids = ["query", "atlas", "other", "held_out", "low_grade"]
    spectra = pd.DataFrame(
        {
            "spectrum_uid": uids,
            "ik14": uids,
            "source": ["BMRB", "HSQC-Atlas", "BMRB", "BMRB", "BMRB"],
            "fp_bits": [[1, 2, 3, 4], [1, 2, 3, 5], [1, 6], [1, 2, 3, 4], [1, 2, 3, 4]],
            "train_grade": [True, True, True, True, False],
        }
    )
    spectra.to_parquet(processed / "experimental.parquet")
    splits = ["test_scaffold", "train", "train", "val_scaffold", "train"]
    pd.DataFrame({"spectrum_uid": uids, "split": splits}).to_parquet(processed / "splits.parquet")

    test = pd.DataFrame({"source": ["BMRB"]}, index=["query"])
    similarity = paper_readouts.closest_training_similarity(test, tmp_path).loc["query"]

    assert similarity["without_atlas"] == pytest.approx(1 / 5)
    assert similarity["with_atlas"] == pytest.approx(3 / 5)


def test_known_compounds_are_split_by_whether_the_offset_was_chosen_on_them(tmp_path):
    known = pd.DataFrame({"peak_1": [True, False, True], "paper_1": [True, True, False]}, index=["s1", "s2", "s3"])
    ik14 = pd.Series({"s1": "A", "s2": "B", "s3": "C", "s4": "D"})
    path = tmp_path / "compounds.csv"
    path.write_text("ik14\nC\nD\n")

    table = paper_readouts.compounds_not_chosen_on(known, ik14, paper_readouts.read_offset_compounds(path))

    assert table["n"].tolist() == ["2", "1"]
    assert table["combined model (%)"].tolist() == ["100.0", "0.0"]
    assert table["only combined / only distance"].tolist() == ["1 / 0", "0 / 1"]


def test_a_compound_list_without_the_key_column_is_refused(tmp_path):
    path = tmp_path / "compounds.csv"
    path.write_text("smiles\nCCO\n")
    with pytest.raises(ValueError, match="ik14"):
        paper_readouts.read_offset_compounds(path)
