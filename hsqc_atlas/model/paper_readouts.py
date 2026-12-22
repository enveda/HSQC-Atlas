"""The numbers of the supplementary text and of Supplementary Table 1, from stored per-query tables.

``hsqc-model paper-readouts`` reads the folders ``hsqc-model paper-summary`` wrote for the validation rows and the
two test splits, and the split and spectrum tables of the paper's data root, and writes one report. Every read-out
is descriptive and was defined after the test splits were scored: nothing is scored here, and nothing may be chosen
from it.
"""

from pathlib import Path

import numpy as np
import pandas as pd

from hsqc_atlas.model import paths
from hsqc_atlas.model.constants import FP_BITS, SPLIT_TRAIN
from hsqc_atlas.model.data.splits import max_tanimoto_to_training
from hsqc_atlas.model.dereplicate import NOT_FOUND
from hsqc_atlas.model.evaluate import markdown_table
from hsqc_atlas.model.paper_section import RANKERS, SUMMARY_NAME, TABLES_FOLDER, binomial_p, summarise
from hsqc_atlas.model.reporting import report_header

ATLAS = "HSQC-Atlas"
MODEL = "fingerprint model"
VALIDATION, TEST_SCAFFOLD, TEST_RANDOM = "val_scaffold", "test_scaffold", "test_random"
# Read-out -> (manifest row, ranker), on a held-out split.
READOUTS = {
    "peak": ("ft_sim_raw", "peak matching"),
    "peak_corrected": ("ft_sim_corr", "peak matching"),
    "model_no_atlas": ("no_atlas_sim_corr", MODEL),
    "model": ("ft_sim_corr", MODEL),
    "model_seed1": ("ft_seed1_sim_corr", MODEL),
    "model_seed2": ("ft_seed2_sim_corr", MODEL),
    "paper": ("ft_paper", "combined"),
}
# The same for the known-compound queries.
KNOWN = {
    "peak": ("known_sim_raw", "peak matching"),
    "combined_simulated": ("known_sim_corr", "combined"),
    "paper": ("known_paper", "combined"),
}
#: Two peak lists of one compound are the same measurement deposited twice when the median distance from a peak
#: to the nearest peak of the other list is below this, in both directions (ppm of 1H; 13C divided by 10).
NEAR_DUPLICATE = 0.005
#: HSQC-Atlas adds a closer structural relative to a query when the Tanimoto similarity of its closest training
#: compound rises by at least this with the HSQC-Atlas spectra in the training set.
CLOSER_RELATIVE = 0.1
#: Similarities are 32-bit floats: a smaller change is no change, and a gain this close to a threshold reaches it.
SAME_SIMILARITY = 1e-6
RESAMPLES = 2000
SEED = 0
TOP_K = (1, 3, 5, 10)


