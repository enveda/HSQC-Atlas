"""Peak matching and the fingerprint head in one ranking of the structures that fit a mass."""

import numpy as np
import pandas as pd
import pytest

from hsqc_atlas.model import chem
from hsqc_atlas.model.baseline import MeasuredSelection, Reference, reference_spectra
from hsqc_atlas.model.data.arrays import Ragged
from hsqc_atlas.model.data.store import SpectrumSet
from hsqc_atlas.model.dereplicate import (
    NOT_FOUND,
    TOP_ABSENT,
    TOP_CORRECT,
    accuracy_table,
    agreement_table,
    ranks_of_truth,
    score_queries,
    separation,
    top_hit_distances,
    top_hit_tables,
    tops_agree,
)
from hsqc_atlas.model.inference import (
    RANKED_BY_BOTH,
    RANKED_BY_FINGERPRINT,
    RANKED_BY_MODEL,
    MassRanking,
    Predictor,
    combine_peak_and_fingerprint,
)
from hsqc_atlas.model.mass import monoisotopic_mass, mz_of
from tests.model.test_formula import ASPIRIN, ISOMER, LIBRARY_SMILES, OTHERS, _library, _predictor, _spectra


def _spectrum_set(smiles: list[str], spectra: list[np.ndarray], **columns: object) -> SpectrumSet:
    offsets = np.array([0, *np.cumsum([len(s) for s in spectra])])
    meta = pd.DataFrame({"ik14": [chem.ik14_of_smiles(s) for s in smiles], **columns})
    return SpectrumSet(
        meta=meta,
        peaks_c=Ragged(np.concatenate([s[:, 0] for s in spectra]), offsets),
        peaks_h=Ragged(np.concatenate([s[:, 1] for s in spectra]), offsets),
    )


def _reference(library, smiles: list[str], spectra: list[np.ndarray]) -> Reference:
    spectrum_set = _spectrum_set(smiles, spectra)
    return Reference(spectra=spectrum_set, library_row=library.rows_for(spectrum_set.meta["ik14"].to_numpy()))


def _with_reference(reference_smiles: list[str], spectra: list[np.ndarray]) -> Predictor:
    library = _library()
    predictor = _predictor(library)
    predictor.reference = _reference(library, reference_smiles, spectra)
    return predictor


def test_the_reference_is_every_simulated_spectrum_plus_the_open_training_spectra():
    spectra = _spectra(5)
    experimental = _spectrum_set(
        [ASPIRIN, ISOMER, OTHERS[0], OTHERS[1]],
        spectra[:4],
        split=["train", "train", "val_scaffold", "train"],
        is_open=[True, False, True, True],
        train_grade=[True, True, True, False],
    )
    simulated = _spectrum_set([OTHERS[2], OTHERS[0]], [spectra[4], np.zeros((0, 2), dtype=np.float32)], n_peaks=[6, 0])
    reference, n_simulated, n_train = reference_spectra(experimental, simulated)
    assert (n_simulated, n_train) == (1, 1)  # the empty simulated spectrum and the closed, low-grade, held-out rows go
    assert reference.meta["ik14"].tolist() == [chem.ik14_of_smiles(OTHERS[2]), chem.ik14_of_smiles(ASPIRIN)]
    assert np.allclose(reference.peaks(1), spectra[0])


def test_a_run_on_every_split_and_licence_takes_every_measured_spectrum_but_the_excluded_ones_as_reference():
    spectra = _spectra(6)
    experimental = _spectrum_set(
        [ASPIRIN, ISOMER, OTHERS[0], OTHERS[1], OTHERS[2]],
        spectra[:5],
        split=["train", "train", "val_scaffold", "heldout_unreleasable", "excluded"],
        is_open=[True, False, True, False, False],
        train_grade=[True, True, True, False, True],
    )
    simulated = _spectrum_set([OTHERS[2]], [spectra[5]], n_peaks=[6])
    internal = MeasuredSelection(splits=("*",), open_only=False)
    reference, n_simulated, n_measured = reference_spectra(experimental, simulated, internal)
    assert (n_simulated, n_measured) == (1, 3)  # the low-grade spectrum and the excluded spectrum stay out
    assert reference.meta["ik14"].tolist()[1:] == [chem.ik14_of_smiles(s) for s in (ASPIRIN, ISOMER, OTHERS[0])]
    _, _, n_open = reference_spectra(experimental, simulated, MeasuredSelection(splits=("*",)))
    assert n_open == 2  # the same splits, open spectra only


