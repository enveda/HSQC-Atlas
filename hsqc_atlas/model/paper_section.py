"""The numbers behind the figure of the model section of the paper, from stored per-query tables.

A manifest lists the scored rows of the section: which run, in which data root (the root decides the shift
correction), on which split and with which options of ``hsqc-model dereplicate``. ``build_summary`` copies the
per-query table of every row next to the manifest and writes one tidy summary of them. The figure reads only
those files, so no number in it is typed by hand and every panel can be drawn again without a model.
"""

import logging
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import yaml
from pydantic import BaseModel, Field

from hsqc_atlas.model import paths
from hsqc_atlas.model.constants import DEFAULT_PEAK_WEIGHT, SPLIT_VAL_SCAFFOLD
from hsqc_atlas.model.dereplicate import NOT_FOUND, report_stem

LOGGER = logging.getLogger(__name__)

#: Name in the summary of each ranked list of a per-query table. ``combined, no reference`` is the combined
#: ranking with the reference spectrum of the true structure taken out.
RANKERS = {
    "peak matching": "rank_peak_matching",
    "fingerprint model": "rank_fingerprint_head",
    "combined": "rank_combined",
    "combined, no reference": "rank_combined_without_reference",
}
CHANCE = "chance"
TOP_K = (1, 3, 5, 10)
TABLES_FOLDER = "tables"
SUMMARY_NAME = "summary.csv"


class Row(BaseModel):
    """One scored row of the section: a per-query table of ``hsqc-model dereplicate`` and what it stands for."""

    id: str = Field(pattern=r"^[a-z0-9_]+$")
    label: str
    run: str
    root: str  # data root the row was scored in; its ``reports`` folder holds the table
    split: str = SPLIT_VAL_SCAFFOLD
    shift_correction: bool = True
    measured_references: bool = True
    peak_distance: str = "assignment"
    measured_offset: float = 0.0
    peak_weight: float = DEFAULT_PEAK_WEIGHT
    #: Free columns of the summary, e.g. the share of measured molecules, the seed, the experiment.
    tags: dict[str, str | float | int | bool] = {}

    def table_path(self, base: Path) -> Path:
        stem = report_stem(
            self.run,
            self.split,
            self.peak_weight,
            self.shift_correction,
            measured_references=self.measured_references,
            peak_distance=self.peak_distance,
            measured_offset=self.measured_offset,
        )
        return base / self.root / "reports" / f"{stem}.parquet"


class Manifest(BaseModel):
    rows: list[Row]


def load_manifest(path: Path) -> Manifest:
    """Read the manifest.

    Raises:
        ValueError: when two rows share an id; the second would replace the table of the first.
    """
    manifest = Manifest(**yaml.safe_load(path.read_text()))
    ids = [row.id for row in manifest.rows]
    repeated = sorted({i for i in ids if ids.count(i) > 1})
    if repeated:
        raise ValueError(f"rows of {path} share an id: {repeated}")
    return manifest


def wilson_interval(hits: int, n: int, z: float = 1.959964) -> tuple[float, float]:
    """95% Wilson interval of a proportion, as fractions; (nan, nan) without a query."""
    if n == 0:
        return float("nan"), float("nan")
    p = hits / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return float(max(0.0, centre - half)), float(min(1.0, centre + half))


def chance_accuracy(table: pd.DataFrame, k: int) -> float:
    """Expected top-k of a random order of the candidates: the mean of min(1, k / candidates) over the queries.

    A query whose true structure is not in the library counts as never found.
    """
    candidates = table["n_candidates"].to_numpy(dtype=np.float64)
    found = table["truth_in_library"].to_numpy(dtype=bool) & (candidates > 0)
    return float(np.where(found, np.minimum(1.0, k / np.maximum(candidates, 1.0)), 0.0).mean())


