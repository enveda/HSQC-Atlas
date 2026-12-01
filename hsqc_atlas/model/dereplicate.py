"""Score dereplication with a mass: is the true structure found among the library structures that fit it?

It runs the same code as ``hsqc-model predict``
with a mass (``Predictor.rank_by_mass``) and reports three rankers side by side: peak matching alone, the
fingerprint head alone, and both combined. It also asks whether the top hit can be trusted: the distance
of the top hit is compared between queries whose true structure is in the library and the same queries
with the true structure taken out.
"""

import logging
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pandas as pd

from hsqc_atlas.model import paths
from hsqc_atlas.model.chem import tanimoto_bits
from hsqc_atlas.model.constants import SPLIT_KNOWN_HOLDOUT
from hsqc_atlas.model.data.splits import known_compound_holdout
from hsqc_atlas.model.data.store import Library, SpectrumSet, load_experimental
from hsqc_atlas.model.evaluate import (
    FORMULA_SOURCES,
    experimental_queries,
    markdown_table,
)
from hsqc_atlas.model.inference import (
    DEFAULT_PEAK_WEIGHT,
    MassRanking,
    Predictor,
    combine_peak_and_fingerprint,
    resolve_checkpoint,
)
from hsqc_atlas.model.mass import DEFAULT_PPM, MassWindows, adducts_of

LOGGER = logging.getLogger(__name__)
#: Peak weight of the reports whose file name carries no weight (see ``report_stem``).
PLAIN_NAME_PEAK_WEIGHT = 0.5

NOT_FOUND = -1
RANKERS = ("peak matching", "fingerprint head", "combined")
DISTANCE_THRESHOLDS = (0.2, 0.3, 0.4, 0.5, 0.6, 0.8)
#: Top hits by what is true about them; the last one is the same query with the true structure taken out.
TOP_CORRECT, TOP_WRONG, TOP_ABSENT = (
    "top hit is the true structure",
    "top hit is wrong",
    "true structure not in library",
)


def _position(order: np.ndarray, target: int) -> int:
    found = np.flatnonzero(order == target)
    return int(found[0]) if len(found) else NOT_FOUND


def tops_agree(peak_distance: np.ndarray, fingerprint_score: np.ndarray) -> bool:
    """Whether peak matching alone and the fingerprint head alone put the same candidate first."""
    has_distance = np.isfinite(peak_distance)
    if not has_distance.any():
        return False
    return int(np.argmin(np.where(has_distance, peak_distance, np.inf))) == int(np.argmax(fingerprint_score))


def ranks_of_truth(ranking: MassRanking, truth_row: int) -> dict[str, int]:
    """Rank of the true structure for each ranker, 0 is first; NOT_FOUND when it cannot be returned."""
    here = _position(ranking.rows, truth_row)
    if here == NOT_FOUND:
        return dict.fromkeys(RANKERS, NOT_FOUND)
    has_distance = np.isfinite(ranking.peak_distance)
    by_peak = np.argsort(np.where(has_distance, ranking.peak_distance, np.inf), kind="stable")
    by_fingerprint = np.argsort(-ranking.fingerprint_score, kind="stable")
    return {
        "peak matching": _position(by_peak, here) if has_distance[here] else NOT_FOUND,
        "fingerprint head": _position(by_fingerprint, here),
        "combined": here,
    }


def top_hits(ranking: MassRanking) -> dict[str, int]:
    """Library row of the first candidate of each ranker; NOT_FOUND when the ranker returns nothing."""
    if not len(ranking.rows):
        return dict.fromkeys(RANKERS, NOT_FOUND)
    has_distance = np.isfinite(ranking.peak_distance)
    by_peak = int(np.argmin(np.where(has_distance, ranking.peak_distance, np.inf))) if has_distance.any() else None
    return {
        "peak matching": int(ranking.rows[by_peak]) if by_peak is not None else NOT_FOUND,
        "fingerprint head": int(ranking.rows[int(np.argmax(ranking.fingerprint_score))]),
        "combined": int(ranking.rows[0]),
    }