def test_a_held_out_split_cannot_score_a_run_that_trained_on_it():
    open_model, internal = MeasuredSelection(), MeasuredSelection(splits=("*",), open_only=False)
    for split in ("val_scaffold", "test_scaffold", "excluded", "train"):
        open_model.check_held_out(split)
    for split in ("val_scaffold", "test_random", "heldout_unreleasable", "val_scaffold_lowgrade"):
        with pytest.raises(ValueError, match="trained on the split"):
            internal.check_held_out(split)
    internal.check_held_out("excluded")  # the excluded spectra are never trained on
    internal.check_held_out("train")  # read as a score on training data, as for the open model
    assert open_model.describe() == "the open training spectra"
    assert internal.describe() == "the measured spectra of every split but the excluded spectra, every licence"


def test_peak_matching_takes_the_closest_reference_spectrum_of_each_candidate():
    library = _library()
    query, other = _spectra(2)
    reference = _reference(library, [ASPIRIN, ASPIRIN, ISOMER], [other, query, other])
    rows = library.rows_for(np.array([chem.ik14_of_smiles(s) for s in (ASPIRIN, ISOMER, OTHERS[0])]))
    distances = reference.distances(query, rows)
    assert distances[0] == pytest.approx(0.0)  # aspirin has two spectra, one of them is the query itself
    assert 0 < distances[1] <= 2  # unmatched peaks count on both sides, so 2 is the worst
    assert np.isnan(distances[2])  # no reference spectrum
    assert reference.has_spectrum(rows).tolist() == [True, True, False]


def test_the_two_scores_are_standardised_and_mixed():
    distance = np.array([0.1, 0.5, 0.9])
    fingerprint = np.array([1.0, 3.0, 2.0])
    assert np.argsort(-combine_peak_and_fingerprint(distance, fingerprint, 1.0)).tolist() == [0, 1, 2]
    assert np.argsort(-combine_peak_and_fingerprint(distance, fingerprint, 0.0)).tolist() == [1, 2, 0]
    mixed = combine_peak_and_fingerprint(distance, fingerprint, 0.5)
    assert mixed == pytest.approx(0.5 * (0.5 - distance) / distance.std() + 0.5 * (fingerprint - 2) / fingerprint.std())
    assert combine_peak_and_fingerprint(np.array([0.3]), np.array([5.0])).tolist() == [0.0]  # one candidate
    with pytest.raises(ValueError, match="peak_weight"):
        combine_peak_and_fingerprint(distance, fingerprint, 1.5)


def test_a_candidate_without_a_reference_spectrum_gets_the_peak_score_its_fingerprint_predicts():
    rng = np.random.default_rng(0)
    fingerprint = rng.normal(size=40)
    standard = (fingerprint - fingerprint.mean()) / fingerprint.std()
    best = int(np.argmax(fingerprint))
    # The bounds below are those of a peak weight of 0.5, whatever the default is.

    agreeing = 0.5 - 0.1 * fingerprint + rng.normal(scale=0.05, size=40)  # the two rankers largely agree
    agreeing[best] = np.nan
    score = combine_peak_and_fingerprint(agreeing, fingerprint, 0.5)
    assert np.isfinite(score).all()
    # Between an average peak score and a peak score as good as its fingerprint score.
    assert 0.5 * standard[best] < score[best] < standard[best]
    assert score[best] > 0.9 * standard[best]  # they agree, so it keeps most of it

    unrelated = rng.uniform(0.1, 0.9, size=40)  # peak matching says nothing about the fingerprint head
    unrelated[best] = np.nan
    score = combine_peak_and_fingerprint(unrelated, fingerprint, 0.5)
    assert score[best] < 0.7 * standard[best]  # close to an average peak score

    # With no reference spectrum anywhere the fingerprint head ranks alone.
    alone = combine_peak_and_fingerprint(np.full(40, np.nan), fingerprint, 0.5)
    assert np.argsort(-alone).tolist() == np.argsort(-fingerprint).tolist()