def summarise(table: pd.DataFrame) -> pd.DataFrame:
    """Top-k of every ranker of one per-query table, per way the mass is known.

    Returns:
        One row per (``formula_source``, ``ranker``): ``n``, and for each k of ``TOP_K`` the accuracy ``top<k>``
        with its Wilson interval ``top<k>_low`` and ``top<k>_high`` (fractions). The ranker ``chance`` has no
        interval: it is an expectation, not a count.
    """
    records = []
    for source, group in table.groupby("formula_source", sort=False):
        n = len(group)
        for ranker, column in RANKERS.items():
            if column not in group:
                continue
            rank = group[column].to_numpy()
            record: dict[str, object] = {"formula_source": source, "ranker": ranker, "n": n}
            for k in TOP_K:
                hits = int(((rank != NOT_FOUND) & (rank < k)).sum())
                low, high = wilson_interval(hits, n)
                record |= {f"top{k}": hits / n, f"top{k}_low": low, f"top{k}_high": high}
            records.append(record)
        chance = {"formula_source": source, "ranker": CHANCE, "n": n}
        for k in TOP_K:
            chance |= {f"top{k}": chance_accuracy(group, k), f"top{k}_low": np.nan, f"top{k}_high": np.nan}
        records.append(chance)
    return pd.DataFrame(records)


def build_summary(manifest_path: Path, base: Path | None = None) -> Path:
    """Copy the per-query table of every manifest row next to the manifest and write the summary of all rows.

    Args:
        manifest_path: the manifest; ``tables/<id>.parquet`` and ``summary.csv`` are written into its folder.
        base: folder the ``root`` of a row is relative to; the working directory by default.

    Raises:
        FileNotFoundError: naming every row whose table does not exist yet, so a figure is never drawn from a
            part of the section.
    """
    base = base or Path.cwd()
    manifest = load_manifest(manifest_path)
    missing = [f"{row.id}: {row.table_path(base)}" for row in manifest.rows if not row.table_path(base).exists()]
    if missing:
        raise FileNotFoundError("per-query tables that do not exist yet:\n  " + "\n  ".join(missing))
    folder = manifest_path.parent / TABLES_FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    parts = []
    for row in manifest.rows:
        target = folder / f"{row.id}.parquet"
        shutil.copyfile(row.table_path(base), target)
        summary = summarise(pd.read_parquet(target))
        described = {"id": row.id, "label": row.label, "run": row.run, "split": row.split} | {
            "shift_correction": row.shift_correction,
            "measured_references": row.measured_references,
            "peak_distance": row.peak_distance,
        }
        parts.append(summary.assign(**described, **row.tags))
    first = ["id", "label", "run", "split", "formula_source", "ranker", "n"]
    table = pd.concat(parts, ignore_index=True)
    table = table[first + [column for column in table.columns if column not in first]]
    path = manifest_path.parent / SUMMARY_NAME
    table.to_csv(path, index=False, float_format="%.6f")
    LOGGER.info("wrote %s (%s rows of %s tables)", path, len(table), len(manifest.rows))
    write_results(manifest_path.parent)
    return path


def paired_counts(
    first: pd.DataFrame, second: pd.DataFrame, ranker: str, k: int = 1, second_ranker: str | None = None
) -> tuple[int, int]:
    """Queries that only ``first`` or only ``second`` has in its first ``k``, for two tables of the same queries.

    Both tables are limited to one way the mass is known by the caller. ``second_ranker`` compares another
    ranker of the second table (default: the same). Returns (only first, only second).

    Raises:
        ValueError: when the two tables do not hold the same queries.
    """
    a = first.set_index("spectrum_uid")[RANKERS[ranker]]
    b = second.set_index("spectrum_uid")[RANKERS[second_ranker or ranker]]
    if len(a) != len(b) or not a.index.sort_values().equals(b.index.sort_values()):
        raise ValueError("the two tables do not hold the same queries")
    b = b.loc[a.index]
    hit_a = ((a != NOT_FOUND) & (a < k)).to_numpy()
    hit_b = ((b != NOT_FOUND) & (b < k)).to_numpy()
    return int((hit_a & ~hit_b).sum()), int((~hit_a & hit_b).sum())


