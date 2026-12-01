"""Top-N recovery (``notebooks/3_top_n_recovery``, ``scripts/top_n_recovery``): the queries (one experimental HSQC
peak list per in-scope HSQC-Atlas compound with a structure), the Mnova reference library, and the distance.

``modified_hungarian_distance`` is copied verbatim from https://github.com/enveda/NMR-Networking
``src/nmr_networking/similarity/cost_functions.py`` (Stienstra et al., Commun. Chem. 9, 28 (2026)), the zone-weighting
branch included so the defaults reproduce the published function exactly; nothing changed. Peak lists are (n, 2) arrays
of (dH, dC) in ppm, as the function expects (column 0 scaled by sigma_H).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import linear_sum_assignment
from scipy.spatial.distance import cdist

from hsqc_atlas.constants import hsqc_atlas as M
from hsqc_atlas.constants import paths
from hsqc_atlas.constants import top_n as T
from hsqc_atlas.utils.metadata import canonical_solvent

OUT = paths.OUTPUT / "3_top_n_recovery"
OVERVIEW = paths.OUTPUT / "1_overview"


# ---------------------------------------------------------------------------
# NMR-Networking's distance (verbatim)
# ---------------------------------------------------------------------------
def modified_hungarian_distance(
    peaks1,
    peaks2,
    sigma_H=0.01,
    sigma_C=0.2,
    func_H=0.5,
    func_C=2.5,
    penalty_factor=1.0,
    matching="zero",
    zone_floor=1.0,
    zone_gamma=1.0,
    zone_combine="avg",
    H_range=(1.0, 10.0),
    C_range=(0.0, 200.0),
):
    """NMR-Networking ``modified_hungarian_distance`` (see module docstring). Returns (distance, matched_fraction)."""
    p1 = np.asarray(peaks1, float)
    p2 = np.asarray(peaks2, float)
    n1, n2 = len(p1), len(p2)

    # 1) compute normalized threshold T
    fHn = func_H / sigma_H
    fCn = func_C / sigma_C
    T = np.sqrt(fHn * fHn + fCn * fCn)

    # empty-spectrum corner
    if n1 == 0 or n2 == 0:
        # no real matches possible
        return T, 0.0

    # 2) normalize coords & pairwise distances
    coords1 = p1 / np.array([sigma_H, sigma_C])
    coords2 = p2 / np.array([sigma_H, sigma_C])
    D = cdist(coords1, coords2, metric="euclidean")

    # 3) base cost matrix
    C = np.where(D <= T, D, D + penalty_factor)

    # 4) get initial Hungarian assignment
    #    SciPy handles rectangular C directly
    row_idx, col_idx = linear_sum_assignment(C)

    # build up list of all (i,j) pairs we'll score:
    assignments = list(zip(row_idx, col_idx, strict=False))

    if matching == "zero":
        # --- original dummy-slot padding approach ---
        # rebuild square matrix with dummy padding at cost T, then re-solve:
        N = max(n1, n2)
        if n1 > n2:
            pad = np.full((n1, n1 - n2), T)
            C_pad = np.hstack((C, pad))
            # Pad distance matrix D as well
            D_pad = np.hstack((D, np.full((n1, n1 - n2), T)))
        elif n2 > n1:
            pad = np.full((n2 - n1, n2), T)
            C_pad = np.vstack((C, pad))
            # Pad distance matrix D as well
            D_pad = np.vstack((D, np.full((n2 - n1, n2), T)))
        else:
            C_pad = C
            D_pad = D
        row2, col2 = linear_sum_assignment(C_pad)
        assignments = list(zip(row2, col2, strict=False))
        denom = N
        # Use the padded distance matrix for scoring
        D = D_pad

    elif matching == "nn":
        # --- Hungarian + nearest-neighbor for leftovers ---
        N = max(n1, n2)
        # find which peaks in the larger set were left out
        if n1 > n2:
            unmatched = set(range(n1)) - set(row_idx)
            for i in unmatched:
                j_nn = np.argmin(D[i, :])  # allow reuse
                assignments.append((i, j_nn))
        elif n2 > n1:
            unmatched = set(range(n2)) - set(col_idx)
            for j in unmatched:
                i_nn = np.argmin(D[:, j])
                assignments.append((i_nn, j))
        denom = N

    elif matching == "trunc":
        # --- rectangular Hungarian only, drop extra peaks ---
        # assignments already = zip(row_idx, col_idx)
        denom = min(n1, n2)

    else:
        raise ValueError(f"Unknown matching strategy: {matching!r}")

    # 5) compute total penalty & matched count, with optional zone weighting
    H_min, H_max = H_range
    C_min, C_max = C_range
    total_penalty = 0.0
    good_weight = 0.0
    weight_sum = 0.0
    for i, j in assignments:
        dij = D[i, j]
        pen = dij if dij <= T else dij + penalty_factor

        if zone_floor >= 1.0:
            w = 1.0
        else:
            # Use whichever real peak(s) exist (padded 'zero' slots are dummies)
            hs, cs = [], []
            if i < n1:
                hs.append(p1[i, 0])
                cs.append(p1[i, 1])
            if j < n2:
                hs.append(p2[j, 0])
                cs.append(p2[j, 1])
            H_avg = sum(hs) / len(hs)
            C_avg = sum(cs) / len(cs)
            h = min(1.0, max(0.0, (H_avg - H_min) / (H_max - H_min)))
            c = min(1.0, max(0.0, (C_avg - C_min) / (C_max - C_min)))
            z = 0.5 * (h + c) if zone_combine == "avg" else h * c
            w = zone_floor + (1.0 - zone_floor) * (z**zone_gamma)

        total_penalty += w * pen
        weight_sum += w
        if dij <= T:
            good_weight += w

    # Weighted mean keeps the distance on the same scale as the unweighted
    # form (identical when zone_floor == 1.0, since every w == 1).
    denom_w = weight_sum if weight_sum > 0 else denom
    distance = total_penalty / denom_w
    matched_fraction = good_weight / denom_w
    return distance, matched_fraction


def distance(peaks_q: np.ndarray, peaks_r: np.ndarray) -> float:
    """The distance with the default options (``constants.top_n``)."""
    return modified_hungarian_distance(peaks_q, peaks_r, matching=T.MATCHING, **T.DISTANCE_PARAMS)[0]


# ---------------------------------------------------------------------------
# Queries: one experimental peak list per in-scope route-compound with a structure
# ---------------------------------------------------------------------------
def build_queries(cache: Path) -> pd.DataFrame:
    """One query per route-compound counted with a structure (``scope_compounds.tsv`` counted = True): its in-scope
    HSQC-level pairs (``scope_pairs.parquet``) read from the snapshot sheets. Table and Text: every pair of the
    compound, duplicates (same dH, dC at ``SHIFT_DECIMALS``) once; Image: the HSQC figure of the compound with the most
    peaks (a figure is one spectrum). Cached in ``cache``. Each query also
    carries the compound's full InChIKey and the solvent of its peaks (the most frequent canonical solvent name of the
    pairs, Table and Text: the pair's ``solvent``; Image: the figure's solvent, else the caption's)."""
    if cache.exists():
        return pd.read_parquet(cache)
    snap = paths.ATLAS_LOCAL / M.ATLAS_SNAPSHOT
    sc = pd.read_csv(OVERVIEW / "scope_compounds.tsv", sep="\t", dtype=str, keep_default_na=False)
    sc = sc[sc.counted == "True"][["route", "compound_key", "inchikey14", "inchikey", "smiles"]]
    sp = pd.read_parquet(OVERVIEW / "scope_pairs.parquet", columns=["record", "compound_key", "in_scope", "route"])
    sp = sp[sp.in_scope]
    rows = []
    for route in M.ROUTES:
        keys = sp[sp.route == route][["record", "compound_key"]]
        comp = sc[sc.route == route].set_index("compound_key")
        keys = keys[keys.compound_key.isin(comp.index)]
        if route == "A":
            sheet = pd.read_csv(
                snap / M.ROUTE_DIR[route] / M.PAIR_SHEET[route],
                usecols=["fig_id", "peak_index", "dH_ppm", "dC_ppm", "solvent_in_image", "solvent_in_caption"],
                **M.READ_CSV_KW,
            )
            sheet["record"] = sheet.fig_id + "|" + sheet.peak_index
            sheet["solvent"] = sheet.solvent_in_image.where(sheet.solvent_in_image != "", sheet.solvent_in_caption)
        else:
            sheet = pd.read_csv(
                snap / M.ROUTE_DIR[route] / M.PAIR_SHEET[route],
                usecols=["pair_id", "dH_ppm", "dC_ppm", "solvent"],
                **M.READ_CSV_KW,
            )
            sheet = sheet.rename(columns={"pair_id": "record"})
            sheet["fig_id"] = ""
        uniq = sheet.solvent.unique()
        sheet["solvent"] = sheet.solvent.map(dict(zip(uniq, map(canonical_solvent, uniq), strict=False)))
        d = keys.merge(sheet, on="record", how="inner")
        d["dH"] = pd.to_numeric(d.dH_ppm, errors="coerce")
        d["dC"] = pd.to_numeric(d.dC_ppm, errors="coerce")
        d = d.dropna(subset=["dH", "dC"])
        d[["dH", "dC"]] = d[["dH", "dC"]].round(T.SHIFT_DECIMALS)
        if route == "A":
            per_fig = d.groupby(["compound_key", "fig_id"]).size().rename("n").reset_index()
            best = per_fig.sort_values(["compound_key", "n", "fig_id"], ascending=[True, False, True]).drop_duplicates(
                "compound_key"
            )
            d = d.merge(best[["compound_key", "fig_id"]], on=["compound_key", "fig_id"])
        d = d.drop_duplicates(["compound_key", "dH", "dC"]).sort_values(["compound_key", "dC", "dH"])
        for key, g in d.groupby("compound_key", sort=False):
            solv = g.solvent[g.solvent != ""]
            rows.append(
                dict(
                    query_id=f"{route}|{key}",
                    route=route,
                    compound_key=key,
                    inchikey14=comp.at[key, "inchikey14"],
                    inchikey=comp.at[key, "inchikey"],
                    smiles=comp.at[key, "smiles"],
                    fig_id=g.fig_id.iloc[0],
                    n_peaks=len(g),
                    solvent=solv.mode().iloc[0] if len(solv) else "",
                    peaks=np.c_[g.dH.to_numpy(), g.dC.to_numpy()].ravel().tolist(),
                )
            )
    out = pd.DataFrame(rows)
    out.attrs["compounds_counted"] = len(sc)
    cache.parent.mkdir(parents=True, exist_ok=True)
    out.to_parquet(cache, index=False)
    return out