def test_predict_ranks_the_structures_of_a_mass_by_peak_matching_and_fingerprint():
    query, other = _spectra(2)
    predictor = _with_reference([ISOMER, ASPIRIN], [query, other])
    mz = mz_of(monoisotopic_mass("C9H8O4"), "[M-H]-")
    isomer = chem.ik14_of_smiles(ISOMER)

    by_peaks = predictor.predict(query, mz=mz, ion_mode="negative", formula_mode="filter", peak_weight=1.0)
    assert [p.ik14 for p in by_peaks][0] == isomer and len(by_peaks) == 2
    assert by_peaks[0].peak_distance == pytest.approx(0.0) and by_peaks[1].peak_distance > 0
    # The similarity a user sees is the distance turned round: 1 for a perfect match, never outside 0 to 1.
    assert by_peaks[0].peak_similarity == pytest.approx(1.0)
    assert all(0.0 <= p.peak_similarity < 1.0 for p in by_peaks[1:] if p.peak_distance is not None)
    assert all(p.ranked_by == RANKED_BY_BOTH and p.formula_match and p.in_library for p in by_peaks)

    preferred = predictor.predict(query, mz=mz, ion_mode="negative", k=5, peak_weight=1.0)
    assert [p.ik14 for p in preferred[:2]] == [p.ik14 for p in by_peaks]
    assert len({p.ik14 for p in preferred}) == len(preferred) > 2  # filled up without repeating a structure
    assert all(p.ranked_by == RANKED_BY_MODEL and p.peak_distance is None for p in preferred[2:])

    # Without a mass, and without reference spectra, the model ranks alone.
    assert all(p.ranked_by == RANKED_BY_MODEL for p in predictor.predict(query))
    predictor.reference = None
    assert all(p.ranked_by == RANKED_BY_MODEL for p in predictor.predict(query, mz=mz, ion_mode="negative"))


def test_a_structure_without_a_reference_spectrum_is_placed_by_the_fingerprint_head():
    query, other = _spectra(2)
    predictor = _with_reference([ASPIRIN], [other])
    out = predictor.predict(query, formula="C9H8O4", formula_mode="filter")
    by_ik14 = {p.ik14: p for p in out}
    assert by_ik14[chem.ik14_of_smiles(ASPIRIN)].ranked_by == RANKED_BY_BOTH
    lone = by_ik14[chem.ik14_of_smiles(ISOMER)]
    assert lone.ranked_by == RANKED_BY_FINGERPRINT and lone.peak_distance is None


def test_without_its_reference_spectrum_the_truth_is_ranked_on_the_fingerprint_head():
    from hsqc_atlas.model.dereplicate import _record, top_hits

    # Six candidates; row 7 is the truth, the best peak match by far and the worst fingerprint score.
    ranking = MassRanking(
        rows=np.array([7, 3, 9, 4, 5, 6]),
        score=np.array([5.0, 4.0, 3.0, 2.0, 1.0, 0.0]),
        peak_distance=np.array([0.05, 0.5, 0.6, 0.7, 0.8, 0.9]),
        fingerprint_score=np.array([0.0, 5.0, 4.0, 3.0, 2.0, 1.0]),
    )
    record = _record(ranking, 7, peak_weight=0.7)
    assert record["rank_combined"] == 0 and record["rank_fingerprint_head"] == 5
    assert record["rank_combined_without_reference"] > 0  # the peak match that put it first is gone
    # A truth that the fingerprint head likes loses less: a missing spectrum is never an advantage, but the
    # fingerprint score still counts.
    liked = MassRanking(ranking.rows, ranking.score, ranking.peak_distance, np.array([9.0, 5.0, 4.0, 3.0, 2.0, 1.0]))
    without = _record(liked, 7, peak_weight=0.7)["rank_combined_without_reference"]
    assert 0 <= without < record["rank_combined_without_reference"]
    assert _record(liked, 7, peak_weight=0.0)["rank_combined_without_reference"] == 0  # the head alone
    assert _record(ranking, 8, peak_weight=0.7)["rank_combined_without_reference"] == NOT_FOUND
    assert top_hits(ranking) == {"peak matching": 7, "fingerprint head": 3, "combined": 7}
    empty = MassRanking(np.zeros(0, dtype=np.int64), np.zeros(0), np.zeros(0), np.zeros(0))
    assert set(top_hits(empty).values()) == {NOT_FOUND}


