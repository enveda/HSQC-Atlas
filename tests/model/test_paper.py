"""The data root of the paper model holds only what the paper may use."""

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from hsqc_atlas.model.data import licence, paper


def test_the_paper_rule_keeps_open_licence_rows_of_hsqc_atlas_and_every_row_of_the_other_sources():
    table = pd.DataFrame(
        {
            "source": ["HSQC-Atlas", "HSQC-Atlas", "HSQC-Atlas", "2DNMRGym", "OLDB"],
            "licence": ["A", "none", None, "none", ""],
        }
    )
    table["paper_open"] = [licence.paper_open(s, t) for s, t in zip(table["source"], table["licence"], strict=True)]
    assert paper.paper_measured_rows(table).tolist() == [True, False, False, True, True]


def test_a_table_without_the_paper_rule_is_refused():
    with pytest.raises(paper.NotAPaperTableError, match="no column"):
        paper.paper_measured_rows(pd.DataFrame({"source": ["HSQC-Atlas"]}))
    with pytest.raises(paper.NotAPaperTableError, match="no value"):
        paper.paper_measured_rows(pd.DataFrame({"paper_open": [True, None]}))


def test_the_simulated_spectra_are_those_of_the_plant_list_and_of_the_measured_compounds():
    simulated = pd.Series(["PLANT", "MEASURED", "BOTH", "NEITHER"])
    keep = paper.paper_simulated_rows(simulated, {"MEASURED", "BOTH", "NOSPECTRUM"}, frozenset({"PLANT", "BOTH"}))
    assert keep.tolist() == [True, True, True, False]


def test_filtering_keeps_the_column_types_and_sets_the_constant(tmp_path):
    schema = pa.schema(
        [("ik14", pa.string()), ("is_open", pa.bool_()), ("peaks_c", pa.list_(pa.float32())), ("n", pa.int16())]
    )
    source, target = tmp_path / "in.parquet", tmp_path / "out" / "table.parquet"
    rows = {
        "ik14": ["A", "B", "C"],
        "is_open": [True, False, False],
        "peaks_c": [[1.5], [], [2.0, 3.0]],
        "n": [1, 0, 2],
    }
    pq.write_table(pa.table(rows, schema=schema), source)

    assert paper.filter_parquet(source, target, np.array([False, True, True]), {"is_open": True}) == 2
    written = pq.read_table(target)
    assert written.schema.equals(schema)
    assert written.to_pydict() == {
        "ik14": ["B", "C"],
        "is_open": [True, True],
        "peaks_c": [[], [2.0, 3.0]],
        "n": [0, 2],
    }
    with pytest.raises(ValueError, match="rows"):
        paper.filter_parquet(source, target, np.array([True]))