class Folder:
    """The summary and the per-query tables of one folder written by ``hsqc-model paper-summary``."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.summary = pd.read_csv(folder / SUMMARY_NAME).set_index(["id", "ranker", "formula_source"])
        self._tables: dict[str, pd.DataFrame] = {}

    def value(self, row: str, ranker: str, k: int = 1, mass: str = "exact") -> float:
        return 100.0 * float(self.summary.loc[(row, ranker, mass), f"top{k}"])

    def table(self, row: str) -> pd.DataFrame:
        """The queries of one row with the exact molecular formula."""
        if row not in self._tables:
            table = pd.read_parquet(self.folder / TABLES_FOLDER / f"{row}.parquet")
            self._tables[row] = table[table["formula_source"] == "exact"]
        return self._tables[row]


def scaffold_clusters(data_root: Path) -> pd.DataFrame:
    """Per spectrum: the group a bootstrap resamples (its scaffold; a molecule without a ring is its own group)."""
    meta = pd.read_parquet(
        data_root / "processed" / paths.SPLITS_TABLE, columns=["spectrum_uid", "ik14", "scaffold"]
    ).set_index("spectrum_uid")
    meta["cluster"] = meta["scaffold"].where(meta["scaffold"].fillna("") != "", meta["ik14"])
    return meta[["cluster"]]


def queries(folder: Folder, readouts: dict[str, tuple[str, str]], clusters: pd.DataFrame) -> pd.DataFrame:
    """One row per query: source, number of candidates, scaffold group and a hit column per read-out and k."""
    first = folder.table(next(iter(readouts.values()))[0])
    frame = first.set_index("spectrum_uid")[["source", "n_candidates"]].copy()
    for name, (row, ranker) in readouts.items():
        rank = folder.table(row).set_index("spectrum_uid")[RANKERS[ranker]].reindex(frame.index)
        if rank.isna().any():
            raise ValueError(f"{row} does not have every query of {folder.folder}")
        for k in TOP_K:
            frame[f"{name}_{k}"] = (rank != NOT_FOUND) & (rank < k)
    frame = frame.join(clusters)
    if frame["cluster"].isna().any():
        raise ValueError(f"a query of {folder.folder} is not in the split table")
    return frame


def interval_values(frame: pd.DataFrame, first: str, second: str | None = None) -> tuple[float, float, float]:
    """Mean in % of a hit column (or of a difference of two) and its 95% interval from a bootstrap over scaffolds."""
    value = frame[first].astype(float) - (frame[second].astype(float) if second else 0.0)
    groups = pd.DataFrame({"sum": value, "n": 1.0}).groupby(frame["cluster"].to_numpy()).sum().to_numpy()
    rng = np.random.default_rng(SEED)
    picks = rng.integers(0, len(groups), size=(RESAMPLES, len(groups)))
    means = 100.0 * groups[picks, 0].sum(axis=1) / groups[picks, 1].sum(axis=1)
    low, high = np.percentile(means, [2.5, 97.5])
    return 100.0 * float(value.mean()), float(low), float(high)


def _pct(values: pd.Series) -> str:
    return f"{100.0 * values.mean():.1f}"


def _difference(frame: pd.DataFrame, first: str, second: str) -> str:
    mean, low, high = interval_values(frame, first, second)
    return f"{mean:.1f} ({low:.1f} to {high:.1f})"


def by_query_source(frames: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Top-1 accuracy of the fingerprint model fine-tuned without and with HSQC-Atlas, by the source of the query.

    The rows of ``test_scaffold`` are Supplementary Table 1 of the paper.
    """
    rows = []
    for split, frame in frames.items():
        for label, part in (
            ("HSQC-Atlas", frame[frame["source"] == ATLAS]),
            ("Other collections", frame[frame["source"] != ATLAS]),
        ):
            gained = int((part["model_1"] & ~part["model_no_atlas_1"]).sum())
            lost = int((~part["model_1"] & part["model_no_atlas_1"]).sum())
            seeds = [100.0 * part[f"{column}_1"].mean() for column in ("model", "model_seed1", "model_seed2")]
            rows.append(
                {
                    "split": split,
                    "test spectra from": label,
                    "n": f"{len(part):,}",
                    "top-1 without HSQC-Atlas (%)": _pct(part["model_no_atlas_1"]),
                    "top-1 with HSQC-Atlas (%)": _pct(part["model_1"]),
                    "difference in points (95% CI)": _difference(part, "model_1", "model_no_atlas_1"),
                    "only with / only without": f"{gained} / {lost}",
                    "p-value": f"{binomial_p(gained, lost):.2g}",
                    "with HSQC-Atlas, three seeds": f"{min(seeds):.1f} to {max(seeds):.1f}",
                }
            )
    return pd.DataFrame(rows)


def closest_training_similarity(test: pd.DataFrame, data_root: Path) -> pd.DataFrame:
    """Per query: Tanimoto similarity of the closest training compound, without and with HSQC-Atlas in training."""
    processed = data_root / "processed"
    spectra = pd.read_parquet(
        processed / paths.EXPERIMENTAL_TABLE, columns=["spectrum_uid", "ik14", "source", "fp_bits", "train_grade"]
    )
    split = pd.read_parquet(processed / paths.SPLITS_TABLE, columns=["spectrum_uid", "split"])
    spectra = spectra.merge(split, on="spectrum_uid", validate="one_to_one").set_index("spectrum_uid")
    training = spectra[(spectra["split"] == SPLIT_TRAIN) & spectra["train_grade"]]
    query_bits = list(spectra.loc[test.index, "fp_bits"])

    def closest(part: pd.DataFrame) -> np.ndarray:
        return max_tanimoto_to_training(query_bits, list(part.drop_duplicates("ik14")["fp_bits"]), FP_BITS)

    return pd.DataFrame(
        {"without_atlas": closest(training[training["source"] != ATLAS]), "with_atlas": closest(training)},
        index=test.index,
    )


