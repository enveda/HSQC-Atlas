"""A structure for a compound with HSQC data but none of its own: PubChem by the stored CID, and the same compound read
by another route (rules and sources in ``hsqc_atlas.constants.structures``)."""

from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from hsqc_atlas.constants import structures as S
from hsqc_atlas.utils.formula_check import CROSS_ROUTE_TOL, formula_status, mol_info, norm_label, uniform_formula

CID_COLUMNS = ["cid", "found", "smiles", "inchikey", "formula", "title", "queried_utc"]


def pubchem_by_cid(cids, cache: str | Path, ask: bool = True) -> pd.DataFrame:
    """SMILES, InChIKey, formula and title of each PubChem CID (cached; a CID PubChem does not return is kept with
    ``found`` False)."""
    cache = Path(cache)
    have = (
        pd.read_csv(cache, sep="\t", dtype=str, keep_default_na=False)
        if cache.exists()
        else pd.DataFrame(columns=CID_COLUMNS)
    )
    todo = sorted({str(c).strip() for c in cids if str(c).strip().isdigit()} - set(have.cid))
    if todo and ask:
        rows = []
        for i in range(0, len(todo), S.PUBCHEM_BATCH):
            batch = todo[i : i + S.PUBCHEM_BATCH]
            js = None
            for attempt in range(S.PUBCHEM_RETRIES + 1):
                try:
                    r = requests.get(S.PUBCHEM_PROPERTY_URL.format(cids=",".join(batch)), timeout=S.PUBCHEM_TIMEOUT_S)
                    if r.status_code in (200, 404):
                        js = r.json() if r.status_code == 200 else {}
                        break
                except (requests.RequestException, ValueError):
                    pass
                time.sleep(2 ** (attempt + 1))
            if js is None:
                continue  # asked again next run
            got = {str(p["CID"]): p for p in js.get("PropertyTable", {}).get("Properties", [])}
            stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            for c in batch:
                p = got.get(c, {})
                rows.append(
                    dict(
                        cid=c,
                        found=str(bool(p)),
                        smiles=p.get("SMILES", ""),
                        inchikey=p.get("InChIKey", ""),
                        formula=p.get("MolecularFormula", ""),
                        title=p.get("Title", ""),
                        queried_utc=stamp,
                    )
                )
            time.sleep(S.PUBCHEM_PAUSE_S)
        have = pd.concat([have, pd.DataFrame(rows, columns=CID_COLUMNS)], ignore_index=True)
        cache.parent.mkdir(parents=True, exist_ok=True)
        have.to_csv(cache, sep="\t", index=False)
    elif todo:
        print(f"PubChem: {len(have):,} CIDs cached, {len(todo):,} not yet asked (cache read only)")
    return have.drop_duplicates("cid")


def check_structure(smiles: str, printed_formula: str, n_positions) -> str:
    """'structure' when a fetched or linked SMILES passes the rule of a structure read from the paper, else why not."""
    mi = mol_info(smiles)
    if mi is None:
        return "no SMILES RDKit reads"
    if formula_status(uniform_formula(printed_formula, smiles)) == "mismatch":
        return "failed check"
    n = pd.to_numeric(n_positions, errors="coerce")
    if pd.notna(n) and n > mi["nC"]:
        return "failed check"
    return "structure"


def share_agreeing(rec: np.ndarray, don: np.ndarray, tol: tuple[float, float]) -> tuple[int, int]:
    """(pairs of ``rec`` with a pair of ``don`` within ``tol`` (dC, dH ppm), pairs of ``rec``); non-numeric never
    agree."""
    rec, don = rec[~np.isnan(rec).any(axis=1)], don[~np.isnan(don).any(axis=1)]
    if not len(rec) or not len(don):
        return 0, len(rec)
    ok = (np.abs(rec[:, None, 0] - don[None, :, 0]) <= tol[0]) & (np.abs(rec[:, None, 1] - don[None, :, 1]) <= tol[1])
    return int(ok.any(axis=1).sum()), len(rec)


def link_candidates(recipients: pd.DataFrame, donors: pd.DataFrame, shifts: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """One row per (compound without a structure, compound of another route with one) of the same paper and label key.

    ``recipients`` / ``donors``: route, compound_key, paper_id, label, printed_formula, n_positions (recipients) and
    inchikey14, inchikey, smiles (donors). ``shifts[route]``: compound_key, dC, dH of its HSQC-level pairs.
    """
    rec = recipients.assign(key=recipients.label.map(norm_label))
    don = donors.assign(key=donors.label.map(norm_label))
    rec, don = rec[rec.key != ""], don[don.key != ""]

    # a label key used by two compounds of one route in one paper is not a link
    def dup(d):
        return d.duplicated(["route", "paper_id", "key"], keep=False)

    rec, don = rec[~dup(rec)], don[~dup(don)]
    m = rec.merge(don, on=["paper_id", "key"], suffixes=("", "_donor"))
    m = m[m.route != m.route_donor].reset_index(drop=True)
    arr = {
        r: d.groupby("compound_key")[["dC", "dH"]].apply(lambda x: x.to_numpy(float)).to_dict()
        for r, d in shifts.items()
    }
    agree, n = [], []
    for r, k, rd, kd in zip(m.route, m.compound_key, m.route_donor, m.compound_key_donor, strict=False):
        tol = CROSS_ROUTE_TOL["figure_other" if "A" in (r, rd) else "table_text"]
        a, b = share_agreeing(arr[r].get(k, np.empty((0, 2))), arr[rd].get(kd, np.empty((0, 2))), tol)
        agree.append(a)
        n.append(b)
    m["pairs_agreeing"], m["pairs"] = agree, n
    m["share"] = np.where(m.pairs > 0, m.pairs_agreeing / m.pairs.clip(lower=1), 0.0)
    m["formula"] = [formula_status(uniform_formula(f, s)) for f, s in zip(m.printed_formula, m.smiles, strict=False)]
    m["check"] = [check_structure(s, f, p) for s, f, p in zip(m.smiles, m.printed_formula, m.n_positions, strict=False)]
    return m


def link_sweep(cands: pd.DataFrame) -> pd.DataFrame:
    """Compounds linked at each level of ``LINK_SWEEP``, per route: a donor must pass the level and the structure rule;
    two passing donors with two structures (full InChIKey) is a conflict, not a link."""
    out = []
    for name, cut in S.LINK_SWEEP:
        ok = cands[(cands.pairs_agreeing >= 1) & (cands.share >= cut) & (cands.check == "structure")]
        per = ok.groupby(["route", "compound_key"]).inchikey.nunique()
        for r in sorted(set(cands.route)):
            p = per[per.index.get_level_values(0) == r]
            out.append(
                dict(
                    level=name,
                    share_at_least=cut,
                    route=r,
                    candidates=int(cands[cands.route == r].compound_key.nunique()),
                    linked=int((p == 1).sum()),
                    conflict=int((p > 1).sum()),
                )
            )
    return pd.DataFrame(out)
