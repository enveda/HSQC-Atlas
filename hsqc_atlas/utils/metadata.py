"""Normalise metadata strings for counting (rules in ``hsqc_atlas.constants.metadata``).

The solvent matcher is that of the HSQC-Atlas extraction pipeline, with its vocabulary, so the three routes share one
solvent name list; ``SOLVENT_ALIASES_ADDED`` adds printed forms the vocabulary lacks. Every other function only
groups free text for display.
"""

from __future__ import annotations

import html
import re
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

from hsqc_atlas.constants import hsqc_atlas as M
from hsqc_atlas.constants import metadata as MD
from hsqc_atlas.constants import paths
from hsqc_atlas.constants import zenodo as Z


def _solvent_patterns():
    pats, seen = [], set()
    for canon, aliases in MD.SOLVENT_VOCAB.items():
        for n in [canon, *aliases, *MD.SOLVENT_ALIASES_ADDED.get(canon, [])]:
            if n.lower() in seen:
                continue
            seen.add(n.lower())
            esc = re.escape(n).replace(r"\ ", r"\s*").replace(r"\-", r"[-‑–]?")
            pats.append((re.compile(rf"(?<![A-Za-z0-9]){esc}(?![A-Za-z0-9])", re.I), canon, n))
    pats.sort(key=lambda t: -len(t[2]))  # longest printed form first: 'd6-DMSO' before 'DMSO'
    return pats


_SOLV = _solvent_patterns()
_SOLV_ORDER = {c: i for i, c in enumerate(MD.SOLVENT_VOCAB)}
_MIXTURES = {frozenset(m.split("+")): m for m in MD.SOLVENT_MIXTURES}


def find_solvents(text: str) -> list[str]:
    """Canonical solvents named in ``text``, in order of appearance (the extraction pipeline's matcher)."""
    taken, found = [], []
    for rx, canon, _ in _SOLV:
        for m in rx.finditer(text or ""):
            if any(not (m.end() <= a or m.start() >= b) for a, b in taken):
                continue
            taken.append((m.start(), m.end()))
            found.append((m.start(), canon))
    return [c for _, c in sorted(found)]


def canonical_solvent(text: str) -> str:
    """One solvent name, a mixture 'A+B' (the pipeline's mixture name if it has one, else vocabulary order), or ''."""
    names = list(dict.fromkeys(find_solvents(text)))
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    return _MIXTURES.get(frozenset(names), "+".join(sorted(names, key=_SOLV_ORDER.get)))


_NUM = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)")


def single_number(text: str) -> float:
    """The number in ``text`` if it carries exactly one distinct value ('600 MHz', '400.0;400'), else NaN."""
    vals = {float(v) for v in _NUM.findall(str(text or ""))}
    return vals.pop() if len(vals) == 1 else np.nan


def in_range(x: pd.Series, lo_hi: tuple[float, float]) -> pd.Series:
    return x.where((x >= lo_hi[0]) & (x <= lo_hi[1]))


def _first_match(text: str, table: list[tuple[str, str]], other: str) -> str:
    for rx, name in table:
        if re.search(rx, text):
            return name
    return other


def mode(df: pd.DataFrame, key: str, col: str) -> pd.Series:
    """Most frequent non-blank ``col`` per ``key`` (ties: the value seen first)."""
    d = df.loc[df[col].astype(str).str.strip() != "", [key, col]]
    c = d.groupby([key, col], sort=False).size().rename("n").reset_index()
    return c.sort_values("n", ascending=False, kind="stable").drop_duplicates(key).set_index(key)[col]


def by_total(counts: pd.DataFrame | pd.Series) -> pd.DataFrame | pd.Series:
    """Every row, largest row total first, ties in alphabetical order (every category shown, none summed into
    'Other')."""
    counts = counts.loc[sorted(counts.index, key=lambda i: str(i).lower())]
    tot = counts.sum(axis=1) if isinstance(counts, pd.DataFrame) else counts
    return counts.loc[tot.sort_values(ascending=False, kind="stable").index]


def canonical_journal(journal: pd.Series) -> pd.Series:
    """One spelling per journal: HTML entities unescaped, whitespace collapsed, the abbreviations of
    ``Z.JOURNAL_ALIASES`` written as the full title, and every case variant written as its most frequent spelling."""
    j = journal.fillna("").map(lambda s: " ".join(html.unescape(s).split()))
    j = j.str.lower().map(Z.JOURNAL_ALIASES).fillna(j)
    key = j.str.lower()
    spelling = {
        k: sorted(Counter(g).items(), key=lambda kv: (-kv[1], kv[0]))[0][0] for k, g in j[j != ""].groupby(key[j != ""])
    }
    return key.map(spelling).fillna("")


def paper_journals(snapshot: Path, paper_ids) -> pd.Series:
    """The journal of each paper (index ``paper_id``): the Crossref record of its DOI (``Z.CROSSREF_CACHE``, part of the
    reproduction archive; a missing file is an error), else the database's ``Licenses.csv`` field for a DOI the records
    lack, one spelling per journal (``canonical_journal``)."""
    lic = pd.concat(
        pd.read_csv(snapshot / M.ROUTE_DIR[r] / "Licenses.csv", usecols=["paper_id", "doi", "journal"], **M.READ_CSV_KW)
        for r in M.ROUTES
    ).drop_duplicates("paper_id")
    lic = lic[lic.paper_id.isin(set(paper_ids))].set_index("paper_id")
    cache = paths.DATA / Z.RELEASE_DIR / Z.CROSSREF_CACHE
    if not cache.exists():
        raise FileNotFoundError(f"{cache}: the Crossref journal records are needed to name the journals")
    cr = pd.read_csv(cache, sep="\t", **M.READ_CSV_KW).drop_duplicates("doi").set_index("doi").journal
    cr = lic.doi.map(cr).fillna("")
    lic["journal"] = cr.where(cr != "", lic.journal)
    return canonical_journal(lic.journal)