def by_structural_relative(test: pd.DataFrame, similarity: pd.DataFrame) -> pd.DataFrame:
    """Top-1 accuracy without and with HSQC-Atlas, by whether it adds a closer training compound to the query."""
    gain = (similarity["with_atlas"] - similarity["without_atlas"]).reindex(test.index)
    closer = gain >= CLOSER_RELATIVE - SAME_SIMILARITY
    is_atlas = test["source"] == ATLAS
    rows = []
    for label, source in (("HSQC-Atlas", is_atlas), ("Other collections", ~is_atlas)):
        for relative, subset in (
            (f"closer by at least {CLOSER_RELATIVE:g}", closer),
            (f"not closer by {CLOSER_RELATIVE:g}", ~closer),
            ("of these, unchanged", gain <= SAME_SIMILARITY),
        ):
            part = test[source & subset]
            gained = int((part["model_1"] & ~part["model_no_atlas_1"]).sum())
            lost = int((~part["model_1"] & part["model_no_atlas_1"]).sum())
            rows.append(
                {
                    "test spectra from": label,
                    "closest training compound with HSQC-Atlas": relative,
                    "n": f"{len(part):,}",
                    "top-1 without HSQC-Atlas (%)": _pct(part["model_no_atlas_1"]),
                    "top-1 with HSQC-Atlas (%)": _pct(part["model_1"]),
                    "only with / only without": f"{gained} / {lost}",
                    "p-value": f"{binomial_p(gained, lost):.2g}",
                }
            )
    return pd.DataFrame(rows)


def combined_against_distance(frame: pd.DataFrame) -> pd.DataFrame:
    """The combined model minus the Hungarian distance against simulated spectra, per k, with its interval."""
    rows = [
        {
            "k": k,
            "Hungarian distance (%)": _pct(frame[f"peak_{k}"]),
            "combined model (%)": _pct(frame[f"paper_{k}"]),
            "difference in points (95% CI)": _difference(frame, f"paper_{k}", f"peak_{k}"),
        }
        for k in TOP_K
    ]
    return pd.DataFrame(rows)


def closest_other_spectrum(known: pd.DataFrame, data_root: Path) -> pd.DataFrame:
    """For each known-compound query: how close the closest other training spectrum of its compound is.

    Returns:
        ``deviation``: the larger of the two median distances from a peak to the nearest peak of the other spectrum
        (ppm of 1H, 13C divided by 10), for the closest other spectrum; ``other_publication``: another training
        spectrum of the compound comes from another source or another publication.
    """
    processed = data_root / "processed"
    spectra = pd.read_parquet(
        processed / paths.EXPERIMENTAL_TABLE,
        columns=["spectrum_uid", "ik14", "source", "reference_doi", "peaks_c", "peaks_h", "train_grade"],
    )
    split = pd.read_parquet(processed / paths.SPLITS_TABLE, columns=["spectrum_uid", "split"])
    spectra = spectra.merge(split, on="spectrum_uid").set_index("spectrum_uid")
    training = spectra[(spectra["split"] == "train") & spectra["train_grade"] & ~spectra.index.isin(known.index)]
    by_molecule = {ik14: group for ik14, group in training.groupby("ik14")}
    records = []
    for uid in known.index:
        query = spectra.loc[uid]
        points = np.column_stack([np.asarray(query["peaks_c"]) / 10.0, np.asarray(query["peaks_h"])])
        best, other_publication = np.inf, False
        for _, other in by_molecule[query["ik14"]].iterrows():
            reference = np.column_stack([np.asarray(other["peaks_c"]) / 10.0, np.asarray(other["peaks_h"])])
            distance = np.linalg.norm(points[:, None, :] - reference[None, :, :], axis=2)
            best = min(best, max(np.median(distance.min(axis=1)), np.median(distance.min(axis=0))))
            both_cited = pd.notna(query["reference_doi"]) and pd.notna(other["reference_doi"])
            other_publication |= other["source"] != query["source"] or (
                both_cited and other["reference_doi"] != query["reference_doi"]
            )
        records.append({"spectrum_uid": uid, "deviation": best, "other_publication": other_publication})
    return pd.DataFrame(records).set_index("spectrum_uid")