def peaks_array(flat) -> np.ndarray:
    return np.asarray(flat, float).reshape(-1, 2)


# ---------------------------------------------------------------------------
# Retrieval benchmark (constants.top_n): reference = Mnova COCONUT (plants only) + Mnova HSQC-Atlas
# ---------------------------------------------------------------------------
def read_mnova(files) -> pd.DataFrame:
    """The Mnova peak tables ``files`` (paths under data/) as one table: run, mol_num, inchikey, dH, dC, intensity."""
    return pd.concat([pd.read_parquet(paths.DATA / f) for f in files], ignore_index=True)


def run_rank(run: pd.Series) -> pd.Series:
    """Order of the Mnova runs: the HSQC-Atlas runs by ``constants.pred_vs_exp.VERSION_ORDER`` (the label before the
    first '_'), every COCONUT run before them (-1)."""
    from hsqc_atlas.constants.pred_vs_exp import VERSION_ORDER

    return run.str.split("_").str[0].map({v: i for i, v in enumerate(VERSION_ORDER)}).fillna(-1)


def _one_record_per_structure(df: pd.DataFrame, source: str) -> pd.DataFrame:
    """Peak table (run, mol_num, inchikey, dH, dC) -> one row per full InChIKey (the latest run when a structure was
    predicted more than once: ``run_rank``, then the run name, which sorts COCONUT batches in order): record_id,
    inchikey, inchikey14, source, n_peaks, peaks (flat H, C list)."""
    df = df[df.inchikey.str.match(r"^[A-Z]{14}-[A-Z]{10}-[A-Z]$")]
    last = (
        df.assign(_rank=run_rank(df.run))
        .sort_values(["inchikey", "_rank", "run", "mol_num"])
        .drop_duplicates("inchikey", keep="last")[["inchikey", "run", "mol_num"]]
    )
    df = df.merge(last, on=["inchikey", "run", "mol_num"]).sort_values(["inchikey", "dC", "dH"])
    out = (
        df.groupby("inchikey", sort=False)
        .apply(
            lambda g: pd.Series(
                dict(
                    record_id=f"{g.run.iloc[0]}|{g.mol_num.iloc[0]}",
                    n_peaks=len(g),
                    peaks=np.c_[g.dH.to_numpy(), g.dC.to_numpy()].ravel().tolist(),
                )
            ),
            include_groups=False,
        )
        .reset_index()
    )
    out["inchikey14"] = out.inchikey.str[:14]
    out["source"] = source
    return out[["record_id", "inchikey", "inchikey14", "source", "n_peaks", "peaks"]]


