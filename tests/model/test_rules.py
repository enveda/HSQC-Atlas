"""Solvent classes, licence classes and peak parsing."""

import numpy as np
import pytest

from hsqc_atlas.model.data import licence, peaks
from hsqc_atlas.model.data.solvent import classify_solvent


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, "unknown"),
        (float("nan"), "unknown"),
        ("", "unknown"),
        ("CDCl3", "chloroform"),
        ("Chloroform-d 100.0 %", "chloroform"),
        ("CD3OD", "methanol"),
        ("MeOH-d4", "methanol"),
        ("DMSO-d6", "dmso"),
        ("100%_DMSO", "dmso"),
        ("C5D5N", "pyridine"),
        ("pyridine-d5", "pyridine"),
        ("acetone-d6", "acetone"),
        ("C6D6", "benzene"),
        ("Water", "water"),
        ("H2O+D2O_met", "water"),
        ("90% H2O, 10% D2O, 15 μM DSS (sodium trimethylsilylpropanesulfonate)", "water"),
        ("CDCl3+CD3OD", "mixed"),
        ("CD3OD+CDCl3", "mixed"),
        ("THF-d8", "other"),
    ],
)
def test_classify_solvent(raw, expected):
    assert classify_solvent(raw) == expected


@pytest.mark.parametrize(
    ("notes", "expected"),
    [
        ("a=1;paper_license=CC BY;b=2", "permissive"),
        ("paper_license=cc-by", "permissive"),
        ("paper_license=cc-by-sa", "permissive"),
        ("paper_license=http://creativecommons.org/licenses/by/4", "permissive"),
        ("paper_license=public-domain", "permissive"),
        ("paper_license=CC BY-NC", "nc"),
        ("paper_license=CC BY NC SA", "nc"),
        ("paper_license=CCBYNC", "nc"),
        ("paper_license=CC BY-NC-ND", "nd"),
        ("paper_license=cc-by-nd", "nd"),
        ("paper_license=not-stated", "assumed_open"),
        ("structure_source=read from the paper", "assumed_open"),
        (None, "assumed_open"),
        ("paper_license=http://www.springer.com/tdm", "protected"),
        ("paper_license=other-oa", "protected"),
    ],
)
def test_atlas_paper_licence(notes, expected):
    assert licence.classify_licence("HSQC-Atlas", "paper licence in notes", notes) == expected


@pytest.mark.parametrize(
    ("source", "raw_licence", "expected"),
    [
        ("2DNMRGym", "CC-BY-NC-4.0 (data, HF dataset card); MIT (code)", "nc"),
        ("HMDB", "CC-BY-NC-4.0", "nc"),
        # "licence" contains the letters "nc"; the class must come from the source, not a substring match.
        ("BMRB", "open (BMRB public archive; MANIFEST.tsv licence column 'open (BMRB)')", "permissive"),
        ("Edmond", "CC BY 4.0", "permissive"),
        ("NMReDATA", "cc-by-4.0", "permissive"),
        ("NMReDATA", None, "unknown"),
        ("MetaboMiner", "MIT (mcfNMR repository)", "unknown"),
    ],
)
def test_source_licence(source, raw_licence, expected):
    assert licence.classify_licence(source, raw_licence, None) == expected


def test_open_flags():
    assert licence.is_open_recorded("nc") and licence.is_open("nc")
    assert licence.is_open("assumed_open") and not licence.is_open_recorded("assumed_open")
    assert not licence.is_open("protected") and not licence.is_open("unknown")


def test_parse_peak_string_is_carbon_first_and_skips_garbage():
    parsed = peaks.parse_peak_string("19.5:1.07|75.5:4.67|bad|12:x|")
    assert parsed.shape == (2, 2)
    assert parsed[0, 0] == pytest.approx(19.5) and parsed[0, 1] == pytest.approx(1.07)
    assert peaks.parse_peak_string(None).shape == (0, 2)


def test_clean_peaks_drops_out_of_range():
    spectrum = np.array([[20.0, 1.0], [300.0, 1.0], [20.0, 20.0], [np.nan, 1.0]], dtype=np.float32)
    assert len(peaks.clean_peaks(spectrum)) == 1


def test_coverage_counts_distinct_carbons():
    spectrum = np.array([[20.0, 1.0], [20.0, 1.5], [40.0, 2.0]], dtype=np.float32)
    assert peaks.coverage(spectrum, 4) == pytest.approx(0.5)
    assert np.isnan(peaks.coverage(spectrum, 0))


def test_assignment_distance():
    a = np.array([[20.0, 1.0], [40.0, 2.0]], dtype=np.float32)
    assert peaks.assignment_distance(a, a) == pytest.approx(0.0)
    shifted = a + np.array([1.0, 0.0], dtype=np.float32)  # 1 ppm of 13C costs 0.1
    assert peaks.assignment_distance(a, shifted) == pytest.approx(0.1, abs=1e-5)
    far = np.array([[200.0, 9.0]], dtype=np.float32)  # nothing matches: every peak is unmatched
    assert peaks.assignment_distance(a, far) == pytest.approx(3 / 2)