def known_compounds(known: pd.DataFrame, data_root: Path) -> pd.DataFrame:
    """Top-1 accuracy for the known-compound queries, with and without the measurements deposited twice."""
    known = known.join(closest_other_spectrum(known, data_root))
    duplicate = known["deviation"] < NEAR_DUPLICATE
    subsets = [
        ("all", known),
        ("a near-identical training spectrum of the same compound exists", known[duplicate]),
        ("no near-identical spectrum", known[~duplicate]),
        (
            "no near-identical spectrum, and another spectrum from another source or publication",
            known[~duplicate & known["other_publication"]],
        ),
    ]
    return pd.DataFrame(
        [
            {
                "known-compound queries": label,
                "n": f"{len(part):,}",
                "Hungarian distance, simulated spectra (%)": _pct(part["peak_1"]),
                "combined model, simulated references (%)": _pct(part["combined_simulated_1"]),
                "combined model (%)": _pct(part["paper_1"]),
            }
            for label, part in subsets
        ]
    )


def read_offset_compounds(path: Path) -> set[str]:
    """The compounds the offset was chosen on: a CSV with their first InChIKey block in the column ``ik14``.

    Raises:
        ValueError: without that column or without a compound in it.
    """
    table = pd.read_csv(path, dtype=str)
    if "ik14" not in table or table["ik14"].dropna().empty:
        raise ValueError(f"{path} needs a column `ik14` with the compounds the offset was chosen on")
    return set(table["ik14"].dropna())


def compounds_not_chosen_on(known: pd.DataFrame, ik14: pd.Series, chosen_on: set[str]) -> pd.DataFrame:
    """Top-1 accuracy for the known-compound queries, by whether the offset was chosen on their compound.

    Args:
        known: the known-compound queries, one row per ``spectrum_uid``.
        ik14: compound of each spectrum, by ``spectrum_uid``.
        chosen_on: the compounds of the queries the offset was chosen on.
    """
    seen = ik14.reindex(known.index).isin(chosen_on)
    rows = []
    for label, part in (("not chosen on", known[~seen]), ("chosen on", known[seen])):
        gained = int((part["paper_1"] & ~part["peak_1"]).sum())
        lost = int((~part["paper_1"] & part["peak_1"]).sum())
        rows.append(
            {
                "compounds the offset was": label,
                "n": f"{len(part):,}",
                "Hungarian distance, simulated spectra (%)": _pct(part["peak_1"]),
                "combined model (%)": _pct(part["paper_1"]),
                "only combined / only distance": f"{gained} / {lost}",
                "p-value": f"{binomial_p(gained, lost):.2g}",
            }
        )
    return pd.DataFrame(rows)


def incomplete_peak_lists(table_path: Path, validation: Folder) -> tuple[pd.DataFrame, int]:
    """The validation spectra that are not test-grade against the test-grade ones, top-1 / top-5 in %.

    ``table_path`` is the per-query table of ``hsqc-model dereplicate --splits val_scaffold_lowgrade
    --no-measured-references`` for the run of the row ``ft_sim_corr``.
    """
    table = pd.read_parquet(table_path)
    summary = summarise(table[table["formula_source"] == "exact"]).set_index("ranker")
    rows = [
        {
            "ranker": ranker,
            "incomplete peak lists": " / ".join(f"{100.0 * float(summary.loc[ranker, f'top{k}']):.1f}" for k in (1, 5)),
            "complete peak lists": " / ".join(f"{validation.value('ft_sim_corr', ranker, k):.1f}" for k in (1, 5)),
        }
        for ranker in ("peak matching", MODEL, "combined")
    ]
    return pd.DataFrame(rows), int(summary.loc["combined", "n"])