def test_ranks_of_the_truth_for_each_ranker():
    ranking = MassRanking(
        rows=np.array([7, 3, 9]),
        score=np.array([2.0, 1.0, 0.0]),
        peak_distance=np.array([0.4, 0.1, np.nan]),
        fingerprint_score=np.array([1.0, 0.0, 5.0]),
    )
    assert ranks_of_truth(ranking, 7) == {"peak matching": 1, "fingerprint head": 1, "combined": 0}
    assert ranks_of_truth(ranking, 9) == {"peak matching": NOT_FOUND, "fingerprint head": 0, "combined": 2}
    assert set(ranks_of_truth(ranking, 4).values()) == {NOT_FOUND}


def test_scoring_reports_ranks_and_the_top_hit_with_and_without_the_truth():
    query, other, third = _spectra(3)
    predictor = _with_reference([ISOMER, ASPIRIN], [query, other])
    library = predictor.library
    truth = library.rows_for(np.array([chem.ik14_of_smiles(ISOMER), "NOTINLIBRARYXX"]))
    accepted = [frozenset(["C9H8O4"]), frozenset(["C9H8O4"])]
    table = score_queries(predictor, [query, third], np.zeros(2, dtype=np.int64), truth, accepted, peak_weight=1.0)
    first, second = table.iloc[0], table.iloc[1]
    assert first["rank_combined"] == 0 and first["rank_peak_matching"] == 0 and first["top_correct"]
    assert first["top_distance"] == pytest.approx(0.0) and first["absent_top_distance"] > 0
    assert first["truth_has_reference"] and first["n_candidates"] == 2
    assert not second["truth_in_library"] and second["rank_combined"] == NOT_FOUND and not second["top_correct"]
    assert first["rank_combined_without_reference"] >= 0  # still a candidate without its reference spectrum
    assert second["rank_combined_without_reference"] == NOT_FOUND
    # The top hit of every ranker is named, with its similarity to the true structure: 1 when it is the truth.
    for ranker in ("peak_matching", "combined"):
        assert first[f"top_ik14_{ranker}"] == chem.ik14_of_smiles(ISOMER)
        assert first[f"top_tanimoto_{ranker}"] == pytest.approx(1.0)
    assert first["top_ik14_fingerprint_head"] in {chem.ik14_of_smiles(ISOMER), chem.ik14_of_smiles(ASPIRIN)}
    assert second["top_ik14_combined"] in set(library.table["ik14"])  # a wrong hit is still named
    assert np.isnan(second["top_tanimoto_combined"])  # no true structure in the library to compare with

    summary = accuracy_table(table, {"in library": table["truth_in_library"].to_numpy()})
    combined = summary[(summary["ranker"] == "combined")].set_index("queries")
    assert combined.loc["all", "top1"] == 0.5 and combined.loc["in library", "top1"] == 1.0
    kinds = top_hit_distances(table)
    assert len(kinds[TOP_CORRECT]) == 1 and len(kinds[TOP_ABSENT]) == 2
    quantiles, thresholds, _, from_absent = top_hit_tables(table)
    assert from_absent == 1.0  # the true hit matches better than anything left once the truth is gone
    assert quantiles["n"].tolist() == [1, 0, 2] and thresholds[TOP_CORRECT].iloc[0] == 1.0
    agreement = agreement_table(table).set_index("queries")
    assert agreement.loc["true structure in the library", "n"] == 1
    assert agreement.loc["true structure not in library", "n"] == 2


