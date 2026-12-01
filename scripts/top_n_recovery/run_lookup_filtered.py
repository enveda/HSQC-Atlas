"""Top-N lookup with a mass or formula filter on the candidates (``constants.top_n`` MASS_TOLERANCES_PPM,
MASS_TOLERANCE_DA, FILTER_LEVELS). Runs after ``run_lookup.py``; the benchmark of ``3_top_n_recovery/1`` reports the
``CANDIDATE_FILTER`` level of this table (``utils.top_n.load_lookup``), ``3_top_n_recovery/2`` compares every level.

    uv run python scripts/top_n_recovery/run_lookup_filtered.py

Same queries, library, distance and ranking as ``run_lookup.py``; the only change is that a query is scored against the
library records whose neutral monoisotopic mass is within MASS_TOLERANCE_DA of its own structure's mass (every
narrower level is a subset: a ppm window or the same molecular formula). Mass and formula are computed with RDKit from
the SMILES of each library structure (``coconut_plants_only_smiles.tsv``, ``1_overview/scope_compounds.tsv``, the
queries, the COCONUT CSV dump); a library structure without SMILES has no mass and is never a candidate. Writes
``data/output/3_top_n_recovery/library_mass_formula.tsv`` (one row per library record) and
``lookup_coconut_atlas_v1_filtered.parquet``: one row per query and filter level with rank_structure (the rank of the
true structure among the distinct candidate InChIKey-14, stable sort, as in run_lookup.py), n_candidates, d_true,
d_best. The query's own structure is always a candidate (its mass equals its own).
"""

from __future__ import annotations

import argparse
import time
import zipfile
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd
from rdkit import Chem, RDLogger
from rdkit.Chem.Descriptors import ExactMolWt
from rdkit.Chem.rdMolDescriptors import CalcMolFormula

from hsqc_atlas.constants import paths
from hsqc_atlas.constants import public_dbs as PDB
from hsqc_atlas.constants import top_n as T
from hsqc_atlas.utils import top_n as U

RDLogger.DisableLog("rdApp.*")
LIB_FILE = U.OUT / "library_mass_formula.tsv"
OUT_FILE = U.OUT / f"lookup_{T.BENCHMARK}_filtered.parquet"
REF = None


def mass_formula(smiles: str) -> tuple[float, str]:
    m = Chem.MolFromSmiles(smiles) if smiles else None
    if m is None:
        return np.nan, ""
    return ExactMolWt(m), CalcMolFormula(m)


def library_mass_formula(ref: pd.DataFrame) -> pd.DataFrame:
    """SMILES, monoisotopic mass and formula per library record (full InChIKey): the SMILES of the same full InChIKey
    first (coconut_plants_only_smiles.tsv, scope_compounds.tsv, the queries, COCONUT CSV), else any SMILES of its
    InChIKey-14 (same formula and mass in every stereo form)."""
    if LIB_FILE.exists():
        lib = pd.read_csv(LIB_FILE, sep="\t", dtype=str, keep_default_na=False)
        lib["mass"] = pd.to_numeric(lib.mass, errors="coerce")
        return lib
    by_full, by14 = {}, {}

    def add(iks, smis):
        for ik, s in zip(iks, smis, strict=False):
            if not s or not ik:
                continue
            by_full.setdefault(ik, s)
            by14.setdefault(ik[:14], s)

    c = pd.read_csv(U.OUT / "coconut_plants_only_smiles.tsv", sep="\t", dtype=str, keep_default_na=False)
    for iks, smis in zip(c.inchikey, c.smiles, strict=False):
        add(iks.split(" | "), smis.split(" | "))
    sc = pd.read_csv(U.OVERVIEW / "scope_compounds.tsv", sep="\t", dtype=str, keep_default_na=False)
    add(sc.inchikey, sc.smiles)
    qs = pd.read_parquet(U.OUT.parent / T.BENCHMARK_QUERIES, columns=["inchikey", "smiles"])
    add(qs.inchikey, qs.smiles)
    with zipfile.ZipFile(paths.DATA / "public_dbs" / PDB.NP_DUMP_SNAPSHOT / PDB.COCONUT_DUMP) as z, z.open(
        PDB.COCONUT_CSV
    ) as f:
        cc = pd.read_csv(f, usecols=["standard_inchi_key", "canonical_smiles"], dtype=str, keep_default_na=False)
    add(cc.standard_inchi_key, cc.canonical_smiles)
    out = ref[["record_id", "inchikey", "inchikey14", "source"]].copy()
    out["smiles"] = out.inchikey.map(by_full)
    out["smiles_from"] = np.where(out.smiles.notna(), "full InChIKey", "")
    miss = out.smiles.isna()
    out.loc[miss, "smiles"] = out.loc[miss, "inchikey14"].map(by14)
    out.loc[miss & out.smiles.notna(), "smiles_from"] = "InChIKey-14"
    out["smiles"] = out.smiles.fillna("")
    cache = {s: mass_formula(s) for s in out.smiles.unique()}
    out["mass"] = out.smiles.map(lambda s: cache[s][0])
    out["formula"] = out.smiles.map(lambda s: cache[s][1])
    out.to_csv(LIB_FILE, sep="\t", index=False)
    return out