def link_data_root(source: Path, target: Path) -> list[str]:
    """Make ``target`` a data root that shares every table of ``source`` except the shift correction.

    An ablation fits its own correction (``hsqc-model fit-shift-correction --exclude-source`` and the like), and a data
    root has exactly one. Everything else, the runs and the raw folder are symbolic links, so the benchmark, the
    library and the simulated references are the same files as in ``source``.

    Returns:
        The names of the linked tables.

    Raises:
        FileNotFoundError: when ``source`` has no processed tables.
        FileExistsError: when ``target`` already has tables; an existing root is never changed.
    """
    tables = source / "processed"
    if not tables.is_dir():
        raise FileNotFoundError(f"{tables} does not exist; {source} is not a data root with processed tables")
    processed = target / "processed"
    if processed.exists() and any(processed.iterdir()):
        raise FileExistsError(f"{processed} already holds tables; a data root is not linked twice")
    processed.mkdir(parents=True, exist_ok=True)
    (target / "reports").mkdir(exist_ok=True)
    linked = []
    for file in sorted(tables.iterdir()):
        if file.name in (paths.SHIFT_CORRECTION, paths.SHIFT_CORRECTION_META):
            continue
        (processed / file.name).symlink_to(file.resolve())
        linked.append(file.name)
    for name in ("runs", "raw"):
        if (source / name).exists() and not (target / name).exists():
            (target / name).symlink_to((source / name).resolve())
    LOGGER.info("linked %s tables of %s into %s", len(linked), source, target)
    return linked


def dereplicate_arguments(row: Row) -> list[str]:
    """The arguments of ``hsqc-model dereplicate`` that score a manifest row (the data root is set by the caller)."""
    arguments = ["dereplicate", "--run", row.run, "--splits", row.split, "--device", "cpu"]
    if not row.shift_correction:
        arguments.append("--no-shift-correction")
    if not row.measured_references:
        arguments.append("--no-measured-references")
    if row.peak_distance != "assignment":
        arguments += ["--peak-distance", row.peak_distance]
    if row.measured_offset:
        arguments += ["--measured-offset", f"{row.measured_offset:g}"]
    if row.peak_weight != DEFAULT_PEAK_WEIGHT:
        arguments += ["--peak-weight", f"{row.peak_weight:g}"]
    return arguments


def unscored_rows(manifest: Manifest, base: Path, *, with_test_splits: bool = False) -> list[Row]:
    """Rows whose per-query table does not exist yet, one per table.

    A row on a ``test_*`` split is left out unless ``with_test_splits``: the test splits are scored once, on
    purpose, and never as a side effect of scoring something else.
    """
    seen: set[Path] = set()
    rows = []
    for row in manifest.rows:
        table = row.table_path(base)
        if table.exists() or table in seen or (row.split.startswith("test_") and not with_test_splits):
            continue
        seen.add(table)
        rows.append(row)
    return rows


def score_missing(manifest_path: Path, base: Path | None = None, *, jobs: int = 2, with_test_splits: bool = False):
    """Score every manifest row that has no per-query table yet, each in its data root, and return their ids.

    Each row is one ``hsqc-model dereplicate`` call in a process of its own, because the data root, and with it the
    shift correction, comes from the environment.

    Raises:
        RuntimeError: when a row fails, with the end of what the command printed.
    """
    base = base or Path.cwd()
    rows = unscored_rows(load_manifest(manifest_path), base, with_test_splits=with_test_splits)
    executable = Path(sys.executable).parent / "hsqc-model"

    def score(row: Row) -> str:
        root = base / row.root
        environment = os.environ | {
            paths.DATA_ENVIRONMENT_VARIABLE: str(root),
            paths.REPORTS_ENVIRONMENT_VARIABLE: str(root / "reports"),
        }
        done = subprocess.run(  # noqa: S603 - our own command with arguments built from a validated manifest
            [str(executable), *dereplicate_arguments(row)], env=environment, capture_output=True, text=True, check=False
        )
        if done.returncode != 0 or not row.table_path(base).exists():
            raise RuntimeError(f"scoring the row {row.id} failed:\n{(done.stderr or done.stdout)[-2000:]}")
        LOGGER.info("scored %s in %s", row.id, row.root)
        return row.id

    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        return list(pool.map(score, rows))