def top_hit_columns(tops: list[dict[str, int]], truth_rows: np.ndarray, library: Library) -> pd.DataFrame:
    """Per query and ranker: the ``ik14`` of the top hit and its Tanimoto similarity to the true structure.

    The similarity is of the library fingerprints, 1.0 when the top hit is the true structure. It is NaN when
    the ranker returns nothing or the library does not have the true structure. It says how close a wrong top
    hit is.
    """
    ik14 = library.table["ik14"].to_numpy()
    columns: dict[str, list[object]] = {}
    for name in RANKERS:
        key = name.replace(" ", "_")
        rows = [top[name] for top in tops]
        columns[f"top_ik14_{key}"] = [ik14[row] if row != NOT_FOUND else None for row in rows]
        columns[f"top_tanimoto_{key}"] = [
            tanimoto_bits(library.fingerprints.row(row), library.fingerprints.row(int(truth)))
            if row != NOT_FOUND and truth >= 0
            else np.nan
            for row, truth in zip(rows, truth_rows, strict=True)
        ]
    return pd.DataFrame(columns)


def score_queries(
    predictor: Predictor,
    peak_lists: list[np.ndarray],
    solvent_ids: np.ndarray,
    truth_rows: np.ndarray,
    accepted: list[frozenset[str] | MassWindows],
    *,
    peak_weight: float = DEFAULT_PEAK_WEIGHT,
    batch_size: int = 64,
) -> pd.DataFrame:
    """One row per query: rank of the truth for every ranker, and what the top hit looks like.

    ``truth_rows`` holds the library row of each true structure, or -1 when the library does not have it.
    The ``absent_*`` columns describe the top hit of the same query with the true structure taken out
    of the candidates. ``top_ik14_*`` and ``top_tanimoto_*`` name the top hit of each ranker and its
    similarity to the true structure (``top_hit_columns``).
    """
    records, tops = [], []
    for start in range(0, len(peak_lists), batch_size):
        stop = min(start + batch_size, len(peak_lists))
        rankings = predictor.rank_by_mass(
            peak_lists[start:stop], solvent_ids[start:stop], accepted[start:stop], peak_weight=peak_weight
        )
        for ranking, truth in zip(rankings, truth_rows[start:stop], strict=True):
            records.append(_record(ranking, int(truth), peak_weight))
            tops.append(top_hits(ranking))
        LOGGER.info("ranked %s of %s queries", stop, len(peak_lists))
    return pd.concat([pd.DataFrame(records), top_hit_columns(tops, truth_rows, predictor.library)], axis=1)


def _record(ranking: MassRanking, truth: int, peak_weight: float) -> dict[str, object]:
    """What one ranking says about one query; ``truth`` is the library row of its structure, or -1."""
    ranks = ranks_of_truth(ranking, truth)
    here = _position(ranking.rows, truth)
    record: dict[str, object] = {
        "truth_in_library": bool(truth >= 0),
        "n_candidates": len(ranking.rows),
        "truth_has_reference": bool(here != NOT_FOUND and np.isfinite(ranking.peak_distance[here])),
        **{f"rank_{name.replace(' ', '_')}": rank for name, rank in ranks.items()},
        "top_distance": float(ranking.peak_distance[0]) if len(ranking.rows) else np.nan,
        "top_correct": bool(len(ranking.rows) and ranking.rows[0] == truth),
        "rankers_agree": tops_agree(ranking.peak_distance, ranking.fingerprint_score),
    }
    # The same query when the true structure has no reference spectrum: its peak
    # distance is taken away and the candidates are combined again. Peak matching alone cannot return it then,
    # and the fingerprint head ranks it unchanged.
    record["rank_combined_without_reference"] = NOT_FOUND
    if here != NOT_FOUND:
        distance = np.array(ranking.peak_distance, dtype=np.float64)
        distance[here] = np.nan
        rescored = combine_peak_and_fingerprint(distance, ranking.fingerprint_score, peak_weight)
        record["rank_combined_without_reference"] = _position(np.argsort(-rescored, kind="stable"), here)
    others = ranking.rows != truth
    record["absent_top_distance"] = np.nan
    record["absent_rankers_agree"] = False
    if others.any():
        distance, fingerprint = ranking.peak_distance[others], ranking.fingerprint_score[others]
        best = int(np.argmax(combine_peak_and_fingerprint(distance, fingerprint, peak_weight)))
        record["absent_top_distance"] = float(distance[best])
        record["absent_rankers_agree"] = tops_agree(distance, fingerprint)
    return record


def _wilson(hits: int, n: int) -> str:
    if n == 0:
        return ""
    z, p = 1.96, hits / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return f"{centre - half:.3f}-{centre + half:.3f}"


