"""Command line entry point ``hsqc-model``: one subcommand per step, from the raw inputs to the paper's figure."""

import argparse
import logging
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from hsqc_atlas.model import paths, reporting
from hsqc_atlas.model.constants import (
    DEFAULT_PEAK_WEIGHT,
    LOWGRADE_SUFFIX,
    SIM_HELDOUT,
    SIM_TRAIN,
    SIM_VAL,
    SPLIT_EXCLUDED,
    SPLIT_TEST_RANDOM,
    SPLIT_TEST_SCAFFOLD,
    SPLIT_TRAIN,
    SPLIT_VAL_SCAFFOLD,
)
from hsqc_atlas.model.mass import ADDUCTS, DEFAULT_PPM, ION_MODES

LOGGER = logging.getLogger(__name__)
#: Where `paper-summary` writes the tables and the summary of the paper's model section, and `paper-figure` reads them.
PAPER_SECTION_FOLDER = paths.REPO_ROOT / "data" / "model" / "paper_section"


def _default_processes() -> int:
    return max(1, (os.cpu_count() or 2) - 1)


def _write_report(name: str, parts: list[str]) -> Path:
    path = paths.reports_dir() / name
    path.write_text("\n\n".join(parts) + "\n")
    LOGGER.info("wrote %s", path)
    return path


def _count_row(table: pd.DataFrame, label: str, mask: pd.Series) -> dict[str, object]:
    """Spectra and connectivities of the rows selected by ``mask``."""
    return {"set": label, "spectra": int(mask.sum()), "connectivities": table.loc[mask, "ik14"].nunique()}


def cmd_ingest_experimental(args: argparse.Namespace) -> None:
    from hsqc_atlas.model.data import ingest

    csv_path = paths.find_experimental_csv()
    raw = ingest.read_experimental_csv(csv_path)
    measured = reporting.measure_experimental(raw)
    table, counts = ingest.build_experimental_table(raw, processes=args.processes)
    ingest.write_table(table, paths.processed_dir() / paths.EXPERIMENTAL_TABLE)

    by_class = (
        table.groupby("lic_class").agg(spectra=("ik14", "size"), connectivities=("ik14", "nunique")).reset_index()
    )
    solvents = table["solvent_class"].value_counts().rename_axis("solvent_class").reset_index(name="spectra")
    grades = pd.DataFrame(
        [
            _count_row(table, "all", pd.Series(True, index=table.index)),
            _count_row(table, "train_grade", table["train_grade"]),
            _count_row(table, "train_grade and is_open", table["train_grade"] & table["is_open"]),
            _count_row(table, "test_grade", table["test_grade"]),
            _count_row(table, "test_grade and is_open_recorded", table["test_grade"] & table["is_open_recorded"]),
            _count_row(table, "picked lists, train_grade", table["train_grade"] & table["is_picked_list"]),
        ]
    )
    _write_report(
        "data_audit_experimental.md",
        [
            reporting.report_header("Data audit: experimental spectra", "hsqc-model ingest-experimental"),
            f"Input: `{csv_path.name}`.",
            reporting.section("Raw file", reporting.counts_table(measured), "Counted on the raw table."),
            reporting.section("Rows at each ingestion stage", reporting.counts_table(counts)),
            reporting.section(
                "Processed table",
                grades,
                "After structure recomputation, peak range filtering and removal of exact duplicates. "
                "These are the numbers the splits and training use; they are lower than the raw ones.",
            ),
            reporting.section("Licence classes, processed table", by_class),
            reporting.section("Solvent classes, processed table", solvents),
        ],
    )


def cmd_ingest_simulated(args: argparse.Namespace) -> None:
    from hsqc_atlas.model.data import ingest

    parquet_paths = paths.find_simulated_parquets()
    parquet_path = parquet_paths[0]
    LOGGER.info("simulated spectra from %s", [path.name for path in parquet_paths])
    scalars, carbon, proton = ingest.read_simulated_parquets(parquet_paths)
    table, counts = ingest.build_simulated_table(scalars, carbon, proton, processes=args.processes)
    ingest.write_table(table, paths.processed_dir() / paths.SIMULATED_TABLE)

    measured = {"rows": len(scalars), "decoder_grade rows": counts["decoder_grade"]}
    for source, count in scalars["source"].value_counts().items():
        measured[f"source {source}"] = int(count)
    experimental_path = paths.processed_dir() / paths.EXPERIMENTAL_TABLE
    if experimental_path.exists():
        experimental_ik14 = set(pd.read_parquet(experimental_path, columns=["ik14_source"])["ik14_source"])
        measured["experimental connectivities also simulated"] = len(experimental_ik14 & set(scalars["inchikey14"]))
    peak_counts = (
        table["n_peaks"].describe(percentiles=[0.5, 0.99]).rename_axis("statistic").reset_index(name="n_peaks")
    )
    _write_report(
        "data_audit_simulated.md",
        [
            reporting.report_header("Data audit: simulated spectra", "hsqc-model ingest-simulated"),
            f"Input: `{parquet_path.name}`. Peaks are converted from [1H, 13C] to (13C, 1H).",
            reporting.section(
                "Raw file", reporting.counts_table(measured), "decoder_grade uses RDKit heavy-atom counts."
            ),
            reporting.section("Rows at each ingestion stage", reporting.counts_table(counts)),
            reporting.section("Peaks per spectrum, processed table", peak_counts, float_format="{:.1f}"),
        ],
    )


def cmd_build_library(args: argparse.Namespace) -> None:
    from hsqc_atlas.model.data import ingest
    from hsqc_atlas.model.data.store import save_library

    processed = paths.processed_dir()
    experimental, exp_ragged = ingest.read_table(
        processed / paths.EXPERIMENTAL_TABLE, columns=["ik14", "smiles", "n_heavy", "source", "fp_bits"]
    )
    simulated, sim_ragged = ingest.read_table(
        processed / paths.SIMULATED_TABLE, columns=["ik14", "smiles", "n_heavy", "source", "fp_bits"]
    )
    experimental["fp_bits"] = [exp_ragged["fp_bits"].row(i) for i in range(len(experimental))]
    simulated["fp_bits"] = [sim_ragged["fp_bits"].row(i) for i in range(len(simulated))]
    library, fingerprints = ingest.build_library(experimental, simulated)
    save_library(library, fingerprints, processed)
    LOGGER.info("library: %s structures (%s)", len(library), library["origin"].value_counts().to_dict())


