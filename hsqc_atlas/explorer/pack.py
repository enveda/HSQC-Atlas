"""Pack records into the explorer's data block and write the single HTML file.

The page needs no network and no server: the data is columnar JSON, gzipped, base64 inside a ``<script>`` tag, and the
page unpacks it with the browser's own ``DecompressionStream`` (a ``fetch`` of a second file would be blocked on
``file://``). A structure is stored as the 2D coordinates RDKit computed (integers, a few hundred bytes), and the page
draws it as SVG; the pre-rendered SVG of a structure is about 24 KB.
"""

from __future__ import annotations

import base64
import gzip
import json
from datetime import datetime, timezone
from math import hypot
from pathlib import Path

import pandas as pd
from rdkit import Chem, RDLogger
from rdkit.Chem import Descriptors, rdDepictor, rdMolDescriptors

from hsqc_atlas.constants import explorer as X
from hsqc_atlas.explorer.records import RecordSet

WEB = Path(__file__).parent / "web"
FORMAT_VERSION = 1
RDLogger.DisableLog("rdApp.*")
_TYPE = {"single": 1, "double_left": 2, "double_right": 3, "double_centre": 4, "triple": 5, "wedge": 6, "dash": 7}


def _atom_label(a) -> str:
    """'' for a plain carbon, else the element with its hydrogens and charge ('OH', 'NH2', 'N+')."""
    sym, charge, h = a.GetSymbol(), a.GetFormalCharge(), a.GetTotalNumHs()
    if sym == "C" and charge == 0 and a.GetIsotope() == 0:
        return ""
    label = sym + ("H" if h == 1 else f"H{h}" if h > 1 else "")
    return label + ({1: "+", -1: "-"}.get(charge, f"{abs(charge)}{'+' if charge > 0 else '-'}") if charge else "")


def drawing(mol) -> list | None:
    """``[width, height, [x0, y0, x1, y1, ...], 'label|label|...', [i, j, type, ...]]`` in integer units where a bond
    is :data:`constants.explorer.BOND_UNITS` long, y pointing down (SVG), or None when the molecule is too large."""
    if mol.GetNumHeavyAtoms() > X.MAX_HEAVY_ATOMS or mol.GetNumAtoms() == 0:
        return None
    m = Chem.Mol(mol)
    rdDepictor.SetPreferCoordGen(True)
    rdDepictor.Compute2DCoords(m)
    Chem.WedgeMolBonds(m, m.GetConformer())
    labels = [_atom_label(a) for a in m.GetAtoms()]
    wedge = {b.GetIdx(): b.GetBondDir() for b in m.GetBonds()}
    Chem.Kekulize(m, clearAromaticFlags=True)
    conf = m.GetConformer()
    pts = [(conf.GetAtomPosition(i).x, -conf.GetAtomPosition(i).y) for i in range(m.GetNumAtoms())]
    lens = [
        hypot(
            pts[b.GetBeginAtomIdx()][0] - pts[b.GetEndAtomIdx()][0],
            pts[b.GetBeginAtomIdx()][1] - pts[b.GetEndAtomIdx()][1],
        )
        for b in m.GetBonds()
    ]
    scale = X.BOND_UNITS / (sum(lens) / len(lens)) if lens and sum(lens) > 0 else X.BOND_UNITS / 1.5
    ring_bonds = sorted(m.GetRingInfo().BondRings(), key=len)
    bonds = []
    for b in m.GetBonds():
        i, j = b.GetBeginAtomIdx(), b.GetEndAtomIdx()
        order = b.GetBondType()
        if wedge[b.GetIdx()] == Chem.BondDir.BEGINWEDGE:
            t = _TYPE["wedge"]
        elif wedge[b.GetIdx()] == Chem.BondDir.BEGINDASH:
            t = _TYPE["dash"]
        elif order == Chem.BondType.TRIPLE:
            t = _TYPE["triple"]
        elif order == Chem.BondType.DOUBLE:
            t = _TYPE["double_centre"]
            (xi, yi), (xj, yj) = pts[i], pts[j]
            nx, ny = -(yj - yi), xj - xi
            ref = None
            ring = next((r for r in ring_bonds if b.GetIdx() in r), None)
            if ring is not None:
                atoms = {m.GetBondWithIdx(k).GetBeginAtomIdx() for k in ring} | {
                    m.GetBondWithIdx(k).GetEndAtomIdx() for k in ring
                }
                ref = (sum(pts[k][0] for k in atoms) / len(atoms), sum(pts[k][1] for k in atoms) / len(atoms))
            else:  # a chain double bond leans to the side of a substituent, none: centred (C=O)
                for a, other in ((i, j), (j, i)):
                    nb = [n.GetIdx() for n in m.GetAtomWithIdx(a).GetNeighbors() if n.GetIdx() != other]
                    if nb and m.GetAtomWithIdx(other).GetDegree() > 1:
                        ref = pts[nb[0]]
                        break
            if ref is not None:
                side = nx * (ref[0] - (xi + xj) / 2) + ny * (ref[1] - (yi + yj) / 2)
                t = _TYPE["double_left"] if side >= 0 else _TYPE["double_right"]
        else:
            t = _TYPE["single"]
        bonds += [i, j, t]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    x0, y0 = min(xs), min(ys)
    flat = []
    for x, y in pts:
        flat += [round((x - x0) * scale), round((y - y0) * scale)]
    return [round((max(xs) - x0) * scale), round((max(ys) - y0) * scale), flat, "|".join(labels), bonds]