def build_reference_v1() -> pd.DataFrame:
    """The benchmark reference: every COCONUT (plants only) structure (``1_overview/3``) that any Mnova run predicted
    (the COCONUT runs, ``PREDICTED_COCONUT_FILES``, cover the plant structures not in HSQC-Atlas; the HSQC-Atlas runs,
    ``PREDICTED_ATLAS_FILES``, the rest) plus every Mnova prediction of an HSQC-Atlas structure, matched on
    InChIKey-14 (any stereo form predicted for a query's InChIKey-14). One record per full InChIKey, the latest run;
    ``source`` = coconut / atlas / both (an HSQC-Atlas structure that is also a COCONUT plant structure); records with
    at least one peak. Cached in ``OUT / BENCHMARK_REFERENCE_FILE``."""
    cache = OUT / T.BENCHMARK_REFERENCE_FILE
    if cache.exists():
        return pd.read_parquet(cache)
    plants = set(pd.read_csv(OVERVIEW / T.COCONUT_PLANTS_FILE, sep="\t").inchikey14)
    q = pd.read_parquet(paths.OUTPUT / T.BENCHMARK_QUERIES, columns=["inchikey14"])
    atlas_ik14 = set(q.inchikey14)
    coco = read_mnova(T.PREDICTED_COCONUT_FILES)
    atlas = read_mnova(T.PREDICTED_ATLAS_FILES)
    keep_atlas = atlas.inchikey.str[:14].isin(plants | atlas_ik14)
    allp = pd.concat([coco[coco.inchikey.str[:14].isin(plants)], atlas[keep_atlas]], ignore_index=True)
    out = _one_record_per_structure(allp, "")
    is_plant = out.inchikey14.isin(plants)
    is_atlas = out.inchikey14.isin(atlas_ik14)
    out["source"] = np.select([is_plant & is_atlas, is_plant], ["both", "coconut"], "atlas")
    out = out[out.n_peaks > 0].reset_index(drop=True)
    cache.parent.mkdir(parents=True, exist_ok=True)
    out.to_parquet(cache, index=False)
    return out