def cmd_build_formulas(args: argparse.Namespace) -> None:
    from hsqc_atlas.model import chem
    from hsqc_atlas.model.data.store import load_library, save_library_formulas

    chem.silence_rdkit()
    table = load_library().table
    formulas = [chem.formula_of_smiles(smiles) for smiles in table["smiles"]]
    missing = sum(formula is None for formula in formulas)
    if missing:
        LOGGER.warning("%s library structures have no formula because RDKit cannot parse them", missing)
    path = save_library_formulas(table["ik14"].to_numpy(), formulas)
    LOGGER.info("wrote %s: %s structures, %s distinct formulas", path, len(formulas), len(set(formulas) - {None}))


def _read_excluded_ik14(path: Path | None = None) -> set[str]:
    """Connectivities of the optional exclusion list, ``raw/excluded_structures.csv`` (column ``smiles``).

    Its structures are kept out of every training and held-out set. Without the file nothing is excluded.
    """
    from hsqc_atlas.model import chem

    path = path or paths.raw_dir() / paths.EXCLUDED_STRUCTURES_NAME
    if not path.exists():
        LOGGER.info("%s not found: no structure is excluded", path)
        return set()
    frame = pd.read_csv(path)
    if "smiles" not in frame:
        raise ValueError(f"{path} needs a `smiles` column")
    chem.silence_rdkit()
    keys = [chem.ik14_of_smiles(s) for s in frame["smiles"]]
    unparsed = [s for s, key in zip(frame["smiles"], keys, strict=True) if key is None]
    if unparsed:
        raise ValueError(f"cannot parse {len(unparsed)} excluded structures, for example {unparsed[:3]}")
    return set(keys)


def cmd_split(args: argparse.Namespace) -> None:
    from hsqc_atlas.model.data import ingest, splits

    processed = paths.processed_dir()
    experimental, exp_ragged = ingest.read_table(processed / paths.EXPERIMENTAL_TABLE)
    simulated = pd.read_parquet(processed / paths.SIMULATED_TABLE, columns=["ik14", "scaffold", "decoder_grade"])
    excluded = _read_excluded_ik14()

    frozen, frozen_sim = paths.raw_dir() / paths.FROZEN_SPLITS_NAME, paths.raw_dir() / paths.FROZEN_SIM_SPLITS_NAME
    if frozen.exists() != frozen_sim.exists():
        raise FileNotFoundError(f"{frozen} and {frozen_sim} belong together; one of them is missing")
    if frozen.exists():
        LOGGER.info("keeping the held-out molecules and scaffolds of %s", frozen)
        exp_splits = splits.carry_over_experimental_splits(experimental, pd.read_parquet(frozen), excluded)
        sim_splits = splits.carry_over_simulated_splits(simulated, pd.read_parquet(frozen_sim), exp_splits, excluded)
    else:
        exp_splits = splits.assign_experimental_splits(experimental, excluded)
        sim_splits = splits.assign_simulated_splits(simulated, exp_splits, excluded)
    splits.check_no_leaks(exp_splits, simulated, sim_splits)

    # Similarity of each evaluated molecule to the open training set, and whether simulation knows it.
    experimental = experimental.merge(exp_splits[["spectrum_uid", "split"]], on="spectrum_uid", validate="one_to_one")
    bits = exp_ragged["fp_bits"]
    is_train_open = (
        (experimental["split"] == SPLIT_TRAIN) & experimental["is_open"] & experimental["train_grade"]
    ).to_numpy()
    train_first = experimental[is_train_open].drop_duplicates("ik14").index.to_numpy()
    evaluated = experimental["split"].isin([SPLIT_TEST_SCAFFOLD, SPLIT_VAL_SCAFFOLD, SPLIT_TEST_RANDOM]).to_numpy()
    eval_first = experimental[evaluated].drop_duplicates("ik14")
    similarity = splits.max_tanimoto_to_training(
        [bits.row(int(i)) for i in eval_first.index], [bits.row(int(i)) for i in train_first], n_bits=4096
    )
    similarity_by_ik14 = dict(zip(eval_first["ik14"], similarity, strict=True))
    exp_splits["max_tanimoto_train"] = np.where(evaluated, exp_splits["ik14"].map(similarity_by_ik14), np.nan)
    exp_splits["in_sim_library"] = exp_splits["ik14"].isin(set(simulated["ik14"]))
    exp_splits.to_parquet(processed / paths.SPLITS_TABLE, index=False)
    sim_splits.to_parquet(processed / paths.SIM_SPLITS_TABLE, index=False)

    experimental = experimental.drop(columns=["split"]).merge(
        exp_splits[["spectrum_uid", "split", "max_tanimoto_train", "in_sim_library"]], on="spectrum_uid"
    )
    per_split = (
        experimental.groupby("split")
        .agg(
            spectra=("ik14", "size"),
            connectivities=("ik14", "nunique"),
            scaffolds=("scaffold", "nunique"),
            in_sim_library=("in_sim_library", "mean"),
            median_max_tanimoto_train=("max_tanimoto_train", "median"),
        )
        .reset_index()
    )
    train = experimental[experimental["split"] == SPLIT_TRAIN]
    training_sets = pd.DataFrame(
        [
            _count_row(
                train, "train_open (split train, is_open, train_grade)", train["is_open"] & train["train_grade"]
            ),
            _count_row(train, "train_all (split train, train_grade)", train["train_grade"]),
            _count_row(train, "train, below train_grade (used only if min_coverage is lowered)", ~train["train_grade"]),
        ]
    )
    sim_counts = sim_splits["sim_split"].value_counts().rename_axis("sim_split").reset_index(name="connectivities")
    excluded_note = (
        f"Exclusion list: {len(excluded)} connectivities read from `{paths.EXCLUDED_STRUCTURES_NAME}`; "
        f"{int((exp_splits['split'] == SPLIT_EXCLUDED).sum())} experimental spectra excluded."
        if excluded
        else "Exclusion list: none, so no structure is excluded."
    )
    _write_report(
        "splits.md",
        [
            reporting.report_header("Splits", "hsqc-model split"),
            "Leak checks passed: no connectivity is in train and in a held-out set, no held-out scaffold is in "
            "train or in simulated training data, and every test and validation spectrum has a recorded open licence.",
            excluded_note,
            reporting.section(
                "Experimental spectra per split", per_split, f"`*{LOWGRADE_SUFFIX}` rows are held out but not scored."
            ),
            reporting.section("Training sets", training_sets),
            reporting.section(
                "Simulated connectivities per split", sim_counts, f"Only `{SIM_TRAIN}` trains the decoder."
            ),
        ],
    )


