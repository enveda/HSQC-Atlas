"""Top-N lookup of the HSQC-Atlas queries against the Mnova-predicted reference library (``constants.top_n``).

    uv run python scripts/top_n_recovery/run_lookup.py --subset coconut_atlas_v1

Only queries whose true structure (InChIKey-14) is in the reference library are looked up; the others cannot be
recovered at any N and are counted in the notebook. For each query every library record is scored with the default
modified Hungarian distance; the rank of the true structure is 1 + the number of other structures with a smaller best
distance (ties: the true structure is ranked after them). Writes
``data/output/3_top_n_recovery/lookup_<subset>.parquet`` (one row per query: rank_structure, rank_record, d_true,
d_best, the TOP_KEEP best structures and distances) and ``..._progress.log``. Resumable: finished queries are read
back from the parquet parts.
"""

from __future__ import annotations

import argparse
import time
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

from hsqc_atlas.constants import top_n as T
from hsqc_atlas.utils import top_n as U

REF = None  # set in every worker: (list of (n,2) arrays, ik14 array)


def _init(ref_peaks, ref_ik):
    global REF
    REF = (ref_peaks, ref_ik)


def one_query(args):
    qid, ik14, flat = args
    q = U.peaks_array(flat)
    ref_peaks, ref_ik = REF
    d = np.fromiter((U.distance(q, r) for r in ref_peaks), float, len(ref_peaks))
    order = np.argsort(d, kind="stable")
    # best distance per structure, in order of first appearance
    seen, top_ik, top_d, rank_true, rank_rec_true = set(), [], [], None, None
    for pos, i in enumerate(order):
        k = ref_ik[i]
        if k == ik14 and rank_rec_true is None:
            rank_rec_true = pos + 1
        if k in seen:
            continue
        seen.add(k)
        if k == ik14 and rank_true is None:
            rank_true = len(seen)
        if len(top_ik) < T.TOP_KEEP:
            top_ik.append(k)
            top_d.append(float(d[i]))
    true_mask = ref_ik == ik14
    return dict(
        query_id=qid,
        rank_structure=rank_true,
        rank_record=rank_rec_true,
        d_true=float(d[true_mask].min()),
        d_best=float(d[order[0]]),
        n_structures=len(seen),
        top_ik14=top_ik,
        top_d=top_d,
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--subset", choices=[T.BENCHMARK], required=True)
    p.add_argument("--workers", type=int, default=T.WORKERS)
    p.add_argument("--limit", type=int, default=0, help="queries (0 = all); for timing")
    a = p.parse_args()
    out_dir = U.OUT
    out_dir.mkdir(parents=True, exist_ok=True)
    key = "inchikey14"  # identity of a structure
    # HSQC-Atlas queries; reference = Mnova COCONUT (plants only) + Mnova HSQC-Atlas
    q = U.build_queries(U.OUT.parent / T.BENCHMARK_QUERIES)  # first: the reference takes the queries' InChIKey-14
    ref = U.build_reference_v1()
    lib = set(ref[key])
    q = q[q[key].isin(lib)].reset_index(drop=True)
    parts = out_dir / f"lookup_{a.subset}_parts"
    parts.mkdir(exist_ok=True)
    done = set()
    for f in parts.glob("*.parquet"):
        done |= set(pd.read_parquet(f, columns=["query_id"]).query_id)
    todo = q[~q.query_id.isin(done)]
    if a.limit:
        todo = todo.head(a.limit)
    log = open(out_dir / f"lookup_{a.subset}_progress.log", "a")
    msg = (
        f"{time.strftime('%Y-%m-%d %H:%M:%S')} subset={a.subset} library records={len(ref):,} structures={len(lib):,} "
        f"queries in library={len(q):,} done={len(done):,} todo={len(todo):,} workers={a.workers}"
    )
    print(msg)
    log.write(msg + "\n")
    log.flush()
    ref_peaks = [U.peaks_array(x) for x in ref.peaks]
    ref_ik = ref[key].to_numpy()  # ranking among distinct values of this key (top_ik14 then holds full InChIKeys)
    tasks = list(zip(todo.query_id, todo[key], todo.peaks, strict=False))
    t0, buf, n_done, part = time.time(), [], 0, int(time.time())
    with ProcessPoolExecutor(a.workers, initializer=_init, initargs=(ref_peaks, ref_ik)) as pool:
        for res in pool.map(one_query, tasks, chunksize=4):
            buf.append(res)
            n_done += 1
            if len(buf) >= 200 or n_done == len(tasks):
                pd.DataFrame(buf).to_parquet(parts / f"part_{part}_{n_done}.parquet", index=False)
                buf = []
                el = time.time() - t0
                msg = (
                    f"{time.strftime('%H:%M:%S')} {n_done:,}/{len(tasks):,} queries, {el / 60:.1f} min, "
                    f"ETA {el / n_done * (len(tasks) - n_done) / 60:.1f} min"
                )
                print(msg)
                log.write(msg + "\n")
                log.flush()
    allp = pd.concat([pd.read_parquet(f) for f in sorted(parts.glob("*.parquet"))], ignore_index=True)
    allp = allp.drop_duplicates("query_id").merge(
        q[[c for c in ("query_id", "route", "compound_key", "inchikey14", "inchikey", "n_peaks") if c in q.columns]],
        on="query_id",
    )
    allp.to_parquet(out_dir / f"lookup_{a.subset}.parquet", index=False)
    msg = f"{time.strftime('%Y-%m-%d %H:%M:%S')} written lookup_{a.subset}.parquet: {len(allp):,} queries"
    print(msg)
    log.write(msg + "\n")


if __name__ == "__main__":
    main()
