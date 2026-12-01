"""Counts over a HSQC-Atlas snapshot that more than one notebook needs (rules in ``constants.hsqc_atlas``)."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from hsqc_atlas.constants import hsqc_atlas as M


def papers_read(snapshot: Path, extracted: dict[str, set[str]]) -> pd.DataFrame:
    """Every paper each route read: one row per (``route``, ``paper_id``), with ``by`` saying why.

    ``by`` is ``accounting`` when the route's ``PDF_accounting.csv`` holds a verdict (``M.READ_RULE``, one
    rule for the three routes) and ``pairs`` when it does not but the paper is in ``extracted`` (it has HSQC-level
    pairs, so it was read).
    """
    rows = []
    for route, (col, ok) in M.READ_RULE.items():
        acc = pd.read_csv(
            snapshot / M.ROUTE_DIR[route] / "PDF_accounting.csv", usecols=["paper_id", col], **M.READ_CSV_KW
        )
        by_verdict = set(acc.loc[acc[col].isin(ok), "paper_id"])
        rows += [(route, p, "accounting") for p in sorted(by_verdict)]
        rows += [(route, p, "pairs") for p in sorted(extracted.get(route, set()) - by_verdict)]
    return pd.DataFrame(rows, columns=["route", "paper_id", "by"])


def read_sheet(snapshot: Path, route: str, sheet: str, **kw) -> pd.DataFrame:
    """Read one CSV sheet of ``route`` in the ``snapshot`` folder as text (``hsqc_atlas.READ_CSV_KW``)."""
    return pd.read_csv(snapshot / M.ROUTE_DIR[route] / sheet, **{**M.READ_CSV_KW, **kw})