def test_the_rankers_agree_when_both_put_the_same_candidate_first():
    assert tops_agree(np.array([0.1, 0.5]), np.array([3.0, 1.0]))
    assert not tops_agree(np.array([0.1, 0.5]), np.array([1.0, 3.0]))
    assert not tops_agree(np.array([np.nan, 0.5]), np.array([3.0, 1.0]))  # the head's choice has no spectrum
    assert not tops_agree(np.array([np.nan, np.nan]), np.array([3.0, 1.0]))


def test_separation_is_the_chance_that_a_true_hit_matches_better():
    assert separation(np.array([0.1, 0.2]), np.array([0.3, 0.4])) == 1.0
    assert separation(np.array([0.3, 0.4]), np.array([0.1, 0.2])) == 0.0
    assert separation(np.array([0.2, np.nan]), np.array([0.2])) == 0.5
    assert np.isnan(separation(np.array([np.nan]), np.array([0.2])))


def test_library_smiles_cover_the_fixtures():
    assert {ASPIRIN, ISOMER, *OTHERS} == set(LIBRARY_SMILES)


def test_a_ranking_against_the_simulated_references_alone_has_its_own_name_and_no_measured_spectrum():
    import pandas as pd

    from hsqc_atlas.model.baseline import NO_MEASURED, MeasuredSelection
    from hsqc_atlas.model.dereplicate import report_stem

    meta = pd.DataFrame({"split": ["train", "val_scaffold", "train"], "train_grade": True, "is_open": True})
    assert MeasuredSelection().mask(meta).tolist() == [True, False, True]
    assert not NO_MEASURED.mask(meta).any() and NO_MEASURED.describe() == "no measured spectrum"
    assert not NO_MEASURED.covers("train")
    default = report_stem("run", "val_scaffold", 0.7, True)
    assert report_stem("run", "val_scaffold", 0.7, True, measured_references=False) == default + "_simulated_references"
    assert report_stem("run", "val_scaffold", 0.7, True, measured_references=True) == default


