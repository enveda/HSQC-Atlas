"""The step reports: a header, sections with a table each, and the counts of the raw measured table."""

from datetime import UTC, datetime

import numpy as np
import pandas as pd

from hsqc_atlas.model.constants import (
    MAX_HEAVY_ATOMS,
    MIN_PEAKS,
    TEST_MAX_COVERAGE,
    TEST_MIN_COVERAGE,
    TRAIN_MIN_COVERAGE,
)
from hsqc_atlas.model.data import licence
from hsqc_atlas.model.evaluate import markdown_table


def measure_experimental(raw: pd.DataFrame) -> dict[str, int]:
    """Counts of the raw measured table, before ingestion: sources, licence classes and quality grades."""
    lic_class = pd.Series(
        [
            licence.classify_licence(s, lic, notes)
            for s, lic, notes in zip(raw["source"], raw["licence"], raw["notes"], strict=True)
        ],
        index=raw.index,
    )
    recorded = lic_class.map(licence.is_open_recorded)
    is_open = lic_class.map(licence.is_open)
    distinct_carbons = (
        raw["peaks_raw"]
        .fillna("")
        .map(lambda text: len({pair.split(":")[0] for pair in text.split("|") if ":" in pair}))
    )
    coverage = distinct_carbons / raw["n_c_with_h"].replace(0, np.nan)
    usable = (raw["n_peaks"] >= MIN_PEAKS) & (raw["n_heavy"] <= MAX_HEAVY_ATOMS)
    train_grade = usable & (coverage >= TRAIN_MIN_COVERAGE)
    test_grade = usable & coverage.between(TEST_MIN_COVERAGE, TEST_MAX_COVERAGE)
    is_atlas, is_gym = raw["source"] == "HSQC-Atlas", raw["source"] == "2DNMRGym"
    measured = {
        "spectra": len(raw),
        "unique structures (full InChIKey)": raw["inchikey_standardised"].nunique(),
        "unique connectivities (inchikey14)": raw["inchikey14"].nunique(),
        "HSQC-Atlas spectra": int(is_atlas.sum()),
        "2DNMRGym spectra": int(is_gym.sum()),
        "other sources, spectra": int((~is_atlas & ~is_gym).sum()),
        "solvent missing": int(raw["solvent"].isna().sum()),
        "spectra with a phase sign": int((raw["has_phase_sign"] == "yes").sum()),
        "spectra with intensity": int((raw["has_intensity"] == "yes").sum()),
        "is_open_recorded spectra": int(recorded.sum()),
        "is_open_recorded connectivities": raw.loc[recorded, "inchikey14"].nunique(),
        "is_open spectra": int(is_open.sum()),
        "is_open connectivities": raw.loc[is_open, "inchikey14"].nunique(),
        "train_grade spectra (raw definition)": int(train_grade.sum()),
        "train_grade connectivities (raw definition)": raw.loc[train_grade, "inchikey14"].nunique(),
        "test_grade spectra (raw definition)": int(test_grade.sum()),
        "test_grade connectivities (raw definition)": raw.loc[test_grade, "inchikey14"].nunique(),
        "test_grade and is_open_recorded spectra": int((test_grade & recorded).sum()),
        "train_grade and is_open spectra": int((train_grade & is_open).sum()),
        "train_grade and is_open connectivities": raw.loc[train_grade & is_open, "inchikey14"].nunique(),
    }
    for name, count in lic_class.value_counts().items():
        measured[f"lic_class {name}"] = int(count)
    return measured


def counts_table(counts: dict[str, int]) -> pd.DataFrame:
    return pd.DataFrame({"quantity": list(counts), "value": list(counts.values())})


def report_header(title: str, command: str) -> str:
    stamp = datetime.now(tz=UTC).strftime("%Y-%m-%d %H:%M UTC")
    return f"# {title}\n\nGenerated {stamp} by `{command}`."


def section(title: str, frame: pd.DataFrame, note: str = "", float_format: str = "{:.3f}") -> str:
    body = markdown_table(frame, float_format=float_format)
    return f"## {title}\n\n{note + chr(10) + chr(10) if note else ''}{body}"