def cmd_fit_noise(args: argparse.Namespace) -> None:
    from hsqc_atlas.model.constants import LITERATURE_SOURCES
    from hsqc_atlas.model.data import noise
    from hsqc_atlas.model.data.store import load_experimental, load_simulated

    experimental = load_experimental()
    simulated = load_simulated(with_splits=False)
    sim_row = {ik14: i for i, ik14 in enumerate(simulated.meta["ik14"])}
    meta = experimental.meta
    usable = ((meta["split"] == SPLIT_TRAIN) & meta["train_grade"] & meta["ik14"].isin(sim_row)).to_numpy()
    groups: dict[str, list[noise.PairStatistics]] = {"HSQC-Atlas": [], "2DNMRGym": [], "picked lists": []}
    for i in np.flatnonzero(usable):
        stats = noise.pair_statistics(experimental.peaks(int(i)), simulated.peaks(sim_row[meta["ik14"].iat[i]]))
        if stats is None:
            continue
        source = meta["source"].iat[i]
        groups[source if source in LITERATURE_SOURCES else "picked lists"].append(stats)
    pooled = [s for group in groups.values() for s in group]
    model = noise.fit_noise_model(pooled)
    model.save(paths.processed_dir() / paths.NOISE_MODEL)

    summary = pd.DataFrame(
        [{"group": name, **noise.summarise(group)} for name, group in [*groups.items(), ("pooled", pooled)]]
    )
    missing, extra = model.missing_quantiles, model.extra_quantiles
    fitted = pd.DataFrame(
        [
            ("Laplace scale 13C (ppm)", model.laplace_scale_c, "accepted: 0.5 to 4"),
            ("Laplace scale 1H (ppm)", model.laplace_scale_h, "accepted: 0.05 to 0.4"),
            ("p_merge (diastereotopic CH2 reported as one peak)", model.p_merge, ""),
            ("missing fraction, median", missing[50], f"90th percentile {missing[90]:.3f}"),
            ("extra fraction, median", extra[50], f"90th percentile {extra[90]:.3f}"),
        ],
        columns=["parameter", "value", "note"],
    )
    in_range = 0.5 <= model.laplace_scale_c <= 4 and 0.05 <= model.laplace_scale_h <= 0.4
    _write_report(
        "noise_model.md",
        [
            reporting.report_header("Noise model: simulated against experimental", "hsqc-model fit-noise"),
            f"Fitted on {model.n_spectra} training spectra whose molecule is also in the simulated library. "
            f"The fitted scales are {'inside' if in_range else 'OUTSIDE'} the accepted ranges.",
            reporting.section("Fitted parameters (pooled)", fitted),
            reporting.section(
                "By group",
                summary,
                "Missing: share of simulated peaks with no experimental partner, after discounting merged CH2 pairs. "
                "Extra: share of experimental peaks with no simulated partner; this also counts real peaks that "
                "simulation placed more than the acceptance threshold away, so it is an upper bound on stray peaks.",
            ),
        ],
    )
    if not in_range:
        LOGGER.warning("fitted noise scales are outside the accepted ranges; report this before training")


def cmd_assign_atoms(args: argparse.Namespace) -> None:
    from hsqc_atlas.model.data import atoms
    from hsqc_atlas.model.data.store import load_simulated

    table = atoms.assign_atoms(load_simulated(with_splits=False), rounds=args.rounds, workers=args.workers)
    atoms.save_atoms(table)


def cmd_extract_mnova(args: argparse.Namespace) -> None:
    from hsqc_atlas.model.data import mnova

    if (args.archives is None) == (args.folder is None):
        raise ValueError("give the export as --archives (zip files) or as --folder (unzipped), one of the two")
    given = Path(args.archives or args.folder)
    predictions = mnova.read_archives(given) if args.archives else mnova.read_folder(given)
    rows, counts = mnova.library_rows(predictions, args.source)
    out = paths.raw_dir() / args.output
    mnova.write_library_rows(rows, out)
    LOGGER.info("wrote %s: %s", out, counts)
    _write_report(
        "mnova_extract.md",
        [
            reporting.report_header(
                "Simulated spectra read from the MestReNova export",
                f"hsqc-model extract-mnova --{'archives' if args.archives else 'folder'} {given.name} "
                f"--source {args.source} --output {args.output}",
            ),
            f"Every `mol-N-hsqc.json` of the export in `{given.name}`, one row per molecule "
            f"(`ik14`), written to `raw/{out.name}` in the format of the simulated library. `hsqc-model "
            "ingest-simulated` reads it after the main library, so a molecule that is in both keeps the spectrum "
            "of the main library.",
            reporting.section("Counts", reporting.counts_table(counts)),
        ],
    )


