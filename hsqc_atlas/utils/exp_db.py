"""The HSQC-Atlas row of the metadata-completeness heat map, computed for the spectra of this study.

One spectrum = one query of ``utils.top_n.build_queries`` (a route-compound counted with a structure). Each field
follows the HSQC-EXP-DB rule for HSQC-Atlas: a text field is the one distinct
value the spectrum's rows state (several values or none = empty), a flag is ``yes`` when any row states it.
"""

from __future__ import annotations

import re

import pandas as pd

from hsqc_atlas.constants import exp_db as X
from hsqc_atlas.constants import hsqc_atlas as M
from hsqc_atlas.constants import paths

OVERVIEW = paths.OUTPUT / "1_overview"
_LETTER = re.compile("[A-Za-z]")


def _one(values) -> str:
    """One distinct non-empty value -> it; none or several -> empty."""
    v = sorted({x for x in values if x != ""})
    return v[0] if len(v) == 1 else ""


def _one_number(values) -> str:
    """As ``_one``, with '600' and '600.0' one value."""
    out = set()
    for x in values:
        if x == "":
            continue
        try:
            out.add(str(float(x)))
        except ValueError:
            out.add(x)
    return next(iter(out)) if len(out) == 1 else ""


def _flag(ok: bool) -> str:
    return X.FLAG_YES if ok else "no"


def _sheet(route: str, name: str) -> pd.DataFrame:
    return pd.read_csv(paths.ATLAS_LOCAL / M.ATLAS_SNAPSHOT / M.ROUTE_DIR[route] / name, **M.READ_CSV_KW)


def _acquisition_fields() -> tuple[dict, dict]:
    """Table route: vendor and reference per acquisition id, and per paper from the rows of scope ``paper``."""
    a = _sheet("B", X.ACQUISITION_SHEET)
    a["reference_standard"] = a.reference_standard.where(
        a.reference_standard != "", a.reference_as_printed.str[: X.REFERENCE_PRINTED_CHARS]
    )
    fields = ["instrument_vendor", "reference_standard"]
    as_set = lambda s: set(s) - {""}  # noqa: E731
    by_id = {f: a.groupby("acquisition_id")[f].agg(as_set).to_dict() for f in fields}
    p = a[a.scope == X.ACQ_PAPER_SCOPE]
    by_paper = {f: p.groupby("paper_id")[f].agg(as_set).to_dict() for f in fields}
    return by_id, by_paper


def spectrum_fields(queries: pd.DataFrame) -> pd.DataFrame:
    """One row per query (``query_id``, ``route``, ``compound_key``, ``fig_id``): the HSQC-EXP-DB columns of
    ``constants.exp_db.SPECTRUM_FIELDS``, from the in-scope rows of that spectrum."""
    sp = pd.read_parquet(OVERVIEW / "scope_pairs.parquet", columns=["record", "in_scope"])
    in_scope = set(sp.loc[sp.in_scope, "record"])
    by_id, by_paper = _acquisition_fields()
    rows = []
    for route in ("B", "C"):  # Table, Text: every in-scope HSQC-level pair of the compound
        p = _sheet(route, M.PAIR_SHEET[route])
        keys = set(queries.loc[queries.route == route, "compound_key"])
        p = p[p.pair_id.isin(in_scope) & p.compound_id.isin(keys)]
        j_first = pd.to_numeric(p.J_Hz.str.split(";").str[0].str.strip(), errors="coerce")
        for cid, g in p.groupby("compound_id"):
            r = dict(
                query_id=f"{route}|{cid}",
                solvent=_one(g.solvent),
                h_freq_mhz=_one_number(g.field_1H_MHz),
                c_freq_mhz=_one_number(g.field_13C_MHz),
                temperature_k=_one_number(g.temperature_K),
                has_carbon_multiplicity=_flag(g.carbon_type.isin(X.CARBON_TYPES).any()),
                has_h_multiplicity=_flag((g.dH_multiplicity != "").any()),
                has_j_coupling=_flag(j_first[g.index].notna().any()),
                has_atom_assignment=_flag((g.position_label != "").any()),
            )
            for f in ("instrument_vendor", "reference_standard"):
                if route == "B":  # the table's own acquisition rows, else the paper's
                    v = set().union(*(by_id[f].get(i, set()) for i in set(g.acquisition_id) - {""}))
                    r[f] = _one(v or by_paper[f].get(g.paper_id.iat[0], set()))
                else:  # Text: no acquisition table
                    r[f] = ""
            rows.append(r)
    # Image: the query's figure; solvent from the image, else the caption, else the paper's one solvent
    pk = _sheet("A", M.PAIR_SHEET["A"])
    pk = pk[(pk.fig_id + "|" + pk.peak_index).isin(in_scope)]
    pk["compound_key"] = pk.paper_id + "|" + pk.compound_label.str.strip()
    groups = pk.groupby(["compound_key", "fig_id"])
    for q in queries[queries.route == "A"].itertuples():
        g = groups.get_group((q.compound_key, q.fig_id))
        img, cap, pap = (
            [v.strip() for v in sorted(set(g[c]) - {""}) if _LETTER.search(v)]
            for c in ("solvent_in_image", "solvent_in_caption", "solvents_paper")
        )
        solvent = _one(img) if img else _one(cap) if cap else (pap[0] if len(pap) == 1 and ";" not in pap[0] else "")
        rows.append(
            dict(
                query_id=q.query_id,
                solvent=solvent,
                h_freq_mhz=_one_number(g.field_1H_MHz_paper),
                c_freq_mhz="",
                temperature_k=_one_number(g.temperature_K_paper),
                has_carbon_multiplicity="no",
                has_h_multiplicity="no",
                has_j_coupling="no",
                has_atom_assignment="no",
                instrument_vendor="",
                reference_standard="",
            )
        )
    out = pd.DataFrame(rows).assign(has_peak_list=X.FLAG_YES)
    missing = set(queries.query_id) - set(out.query_id)
    assert not missing, f"{len(missing)} spectra without rows, e.g. {sorted(missing)[:3]}"
    return out.set_index("query_id").loc[queries.query_id, list(X.SPECTRUM_FIELDS)].reset_index()