def load_lookup() -> pd.DataFrame:
    """The benchmark lookup, one row per looked-up query (``run_lookup.py``): route, compound_key, inchikey14, inchikey,
    n_peaks, rank_structure, n_structures, d_true, d_best. With ``T.CANDIDATE_FILTER`` set, the rank, candidate count
    and distances are those of that filter level in ``run_lookup_filtered.py``'s table (the rank of the true structure
    among the candidates the filter keeps); without it, the unfiltered ones."""
    look = pd.read_parquet(
        OUT / f"lookup_{T.BENCHMARK}.parquet",
        columns=["query_id", "route", "compound_key", "inchikey14", "inchikey", "n_peaks", "rank_structure",
                 "n_structures", "d_true", "d_best"],
    )
    if T.CANDIDATE_FILTER is None:
        return look
    filt = pd.read_parquet(OUT / f"lookup_{T.BENCHMARK}_filtered.parquet")
    filt = filt[filt["filter"] == T.CANDIDATE_FILTER].rename(columns={"n_candidates": "n_structures"})
    filt = filt[["query_id", "rank_structure", "n_structures", "d_true", "d_best"]]
    assert set(filt.query_id) == set(look.query_id), "the filtered lookup must cover the same queries as the lookup"
    return look.drop(columns=["rank_structure", "n_structures", "d_true", "d_best"]).merge(filt, on="query_id")