def cmd_add_simulated_subset(args: argparse.Namespace) -> None:
    from hsqc_atlas.model.data.store import load_simulated, save_simulated_subset
    from hsqc_atlas.model.train import DataSelection, simulated_mask

    table = pd.read_csv(args.file, sep=None, engine="python", dtype=str, keep_default_na=False)
    if args.column not in table.columns:
        raise ValueError(f"{args.file} has no column {args.column!r}; it has {list(table.columns)}")
    keys = {key.strip() for key in table[args.column] if key.strip()}
    if not keys:
        raise ValueError(f"{args.file} has no value in column {args.column!r}")
    selection = DataSelection(simulated_subset=args.name)  # validates the name
    path = save_simulated_subset(args.name, keys)

    simulated = load_simulated()
    meta = simulated.meta
    in_list = meta["ik14"].isin(keys).to_numpy()
    everything = simulated_mask(simulated, DataSelection())
    trained = simulated_mask(simulated, selection, frozenset(keys))
    counts = {
        "molecules in the list": len(keys),
        "of them with a simulated spectrum": int(in_list.sum()),
        "pretraining spectra without the list (sim_train, decoder grade)": int(everything.sum()),
        "pretraining spectra with the list": int(trained.sum()),
        "sim_val spectra": int((meta["sim_split"] == SIM_VAL).sum()),
        "sim_val spectra in the list (the monitor of such a run)": int(
            ((meta["sim_split"] == SIM_VAL) & in_list).sum()
        ),
        "held-out simulated spectra in the list (never trained on)": int(
            ((meta["sim_split"] == SIM_HELDOUT) & in_list).sum()
        ),
    }
    LOGGER.info("simulated subset %s at %s: %s", args.name, path, counts)
    _write_report(
        f"simulated_subset_{args.name}.md",
        [
            reporting.report_header(
                f"Simulated subset `{args.name}`",
                f"hsqc-model add-simulated-subset --name {args.name} --file {Path(args.file).name} "
                f"--column {args.column}",
            ),
            f"A run with `data.simulated_subset: {args.name}` trains on the simulated spectra of these molecules "
            "only and is monitored on the `sim_val` spectra among them. The molecules are matched by `ik14` "
            f"(column `{args.column}` of the file). The splits are untouched: a molecule of the list that is held "
            "out stays held out.",
            reporting.section("Counts", reporting.counts_table(counts)),
        ],
    )


def cmd_build_paper_data(args: argparse.Namespace) -> None:
    """Fill this data root with the tables of the paper model, taken from the data root ``--source``."""
    import shutil

    from hsqc_atlas.model.data import paper
    from hsqc_atlas.model.data.store import load_simulated_subset

    source = Path(args.source).expanduser() / "processed"
    processed, raw = paths.processed_dir(), paths.raw_dir()
    if source.resolve() == processed.resolve():
        raise ValueError(
            f"--source is this data root ({paths.data_root()}); set {paths.DATA_ENVIRONMENT_VARIABLE} to the new root"
        )
    target = processed / paths.EXPERIMENTAL_TABLE
    if target.exists() and not args.overwrite:
        raise FileExistsError(f"{target} exists; pass --overwrite to replace the tables of this data root")

    experimental = pd.read_parquet(
        source / paths.EXPERIMENTAL_TABLE, columns=["ik14", "source", paper.PAPER_COLUMN, "is_open"]
    )
    keep = paper.paper_measured_rows(experimental)
    measured = experimental[keep]
    plants = load_simulated_subset(args.subset, source)
    simulated_ik14 = pd.read_parquet(source / paths.SIMULATED_TABLE, columns=["ik14"])["ik14"]
    keep_simulated = paper.paper_simulated_rows(simulated_ik14, set(measured["ik14"]), plants)

    paper.filter_parquet(source / paths.EXPERIMENTAL_TABLE, target, keep, {"is_open": True})
    paper.filter_parquet(source / paths.SIMULATED_TABLE, processed / paths.SIMULATED_TABLE, keep_simulated)
    # The vocabulary has to be the one of the checkpoints; the list of plant molecules is what pretraining reads.
    for name in (paths.VOCAB, paths.simulated_subset_table(args.subset)):
        shutil.copyfile(source / name, processed / name)
    # `hsqc-model split` keeps every held-out molecule and scaffold of the source when these two are in the raw folder.
    raw.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source / paths.SPLITS_TABLE, raw / paths.FROZEN_SPLITS_NAME)
    shutil.copyfile(source / paths.SIM_SPLITS_TABLE, raw / paths.FROZEN_SIM_SPLITS_NAME)

    kept_simulated = simulated_ik14[keep_simulated]
    is_atlas = measured["source"] == "HSQC-Atlas"
    counts = {
        "measured spectra in the source": len(experimental),
        "measured spectra kept": int(keep.sum()),
        "of them HSQC-Atlas (open licence)": int(is_atlas.sum()),
        "of them other sources": int((~is_atlas).sum()),
        "kept spectra that the licence class alone does not count as open": int((~measured["is_open"]).sum()),
        "measured molecules kept": measured["ik14"].nunique(),
        "simulated spectra in the source": len(simulated_ik14),
        "simulated spectra kept": int(keep_simulated.sum()),
        f"of them molecules of the list `{args.subset}`": int(kept_simulated.isin(plants).sum()),
        "of them measured molecules of the paper": int(kept_simulated.isin(set(measured["ik14"])).sum()),
        "measured molecules of the paper without a simulated spectrum": measured["ik14"].nunique()
        - int(kept_simulated.isin(set(measured["ik14"])).sum()),
    }
    LOGGER.info("paper data in %s: %s", paths.data_root(), counts)
    _write_report(
        "paper_data.md",
        [
            reporting.report_header(
                "Data of the paper model", f"hsqc-model build-paper-data --source {args.source} --subset {args.subset}"
            ),
            "This data root holds only what the paper model may use: the measured spectra of HSQC-Atlas with "
            "an open licence and every measured spectrum of the other sources, and the simulated spectra of the "
            f"molecules of `{args.subset}` and of those measured compounds. `is_open` is true for every row here. The "
            "held-out molecules and scaffolds are those of the source (`hsqc-model split` reads the two frozen split "
            "tables written to the raw folder). Next: `hsqc-model build-library`, `build-formulas`, `split`, "
            "`fit-noise`, `assign-atoms`, `fit-shift-correction`.",
            reporting.section("Counts", reporting.counts_table(counts)),
        ],
    )