#: Paired comparisons written into ``results.md`` when both rows are in the summary:
#: (what is compared, first row, its ranker, second row, its ranker).
COMPARISONS = (
    ("our distance against the published one", "ft_sim_raw", "peak matching", "published_sim_raw", "peak matching"),
    ("shift correction, simulated references", "ft_sim_corr", "peak matching", "ft_sim_raw", "peak matching"),
    ("measured references added, no offset", "ft_meas_corr", "peak matching", "ft_sim_corr", "peak matching"),
    ("measured references added, the paper's offset", "ft_paper", "peak matching", "ft_sim_corr", "peak matching"),
    ("combined against peak matching, simulated references", "ft_sim_corr", "combined", "ft_sim_corr", "peak matching"),
    (
        "the paper's ranking against peak matching without any measured spectrum",
        "ft_paper",
        "combined",
        "ft_sim_raw",
        "peak matching",
    ),
    (
        "the paper's ranking against the published distance",
        "ft_paper",
        "combined",
        "published_sim_raw",
        "peak matching",
    ),
    (
        "the paper's ranking against measured references without the offset",
        "ft_paper",
        "combined",
        "ft_meas_corr",
        "combined",
    ),
    ("the paper's ranking against simulated references alone", "ft_paper", "combined", "ft_sim_corr", "combined"),
    (
        "fine-tune on measured spectra, fingerprint model",
        "ft_sim_corr",
        "fingerprint model",
        "pretrain_sim_raw",
        "fingerprint model",
    ),
    (
        "pretraining before the fine-tune, fingerprint model",
        "ft_sim_corr",
        "fingerprint model",
        "scratch_sim_corr",
        "fingerprint model",
    ),
    (
        "measured only against simulated only, fingerprint model",
        "scratch_sim_corr",
        "fingerprint model",
        "pretrain_sim_raw",
        "fingerprint model",
    ),
    (
        "12.5% of the measured molecules against none, fingerprint model",
        "frac12_sim_corr",
        "fingerprint model",
        "pretrain_sim_raw",
        "fingerprint model",
    ),
    (
        "25% against 12.5%, fingerprint model",
        "frac25_sim_corr",
        "fingerprint model",
        "frac12_sim_corr",
        "fingerprint model",
    ),
    (
        "50% against 25%, fingerprint model",
        "frac50_sim_corr",
        "fingerprint model",
        "frac25_sim_corr",
        "fingerprint model",
    ),
    ("100% against 50%, fingerprint model", "ft_sim_corr", "fingerprint model", "frac50_sim_corr", "fingerprint model"),
    (
        "HSQC-Atlas in the fine-tune, fingerprint model",
        "ft_sim_corr",
        "fingerprint model",
        "no_atlas_sim_corr",
        "fingerprint model",
    ),
    (
        "HSQC-Atlas alone against no measured spectrum",
        "atlas_only_sim_corr",
        "fingerprint model",
        "pretrain_sim_raw",
        "fingerprint model",
    ),
    (
        "HSQC-Atlas alone against the other sources alone",
        "atlas_only_sim_corr",
        "fingerprint model",
        "no_atlas_sim_corr",
        "fingerprint model",
    ),
    (
        "every source against HSQC-Atlas alone",
        "ft_sim_corr",
        "fingerprint model",
        "atlas_only_sim_corr",
        "fingerprint model",
    ),
    (
        "HSQC-Atlas in the fine-tune and the correction, combined",
        "ft_sim_corr",
        "combined",
        "no_atlas_sim_corr",
        "combined",
    ),
    (
        "known compounds: the paper's ranking against simulated references alone",
        "known_paper",
        "combined",
        "known_sim_corr",
        "combined",
    ),
    (
        "known compounds: the paper's ranking against no offset",
        "known_paper",
        "combined",
        "known_meas_corr",
        "combined",
    ),
    (
        "known compounds: the paper's ranking against simulated references, uncorrected",
        "known_paper",
        "combined",
        "known_sim_raw",
        "combined",
    ),
    (
        "known compounds: shift correction, simulated references",
        "known_sim_corr",
        "combined",
        "known_sim_raw",
        "combined",
    ),
)


