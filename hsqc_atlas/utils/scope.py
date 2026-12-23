"""Scope flags of HSQC-Atlas records: plant source with a GBIF taxon ID, journal article with an open licence.

The rules and their sources are in ``hsqc_atlas.constants.scope``. Nothing here drops a row: each function
returns a flag table, and the notebooks filter on it.
"""

from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

from hsqc_atlas.constants import annotation as AN
from hsqc_atlas.constants import hsqc_atlas as M
from hsqc_atlas.constants import scope as S
from hsqc_atlas.utils.annotation import clean_family, gbif_names, species_name

_NON_PEAK = re.compile(S.NON_PEAK_LABEL)

ORG_COLUMNS = [
    "paper_id",
    "org_key",
    "source",
    "organism_as_printed",
    "query_name",
    "query_family",
    "how",
    "match_type",
    "usage_key",
    "kingdom",
    "class",
    "order",
    "family",
    "genus",
    "species",
    "matched",
    "plant",
]


def _read(snapshot: Path, route: str, sheet: str, **kw) -> pd.DataFrame:
    return pd.read_csv(snapshot / M.ROUTE_DIR[route] / sheet, **{**M.READ_CSV_KW, **kw})


def _gate_parts(text: str) -> list[tuple[str, str]]:
    """(printed name, GBIF query name) per species of one plant-gate string; 'O. laciniata' takes the genus of the
    earlier species in the same string that starts with O."""
    out, seen = [], []
    for part in (p.strip() for p in str(text or "").split(S.GATE_ORGANISM_SEP)):
        if not part:
            continue
        m = re.match(S.ABBREVIATED_GENUS, part)
        if m:
            g = next((g for g in reversed(seen) if g.startswith(m.group(1))), "")
            name = species_name(f"{g} {part[m.end() :]}") if g else ""
        else:
            name = species_name(part)
        out.append((part, name))
        if name:
            seen.append(name.split()[0])
    return out


def organisms(snapshot: Path, gbif_cache: Path, ask: bool = True) -> pd.DataFrame:
    """Every organism named for a paper, one row each, with its GBIF backbone classification and the plant flag.

    ``source`` is ``table`` (Table route ``Organisms.csv``; ``org_key`` = its ``organism_id``) or ``image_gate``
    (Image route ``Papers_gate.csv`` ``organism_final``, one row per species; ``org_key`` = paper_id|gate<i>). Each is
    matched on its species name, with the printed family where the Table route has one
    (``utils.annotation.gbif_names``).
    """
    t = _read(
        snapshot,
        "B",
        "Organisms.csv",
        usecols=["organism_id", "paper_id", "organism_as_printed", "genus", "species", "family"],
    )
    t = t.drop_duplicates("organism_id")
    t = t.assign(
        source="table",
        org_key=t.organism_id,
        query_family=t.family.map(clean_family),
        query_name=[species_name(p, g, e) for p, g, e in zip(t.organism_as_printed, t.genus, t.species, strict=False)],
    )
    g = _read(snapshot, "A", "Papers_gate.csv", usecols=["pmcid", "organism_final"])  # pmcid holds the paper_id
    rows = [
        (pid, f"{pid}|gate{i}", name, q)
        for pid, s in zip(g.pmcid, g.organism_final, strict=False)
        for i, (name, q) in enumerate(_gate_parts(s), 1)
    ]
    a = pd.DataFrame(rows, columns=["paper_id", "org_key", "organism_as_printed", "query_name"]).assign(
        source="image_gate", query_family=""
    )
    o = pd.concat(
        [t[["paper_id", "org_key", "source", "organism_as_printed", "query_name", "query_family"]], a],
        ignore_index=True,
    )
    o["query_name"] = o.query_name.map(lambda n: S.ORGANISM_QUERY_OVERRIDES.get(n, n))
    gb = gbif_names(list(zip(o.query_name, o.query_family, strict=False)), gbif_cache, ask=ask)
    o = o.merge(
        gb[
            [
                "query_name",
                "query_family",
                "how",
                "match_type",
                "usage_key",
                "kingdom",
                "class",
                "order",
                "family",
                "genus",
                "species",
            ]
        ],
        on=["query_name", "query_family"],
        how="left",
    ).fillna("")
    o["matched"] = o.how.isin(AN.GBIF_MATCHED_HOW) & (o.usage_key != "")
    o["plant"] = o.matched & (o.kingdom == S.PLANT_KINGDOM)
    return o[ORG_COLUMNS]


def article_types(snapshot: Path, register: pd.DataFrame, paper_ids) -> pd.DataFrame:
    """Crossref type of each paper: the register's ``crossref_type``, else the route Papers sheet ``work_type``."""
    out = pd.DataFrame({"paper_id": sorted(set(paper_ids))})
    reg = register.drop_duplicates("paper_id").set_index("paper_id")
    in_reg = out.paper_id.isin(reg.index)
    out["article_type"] = out.paper_id.map(reg.crossref_type).where(in_reg, "")
    out["type_source"] = pd.Series("register", index=out.index).where(in_reg, "")
    for route in S.ARTICLE_TYPE_FALLBACK_SHEETS:
        p = (
            _read(snapshot, route, "Papers.csv", usecols=["paper_id", "work_type"])
            .drop_duplicates("paper_id")
            .set_index("paper_id")
        )
        fill = ~in_reg & (out.type_source == "") & out.paper_id.isin(p.index)
        out.loc[fill, "article_type"] = out.loc[fill, "paper_id"].map(p.work_type)
        out.loc[fill, "type_source"] = f"{M.ROUTE_LABEL[route]} Papers.csv"
    out["journal_article"] = out.article_type.isin(S.ARTICLE_TYPE_KEEP)
    return out