def _init(ref_peaks, ref_ik, ref_mass, ref_formula):
    global REF
    REF = (ref_peaks, ref_ik, ref_mass, ref_formula)


def _rank(order, ik, ik14, d):
    """Rank of ik14 among distinct structures in ``order`` (stable), its best distance and the best overall."""
    seen, rank = set(), None
    if len(order) == 0:
        return None, 0, np.nan, np.nan
    for i in order:
        k = ik[i]
        if k in seen:
            continue
        seen.add(k)
        if k == ik14:
            rank = len(seen)
            break
    return rank, len(set(ik[order])), float(d[ik == ik14].min()) if rank else np.nan, float(d[order[0]])


def one_query(args):
    qid, ik14, flat, mass, formula = args
    ref_peaks, ref_ik, ref_mass, ref_formula = REF
    q = U.peaks_array(flat)
    cand = np.flatnonzero(np.abs(ref_mass - mass) <= T.MASS_TOLERANCE_DA)
    d = np.fromiter((U.distance(q, ref_peaks[i]) for i in cand), float, len(cand))
    ik = ref_ik[cand]
    ppm = np.abs(ref_mass[cand] - mass) / mass * 1e6
    levels = {"mass_0.5_Da": np.ones(len(cand), bool)}
    for p in T.MASS_TOLERANCES_PPM:
        levels[f"mass_{p}_ppm"] = ppm <= p
    levels["formula"] = ref_formula[cand] == formula
    rows = []
    for name, keep in levels.items():
        idx = np.flatnonzero(keep)
        order = idx[np.argsort(d[idx], kind="stable")]
        r, n_struct, d_true, d_best = _rank(order, ik, ik14, d)
        rows.append(
            dict(query_id=qid, filter=name, rank_structure=r, n_candidates=n_struct, d_true=d_true, d_best=d_best)
        )
    return rows


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--workers", type=int, default=T.WORKERS)
    p.add_argument("--limit", type=int, default=0)
    a = p.parse_args()
    ref = U.build_reference_v1()
    lib = library_mass_formula(ref)
    assert (lib.record_id.to_numpy() == ref.record_id.to_numpy()).all()
    q = U.build_queries(U.OUT.parent / T.BENCHMARK_QUERIES)
    qmf = {s: mass_formula(s) for s in q.smiles.unique()}
    q["mass"] = q.smiles.map(lambda s: qmf[s][0])
    q["formula"] = q.smiles.map(lambda s: qmf[s][1])
    print(
        f"library records {len(ref):,}, with SMILES {(lib.smiles != '').sum():,}, with mass {lib.mass.notna().sum():,} "
        f"(from full InChIKey {(lib.smiles_from == 'full InChIKey').sum():,}, from InChIKey-14 "
        f"{(lib.smiles_from == 'InChIKey-14').sum():,}); queries {len(q):,}, with mass {q.mass.notna().sum():,}"
    )
    q = q[q.mass.notna() & q.inchikey14.isin(set(ref.inchikey14))].reset_index(drop=True)
    if a.limit:
        q = q.head(a.limit)
    ref_peaks = [U.peaks_array(x) for x in ref.peaks]
    ref_ik = ref.inchikey14.to_numpy()
    ref_mass = lib.mass.to_numpy(float)  # NaN never within tolerance
    ref_formula = lib.formula.to_numpy(str)
    tasks = list(zip(q.query_id, q.inchikey14, q.peaks, q.mass, q.formula, strict=False))
    t0, rows = time.time(), []
    with ProcessPoolExecutor(a.workers, initializer=_init, initargs=(ref_peaks, ref_ik, ref_mass, ref_formula)) as pool:
        for n, res in enumerate(pool.map(one_query, tasks, chunksize=8), 1):
            rows.extend(res)
            if n % 500 == 0 or n == len(tasks):
                el = time.time() - t0
                print(f"{time.strftime('%H:%M:%S')} {n:,}/{len(tasks):,} queries, {el / 60:.1f} min")
    out = pd.DataFrame(rows).merge(
        q[["query_id", "route", "compound_key", "inchikey14", "inchikey", "n_peaks", "mass", "formula"]], on="query_id"
    )
    out.to_parquet(OUT_FILE, index=False)
    print(f"written {OUT_FILE}: {len(out):,} rows, {out.query_id.nunique():,} queries")


if __name__ == "__main__":
    main()