def binomial_p(gained: int, lost: int) -> float:
    """Two-sided exact binomial test of ``gained`` against ``lost`` discordant pairs; 1.0 without any."""
    from scipy.stats import binomtest

    return float(binomtest(gained, gained + lost, 0.5).pvalue) if gained + lost else 1.0


def write_results(folder: Path) -> Path:
    """Write ``results.md`` next to the summary: every row and ranker per mass setting, and the paired tests.

    The tables of the reports of the section are copied from this file, so that no number is typed by hand.
    """
    summary = pd.read_csv(folder / SUMMARY_NAME)
    rankers = [*RANKERS, CHANCE]
    parts = [
        "# Results of the paper section, generated\n\n"
        f"Written by `hsqc-model paper-summary` from `{SUMMARY_NAME}` and the per-query tables in `{TABLES_FOLDER}/`. "
        "Top-1 / top-5 / top-10 in %. `combined, no reference` is the combined ranking with the reference spectrum "
        "of the true structure taken away. Paired tests: queries only the first or only the second row has in "
        "its first k, and the p of an exact binomial test."
    ]
    for source, group in summary.groupby("formula_source", sort=False):
        wide = {ranker: group[group["ranker"] == ranker].set_index("id") for ranker in rankers}
        lines = ["| row | split | n | " + " | ".join(rankers) + " |", "|---|---|---|" + "---|" * len(rankers)]
        for row_id in group["id"].drop_duplicates():
            cells = []
            for ranker in rankers:
                if row_id not in wide[ranker].index:
                    cells.append("")
                    continue
                record = wide[ranker].loc[row_id]
                cells.append(" / ".join(f"{100 * record[f'top{k}']:.1f}" for k in (1, 5, 10)))
            first = group[group["id"] == row_id].iloc[0]
            lines.append(f"| `{row_id}` | {first['split']} | {int(first['n'])} | " + " | ".join(cells) + " |")
        parts.append(f"## Mass known as: {source}\n\n" + "\n".join(lines))
        tables = {}
        tests = ["| comparison | first | second | k | only first | only second | p |", "|---|---|---|---|---|---|---|"]
        present = set(group["id"])
        for what, first_id, first_ranker, second_id, second_ranker in COMPARISONS:
            if first_id not in present or second_id not in present:
                continue
            for row_id in (first_id, second_id):
                if row_id not in tables:
                    table = pd.read_parquet(folder / TABLES_FOLDER / f"{row_id}.parquet")
                    tables[row_id] = table[table["formula_source"] == source]
            for k in (1, 5):
                gained, lost = paired_counts(tables[first_id], tables[second_id], first_ranker, k, second_ranker)
                tests.append(
                    f"| {what} | `{first_id}`, {first_ranker} | `{second_id}`, {second_ranker} | {k} | {gained} | "
                    f"{lost} | {binomial_p(gained, lost):.2g} |"
                )
        if len(tests) > 2:
            parts.append(f"### Paired tests, {source}\n\n" + "\n".join(tests))
    path = folder / "results.md"
    path.write_text("\n\n".join(parts) + "\n")
    LOGGER.info("wrote %s", path)
    return path
