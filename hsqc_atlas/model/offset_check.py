"""The offset of the experimental references, chosen without the queries its accuracy is read on.

The combined model adds ``measured_offset`` to the distance of an experimental reference spectrum
(``baseline.combine_reference_kinds``). The paper's value was chosen on the known-compound queries together with
``val_scaffold``, so the accuracy for known compounds is read on queries that helped to choose it.
``hsqc-model offset-check`` measures what that is worth: it ranks both query sets with every offset of a grid, then
chooses the offset on a random half of the known-compound queries plus ``val_scaffold`` and reads the accuracy on the
other half. No test split is scored.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from hsqc_atlas.model import paths
from hsqc_atlas.model.baseline import combine_reference_kinds
from hsqc_atlas.model.constants import DEFAULT_PEAK_WEIGHT, SPLIT_KNOWN_HOLDOUT, SPLIT_VAL_SCAFFOLD
from hsqc_atlas.model.data.store import load_experimental
from hsqc_atlas.model.dereplicate import known_holdout_queries
from hsqc_atlas.model.evaluate import experimental_queries, markdown_table
from hsqc_atlas.model.inference import Predictor, combine_peak_and_fingerprint
from hsqc_atlas.model.reporting import report_header

LOGGER = logging.getLogger(__name__)

#: Offsets that are compared, in units of the Hungarian distance (0 to 2).
OFFSETS = (0.0, 0.02, 0.04, 0.06, 0.08, 0.1, 0.12, 0.15, 0.2, 0.25, 0.3, 0.4, 0.6)
#: The offset of the paper's combined model.
PAPER_OFFSET = 0.1
RESAMPLES = 200
SEED = 0
BATCH = 64


@dataclass(frozen=True)
class SplitHalf:
    """Top-1 accuracy (%) for known compounds with the offset chosen on the other half of the queries."""

    mean: float
    low: float
    high: float
    #: Offset -> share of the choices that picked it.
    chosen: dict[float, float]


def rank_with_offsets(
    simulated: np.ndarray, measured: np.ndarray, fingerprint: np.ndarray, truth: int, offsets: Sequence[float]
) -> list[int]:
    """Rank of the candidate ``truth`` (0 is first) in the combined ranking with each offset.

    Args:
        simulated: distance of each candidate to its simulated reference, NaN without one.
        measured: the same for its closest experimental reference.
        fingerprint: score of the fingerprint model per candidate.
        truth: position of the true structure among the candidates.

    Candidates with the same score keep the order they are given in, as in ``Predictor.rank_by_mass``, so they have to
    be in library order.
    """
    ranks = []
    for offset in offsets:
        distance = combine_reference_kinds(simulated, measured, offset)
        score = combine_peak_and_fingerprint(distance, fingerprint, DEFAULT_PEAK_WEIGHT)
        order = np.argsort(-score, kind="stable")
        ranks.append(int(np.flatnonzero(order == truth)[0]))
    return ranks


def score_offsets(run: str, *, offsets: Sequence[float] = OFFSETS, device: str = "auto") -> pd.DataFrame:
    """Rank of the true structure per query and offset, for the known-compound queries and ``val_scaffold``.

    ``run`` is the fine-tune with a known-compound hold-out; the data root has to hold the shift correction that was
    fitted without those queries. The mass is known as the exact molecular formula.

    Returns:
        ``split``, ``spectrum_uid`` and one column per offset (its value as the name).
    """
    predictor = Predictor.load(run, device=device, use_decoder=False, peak_matching=True)
    experimental = load_experimental()
    fraction = predictor.measured.known_holdout_fraction
    parts = []
    for split, spectra in (
        (SPLIT_KNOWN_HOLDOUT, known_holdout_queries(experimental, fraction)),
        (SPLIT_VAL_SCAFFOLD, experimental),
    ):
        predictor.measured.check_held_out(split)
        queries = experimental_queries(spectra, split, predictor.library, None, with_formula=True)
        truth_rows = predictor.library.rows_for(queries.meta["ik14"].to_numpy())
        solvents = queries.meta["solvent_id"].to_numpy()
        ranks = []
        logits = np.concatenate(
            [
                predictor.fingerprint_logits(queries.peak_lists[start : start + BATCH], solvents[start : start + BATCH])
                for start in range(0, len(queries.peak_lists), BATCH)
            ]
        )
        for query, peaks in enumerate(queries.peak_lists):
            # The candidates and scores of `Predictor.rank_by_mass`, with the distances kept apart by kind.
            rows = predictor.library.rows_matching(queries.formulas[query])
            fingerprint = np.asarray(predictor.library.csr[rows].dot(logits[query])).ravel()
            simulated, measured = predictor.reference.distances_by_kind(peaks, rows, int(solvents[query]))
            truth = int(np.flatnonzero(rows == truth_rows[query])[0])
            ranks.append(rank_with_offsets(simulated, measured, fingerprint, truth, offsets))
        table = pd.DataFrame(ranks, columns=list(offsets))
        table.insert(0, "spectrum_uid", queries.meta["spectrum_uid"].to_numpy())
        table.insert(0, "split", split)
        parts.append(table)
        LOGGER.info("ranked %s queries of %s with %s offsets", len(table), split, len(offsets))
    return pd.concat(parts, ignore_index=True)


def split_half(known: np.ndarray, validation: np.ndarray, offsets: Sequence[float]) -> SplitHalf:
    """Accuracy for known compounds when the offset is chosen on one half of the queries and read on the other.

    The rule: the offset with the best mean of the two top-1 accuracies, known compounds (the choosing half) and
    ``val_scaffold``; a tie goes to the smaller offset. Each of the ``RESAMPLES`` random splits uses both halves once
    for choosing and once for reading.

    Args:
        known: (known-compound queries, offsets), true where the correct structure is first.
        validation: the same for ``val_scaffold``.
        offsets: the offsets of the columns, in increasing order.
    """
    rng = np.random.default_rng(SEED)
    known = known.astype(float)
    new_scaffolds = validation.mean(axis=0)
    accuracies, chosen = [], []
    for _ in range(RESAMPLES):
        half = rng.permutation(len(known)) % 2
        hits = 0.0
        for reading in (0, 1):
            objective = known[half != reading].mean(axis=0) + new_scaffolds
            best = int(np.argmax(np.round(objective, 9)))
            chosen.append(offsets[best])
            hits += known[half == reading, best].sum()
        accuracies.append(100.0 * hits / len(known))
    low, high = np.percentile(accuracies, [2.5, 97.5])
    shares = pd.Series(chosen).value_counts(normalize=True).sort_index()
    return SplitHalf(
        float(np.mean(accuracies)), float(low), float(high), {float(k): float(v) for k, v in shares.items()}
    )


def write_offset_check(run: str, *, device: str = "auto") -> Path:
    """Score the offsets with ``run`` and write ``offset_check.md`` and its per-query table to the reports folder."""
    table = score_offsets(run, device=device)
    known = table.loc[table["split"] == SPLIT_KNOWN_HOLDOUT, list(OFFSETS)].to_numpy()
    validation = table.loc[table["split"] == SPLIT_VAL_SCAFFOLD, list(OFFSETS)].to_numpy()
    result = split_half(known < 1, validation < 1, OFFSETS)
    sweep = pd.DataFrame(
        [
            {
                "offset": f"{offset:g}",
                "known compounds, top-1 (%)": f"{100.0 * (known[:, i] < 1).mean():.1f}",
                "known compounds, top-5 (%)": f"{100.0 * (known[:, i] < 5).mean():.1f}",
                "new scaffolds, top-1 (%)": f"{100.0 * (validation[:, i] < 1).mean():.1f}",
                "new scaffolds, top-5 (%)": f"{100.0 * (validation[:, i] < 5).mean():.1f}",
            }
            for i, offset in enumerate(OFFSETS)
        ]
    )
    chosen = ", ".join(f"{offset:g} ({100.0 * share:.0f}%)" for offset, share in result.chosen.items())
    fixed = 100.0 * (known[:, OFFSETS.index(PAPER_OFFSET)] < 1).mean()
    path = paths.reports_dir() / "offset_check.md"
    parts = [
        report_header("The offset of the experimental references", f"hsqc-model offset-check --run {run}"),
        f"Combined model, exact molecular formula: {len(known):,} known-compound queries and {len(validation):,} "
        "queries of `val_scaffold` (new scaffolds). No test split is scored.",
        "## Offset chosen on one half of the known-compound queries, read on the other\n\n"
        f"Top-1 for known compounds: {result.mean:.1f}% (mean of {RESAMPLES} random splits; 95% of them between "
        f"{result.low:.1f}% and {result.high:.1f}%), against {fixed:.1f}% with the offset fixed at {PAPER_OFFSET:g}. "
        "The offset with the best mean of the two top-1 accuracies is chosen, the smaller one on a tie. "
        f"Offsets chosen: {chosen}.",
        "## Every offset\n\n" + markdown_table(sweep),
    ]
    path.write_text("\n\n".join(parts) + "\n")
    table.rename(columns=str).to_parquet(path.with_suffix(".parquet"), index=False)
    LOGGER.info("wrote %s", path)
    return path