def cmd_correction_residuals(args: argparse.Namespace) -> None:
    """The simulator's error per matched peak, as a table for figures and a summary."""
    from hsqc_atlas.model import correction
    from hsqc_atlas.model.data.store import load_experimental, load_simulated

    table = correction.residual_table(
        load_experimental(), load_simulated(with_splits=False), correction.load_shift_correction()
    )
    path = paths.reports_dir() / "shift_correction_residuals.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    table.to_parquet(path, index=False)
    held_out = table[table["is_val"]]
    summary = (
        held_out.assign(abs_c=held_out["d_c"].abs(), abs_h=held_out["d_h"].abs())
        .assign(abs_c_corrected=held_out["d_c_corrected"].abs(), abs_h_corrected=held_out["d_h_corrected"].abs())
        .groupby("solvent")
        .agg(
            matched_peaks=("cost", "size"),
            mean_abs_13c=("abs_c", "mean"),
            mean_abs_13c_corrected=("abs_c_corrected", "mean"),
            mean_abs_1h=("abs_h", "mean"),
            mean_abs_1h_corrected=("abs_h_corrected", "mean"),
            mean_cost=("cost", "mean"),
            mean_cost_corrected=("cost_corrected", "mean"),
        )
        .reset_index()
    )
    _write_report(
        "shift_correction_residuals.md",
        [
            reporting.report_header(
                "Measured minus simulated shifts, before and after the shift correction",
                "hsqc-model correction-residuals",
            ),
            f"One row per matched peak in `{path.name}`: {len(table)} peaks, {len(held_out)} of them of "
            "`val_scaffold`, which the correction never saw.",
            reporting.section(
                "`val_scaffold`, by solvent class of the measured spectrum",
                summary,
                "Mean absolute difference in ppm and mean matching cost, sqrt((d13C / 10)^2 + d1H^2).",
                float_format="{:.4f}",
            ),
        ],
    )


def cmd_fit_shift_correction(args: argparse.Namespace) -> None:
    from hsqc_atlas.model import correction
    from hsqc_atlas.model.data.atoms import load_atoms
    from hsqc_atlas.model.data.store import load_experimental, load_simulated

    exclude_sources = tuple(getattr(args, "exclude_source", None) or ())
    measured_fraction = getattr(args, "measured_fraction", 1.0)
    known_holdout_fraction = getattr(args, "known_holdout_fraction", 0.0)
    subset_options = (
        "".join(f" --exclude-source {source}" for source in exclude_sources)
        + (f" --measured-fraction {measured_fraction}" if measured_fraction < 1 else "")
        + (f" --known-holdout-fraction {known_holdout_fraction}" if known_holdout_fraction > 0 else "")
    )
    subset_sentence = (
        " This fit is an ablation: of the open training spectra it uses "
        + " and ".join(
            [f"none of {', '.join(exclude_sources)}"] * bool(exclude_sources)
            + [f"{measured_fraction:.0%} of the molecules"] * (measured_fraction < 1)
            + ["none of the spectra held out as known-compound queries"] * (known_holdout_fraction > 0)
        )
        + "."
        if subset_options
        else ""
    )
    numbers, fitted = correction.build_shift_correction(
        load_experimental(),
        load_simulated(with_splits=False),
        load_atoms(),
        epochs=args.epochs,
        fits=args.fits,
        exclude_sources=exclude_sources,
        measured_fraction=measured_fraction,
        known_holdout_fraction=known_holdout_fraction,
    )
    rows = [
        {
            "correction": f"fit {i + 1} alone (epoch {epoch} of {numbers.epochs})",
            "held-out training scaffolds": held,
            "val_scaffold": val,
            "val_scaffold, share removed": 1 - val / numbers.val_scaffold_before,
        }
        for i, (epoch, held, val) in enumerate(
            zip(
                numbers.best_epochs,
                numbers.single_fit_held_out_after,
                numbers.single_fit_val_scaffold_after,
                strict=True,
            )
        )
    ]
    fit = pd.DataFrame(
        [
            {
                "correction": "none",
                "held-out training scaffolds": numbers.held_out_before,
                "val_scaffold": numbers.val_scaffold_before,
                "val_scaffold, share removed": 0.0,
            },
            *rows,
            {
                "correction": f"mean of the {len(rows)} fits (stored)",
                "held-out training scaffolds": numbers.held_out_after,
                "val_scaffold": numbers.val_scaffold_after,
                "val_scaffold, share removed": numbers.val_scaffold_removed,
            },
        ]
    )
    solvents = pd.DataFrame([{"solvent class": name, "fitted matched peaks": count} for name, count in fitted.items()])
    _write_report(
        "shift_correction_fit.md",
        [
            reporting.report_header(
                "Shift correction: simulated shifts moved towards measured ones",
                f"hsqc-model fit-shift-correction --epochs {args.epochs} --fits {args.fits}{subset_options}",
            ),
            f"A network predicts measured minus simulated for one simulated peak (`hsqc_atlas/model/correction.py`). "
            f"{len(rows)} networks that differ only in their seed are fitted on {numbers.n_fit} matched peaks of the "
            "open training spectra, and the stored shift is the mean of their predictions. Each keeps the epoch that "
            f"is best on a tenth of the training scaffolds held out of the fit ({numbers.n_held_out} matched peaks). "
            f"`val_scaffold` ({numbers.n_val_scaffold} matched peaks) is only scored and no `test_*` split is read. "
            f"{100 * numbers.share_of_pairs_with_an_atom:.1f}% of the matched peaks have an atom from "
            "`hsqc-model assign-atoms`." + subset_sentence,
            reporting.section(
                "Mean matching cost of the matched peaks",
                fit,
                "The matching cost of a pair is sqrt((d13C / 10)^2 + d1H^2), lower is better.",
                float_format="{:.4f}",
            ),
            reporting.section(
                "Solvent classes",
                solvents,
                "A class without fitted peaks reads the correction for an unknown solvent.",
            ),
        ],
    )


def cmd_train(args: argparse.Namespace) -> None:
    from hsqc_atlas.model.train import load_config, train

    config = load_config(paths.resolve_config(args.config), args.set)
    run_dir = train(config, resume=args.resume)
    LOGGER.info("finished run in %s", run_dir)


def cmd_dereplicate(args: argparse.Namespace) -> None:
    from hsqc_atlas.model.dereplicate import dereplication_report

    for split in args.splits:
        dereplication_report(
            args.run,
            split,
            formula_sources=args.formula_sources,
            ppm=args.ppm,
            peak_weight=args.peak_weight,
            shift_correction=args.shift_correction,
            device=args.device,
            limit=args.limit,
            measured_references=args.measured_references,
            peak_distance=args.peak_distance,
            measured_offset=args.measured_offset,
        )