def test_peak_key_ignores_order():
    a = np.array([[20.0, 1.0], [40.0, 2.0]], dtype=np.float32)
    assert peaks.peak_key(a) == peaks.peak_key(a[::-1])


def test_missing_experimental_csv_says_where_it_is_looked_for(tmp_path, monkeypatch):
    from hsqc_atlas.model import paths

    monkeypatch.setenv("HSQC_MODEL_DATA", str(tmp_path))
    with pytest.raises(FileNotFoundError, match="Experimental table not found") as error:
        paths.find_experimental_csv()
    message = str(error.value)
    assert str(tmp_path) in message and paths.EXPERIMENTAL_CSV_NAMES[0] in message
    (tmp_path / "raw").mkdir()
    (tmp_path / "raw" / paths.EXPERIMENTAL_CSV_NAMES[0]).write_bytes(b"")
    assert paths.find_experimental_csv().name == paths.EXPERIMENTAL_CSV_NAMES[0]


def test_the_similarity_shown_to_a_user_is_the_distance_between_zero_and_one():
    from hsqc_atlas.model.data.peaks import MAX_ASSIGNMENT_DISTANCE, assignment_distance, similarity_of_distance

    same = np.array([[20.0, 1.0], [70.0, 4.0]], dtype=np.float32)
    apart = np.array([[150.0, 9.0], [110.0, 7.0]], dtype=np.float32)
    assert similarity_of_distance(assignment_distance(same, same)) == 1.0
    # Two lists of the same length without one accepted pair are the largest distance there is.
    assert assignment_distance(same, apart) == MAX_ASSIGNMENT_DISTANCE
    assert similarity_of_distance(assignment_distance(same, apart)) == 0.0
    assert similarity_of_distance(assignment_distance(same, same[:1])) == 0.75
    assert similarity_of_distance(2.0000001) == 0.0  # float32 rounding is not an error
    with pytest.raises(ValueError, match="between 0 and"):
        similarity_of_distance(2.5)


def test_the_published_hungarian_distance_is_the_one_of_nmr_networking():
    import importlib.util
    from pathlib import Path

    from hsqc_atlas.model.data.peaks import PEAK_DISTANCES, assignment_distance, published_hungarian_distance

    limit = float(np.hypot(0.5 / 0.01, 2.5 / 0.2))
    a = np.array([[20.0, 1.00], [75.0, 4.50], [120.0, 5.30]])
    assert published_hungarian_distance(a, a) == pytest.approx(0.0)
    # One peak 0.2 ppm off in 13C and 0.01 ppm in 1H: sqrt(1 + 1) uncertainties, over three peaks.
    moved = a + np.array([[0.2, 0.01], [0.0, 0.0], [0.0, 0.0]])
    assert published_hungarian_distance(a, moved) == pytest.approx(np.sqrt(2) / 3)
    # A missing peak costs the functional-group range; an empty list is the range itself.
    assert published_hungarian_distance(a, a[:2]) == pytest.approx(limit / 3)
    assert published_hungarian_distance(a, np.zeros((0, 2))) == pytest.approx(limit)
    # A pair outside the range pays its distance plus the penalty.
    far = a + np.array([[0.0, 0.0], [0.0, 0.0], [11.0, 0.0]])
    assert published_hungarian_distance(a, far) == pytest.approx((11.0 / 0.2 + 1.0) / 3)
    inside = a + np.array([[0.0, 0.0], [0.0, 0.0], [10.0, 0.0]])  # 50 uncertainties, inside the range of 51.5
    assert published_hungarian_distance(a, inside) == pytest.approx(10.0 / 0.2 / 3)
    assert PEAK_DISTANCES == {"assignment": assignment_distance, "published": published_hungarian_distance}

    # Against the published code itself, when a checkout of it is under reference/ or next to this repository.
    root = Path(__file__).resolve().parents[2]
    relative = "NMR-Networking/src/nmr_networking/similarity/cost_functions.py"
    source = next((path for path in (root / "reference" / relative, root.parent / relative) if path.exists()), None)
    if source is None:
        pytest.skip("no checkout of NMR-Networking under reference/ or next to this repository")
    spec = importlib.util.spec_from_file_location("nmr_networking_cost_functions", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    rng = np.random.default_rng(0)
    for _ in range(50):
        first = np.column_stack([rng.uniform(10, 160, n := int(rng.integers(1, 25))), rng.uniform(0.5, 8.0, n)])
        second = np.column_stack([rng.uniform(10, 160, m := int(rng.integers(1, 25))), rng.uniform(0.5, 8.0, m)])
        if rng.random() < 0.5:  # a noisy copy, so that pairs inside the range are tested as well
            second = first[: max(1, n - 2)] + rng.normal(0, [0.5, 0.05], (max(1, n - 2), 2))
        published, _ = module.modified_hungarian_distance(first[:, ::-1], second[:, ::-1])
        assert published_hungarian_distance(first, second) == pytest.approx(published, rel=1e-9)
