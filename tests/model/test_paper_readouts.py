"""The supplementary read-outs of the model section: intervals over scaffolds and accuracy by query source."""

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