def cmd_paper_summary(args: argparse.Namespace) -> None:
    import shutil

    from hsqc_atlas.model.paper_section import build_summary

    # The tables and the summary are written next to the manifest, so the manifest is copied to the output folder.
    folder = Path(args.output)
    folder.mkdir(parents=True, exist_ok=True)
    manifest = folder / Path(args.manifest).name
    if Path(args.manifest).resolve() != manifest.resolve():
        shutil.copyfile(args.manifest, manifest)
    build_summary(manifest)


def cmd_paper_score(args: argparse.Namespace) -> None:
    from hsqc_atlas.model.paper_section import score_missing

    scored = score_missing(Path(args.manifest), jobs=args.jobs, with_test_splits=args.with_test_splits)
    LOGGER.info("scored %s rows: %s", len(scored), ", ".join(scored) or "none was missing")


def cmd_add_atlas_release(args: argparse.Namespace) -> None:
    """Write the measured table of this data root from the released HSQC-Atlas, with the other collections if given."""
    from hsqc_atlas.model.data import atlas_release

    raw = paths.raw_dir()
    target = raw / paths.EXPERIMENTAL_CSV_NAMES[0]
    existing = [raw / name for name in paths.EXPERIMENTAL_CSV_NAMES if (raw / name).exists()]
    if existing:
        raise FileExistsError(f"{existing[0]} exists already; a measured table is not written twice")
    release = atlas_release.release_rows(Path(args.release).expanduser(), processes=args.processes)
    if args.base is None:
        table, counts = release, {"rows of the release, added": len(release), "rows written": len(release)}
    else:
        table, counts = atlas_release.replace_atlas_rows(Path(args.base).expanduser(), release)
    raw.mkdir(parents=True, exist_ok=True)
    table.to_csv(target, index=False)
    by_route = (
        release["notes"]
        .str.extract(r"route=([^;]*)")[0]
        .value_counts()
        .rename_axis("route")
        .reset_index(name="spectra")
    )
    base_note = (
        "No other collection was given, so the table holds HSQC-Atlas alone."
        if args.base is None
        else f"The rows of the other collections are those of `{Path(args.base).name}`, unchanged; an HSQC-Atlas "
        "row of that file is replaced by the release."
    )
    _write_report(
        "atlas_release.md",
        [
            reporting.report_header(
                "The released HSQC-Atlas as rows of the measured table",
                f"hsqc-model add-atlas-release --release {args.release}"
                + (f" --base {args.base}" if args.base is not None else ""),
            ),
            f"One row per peak list of the release that has a structure, written to `{target.name}`. {base_note} "
            "Next: `hsqc-model ingest-experimental`.",
            reporting.section("Rows", reporting.counts_table(counts)),
            reporting.section("Peak lists of the release with a structure, by route", by_route),
        ],
    )


def cmd_link_data_root(args: argparse.Namespace) -> None:
    from hsqc_atlas.model.paper_section import link_data_root

    link_data_root(Path(args.source), paths.data_root())


def cmd_paper_figure(args: argparse.Namespace) -> None:
    from hsqc_atlas.model.figures import draw_section_figure

    for source in args.formula_sources:
        draw_section_figure(Path(args.folder), formula_source=source)


def cmd_paper_readouts(args: argparse.Namespace) -> None:
    from hsqc_atlas.model.paper_readouts import TEST_RANDOM, TEST_SCAFFOLD, VALIDATION, write_readouts

    base = Path(args.folder)
    folders = {VALIDATION: base, TEST_SCAFFOLD: base.with_name(f"{base.name}_{TEST_SCAFFOLD}")}
    random_test = base.with_name(f"{base.name}_{TEST_RANDOM}")
    if random_test.exists():
        folders[TEST_RANDOM] = random_test
    output = write_readouts(
        folders,
        paths.data_root(),
        Path(args.output) if args.output else base / "readouts.md",
        lowgrade_table=Path(args.lowgrade_table) if args.lowgrade_table else None,
        offset_compounds=Path(args.offset_compounds) if args.offset_compounds else None,
    )
    LOGGER.info("wrote %s", output)


def cmd_offset_check(args: argparse.Namespace) -> None:
    from hsqc_atlas.model.offset_check import write_offset_check

    write_offset_check(args.run, device=args.device)