def accuracy_table(table: pd.DataFrame, groups: dict[str, np.ndarray] | None = None) -> pd.DataFrame:
    """Top-1, top-5 and top-10 of every ranker, for all queries and for each named subset."""
    groups = {"all": np.ones(len(table), dtype=bool), **(groups or {})}
    rows = []
    for label, mask in groups.items():
        part = table[mask]
        for ranker in RANKERS:
            ranks = part[f"rank_{ranker.replace(' ', '_')}"]
            found = ranks >= 0
            rows.append(
                {
                    "queries": label,
                    "n": len(part),
                    "ranker": ranker,
                    "top1": float((found & (ranks < 1)).mean()) if len(part) else np.nan,
                    "top1_ci": _wilson(int((found & (ranks < 1)).sum()), len(part)),
                    "top5": float((found & (ranks < 5)).mean()) if len(part) else np.nan,
                    "top10": float((found & (ranks < 10)).mean()) if len(part) else np.nan,
                }
            )
    return pd.DataFrame(rows)


def top_hit_distances(table: pd.DataFrame) -> dict[str, np.ndarray]:
    """Peak-matching distance of the top hit, by what is true about it. NaN: the hit has no reference spectrum."""
    present = table[table["truth_in_library"]]
    absent = table.loc[~table["truth_in_library"], "top_distance"]
    return {
        TOP_CORRECT: present.loc[present["top_correct"], "top_distance"].to_numpy(),
        TOP_WRONG: present.loc[~present["top_correct"], "top_distance"].to_numpy(),
        TOP_ABSENT: np.concatenate([present["absent_top_distance"].to_numpy(), absent.to_numpy()]),
    }


def separation(better: np.ndarray, worse: np.ndarray) -> float:
    """Probability that a hit from ``better`` has a smaller distance than one from ``worse`` (0.5 is chance)."""
    better, worse = better[np.isfinite(better)], worse[np.isfinite(worse)]
    if len(better) == 0 or len(worse) == 0:
        return float("nan")
    smaller = (better[:, None] < worse[None, :]).sum() + 0.5 * (better[:, None] == worse[None, :]).sum()
    return float(smaller / (len(better) * len(worse)))


def top_hit_tables(table: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, float, float]:
    """How well the top hit's peak-matching distance tells a true hit from the rest.

    Returns:
        (distance quantiles per kind of top hit, share of each kind at or below each threshold,
        separation of true hits from wrong ones, separation of true hits from "not in library")
    """
    kinds = top_hit_distances(table)
    quantiles, thresholds = [], []
    for kind, values in kinds.items():
        finite = values[np.isfinite(values)]
        quantiles.append(
            {
                "top hit": kind,
                "n": len(values),
                "with a reference spectrum": float(np.isfinite(values).mean()) if len(values) else np.nan,
                **{
                    f"distance p{q}": float(np.quantile(finite, q / 100)) if len(finite) else np.nan
                    for q in (10, 50, 90)
                },
            }
        )
    for threshold in DISTANCE_THRESHOLDS:
        thresholds.append(
            {
                "distance at or below": threshold,
                # A hit without a reference spectrum has no distance and is never accepted.
                **{
                    kind: float((values <= threshold).mean()) if len(values) else np.nan
                    for kind, values in kinds.items()
                },
            }
        )
    return (
        pd.DataFrame(quantiles),
        pd.DataFrame(thresholds),
        separation(kinds[TOP_CORRECT], kinds[TOP_WRONG]),
        separation(kinds[TOP_CORRECT], kinds[TOP_ABSENT]),
    )


def agreement_table(table: pd.DataFrame) -> pd.DataFrame:
    """When peak matching and the fingerprint head name the same top hit: how often, and how often it is right."""
    present = table[table["truth_in_library"]]
    agreed = present[present["rankers_agree"]]
    absent_agree = np.concatenate(
        [present["absent_rankers_agree"].to_numpy(), table.loc[~table["truth_in_library"], "rankers_agree"].to_numpy()]
    )
    return pd.DataFrame(
        [
            {
                "queries": "true structure in the library",
                "n": len(present),
                "rankers agree on the top hit": float(present["rankers_agree"].mean()) if len(present) else np.nan,
                "top hit right when they agree": float(agreed["top_correct"].mean()) if len(agreed) else np.nan,
                "top hit right when they disagree": float(present.loc[~present["rankers_agree"], "top_correct"].mean())
                if (~present["rankers_agree"]).any()
                else np.nan,
            },
            {
                "queries": "true structure not in library",
                "n": len(absent_agree),
                "rankers agree on the top hit": float(absent_agree.mean()) if len(absent_agree) else np.nan,
                "top hit right when they agree": 0.0,
                "top hit right when they disagree": 0.0,
            },
        ]
    )


def describe_source(formula_source: str, ppm: float) -> str:
    if formula_source == "exact":
        return "exact formula of the true structure"
    allowed = adducts_of(formula_source.removeprefix("mz_"))
    return f"m/z of the true structure as {allowed[0]}, read as any of {', '.join(allowed)} within {ppm:g} ppm"


