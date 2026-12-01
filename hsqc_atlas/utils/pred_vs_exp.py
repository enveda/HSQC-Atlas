"""Predicted versus experimental HSQC (``constants.pred_vs_exp``): the Hungarian assignment of NMR-Networking read out
peak by peak, and the tables the notebook plots."""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.optimize import linear_sum_assignment
from scipy.spatial.distance import cdist

from hsqc_atlas.constants import paths
from hsqc_atlas.constants import pred_vs_exp as P
from hsqc_atlas.constants import top_n as T
from hsqc_atlas.utils.top_n import read_mnova

OUT = paths.OUTPUT / "4_prediction_vs_experiment"


def threshold() -> float:
    """T of ``modified_hungarian_distance`` at the default options (scaled units)."""
    p = T.DISTANCE_PARAMS
    return float(np.sqrt((p["func_H"] / p["sigma_H"]) ** 2 + (p["func_C"] / p["sigma_C"]) ** 2))


def assign(exp: np.ndarray, pred: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The 'zero'-matching assignment of ``modified_hungarian_distance`` (``utils.top_n``), steps 2-4, for one compound.
    ``exp`` and ``pred`` are (n, 2) arrays of (dH, dC). Returns (exp_index, pred_index, scaled_distance) of the
    assignment pairs in which both peaks are real; a real peak assigned to a dummy slot is left out (unmatched)."""
    p = T.DISTANCE_PARAMS
    Tt = threshold()
    n1, n2 = len(exp), len(pred)
    if n1 == 0 or n2 == 0:
        return np.zeros(0, int), np.zeros(0, int), np.zeros(0)
    scale = np.array([p["sigma_H"], p["sigma_C"]])
    D = cdist(exp / scale, pred / scale, metric="euclidean")
    C = np.where(D <= Tt, D, D + p["penalty_factor"])
    N = max(n1, n2)
    C_pad = np.full((N, N), Tt)
    C_pad[:n1, :n2] = C
    r, c = linear_sum_assignment(C_pad)
    keep = (r < n1) & (c < n2)
    return r[keep], c[keep], D[r[keep], c[keep]]


def match_compound(exp: np.ndarray, pred: np.ndarray) -> pd.DataFrame:
    """One row per experimental and per predicted peak of a compound: status 'matched' (both real, within T), 'exp_only'
    (an experimental peak with no predicted partner within T: missing in the prediction) or 'pred_only' (a predicted
    peak with no experimental partner: missing in the experiment); for matched rows the differences experimental -
    predicted."""
    Tt = threshold()
    r, c, d = assign(exp, pred)
    within = d <= Tt
    rows = []
    for i, j, dij, ok in zip(r, c, d, within, strict=False):
        if ok:
            rows.append(
                dict(
                    status="matched",
                    exp_i=int(i),
                    pred_j=int(j),
                    dH_exp=exp[i, 0],
                    dC_exp=exp[i, 1],
                    dH_pred=pred[j, 0],
                    dC_pred=pred[j, 1],
                    dH_diff=exp[i, 0] - pred[j, 0],
                    dC_diff=exp[i, 1] - pred[j, 1],
                    dist=float(dij),
                )
            )
    matched_i = {int(i) for i, ok in zip(r, within, strict=False) if ok}
    matched_j = {int(j) for j, ok in zip(c, within, strict=False) if ok}
    for i in range(len(exp)):
        if i not in matched_i:
            rows.append(
                dict(
                    status="exp_only",
                    exp_i=i,
                    pred_j=-1,
                    dH_exp=exp[i, 0],
                    dC_exp=exp[i, 1],
                    dH_pred=np.nan,
                    dC_pred=np.nan,
                    dH_diff=np.nan,
                    dC_diff=np.nan,
                    dist=np.nan,
                )
            )
    for j in range(len(pred)):
        if j not in matched_j:
            rows.append(
                dict(
                    status="pred_only",
                    exp_i=-1,
                    pred_j=j,
                    dH_exp=np.nan,
                    dC_exp=np.nan,
                    dH_pred=pred[j, 0],
                    dC_pred=pred[j, 1],
                    dH_diff=np.nan,
                    dC_diff=np.nan,
                    dist=np.nan,
                )
            )
    return pd.DataFrame(rows)


def load_predictions() -> pd.DataFrame:
    """One row per predicted structure (full InChIKey): run, mol_num, n_peaks, peaks (flat dH, dC list); the latest
    version when a structure was predicted in several runs (``VERSION_ORDER``). Structures without an InChIKey are
    dropped."""
    df = read_mnova(P.PREDICTED_FILES)
    df = df[df.inchikey.str.match(r"^[A-Z]{14}-[A-Z]{10}-[A-Z]$")]
    df["version"] = df.run.str.split("_").str[0]
    df["v_rank"] = df.version.map({v: i for i, v in enumerate(P.VERSION_ORDER)})
    df = df.sort_values(["inchikey", "v_rank", "run", "mol_num", "dC", "dH"])
    keyed = df.groupby("inchikey")[["v_rank", "run", "mol_num"]].last()  # the latest run of each structure
    df = df.merge(keyed.reset_index(), on=["inchikey", "v_rank", "run", "mol_num"])
    out = (
        df.groupby(["inchikey", "run", "mol_num"], sort=False)
        .apply(
            lambda g: pd.Series(dict(n_peaks=len(g), peaks=np.c_[g.dH.to_numpy(), g.dC.to_numpy()].ravel().tolist())),
            include_groups=False,
        )
        .reset_index()
    )
    out.attrs["runs_per_structure"] = df.groupby("inchikey").run.nunique()
    return out


def match_all(queries: pd.DataFrame, pred: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Match every query (``utils.top_n.build_queries``) whose full InChIKey has a prediction. Returns (matches: one
    row per peak with query_id, route, status, ...; per_compound: one row per query with the counts and median
    differences)."""
    pk = pred.set_index("inchikey")
    rows, per = [], []
    for q in queries.itertuples(index=False):
        if q.inchikey not in pk.index:
            continue
        e = np.asarray(q.peaks, float).reshape(-1, 2)
        p = np.asarray(pk.at[q.inchikey, "peaks"], float).reshape(-1, 2)
        m = match_compound(e, p)
        m.insert(0, "query_id", q.query_id)
        m.insert(1, "route", q.route)
        rows.append(m)
        mm = m[m.status == "matched"]
        per.append(
            dict(
                query_id=q.query_id,
                route=q.route,
                compound_key=q.compound_key,
                inchikey=q.inchikey,
                inchikey14=q.inchikey14,
                solvent=q.solvent,
                n_exp=len(e),
                n_pred=len(p),
                n_matched=len(mm),
                n_exp_only=int((m.status == "exp_only").sum()),
                n_pred_only=int((m.status == "pred_only").sum()),
                median_abs_dC=mm.dC_diff.abs().median() if len(mm) else np.nan,
                median_abs_dH=mm.dH_diff.abs().median() if len(mm) else np.nan,
                pred_run=pk.at[q.inchikey, "run"],
                pred_mol_num=int(pk.at[q.inchikey, "mol_num"]),
            )
        )
    return pd.concat(rows, ignore_index=True), pd.DataFrame(per)


def error_rates(diff: pd.Series, bins: tuple[float, ...]) -> pd.DataFrame:
    """Share of matched peaks whose |difference| is within each bin edge (cumulative) and within each bin."""
    a = diff.abs().dropna().to_numpy()
    rows = []
    for lo, hi in zip(bins[:-1], bins[1:], strict=False):
        rows.append(
            dict(
                bin=f"{lo:g}-{hi:g}",
                within_bin=int(((a > lo) & (a <= hi)).sum()) if lo > 0 else int((a <= hi).sum()),
                cumulative_within=int((a <= hi).sum()),
                share_within=float((a <= hi).mean()) if len(a) else np.nan,
            )
        )
    rows.append(
        dict(
            bin=f">{bins[-1]:g}",
            within_bin=int((a > bins[-1]).sum()),
            cumulative_within=len(a),
            share_within=1.0 if len(a) else np.nan,
        )
    )
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Charts (notebooks 1 and 2 of 4_prediction_vs_experiment)
# ---------------------------------------------------------------------------
def overlay_hist(ax, series, colors, labels, bins, xmax: float, median_text: bool = True) -> None:
    """Two overlaid histograms (translucent), a dashed line at each median with the median printed above it
    (``median_text`` False: the line only); the legend names the series with its n."""
    from matplotlib.ticker import MaxNLocator

    from hsqc_atlas.constants.figures import VALUE_SIZE
    from hsqc_atlas.utils.plotting import format_count

    ymax = max(np.histogram(np.clip(s, None, xmax), bins=bins)[0].max() for s in series)
    for k, (s, c, lab) in enumerate(zip(series, colors, labels, strict=False)):
        ax.hist(
            np.clip(s, None, xmax), bins=bins, color=c, alpha=0.55, lw=0, label=f"{lab} (n = {format_count(len(s))})"
        )
        ax.axvline(s.median(), color=c, lw=1.2, ls="--")
        if median_text:
            ax.text(
                xmax + 2,
                ymax * (1.22 - 0.14 * k),
                f"median {s.median():g}",
                color=c,
                ha="right",
                va="top",
                fontsize=VALUE_SIZE,
            )
    ax.set_ylim(0, ymax * 1.24)
    ax.set_xlim(bins[0], xmax + 3)
    ax.spines["bottom"].set_bounds(0, xmax)
    ticks = np.linspace(0, xmax, 5)
    ax.set_xticks(ticks)
    ax.set_xticklabels([f"{t:g}" for t in ticks[:-1]] + [f"{xmax:g}+"])
    ax.yaxis.set_major_locator(MaxNLocator(4))


def diff_hist(ax, series, colors, labels, rng, binw: float, density: bool) -> None:
    """Histogram(s) of shift differences within ``rng`` (one series filled, several as outlines), a line at 0;
    ``density``: y = % of each series."""
    from matplotlib.ticker import MaxNLocator

    edges = np.arange(rng[0], rng[1] + binw / 2, binw)
    for s, c, lab in zip(series, colors, labels, strict=False):
        v = s[(s >= rng[0]) & (s <= rng[1])]
        w = np.full(len(v), 100.0 / len(s)) if density else None
        if len(series) == 1:
            ax.hist(v, bins=edges, color=c, lw=0, weights=w, label=lab)
        else:
            ax.hist(v, bins=edges, histtype="step", color=c, lw=1.2, weights=w, label=lab)
    ax.axvline(0, color="black", lw=0.5)
    ax.set_xlim(*rng)
    ax.yaxis.set_major_locator(MaxNLocator(4))
    ax.xaxis.set_major_locator(MaxNLocator(5))


def structure_image(smiles: str, width_px: int = 1400, height_px: int = 1000) -> np.ndarray:
    """RGBA image of the 2D structure: black atoms and bonds (all text black), atom labels in the figure font,
    transparent background; for ``imshow`` in a figure panel."""
    import io

    from matplotlib.image import imread
    from rdkit import Chem
    from rdkit.Chem.Draw import rdMolDraw2D

    from hsqc_atlas.constants import paths as _paths

    mol = Chem.MolFromSmiles(smiles)
    d = rdMolDraw2D.MolDraw2DCairo(width_px, height_px)
    o = d.drawOptions()
    o.useBWAtomPalette()
    o.clearBackground = False
    o.bondLineWidth = 7
    o.minFontSize = 90
    o.padding = 0.02
    from matplotlib import font_manager

    from hsqc_atlas.constants.figures import FONT_FAMILY

    for ttf in sorted(_paths.FONT_DIR.glob("*.ttf")):
        font_manager.fontManager.addfont(str(ttf))
    o.fontFile = font_manager.findfont(font_manager.FontProperties(family=FONT_FAMILY))
    d.DrawMolecule(mol)
    d.FinishDrawing()
    return imread(io.BytesIO(d.GetDrawingText()), format="png")