def cmd_predict(args: argparse.Namespace) -> None:
    from hsqc_atlas.model.data.peaks import parse_peak_string
    from hsqc_atlas.model.inference import Predictor

    has_mass = args.mz is not None or bool(args.formula)
    peak_matching = has_mass and not args.no_peak_matching
    predictor = Predictor.load(
        args.run,
        device=args.device,
        beam_size=args.beam_size,
        peak_matching=peak_matching,
        shift_correction=args.shift_correction,
    )
    predictions = predictor.predict(
        parse_peak_string(args.peaks),
        args.solvent,
        k=args.k,
        formula=args.formula,
        formula_mode=args.formula_mode,
        mz=args.mz,
        ion_mode=args.ion_mode,
        adducts=args.adducts,
        ppm=args.ppm,
        peak_weight=args.peak_weight,
    )
    # A user reads the similarity (0 to 1, 1 is a perfect match); the distance stays on the prediction.
    frame = pd.DataFrame([vars(p) | {"peak_distance": p.peak_similarity} for p in predictions]).rename(
        columns={"peak_distance": "peak_similarity"}
    )
    # This is the command's output, not a diagnostic.
    print(frame.to_string(index=False))  # noqa: T201


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hsqc-model", description=__doc__)
    parser.add_argument("--verbose", action="store_true")
    commands = parser.add_subparsers(dest="command", required=True)

    for name, function, help_text in [
        ("ingest-experimental", cmd_ingest_experimental, "build experimental.parquet and its audit"),
        ("ingest-simulated", cmd_ingest_simulated, "build simulated.parquet and its audit"),
    ]:
        sub = commands.add_parser(name, help=help_text)
        sub.add_argument("--processes", type=int, default=_default_processes())
        sub.set_defaults(function=function)

    commands.add_parser("build-library", help="build the retrieval library").set_defaults(function=cmd_build_library)
    commands.add_parser(
        "build-formulas", help="molecular formula of every library structure (for dereplication and --formula)"
    ).set_defaults(function=cmd_build_formulas)
    commands.add_parser("split", help="build the splits and run the leak checks").set_defaults(function=cmd_split)
    commands.add_parser("fit-noise", help="fit the noise model").set_defaults(function=cmd_fit_noise)

    sub = commands.add_parser(
        "assign-atoms", help="shift correction, 1 of 2: infer which atoms each simulated peak belongs to"
    )
    sub.add_argument("--rounds", type=int, default=20, help="turns of table and assignment after the first guess")
    sub.add_argument("--workers", type=int, default=_default_processes())
    sub.set_defaults(function=cmd_assign_atoms)

    sub = commands.add_parser(
        "paper-summary",
        help="collect the per-query tables of the paper section named in a manifest and write their summary",
    )
    sub.add_argument("--manifest", default=str(paths.configs_dir() / "paper_rows.yaml"))
    sub.add_argument(
        "--output", default=str(PAPER_SECTION_FOLDER), help="folder for the manifest copy, tables/ and summary.csv"
    )
    sub.set_defaults(function=cmd_paper_summary)

    sub = commands.add_parser(
        "paper-score",
        help="score every row of the paper-section manifest that has no per-query table yet, each in its data root",
    )
    sub.add_argument("--manifest", default=str(paths.configs_dir() / "paper_rows.yaml"))
    sub.add_argument("--jobs", type=int, default=2, help="rows scored at the same time")
    sub.add_argument(
        "--with-test-splits",
        action="store_true",
        help="also score rows on a test_* split; they are scored once, on purpose, and never chosen from",
    )
    sub.set_defaults(function=cmd_paper_score)

    sub = commands.add_parser(
        "add-atlas-release",
        help="write the measured table of $HSQC_MODEL_DATA from the released HSQC-Atlas tables: one row per peak "
        "list with a structure, next to the rows of the other collections when --base names their table",
    )
    sub.add_argument("--release", required=True, help="the release folder, for example data/zenodo/HSQC-Atlas_v1")
    sub.add_argument(
        "--base",
        default=None,
        help="measured table (CSV) of the other collections; its HSQC-Atlas rows, if any, are replaced",
    )
    sub.add_argument("--processes", type=int, default=1)
    sub.set_defaults(function=cmd_add_atlas_release)

    sub = commands.add_parser(
        "link-data-root",
        help="make $HSQC_MODEL_DATA a data root that links every table of --source except the shift correction, "
        "for an ablation that fits its own",
    )
    sub.add_argument("--source", required=True, help="the data root to link, for example data/model/paper")
    sub.set_defaults(function=cmd_link_data_root)

    sub = commands.add_parser(
        "paper-figure",
        help="draw the figure of the paper's model section from the summary and tables of `hsqc-model paper-summary`",
    )
    sub.add_argument("--folder", default=str(PAPER_SECTION_FOLDER), help="the output folder of `paper-summary`")
    sub.add_argument("--formula-sources", nargs="+", choices=["exact", "mz_positive", "mz_negative"], default=["exact"])
    sub.set_defaults(function=cmd_paper_figure)

    sub = commands.add_parser(
        "paper-readouts",
        help="write the numbers of the supplementary text and of Supplementary Table 1 (intervals over scaffolds, "
        "accuracy by the source of the query and by its closest training compound, known compounds without "
        "duplicated measurements) from the folders of "
        "`hsqc-model paper-summary`; $HSQC_MODEL_DATA is the data root of the paper data",
    )
    sub.add_argument(
        "--folder",
        default=str(PAPER_SECTION_FOLDER),
        help="the `paper-summary` folder of the validation rows; the test rows are read from <folder>_test_scaffold "
        "and, if it exists, <folder>_test_random",
    )
    sub.add_argument("--output", default=None, help="the report to write; default <folder>/readouts.md")
    sub.add_argument(
        "--lowgrade-table",
        default=None,
        help="per-query table of `dereplicate --splits val_scaffold_lowgrade --no-measured-references`, to add the "
        "validation spectra with incomplete peak lists",
    )
    sub.add_argument(
        "--offset-compounds",
        default=None,
        help="CSV with a column `ik14`: the compounds the offset of the experimental references was chosen on, to add "
        "the accuracy for the known compounds that are not among them",
    )
    sub.set_defaults(function=cmd_paper_readouts)

    sub = commands.add_parser(
        "offset-check",
        help="choose the offset of the experimental references on half of the known-compound queries and read the "
        "accuracy on the other half; scores the known-compound queries and `val_scaffold`, no test split",
    )
    sub.add_argument("--run", required=True, help="the fine-tune with a known-compound hold-out")
    sub.add_argument("--device", default="auto")
    sub.set_defaults(function=cmd_offset_check)

    sub = commands.add_parser(
        "correction-residuals",
        help="write measured minus simulated shift of every matched peak, before and after the stored correction",
    )
    sub.set_defaults(function=cmd_correction_residuals)

    sub = commands.add_parser(
        "fit-shift-correction",
        help="shift correction, 2 of 2: fit measured minus simulated and store the shift of every simulated peak",
    )
    sub.add_argument("--epochs", type=int, default=30)
    sub.add_argument("--fits", type=int, default=5, help="networks with different seeds whose mean is stored")
    sub.add_argument(
        "--exclude-source",
        action="append",
        metavar="SOURCE",
        help="leave the training spectra of this source out of the fit (repeatable); an ablation, run it in a "
        "data root of its own because it replaces the root's correction",
    )
    sub.add_argument(
        "--measured-fraction",
        type=float,
        default=1.0,
        help="share of the measured training molecules the fit uses (an ablation, as --exclude-source)",
    )
    sub.add_argument(
        "--known-holdout-fraction",
        type=float,
        default=0.0,
        help="leave out the training spectra a run with this data.known_holdout_fraction holds out as "
        "known-compound queries, so the correction that scores them has not seen them (a data root of its own)",
    )
    sub.set_defaults(function=cmd_fit_shift_correction)

    sub = commands.add_parser(
        "extract-mnova",
        help="read the predicted HSQC spectra of the MestReNova export (zip archives) into a raw file that "
        "`hsqc-model ingest-simulated` adds to the simulated library",
    )
    sub.add_argument("--archives", default=None, help="folder with the zip archives of the export")
    sub.add_argument("--folder", default=None, help="folder with an unzipped export (`mol-N-hsqc.json` files)")
    sub.add_argument("--source", default="mnova_hsqc_atlas", help="value of the `source` column of the new rows")
    sub.add_argument(
        "--output",
        choices=paths.SIMULATED_EXTRA_PARQUET_NAMES,
        default=paths.SIMULATED_EXTRA_PARQUET_NAMES[0],
        help="raw file to write",
    )
    sub.set_defaults(function=cmd_extract_mnova)

    sub = commands.add_parser(
        "add-simulated-subset",
        help="store a named list of molecules that a run's simulated spectra can be limited to "
        "(`data.simulated_subset`), from a table with an InChIKey first block per row",
    )
    sub.add_argument("--name", required=True, help="lower-case letters, digits and underscores")
    sub.add_argument("--file", required=True, help="CSV or TSV with a header row")
    sub.add_argument("--column", default="inchikey14", help="column with the first InChIKey block (ik14)")
    sub.set_defaults(function=cmd_add_simulated_subset)

    sub = commands.add_parser(
        "build-paper-data",
        help="fill this data root ($HSQC_MODEL_DATA) with the measured spectra the paper model may use "
        "and the simulated spectra of the plant list and of those compounds, taken from another data root",
    )
    sub.add_argument("--source", required=True, help="data root to take the tables from, for example data/model/full")
    sub.add_argument("--subset", default="coconut_plants", help="named list of molecules for pretraining")
    sub.add_argument("--overwrite", action="store_true", help="replace the tables this data root already has")
    sub.set_defaults(function=cmd_build_paper_data)

    sub = commands.add_parser("train", help="run one training job")
    sub.add_argument("--config", required=True, help="a packaged config name such as `fp_only_plants`, or a YAML path")
    sub.add_argument(
        "--set",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="override a config value, e.g. batch.batch_size=64",
    )
    sub.add_argument("--resume", action="store_true", help="continue from last.pt of this run")
    sub.set_defaults(function=cmd_train)

    def add_shift_correction_argument(sub: argparse.ArgumentParser) -> None:
        sub.add_argument(
            "--shift-correction",
            action=argparse.BooleanOptionalAction,
            default=True,
            help="move the simulated reference spectra by the stored shift correction for the query's solvent "
            "(built by `hsqc-model assign-atoms` and `hsqc-model fit-shift-correction`); on by default, "
            "--no-shift-correction compares the simulated spectra as they are",
        )

    def add_inference_arguments(sub: argparse.ArgumentParser) -> None:
        sub.add_argument("--run", required=True, help="run name, run directory or checkpoint file")
        sub.add_argument("--device", default="auto")
        sub.add_argument("--beam-size", type=int, default=20)

    sub = commands.add_parser(
        "dereplicate", help="score dereplication with a mass: peak matching, fingerprint head and both combined"
    )
    sub.add_argument("--run", required=True, help="run name, run directory or checkpoint file")
    sub.add_argument("--device", default="auto")
    sub.add_argument("--splits", nargs="+", required=True)
    sub.add_argument("--limit", type=int, default=None)
    sub.add_argument(
        "--no-measured-references",
        dest="measured_references",
        action="store_false",
        help="rank against the simulated reference spectra alone; the report ends in _simulated_references",
    )
    sub.add_argument(
        "--peak-distance",
        choices=["assignment", "published"],
        default="assignment",
        help="distance of peak matching: ours, or the published modified Hungarian distance of NMR molecular "
        "networking as a baseline (the report ends in _published_distance)",
    )
    sub.add_argument(
        "--measured-offset",
        type=float,
        default=0.0,
        help="add this to the distance of a measured reference spectrum before the closest reference of a "
        "candidate is taken. 0 is the default ranking",
    )
    sub.add_argument(
        "--formula-sources",
        nargs="+",
        choices=["exact", "mz_positive", "mz_negative"],
        default=["exact", "mz_positive", "mz_negative"],
        help="what is known about the mass: the exact formula, or the m/z read with the default adducts of an ion mode",
    )
    sub.add_argument("--ppm", type=float, default=DEFAULT_PPM)
    sub.add_argument(
        "--peak-weight",
        type=float,
        default=None,
        help=f"share of peak matching in the ranking of the structures of a mass; {DEFAULT_PEAK_WEIGHT:g} by default",
    )
    add_shift_correction_argument(sub)
    sub.set_defaults(function=cmd_dereplicate)

    sub = commands.add_parser("predict", help="rank structures for one peak list")
    add_inference_arguments(sub)
    sub.add_argument("--peaks", required=True, help='"13C:1H|13C:1H|..." in ppm')
    sub.add_argument("--solvent", default=None)
    sub.add_argument("-k", type=int, default=5, help="candidates to return")
    sub.add_argument(
        "--formula",
        nargs="+",
        default=None,
        help="neutral molecular formula, e.g. C9H8O4, only when it is certain; otherwise give --mz",
    )
    sub.add_argument("--mz", type=float, default=None, help="measured m/z of the ion; needs --ion-mode or --adducts")
    sub.add_argument(
        "--ion-mode", choices=list(ION_MODES), default=None, help="allows the most common adducts of that mode"
    )
    sub.add_argument(
        "--adducts",
        nargs="+",
        default=None,
        choices=list(ADDUCTS),
        metavar="ADDUCT",
        help="the adducts the ion may be, in place of the default ones of the ion mode; known: " + " ".join(ADDUCTS),
    )
    sub.add_argument("--ppm", type=float, default=DEFAULT_PPM, help="mass tolerance on the m/z")
    sub.add_argument(
        "--no-peak-matching",
        action="store_true",
        help="with a mass, rank with the model alone instead of peak matching plus the fingerprint head",
    )
    sub.add_argument(
        "--peak-weight",
        type=float,
        default=DEFAULT_PEAK_WEIGHT,
        help="share of peak matching in the ranking of the structures of a mass",
    )
    add_shift_correction_argument(sub)
    sub.add_argument(
        "--formula-mode",
        choices=["prefer", "filter"],
        default="prefer",
        help="prefer: candidates of that formula or mass first; filter: only those",
    )
    sub.set_defaults(function=cmd_predict)
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    args.function(args)


if __name__ == "__main__":
    main()