def query_annotations(queries: pd.DataFrame) -> pd.DataFrame:
    """The strata of the benchmark, one row per query: ``confidence`` (the extraction_confidence tier of most of the
    query's in-scope HSQC-level pairs, read from the HSQC-Atlas v1 pair sheets; a tie takes the higher tier;
    ``confidence_mixed`` when the pairs carry more than one tier) and ``np_superclass`` / ``np_pathway`` (NPClassifier
    of ``1_overview/2``, matched by SMILES, else by InChIKey-14 to any classified SMILES of the same structure;
    empty = not classified)."""
    snap = paths.ATLAS_LOCAL / M.ATLAS_SNAPSHOT
    sp = pd.read_parquet(OVERVIEW / "scope_pairs.parquet", columns=["record", "compound_key", "in_scope", "route"])
    sp = sp[sp.in_scope & sp.compound_key.isin(set(queries.compound_key))]
    rank = {t: i for i, t in enumerate(T.CONFIDENCE_TIERS)}
    conf = []
    for route in M.ROUTES:
        if route == "A":
            s = pd.read_csv(
                snap / M.ROUTE_DIR[route] / M.PAIR_SHEET[route],
                usecols=["fig_id", "peak_index", "extraction_confidence"],
                **M.READ_CSV_KW,
            )
            s["record"] = s.fig_id + "|" + s.peak_index
        else:
            s = pd.read_csv(
                snap / M.ROUTE_DIR[route] / M.PAIR_SHEET[route],
                usecols=["pair_id", "extraction_confidence"],
                **M.READ_CSV_KW,
            )
            s = s.rename(columns={"pair_id": "record"})
        d = sp[sp.route == route].merge(s[["record", "extraction_confidence"]], on="record")
        d = d[d.extraction_confidence.isin(rank)]
        cnt = d.groupby(["compound_key", "extraction_confidence"]).size().rename("n").reset_index()
        cnt["r"] = cnt.extraction_confidence.map(rank)
        top = cnt.sort_values(["compound_key", "n", "r"], ascending=[True, False, True]).drop_duplicates("compound_key")
        mixed = cnt.groupby("compound_key").size() > 1
        top = top.set_index("compound_key")
        conf.append(
            pd.DataFrame(
                {
                    "query_id": route + "|" + top.index,
                    "confidence": top.extraction_confidence.to_numpy(),
                    "confidence_mixed": mixed.reindex(top.index).to_numpy(),
                }
            )
        )
    conf = pd.concat(conf, ignore_index=True)
    npc = pd.read_csv(OVERVIEW / "npclassifier_gnps2.tsv", sep="\t", dtype=str, keep_default_na=False)
    npc = npc.drop_duplicates("smiles").set_index("smiles")
    out = queries[["query_id", "route", "compound_key", "inchikey", "inchikey14", "smiles", "n_peaks"]].merge(
        conf, on="query_id", how="left"
    )
    out["np_superclass"] = out.smiles.map(npc.superclass).fillna("")
    out["np_pathway"] = out.smiles.map(npc.pathway).fillna("")
    # a structure whose own SMILES string was not queried: any classified SMILES of the same InChIKey-14
    by14 = out[out.np_superclass != ""].drop_duplicates("inchikey14").set_index("inchikey14")
    miss = out.np_superclass == ""
    out.loc[miss, "np_superclass"] = out.loc[miss, "inchikey14"].map(by14.np_superclass).fillna("")
    out.loc[miss, "np_pathway"] = out.loc[miss, "inchikey14"].map(by14.np_pathway).fillna("")
    out["confidence"] = out.confidence.fillna("")
    out["confidence_mixed"] = out.confidence_mixed.fillna(False).astype(bool)
    return out