def top_hit_section(table: pd.DataFrame) -> str:
    quantiles, thresholds, from_wrong, from_absent = top_hit_tables(table)
    return (
        "Can the top hit be trusted? The peak-matching distance of the top hit (0 is a perfect match, 2 the worst), by "
        'what is true about it. "True structure not in library" is every query once more with its true structure '
        "taken out of the candidates, plus the queries whose structure the library never had.\n\n"
        + markdown_table(quantiles)
        + f"\n\nA true top hit has a smaller distance than a wrong one with probability {from_wrong:.3f}, and "
        f"a smaller one than the top hit of a query whose structure is not in the library with probability "
        f"{from_absent:.3f} (0.5 would be chance).\n\n"
        "Share of top hits accepted at each distance threshold. A hit without a reference spectrum has no distance "
        "and is not accepted.\n\n" + markdown_table(thresholds) + "\n\n"
        "Agreement of the two rankers as a signal: does peak matching alone name the same top hit as the fingerprint "
        "head alone?\n\n" + markdown_table(agreement_table(table))
    )


def report_stem(
    run_name: str,
    split: str,
    peak_weight: float,
    shift_correction: bool,
    *,
    measured_references: bool = True,
    peak_distance: str = "assignment",
    measured_offset: float = 0.0,
) -> str:
    """File name of a dereplication report, which names the ranking.

    The plain name is the ranking without the shift correction at a peak weight of 0.5. The default ranking
    (corrected, ``DEFAULT_PEAK_WEIGHT``) is ``..._shift_corrected_weight_0.7``. A ranking against the simulated
    references alone ends in ``_simulated_references``, one with another peak-matching distance than ours in
    ``_<name>_distance``, one with an offset on the measured references in ``_measured_offset_<value>``.
    """
    stem = f"dereplication_{run_name}_{split}"
    if shift_correction:
        stem += "_shift_corrected"
    if peak_weight != PLAIN_NAME_PEAK_WEIGHT:
        stem += f"_weight_{peak_weight:g}"
    if not measured_references:
        stem += "_simulated_references"
    if peak_distance != "assignment":
        stem += f"_{peak_distance}_distance"
    if measured_offset:
        stem += f"_measured_offset_{measured_offset:g}"
    return stem


def _run_name(run: str) -> str:
    return Path(run).name if Path(run).is_dir() else (Path(run).parent.name if Path(run).is_file() else str(run))


def _source_groups(meta: pd.DataFrame) -> dict[str, np.ndarray]:
    """The queries by where their spectrum comes from; empty when the table does not say."""
    if "source" not in meta or "is_picked_list" not in meta:
        return {}
    origin = meta["source"].where(~meta["is_picked_list"], "picked lists")
    return {f"source: {name}": (origin == name).to_numpy() for name in sorted(origin.unique())}


def _shift_correction_sentence(shift_correction: bool) -> str:
    if shift_correction:
        return (
            " The simulated reference spectra are moved by the stored shift correction for the solvent of each "
            "query (`--shift-correction`, fitted by `hsqc-model fit-shift-correction`); measured reference spectra "
            "are not."
        )
    return " The simulated reference spectra are compared as they are (`--no-shift-correction`)."


def known_holdout_queries(experimental: SpectrumSet, fraction: float) -> SpectrumSet:
    """The table with the spectra a run held out as known-compound queries relabelled as ``known_holdout``.

    Those are training spectra the run did not train on, of molecules it knows from another spectrum
    (``splits.known_compound_holdout``). The reference set of such a run leaves them out
    (``MeasuredSelection.known_holdout_fraction``), so a query never meets itself and still finds the other
    measured spectra of its molecule.

    Raises:
        ValueError: for a run that held nothing out; it trained on every such spectrum.
    """
    if fraction <= 0:
        raise ValueError(
            f"this run has no known-compound hold-out (data.known_holdout_fraction is 0), so {SPLIT_KNOWN_HOLDOUT!r} "
            "cannot score it"
        )
    held_out = known_compound_holdout(experimental.meta, fraction)
    split = experimental.meta["split"].astype(object).where(~held_out, SPLIT_KNOWN_HOLDOUT)
    return SpectrumSet(experimental.meta.assign(split=split), experimental.peaks_c, experimental.peaks_h)