def paper_licences(papers: pd.DataFrame, snapshot: Path) -> pd.DataFrame:
    """``papers`` (column paper_id) with ``open_licence``: the paper's licence in ``Licenses.csv`` of ``snapshot``
    is one that ``constants.scope`` keeps."""
    lic = pd.concat([_read(snapshot, r, S.LICENCE_SHEET) for r in M.ROUTES], ignore_index=True)
    assert (lic.groupby("paper_id")[S.LICENCE_COLUMN].nunique() == 1).all(), (
        "a paper with two licences across the route Licenses sheets"
    )
    licence = lic.drop_duplicates("paper_id").set_index("paper_id")[S.LICENCE_COLUMN]
    out = papers.copy()
    out["open_licence"] = out.paper_id.map(licence).isin(S.LICENCE_KEPT)
    return out


def links(records: pd.DataFrame, orgs: pd.DataFrame) -> pd.DataFrame:
    """The organisms of each distinct (paper_id, organism_id) of ``records``: its own organism when it names one
    that ``orgs`` holds, else every organism of its paper. Columns paper_id, organism_id, org_source, org_key."""
    keys = records[["paper_id", "organism_id"]].drop_duplicates()
    own = keys[keys.organism_id.isin(set(orgs.org_key))].assign(org_source="own", org_key=lambda d: d.organism_id)
    rest = keys.drop(own.index)
    paper = rest.merge(orgs[["paper_id", "org_key"]], on="paper_id", how="left").assign(org_source="paper")
    none = paper.org_key.isna()
    paper.loc[none, "org_source"], paper.loc[none, "org_key"] = "none", ""
    return pd.concat([own, paper], ignore_index=True)[["paper_id", "organism_id", "org_source", "org_key"]]


def record_scope(records: pd.DataFrame, orgs: pd.DataFrame, types: pd.DataFrame) -> pd.DataFrame:
    """One row per record of ``records`` (columns paper_id and organism_id; organism_id may be blank), same
    index: org_source, n_organisms, journal_article, open_licence, reason (``constants.scope``) and in_scope.
    ``types`` holds paper_id, journal_article and open_licence (``article_types`` then ``paper_licences``)."""
    rec = records[["paper_id", "organism_id"]].copy()
    lk = links(rec, orgs).merge(orgs[["org_key", "matched", "plant"]], on="org_key", how="left")
    lk["has"] = lk.org_key != ""
    matched = lk.matched.fillna(False).astype(bool)
    lk["other"] = lk.has & matched & ~lk.plant.fillna(False).astype(bool)
    lk["unmatched"] = lk.has & ~matched
    agg = (
        lk.groupby(["paper_id", "organism_id"])
        .agg(
            org_source=("org_source", "first"),
            n_organisms=("has", "sum"),
            n_other=("other", "sum"),
            n_unmatched=("unmatched", "sum"),
        )
        .reset_index()
    )
    out = rec.reset_index().merge(agg, on=["paper_id", "organism_id"], how="left").set_index("index")
    out = out.merge(types[["paper_id", "journal_article", "open_licence"]], on="paper_id", how="left").set_axis(
        out.index
    )
    out["journal_article"] = out.journal_article.fillna(False).astype(bool)
    out["open_licence"] = out.open_licence.fillna(False).astype(bool)
    reason = pd.Series(
        S.IN_SCOPE, index=out.index
    )  # later lines win: the paper-level reasons come first in SCOPE_ORDER
    reason[out.n_unmatched > 0] = S.OUT_NO_GBIF
    reason[out.n_other > 0] = S.OUT_NOT_PLANT
    reason[out.n_organisms == 0] = S.OUT_NO_ORGANISM
    reason[~out.open_licence] = S.OUT_NOT_OPEN_LICENCE
    reason[~out.journal_article] = S.OUT_NOT_ARTICLE
    out["reason"] = reason
    out["in_scope"] = reason == S.IN_SCOPE
    return out[["org_source", "n_organisms", "journal_article", "open_licence", "reason", "in_scope"]]


def row_reasons(rows: pd.DataFrame, route: str) -> pd.Series:
    """One reason per HSQC-level row that cannot be a cross-peak (``constants.scope.ROW_REASONS``, then the
    database's own flag in ``constants.scope.ROW_FLAG_COLUMN``), else ''; the first reason wins. ``rows``: one route's
    HSQC-level rows with ``compound_key``, ``dC_ppm``, ``dH_ppm``, the flag column and, for the Table and Text routes,
    ``position_label``."""
    out = pd.Series("", index=rows.index)
    dc = pd.to_numeric(rows.dC_ppm, errors="coerce")
    dh = pd.to_numeric(rows.dH_ppm, errors="coerce")
    if route != "A":
        dup = rows.duplicated(["compound_key", "position_label", "dC_ppm", "dH_ppm"], keep="first")
        out[dup] = S.OUT_DUPLICATE_ROW
        non_peak = rows.position_label.map(lambda s: bool(_NON_PEAK.match(str(s))))
        out[(out == "") & non_peak] = S.OUT_NOT_A_PEAK
    impossible = (dc < S.DC_MIN) | (dc > S.DC_MAX) | (dh < S.DH_MIN) | (dh > S.DH_MAX)
    if route == "A":
        impossible |= (dc.abs() <= S.TMS_DC_MAX) & (dh.abs() <= S.TMS_DH_MAX)
    out[(out == "") & impossible.fillna(False)] = S.OUT_IMPOSSIBLE_SHIFT
    if S.ROW_FLAG_COLUMN in rows.columns:
        flag = rows[S.ROW_FLAG_COLUMN].fillna("")
        hit = (out == "") & (flag != "")
        out[hit] = flag[hit]
    return out
