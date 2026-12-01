"""Formula check and compound-label key of the HSQC-Atlas extraction pipeline, so counts here follow the same rules.

- ``norm09``, ``parse_formula``, ``mol_info``, ``uniform_formula``: the uniform formula parser of the three routes.
- ``formula_status``: a ``uniform_formula`` result as ok / mismatch / none.
- ``norm_label``: the compound-label key of the cross-route join.
- ``CROSS_ROUTE_TOL``: the cross-route shift tolerances.
"""

from __future__ import annotations

import re

from rdkit import Chem, RDLogger

RDLogger.DisableLog("rdApp.*")
EL = re.compile(r"([A-Z][a-z]?)(\d*)")

# (dC, dH) ppm: table vs text = the same printed numbers, rounding only; figure vs table or text = digitising error
CROSS_ROUTE_TOL = {"table_text": (0.15, 0.02), "figure_other": (1.00, 0.10)}


def norm09(f):
    f = re.sub(r"[\s·.]+|\[.*?\]|\(.*?\)", "", str(f))
    return re.sub(r"[^A-Za-z0-9]", "", f)


def parse_formula(f):
    s = norm09(f)
    s = re.sub(r"(\d)[+-]$", r"\1", s)
    if not s or not EL.fullmatch(s.replace(" ", "")) and "".join(m.group(0) for m in EL.finditer(s)) != s:
        return None
    d = {}
    for e, n in EL.findall(s):
        d[e] = d.get(e, 0) + (int(n) if n else 1)
    return d if d.get("C", 0) > 0 else None


def mol_info(smi):
    m = Chem.MolFromSmiles(str(smi)) if str(smi).strip() else None
    if m is None:
        return None
    d = {}
    for a in m.GetAtoms():
        d[a.GetSymbol()] = d.get(a.GetSymbol(), 0) + 1
    h = sum(a.GetTotalNumHs() for a in m.GetAtoms())
    if h:
        d["H"] = d.get("H", 0) + h
    return dict(
        el=d,
        nC=sum(1 for a in m.GetAtoms() if a.GetSymbol() == "C"),
        nCH=sum(1 for a in m.GetAtoms() if a.GetSymbol() == "C" and a.GetTotalNumHs() > 0),
        charge=Chem.GetFormalCharge(m),
    )


ADD = [
    ("+H", {"H": 1}),
    ("-H", {"H": -1}),
    ("+Na", {"Na": 1}),
    ("+K", {"K": 1}),
    ("+NH4", {"N": 1, "H": 4}),
    ("+Cl", {"Cl": 1}),
    ("+HCOO", {"C": 1, "H": 1, "O": 2}),
    ("+Na-H", {"Na": 1, "H": -1}),
    ("+2H", {"H": 2}),
]


def uniform_formula(printed, smi):
    if not str(printed).strip():
        return "no_printed_formula"
    mi = mol_info(smi)
    if mi is None:
        return "no_structure"
    p = parse_formula(printed)
    if p is None:
        return "printed_unparseable"
    s = dict(mi["el"])
    if p == s:
        return "match"
    for name, delta in ADD[:-1]:  # +2H is not an adduct; listed for completeness
        t = dict(s)
        for e, n in delta.items():
            t[e] = t.get(e, 0) + n
        t = {e: n for e, n in t.items() if n}
        if p == t:
            return "ion_formula_" + name
    keys = set(p) | set(s)
    diff = {e: p.get(e, 0) - s.get(e, 0) for e in keys if p.get(e, 0) != s.get(e, 0)}
    if set(diff) == {"H"}:
        return "mismatch_H%+d" % diff["H"] if abs(diff["H"]) <= 2 else "mismatch_H_other"
    if "C" in diff:
        return "mismatch_C_count"
    return "mismatch_heteroatom"


def formula_status(detail):
    d = str(detail)
    if d == "match" or d.startswith("ion_formula"):
        return "ok"
    if d.startswith("mismatch"):
        return "mismatch"
    return "none"


def norm_label(s):
    """Compound-label key shared by the cross-route join and every later join."""
    s = str(s or "").strip().lower()
    s = re.sub(r"^(compound|cpd\.?|comp\.?)\s+", "", s)
    s = re.sub(r"[\s  ]+", "", s)
    return s.replace("(", "").replace(")", "").replace("**", "").replace("*", "")
