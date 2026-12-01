"""The data of the paper model as tables of their own.

A data root built here holds nothing the paper may not use: the measured spectra of the paper rule
(``licence.paper_open``: HSQC-Atlas under an open licence, every spectrum of the other sources) and the simulated
spectra of the COCONUT plant molecules and of those measured compounds. Every later step (library, splits,
shift correction, training, scoring) runs on that root as it runs on any other, so no step needs a
licence switch and the root can be released as a whole.

In such a root ``is_open`` is true for every row: the paper rule is what "may be used" means there. The licence
class and ``is_open_recorded`` are kept unchanged.
"""

import logging
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

LOGGER = logging.getLogger(__name__)

PAPER_COLUMN = "paper_open"


class NotAPaperTableError(ValueError):
    """The measured table has no paper rule per row, so nothing can be selected from it."""


def paper_measured_rows(experimental: pd.DataFrame) -> np.ndarray:
    """Rows of a measured table the paper may use."""
    if PAPER_COLUMN not in experimental.columns:
        raise NotAPaperTableError(
            f"the measured table has no column {PAPER_COLUMN!r}; ingest the table with the paper licence per row first"
        )
    allowed = experimental[PAPER_COLUMN]
    if allowed.isna().any():
        raise NotAPaperTableError(f"{int(allowed.isna().sum())} rows have no value in {PAPER_COLUMN!r}")
    return allowed.to_numpy(dtype=bool)


def paper_simulated_rows(simulated_ik14: pd.Series, measured_ik14: set[str], plants: frozenset[str]) -> np.ndarray:
    """Rows of a simulated table the paper uses: the plant molecules and the measured compounds of the paper."""
    return simulated_ik14.isin(plants | measured_ik14).to_numpy()


def filter_parquet(source: Path, target: Path, keep: np.ndarray, constants: dict[str, bool] | None = None) -> int:
    """Copy the rows ``keep`` of a parquet table, with its column types as they are.

    Args:
        constants: boolean columns that get one value in every kept row.

    Returns:
        The number of rows written.
    """
    table = pq.read_table(source)
    if len(keep) != table.num_rows:
        raise ValueError(f"{source} has {table.num_rows} rows and the selection {len(keep)}")
    table = table.filter(pa.array(keep))
    for name, value in (constants or {}).items():
        column = pa.array(np.full(table.num_rows, value, dtype=bool))
        table = table.set_column(table.schema.get_field_index(name), name, column)
    target.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, target, compression="zstd")
    LOGGER.info("wrote %s rows to %s", table.num_rows, target)
    return table.num_rows