def molecule_table(smiles: pd.Series) -> tuple[pd.DataFrame, dict[str, int], dict[str, str]]:
    """One row per distinct SMILES: canonical SMILES, formula, weights and the drawing; the row of each input SMILES
    and, for a SMILES RDKit cannot read, the reason."""
    rows, index, bad = [], {}, {}
    for smi in sorted({s for s in smiles if s}):
        mol = Chem.MolFromSmiles(smi)
        if mol is None:
            bad[smi] = X.UNREADABLE
            continue
        index[smi] = len(rows)
        rows.append(
            dict(
                smiles=Chem.MolToSmiles(mol),
                formula=rdMolDescriptors.CalcMolFormula(mol),
                mw=round(Descriptors.MolWt(mol), 3),
                exact=round(Descriptors.ExactMolWt(mol), 4),
                dep=drawing(mol),
            )
        )
    return pd.DataFrame(rows, columns=["smiles", "formula", "mw", "exact", "dep"]), index, bad


def _cat(values) -> dict:
    """Dictionary-encode a column: {'v': distinct values, 'i': index per row}."""
    values = [("" if v is None else str(v)) for v in values]
    uniq = sorted(set(values))
    pos = {v: i for i, v in enumerate(uniq)}
    return {"v": uniq, "i": [pos[v] for v in values]}


def _num(values) -> list:
    out = pd.to_numeric(pd.Series(list(values)), errors="coerce")
    return [None if pd.isna(v) else (int(v) if float(v).is_integer() else float(v)) for v in out]


def pack(rs: RecordSet, sampled: bool) -> dict:
    """The data block of the page (see ``web/app.js``, ``decode``)."""
    rec, pap = rs.records, rs.papers
    mols, index, bad = molecule_table(rec.smiles)
    mol_of = [index.get(s, -1) for s in rec.smiles]
    status = [bad.get(s, st) for s, st in zip(rec.smiles, rec.structure_status, strict=False)]
    paper_ids = list(pap.index)
    paper_pos = {p: i for i, p in enumerate(paper_ids)}
    for p in sorted(
        set(rec.paper) - set(paper_pos) - {""}
    ):  # a paper of a record that papers.csv lacks still gets a row
        paper_pos[p] = len(paper_ids)
        paper_ids.append(p)
    pap = pap.reindex(paper_ids).fillna("")
    pap["doi"] = [d if d else p.replace("_", "/", 1) for d, p in zip(pap.doi, paper_ids, strict=False)]
    return {
        "format": FORMAT_VERSION,
        "meta": {
            "built_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "release": rs.release,
            "sample": sampled,
            "n_records": len(rec),
            "n_peaks": int(rec.n_pairs.sum()),
            "n_papers": len(paper_ids),
            "n_structures": len({s for s in rec.smiles if s in index}),
            "n_with_structure": int((pd.Series(mol_of) >= 0).sum()),
            "routes": {r: int(n) for r, n in rec.route.value_counts().sort_index().items()},
            "report": rs.report.as_dict(),
        },
        "papers": {
            "id": paper_ids,
            "doi": list(pap.doi),
            "title": list(pap.title),
            "journal": _cat(pap.journal),
            "year": _cat(pap.year),
            "publisher": _cat(pap.publisher),
        },
        "mols": {
            "smiles": list(mols.smiles),
            "formula": list(mols.formula),
            "mw": list(mols.mw),
            "exact": list(mols.exact),
            "dep": list(mols.dep),
        },
        "rec": {
            "route": _cat(rec.route),
            "key": list(rec.key),
            "name": list(rec.name),
            "mol": mol_of,
            "ik": list(rec.inchikey),
            "cid": list(rec.cid),
            "formula_printed": list(rec.formula_printed),
            "paper": [paper_pos.get(p, -1) for p in rec.paper],
            "organism": list(rec.organism),
            "oclass": _cat(rec.organism_class),
            "order": _cat(rec.organism_order),
            "family": _cat(rec.family),
            "genus": _cat(rec.genus),
            "species": list(rec.species),
            "plant_part": list(rec.plant_part),
            "pathway": _cat(rec.pathway),
            "superclass": _cat(rec.superclass),
            "npclass": _cat(rec.npclass),
            "solvent": _cat(rec.solvent),
            "field_1H": _num(rec.field_1H),
            "field_13C": _num(rec.field_13C),
            "reference": list(rec.reference),
            "vendor": _cat(rec.vendor),
            "confidence": _cat(rec.confidence),
            "evidence": _cat(rec.evidence),
            "hsqc_evidence": _cat(rec.hsqc_evidence),
            "sconf": _cat(rec.structure_confidence),
            "hsqc_type": _cat(rec.hsqc_type),
            "sstatus": _cat(status),
            "n_pairs": list(rec.n_pairs),
            "pairs": [[list(p) for p in ps] for ps in rec.pairs],
        },
    }


def encode(data: dict) -> str:
    """The data block as base64 of gzipped compact JSON."""
    raw = json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return base64.b64encode(gzip.compress(raw, 9, mtime=0)).decode("ascii")


def write_html(data: dict, out: Path) -> Path:
    """Fill ``web/page.tmpl`` with the stylesheet, the script and the data block and write ``out``."""
    page = (WEB / "page.tmpl").read_text(encoding="utf-8")
    css = (WEB / "app.css").read_text(encoding="utf-8")
    js = (WEB / "app.js").read_text(encoding="utf-8")
    assert "</script" not in js and "__DATA__" not in js
    html = page.replace("/*__CSS__*/", css).replace("/*__JS__*/", js).replace("__DATA__", encode(data))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    return out