def test_known_compound_queries_are_held_out_of_the_references_and_keep_their_molecule():
    import pandas as pd

    from hsqc_atlas.model import paths
    from hsqc_atlas.model.baseline import MeasuredSelection
    from hsqc_atlas.model.constants import SPLIT_KNOWN_HOLDOUT
    from hsqc_atlas.model.data.arrays import Ragged
    from hsqc_atlas.model.data.splits import known_compound_holdout
    from hsqc_atlas.model.data.store import SpectrumSet
    from hsqc_atlas.model.dereplicate import known_holdout_queries
    from hsqc_atlas.model.inference import measured_selection
    from hsqc_atlas.model.train import load_config

    n = 600
    meta = pd.DataFrame(
        {
            "spectrum_uid": [f"S{i:04d}" for i in range(n)],
            "ik14": [f"MOLECULE{i // 2:06d}" for i in range(n)],  # two spectra per molecule
            "split": ["val_scaffold" if (i // 2) % 10 == 0 else "train" for i in range(n)],
            "is_open": True,
            "train_grade": True,
        }
    )
    empty = Ragged(np.zeros(0, dtype=np.float32), np.zeros(n + 1, dtype=np.int64))
    experimental = SpectrumSet(meta, empty, empty)
    held_out = known_compound_holdout(meta, 0.33)
    assert 0 < held_out.sum() < (meta["split"] == "train").sum() / 2

    queries = known_holdout_queries(experimental, 0.33)
    assert ((queries.meta["split"] == SPLIT_KNOWN_HOLDOUT).to_numpy() == held_out).all()
    assert (queries.meta.loc[~held_out, "split"] == meta.loc[~held_out, "split"]).all()
    assert (meta["split"] != SPLIT_KNOWN_HOLDOUT).all()  # the table itself is not changed
    with pytest.raises(ValueError, match="no known-compound hold-out"):
        known_holdout_queries(experimental, 0.0)

    # The references of such a run: every training spectrum but the queries, so the molecule is still there.
    selection = MeasuredSelection(known_holdout_fraction=0.33)
    references = selection.mask(meta)
    assert not (references & held_out).any()
    assert (references | held_out)[(meta["split"] == "train").to_numpy()].all()
    assert set(meta.loc[held_out, "ik14"]) <= set(meta.loc[references, "ik14"])
    assert "known-compound queries" in selection.describe()
    selection.check_held_out(SPLIT_KNOWN_HOLDOUT)  # not a split the run trained on

    stored = load_config(paths.resolve_config("paper_finetune"), ["data.known_holdout_fraction=0.33"]).model_dump()
    assert measured_selection(stored) == selection


def test_the_paper_summary_is_built_from_the_per_query_tables_a_manifest_names(tmp_path):
    import pandas as pd
    import yaml

    from hsqc_atlas.model.paper_section import (
        CHANCE,
        build_summary,
        chance_accuracy,
        paired_counts,
        summarise,
        wilson_interval,
    )

    table = pd.DataFrame(
        {
            "spectrum_uid": ["a", "b", "c", "d"],
            "formula_source": "exact",
            "truth_in_library": True,
            "n_candidates": [1, 2, 4, 10],
            "rank_peak_matching": [0, 0, 3, NOT_FOUND],
            "rank_fingerprint_head": [0, 1, 0, 7],
            "rank_combined": [0, 0, 1, 4],
            "rank_combined_without_reference": [0, 1, 2, 9],
        }
    )
    summary = summarise(table).set_index("ranker")
    assert summary.loc["peak matching", "top1"] == 0.5 and summary.loc["peak matching", "top5"] == 0.75
    assert summary.loc["peak matching", "top10"] == 0.75  # a structure that cannot be returned is never found
    assert summary.loc["combined", "top5"] == 1.0 and summary.loc["combined, no reference", "top1"] == 0.25
    assert summary.loc[CHANCE, "top1"] == pytest.approx((1 + 0.5 + 0.25 + 0.1) / 4)
    assert chance_accuracy(table, 5) == pytest.approx((1 + 1 + 1 + 0.5) / 4)
    low, high = wilson_interval(2, 4)
    assert 0 < low < 0.5 < high < 1 and np.isnan(wilson_interval(0, 0)[0])

    other = table.assign(rank_combined=[0, 2, 0, 4]).sample(frac=1.0, random_state=0)
    assert paired_counts(table, other, "combined") == (1, 1)  # matched on the query, not on the row order
    with pytest.raises(ValueError, match="same queries"):
        paired_counts(table, other.iloc[:3], "combined")

    reports = tmp_path / "root" / "reports"
    reports.mkdir(parents=True)
    table.to_parquet(reports / "dereplication_run_val_scaffold_shift_corrected_weight_0.7_simulated_references.parquet")
    row = {"id": "first", "label": "a row", "run": "run", "root": "root", "measured_references": False}
    manifest = tmp_path / "section" / "manifest.yaml"
    manifest.parent.mkdir()
    manifest.write_text(
        yaml.safe_dump({"rows": [row | {"tags": {"seed": 1}}, row | {"id": "second", "run": "missing"}]})
    )
    with pytest.raises(FileNotFoundError, match="second"):
        build_summary(manifest, base=tmp_path)  # a figure is never drawn from a part of the section
    manifest.write_text(yaml.safe_dump({"rows": [row | {"tags": {"seed": 1}}]}))
    written = pd.read_csv(build_summary(manifest, base=tmp_path))
    assert (manifest.parent / "tables" / "first.parquet").exists()
    results = (manifest.parent / "results.md").read_text()  # the tables of the reports, generated
    assert "| `first` | val_scaffold | 4 | 50.0 / 75.0 / 75.0 |" in results
    assert set(written["ranker"]) == {
        "peak matching",
        "fingerprint model",
        "combined",
        "combined, no reference",
        CHANCE,
    }
    assert (written["seed"] == 1).all() and (written["id"] == "first").all()
    manifest.write_text(yaml.safe_dump({"rows": [row, row]}))
    with pytest.raises(ValueError, match="share an id"):
        build_summary(manifest, base=tmp_path)


def test_the_section_figure_is_drawn_from_the_summary_and_refuses_a_missing_row(tmp_path):
    pytest.importorskip("matplotlib")
    import pandas as pd
    import yaml

    from hsqc_atlas.model.figures import MissingFigureDataError, Section, draw_section_figure
    from hsqc_atlas.model.paper_section import build_summary

    rng = np.random.default_rng(0)
    n = 40
    table = pd.DataFrame(
        {
            "spectrum_uid": [f"S{i}" for i in range(n)],
            "formula_source": "exact",
            "truth_in_library": True,
            "n_candidates": rng.integers(1, 30, n),
            "rank_peak_matching": rng.integers(0, 4, n),
            "rank_fingerprint_head": rng.integers(0, 12, n),
            "rank_combined": rng.integers(0, 3, n),
            "rank_combined_without_reference": rng.integers(0, 8, n),
        }
    )
    reports = tmp_path / "root" / "reports"
    reports.mkdir(parents=True)
    table.to_parquet(reports / "dereplication_run_val_scaffold_shift_corrected_weight_0.7_simulated_references.parquet")
    ids = [
        "ft_sim_raw", "ft_sim_corr", "ft_meas_corr", "published_sim_raw", "pretrain_sim_raw", "scratch_sim_corr",
        "frac12_sim_corr", "frac25_sim_corr", "frac50_sim_corr", "no_atlas_sim_corr", "known_sim_corr",
        "known_meas_corr", "ft_paper", "known_paper", "known_sim_raw",
    ]  # fmt: skip
    row = {"label": "toy", "run": "run", "root": "root", "measured_references": False}
    rows = [row | {"id": name, "tags": {"training_spectra": 1000 * i}} for i, name in enumerate(ids)]
    manifest = tmp_path / "section" / "manifest.yaml"
    manifest.parent.mkdir()
    manifest.write_text(yaml.safe_dump({"rows": rows}))
    build_summary(manifest, base=tmp_path)

    section = Section(manifest.parent)
    assert section.queries == "New scaffolds" and section.n("ft_sim_corr") == n
    assert section.value("ft_sim_corr", "combined") == pytest.approx(100 * (table["rank_combined"] == 0).mean())
    assert section.curve("ft_sim_corr", "fingerprint model", range(1, 11))[-1] == pytest.approx(
        100 * (table["rank_fingerprint_head"] < 10).mean()
    )
    written = draw_section_figure(manifest.parent)
    assert [path.name for path in written] == [
        "figure_model_section.png",
        "figure_model_section.pdf",
    ]
    assert all(path.stat().st_size > 0 for path in written)

    # A panel never falls back to another row: without the pretrained model nothing is drawn.
    manifest.write_text(yaml.safe_dump({"rows": [r for r in rows if r["id"] != "pretrain_sim_raw"]}))
    build_summary(manifest, base=tmp_path)
    with pytest.raises(MissingFigureDataError, match="pretrain_sim_raw"):
        draw_section_figure(manifest.parent, output=tmp_path / "other")
    assert not (tmp_path / "other.png").exists()
    with pytest.raises(MissingFigureDataError, match="mz_positive"):
        Section(manifest.parent, "mz_positive")


def test_an_offset_for_measured_references_only_moves_candidates_that_have_one():
    from hsqc_atlas.model.baseline import combine_reference_kinds
    from hsqc_atlas.model.dereplicate import report_stem

    nan = np.nan
    simulated = np.array([0.30, 0.40, nan, nan, 0.20])
    measured = np.array([0.25, nan, 0.10, nan, 0.50])
    # Offset 0: the closest reference of any kind; a candidate without a reference stays without.
    assert combine_reference_kinds(simulated, measured) == pytest.approx([0.25, 0.40, 0.10, nan, 0.20], nan_ok=True)
    # With an offset a measured reference has to be that much closer to count; simulated distances never move.
    moved = combine_reference_kinds(simulated, measured, 0.1)
    assert moved == pytest.approx([0.30, 0.40, 0.20, nan, 0.20], nan_ok=True)
    assert np.isnan(combine_reference_kinds(np.array([nan]), np.array([nan]), 0.3)).all()

    query, other, third = _spectra(3)
    predictor = _with_reference([ISOMER, ASPIRIN], [query, other])
    reference = predictor.reference
    rows = predictor.library.rows_for(np.array([chem.ik14_of_smiles(ISOMER), chem.ik14_of_smiles(ASPIRIN)]))
    by_kind = reference.distances_by_kind(query, rows)
    assert reference.distances(query, rows) == pytest.approx(combine_reference_kinds(*by_kind), nan_ok=True)
    with pytest.raises(ValueError, match="measured_offset"):
        type(reference)(spectra=reference.spectra, library_row=reference.library_row, measured_offset=-0.1)

    plain = report_stem("run", "val_scaffold", 0.7, True)
    assert report_stem("run", "val_scaffold", 0.7, True, measured_offset=0.1) == plain + "_measured_offset_0.1"
    assert report_stem("run", "val_scaffold", 0.7, True, measured_offset=0.0) == plain


def test_an_ablation_root_links_every_table_but_the_shift_correction(tmp_path):
    from hsqc_atlas.model import paths
    from hsqc_atlas.model.paper_section import link_data_root

    source = tmp_path / "paper"
    (source / "processed").mkdir(parents=True)
    (source / "runs").mkdir()
    for name in ("experimental.parquet", "library.parquet", paths.SHIFT_CORRECTION, paths.SHIFT_CORRECTION_META):
        (source / "processed" / name).write_text(name)
    target = tmp_path / "paper_no_atlas"
    assert link_data_root(source, target) == ["experimental.parquet", "library.parquet"]
    assert (target / "processed" / "library.parquet").is_symlink()
    assert (target / "processed" / "library.parquet").read_text() == "library.parquet"
    # The correction is the one file an ablation writes itself; a link would let it replace the source's.
    assert not (target / "processed" / paths.SHIFT_CORRECTION).exists()
    assert (target / "runs").is_symlink() and (target / "reports").is_dir() and not (target / "raw").exists()
    with pytest.raises(FileExistsError, match="not linked twice"):
        link_data_root(source, target)
    with pytest.raises(FileNotFoundError, match="not a data root"):
        link_data_root(tmp_path / "nothing", tmp_path / "other")


def test_the_scoring_of_manifest_rows_names_every_option_and_leaves_the_test_splits_alone(tmp_path):
    from hsqc_atlas.model.paper_section import Manifest, Row, dereplicate_arguments, unscored_rows

    plain = Row(id="a", label="default", run="run", root="root")
    assert dereplicate_arguments(plain) == [
        "dereplicate",
        "--run",
        "run",
        "--splits",
        "val_scaffold",
        "--device",
        "cpu",
    ]
    every = Row(
        id="b", label="all options", run="run", root="root", split="known_holdout", shift_correction=False,
        measured_references=False, peak_distance="published", measured_offset=0.1, peak_weight=0.5,
    )  # fmt: skip
    assert dereplicate_arguments(every)[4:] == [
        "known_holdout", "--device", "cpu", "--no-shift-correction", "--no-measured-references",
        "--peak-distance", "published", "--measured-offset", "0.1", "--peak-weight", "0.5",
    ]  # fmt: skip
    assert every.table_path(tmp_path).name == (
        "dereplication_run_known_holdout_simulated_references_published_distance_measured_offset_0.1.parquet"
    )

    test_row = Row(id="c", label="test", run="run", root="root", split="test_scaffold")
    same_table = Row(id="d", label="the table of a", run="run", root="root")
    manifest = Manifest(rows=[plain, every, test_row, same_table])
    assert [row.id for row in unscored_rows(manifest, tmp_path)] == ["a", "b"]  # one per table, no test split
    assert [row.id for row in unscored_rows(manifest, tmp_path, with_test_splits=True)] == ["a", "b", "c"]
    done = plain.table_path(tmp_path)
    done.parent.mkdir(parents=True)
    done.write_text("scored")
    assert [row.id for row in unscored_rows(manifest, tmp_path)] == ["b"]