def dereplication_report(
    run: str,
    split: str,
    *,
    formula_sources: Sequence[str] = FORMULA_SOURCES,
    ppm: float = DEFAULT_PPM,
    peak_weight: float | None = None,
    shift_correction: bool = True,
    device: str = "auto",
    limit: int | None = None,
    measured_references: bool = True,
    peak_distance: str = "assignment",
    measured_offset: float = 0.0,
) -> Path:
    """Score one experimental split with a mass and write the report and the per-query table.

    The file name says what the query was, whether the references were corrected and which peak weight was used
    (``report_stem``), so two rankings never share a report.

    Args:
        peak_weight: share of peak matching; None is ``DEFAULT_PEAK_WEIGHT``.
        measured_references: False ranks against the simulated references alone, to measure what the measured
            references add for a compound the training data has.
        measured_offset: added to the distance of a measured reference (``baseline.combine_reference_kinds``);
            the report name ends in ``_measured_offset_<value>``.
        peak_distance: ``published`` compares with the modified Hungarian distance of NMR molecular networking
            (``peaks.published_hungarian_distance``). Read the peak-matching rows of such a report: the combined
            ranking mixes a distance its weight was not chosen for.
    """
    peak_weight = DEFAULT_PEAK_WEIGHT if peak_weight is None else peak_weight
    experimental = load_experimental()
    predictor = Predictor.load(
        run,
        device=device,
        use_decoder=False,
        peak_matching=True,
        shift_correction=shift_correction,
        measured_references=measured_references,
        peak_distance=peak_distance,
        measured_offset=measured_offset,
    )
    predictor.measured.check_held_out(split)
    library = predictor.library
    references = predictor.measured.describe() if measured_references else "no measured spectrum"
    if split == SPLIT_KNOWN_HOLDOUT:
        experimental = known_holdout_queries(experimental, predictor.measured.known_holdout_fraction)
    run_name = _run_name(run)
    parts = [
        f"# Dereplication of `{split}` with `{run_name}`\n\n"
        f"Checkpoint `{resolve_checkpoint(run)}`. For each spectrum the library structures that fit its mass are "
        "ranked by peak matching against the reference spectra (every simulated spectrum plus "
        f"{references}), by the fingerprint head, and by both with a peak weight of {peak_weight:g} "
        "(`Predictor.rank_by_mass`, the code behind `hsqc-model predict --mz`). Peak matching alone cannot return a "
        "structure that has no reference spectrum. Nothing was tuned on this split. `top1_ci` is a 95% Wilson "
        "interval."
        + _shift_correction_sentence(shift_correction)
        + (
            " **The peak-matching distance is the modified Hungarian distance of NMR molecular networking with its "
            "published parameters** (`peaks.published_hungarian_distance`), not ours: read the peak-matching rows; "
            "the peak weight and the distance thresholds below were chosen for our distance."
            if peak_distance == "published"
            else ""
        )
        + (
            f" A measured reference counts with {measured_offset:g} added to its distance "
            "(`baseline.combine_reference_kinds`)."
            if measured_offset
            else ""
        )
    ]
    tables = []
    for source in formula_sources:
        queries = experimental_queries(
            experimental, split, library, limit, with_formula=True, formula_source=source, ppm=ppm
        )
        truth_rows = library.rows_for(queries.meta["ik14"].to_numpy())
        table = score_queries(
            predictor,
            queries.peak_lists,
            queries.meta["solvent_id"].to_numpy(),
            truth_rows,
            queries.formulas,
            peak_weight=peak_weight,
        )
        meta = queries.meta.reset_index(drop=True)
        has_reference = table["truth_has_reference"].to_numpy()
        groups = {
            "true structure has a reference spectrum": has_reference,
            "true structure has no reference spectrum": ~has_reference,
        }
        groups |= _source_groups(meta)
        parts.append(
            f"## Mass known as: {describe_source(source, ppm)}\n\n"
            f"Median number of candidates: {int(table['n_candidates'].median())}.\n\n"
            + markdown_table(accuracy_table(table, groups))
            + "\n\n"
            + top_hit_section(table)
        )
        keep = [column for column in ("spectrum_uid", "ik14", "source", "is_picked_list") if column in meta]
        tables.append(pd.concat([meta[keep], table], axis=1).assign(formula_source=source))
    stem = report_stem(
        run_name,
        split,
        peak_weight,
        shift_correction,
        measured_references=measured_references,
        peak_distance=peak_distance,
        measured_offset=measured_offset,
    )
    report = paths.reports_dir() / f"{stem}.md"
    report.write_text("\n\n".join(parts) + "\n")
    pd.concat(tables, ignore_index=True).to_parquet(report.with_suffix(".parquet"), index=False)
    LOGGER.info("wrote %s", report)
    return report