# ---------------------------------------------------------------------------
# Figure 2 chart: nested top-k accuracy bars (k = 10 behind, k = 5, k = 1 in front; one row per stratum)
# ---------------------------------------------------------------------------
def recovery_bars(
    ax,
    ax_w: float,
    labels,
    shares: pd.DataFrame,
    colors,
    xlabel: str = "Top-k accuracy (%)",
    bar_h: float = 0.72,
    legend: bool = True,
    rows: int | None = None,
    legend_inside: bool = False,
    value_size: float | None = None,
) -> None:
    """One row per stratum: nested horizontal bars, the share recovered at each N of ``shares.columns`` (ascending N;
    the largest N drawn first in the lightest tint, N = 1 in front in the row's full colour), the values printed after
    the longest bar as "k = 1 / 5 / 10"; the x axis to the longest bar (``panels.axis_to_bars``). ``labels`` carry n.
    ``legend_inside``: the k key in one column at the bottom right inside the axes, instead of in one row above them.
    ``value_size``: font size of the printed values (default ``VALUE_SIZE``)."""
    from matplotlib.patches import Patch
    from matplotlib.ticker import FuncFormatter

    from hsqc_atlas.constants.figures import GREY, VALUE_SIZE
    from hsqc_atlas.utils.panels import _room, _style, axis_to_bars
    from hsqc_atlas.utils.plotting import blend_with_white

    Ns = list(shares.columns)
    ramp = {N: f for N, f in zip(Ns, [0.0, 0.45, 0.75, 0.88][: len(Ns)], strict=False)}
    y = np.arange(len(shares))[::-1]
    vals = [" / ".join(f"{v:.0f}" for v in row) for row in shares.to_numpy()]
    longest = float(np.nanmax(shares.to_numpy()))
    value_size = VALUE_SIZE if value_size is None else value_size
    xlim = _room(ax_w, longest, vals, value_size)
    for N in reversed(Ns):
        ax.barh(y, shares[N].to_numpy(float), color=[blend_with_white(c, ramp[N]) for c in colors], height=bar_h, lw=0)
    for yi, v, s in zip(y, shares.max(axis=1), vals, strict=False):
        ax.text(v + xlim * 0.012, yi, s, va="center", fontsize=value_size)
    _style(ax, y, labels, (-0.6, (rows or len(shares)) - 0.4))
    ax.set_xlim(0, xlim)
    axis_to_bars(ax, longest, xlabel, fmt=FuncFormatter(lambda v, _: f"{v:g}"))
    if legend:
        above = dict(loc="lower left", bbox_to_anchor=(0, 1.0), ncol=len(Ns))
        where = dict(loc="lower right", ncol=1) if legend_inside else above
        ax.legend(
            handles=[Patch(color=blend_with_white(GREY, ramp[N]), label=f"k = {N}") for N in Ns],
            **where,
            handlelength=0.8,
            handleheight=0.8,
            columnspacing=0.8,
            frameon=False,
        )


def recovery_table(look: pd.DataFrame, strata: pd.Series, n_all: pd.Series | None = None, tops=None) -> pd.DataFrame:
    """Recovery at every N per stratum: looked_up, recovered, share_of_looked_up, and (when ``n_all`` gives every
    query's count per stratum, looked up or not) queries_all and share_of_all. ``strata`` is indexed like ``look`` (one
    label per looked-up query)."""
    tops = tops or T.TOP_N
    rows = []
    for name, g in look.groupby(strata, sort=False):
        for N in tops:
            hit = int((g.rank_structure <= N).sum())
            r = dict(stratum=name, N=N, looked_up=len(g), recovered=hit, share_of_looked_up=hit / len(g))
            if n_all is not None:
                r.update(queries_all=int(n_all.get(name, 0)), share_of_all=hit / n_all.get(name, np.nan))
            rows.append(r)
    return pd.DataFrame(rows)