def write_readouts(
    folders: dict[str, Path],
    data_root: Path,
    output: Path,
    *,
    lowgrade_table: Path | None = None,
    offset_compounds: Path | None = None,
) -> Path:
    """Write the report of the read-outs.

    Args:
        folders: split name (``val_scaffold``, ``test_scaffold``, ``test_random``) to the folder that
            ``hsqc-model paper-summary`` wrote for the rows of that split.
        data_root: the data root of the paper data (its split and spectrum tables are read).
        output: the Markdown file to write.
        lowgrade_table: per-query table of the validation spectra with incomplete peak lists, if scored.
        offset_compounds: list of the compounds the offset was chosen on (``read_offset_compounds``), to read the
            known-compound accuracy on the others.
    """
    loaded = {name: Folder(folder) for name, folder in folders.items()}
    clusters = scaffold_clusters(data_root)
    frames = {name: queries(folder, READOUTS, clusters) for name, folder in loaded.items()}
    test, validation = frames[TEST_SCAFFOLD], loaded[VALIDATION]
    several = test[test["n_candidates"] > 1]
    known = queries(validation, KNOWN, clusters)
    summary = loaded[TEST_SCAFFOLD]
    seeds = [summary.value(row, MODEL) for row in ("ft_sim_corr", "ft_seed1_sim_corr", "ft_seed2_sim_corr")]
    parts = [
        report_header("The model section of the paper: supplementary read-outs", "hsqc-model paper-readouts"),
        "Exact molecular formula, top-1 unless stated. Intervals are 95% intervals from "
        f"{RESAMPLES:,} bootstrap resamples of the scaffolds (a compound without a ring is its own group), so "
        "spectra of one scaffold are not counted as independent. p-values are from an exact binomial test on the "
        "queries that only one of the two rankings places first. Every read-out was defined after the test splits "
        "were scored and is exploratory.",
        "## By the source of the query (Supplementary Table 1: the rows of `test_scaffold`)\n\n"
        "Fingerprint model, fine-tuned without (`no_atlas_sim_corr`) and with (`ft_sim_corr`) the HSQC-Atlas "
        "spectra.\n\n" + markdown_table(by_query_source(frames)),
        "## Closer structural relatives in HSQC-Atlas (`test_scaffold`)\n\n"
        "The closest training compound of a query is the one with the highest Tanimoto similarity (Morgan "
        "fingerprint), searched in the training set without and with HSQC-Atlas. Same two models as above.\n\n"
        + markdown_table(by_structural_relative(test, closest_training_similarity(test, data_root))),
        "## Combined model against the Hungarian distance, new scaffolds (`test_scaffold`)\n\n"
        "The Hungarian distance against simulated spectra (`ft_sim_raw`) and the combined model (`ft_paper`).\n\n"
        + markdown_table(combined_against_distance(test))
        + f"\n\nWithout the {len(test) - len(several):,} queries that have a single candidate ({len(several):,} "
        f"left), top-1: Hungarian distance {_pct(several['peak_1'])}%, combined model {_pct(several['paper_1'])}%."
        f"\n\nFingerprint model, top-1 of the three fine-tuning seeds: {min(seeds):.1f}% to {max(seeds):.1f}%. "
        "With the m/z of the protonated or deprotonated compound in place of the formula, combined model: "
        f"{summary.value('ft_paper', 'combined', 1, 'mz_positive'):.1f}% and "
        f"{summary.value('ft_paper', 'combined', 1, 'mz_negative'):.1f}%, against "
        f"{summary.value('ft_paper', 'combined'):.1f}% with the formula.",
        "## Known compounds without duplicated measurements\n\n"
        "A known-compound query is a held-out spectrum of a compound that has another training spectrum. Public "
        "collections hold some measurements twice: near-identical means that the median distance from a peak to "
        f"the nearest peak of the other spectrum is below {NEAR_DUPLICATE} ppm (1H; 13C divided by 10) in both "
        "directions.\n\n" + markdown_table(known_compounds(known, data_root)),
    ]
    if offset_compounds is not None:
        ik14 = pd.read_parquet(data_root / "processed" / paths.SPLITS_TABLE, columns=["spectrum_uid", "ik14"])
        table = compounds_not_chosen_on(
            known, ik14.set_index("spectrum_uid")["ik14"], read_offset_compounds(offset_compounds)
        )
        parts.append(
            "## Known compounds the offset was not chosen on\n\n"
            "The offset of the experimental references was chosen on an earlier build of the known-compound queries. "
            "The queries of compounds that were not in it had no part in that choice.\n\n" + markdown_table(table)
        )
    if TEST_RANDOM in loaded:
        random_test = loaded[TEST_RANDOM]
        parts.append(
            "## Random test set (`test_random`)\n\n"
            f"Top-1: Hungarian distance {random_test.value('ft_sim_raw', 'peak matching'):.1f}%, combined model "
            f"{random_test.value('ft_paper', 'combined'):.1f}%."
        )
    if lowgrade_table is not None:
        table, n = incomplete_peak_lists(lowgrade_table, validation)
        parts.append(
            "## Incomplete peak lists (validation spectra)\n\n"
            f"The {n:,} validation spectra that do not meet the criteria of a query, against those that do; "
            "simulated references with the shift correction, top-1 / top-5 in %.\n\n" + markdown_table(table)
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n\n".join(parts) + "\n")
    return output
