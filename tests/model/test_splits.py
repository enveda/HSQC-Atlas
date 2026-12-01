"""The split must keep molecules and scaffolds on one side."""

import numpy as np
import pandas as pd
import pytest

from hsqc_atlas.model.constants import SIM_EXCLUDED, SIM_TRAIN, SIM_VAL, SPLIT_EXCLUDED, SPLIT_TRAIN, SPLIT_UNRELEASABLE
from hsqc_atlas.model.data import splits


def _tables(n_scaffolds: int = 300, seed: int = 0) -> tuple[pd.DataFrame, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    rows = []
    for s in range(n_scaffolds):
        for m in range(int(rng.integers(1, 5))):
            for r in range(int(rng.integers(1, 3))):
                rows.append(
                    {
                        "spectrum_uid": f"s{s}m{m}r{r}",
                        "ik14": f"IK{s:04d}{m}",
                        "scaffold": f"scaffold{s}",
                        "is_open_recorded": bool(rng.random() < 0.6),
                        "test_grade": bool(rng.random() < 0.8),
                    }
                )
    experimental = pd.DataFrame(rows)
    simulated = experimental.drop_duplicates("ik14")[["ik14", "scaffold"]].assign(decoder_grade=True)
    extra = pd.DataFrame(
        {
            "ik14": [f"SIM{i}" for i in range(400)],
            "scaffold": [f"scaffold{i % 350}" for i in range(400)],
            "decoder_grade": True,
        }
    )
    return experimental, pd.concat([simulated, extra], ignore_index=True)


CONFIG = splits.SplitConfig(n_test_scaffold=60, n_val_scaffold=30, n_test_random=30, n_sim_val=50)


def test_splits_have_no_leaks_and_reach_targets():
    experimental, simulated = _tables()
    exp_splits = splits.assign_experimental_splits(experimental, set(), CONFIG)
    sim_splits = splits.assign_simulated_splits(simulated, exp_splits, set(), CONFIG)
    splits.check_no_leaks(exp_splits, simulated, sim_splits)

    scored = exp_splits[exp_splits["split"].isin(splits.HELD_OUT_SPLITS)]
    assert scored["is_open_recorded"].all() and scored["test_grade"].all()
    assert scored.loc[scored["split"] == "test_scaffold", "ik14"].nunique() >= CONFIG.n_test_scaffold
    assert scored.loc[scored["split"] == "test_random", "ik14"].nunique() == CONFIG.n_test_random
    # Spectra of a held-out molecule without a recorded open licence are never trained on.
    held_ik14 = set(exp_splits.loc[exp_splits["heldout_group"].notna(), "ik14"])
    assert not (set(exp_splits.loc[exp_splits["split"] == SPLIT_TRAIN, "ik14"]) & held_ik14)
    assert (exp_splits["split"] == SPLIT_UNRELEASABLE).any()
    assert (sim_splits["sim_split"] == SIM_VAL).sum() == CONFIG.n_sim_val


def test_splits_are_deterministic():
    experimental, _ = _tables()
    first = splits.assign_experimental_splits(experimental, set(), CONFIG)
    second = splits.assign_experimental_splits(experimental, set(), CONFIG)
    assert first["split"].equals(second["split"])


def test_excluded_compounds_are_excluded_everywhere():
    experimental, simulated = _tables()
    excluded = {"IK00000", "IK00101", "SIM7"}
    exp_splits = splits.assign_experimental_splits(experimental, excluded, CONFIG)
    sim_splits = splits.assign_simulated_splits(simulated, exp_splits, excluded, CONFIG)
    assert (exp_splits.loc[exp_splits["ik14"].isin(excluded), "split"] == SPLIT_EXCLUDED).all()
    assert (sim_splits.loc[sim_splits["ik14"].isin(excluded), "sim_split"] == SIM_EXCLUDED).all()
    splits.check_no_leaks(exp_splits, simulated, sim_splits)


def test_carried_over_splits_keep_every_row_and_place_only_what_is_new():
    experimental, simulated = _tables()
    before = splits.assign_experimental_splits(experimental, set(), CONFIG)
    sim_before = splits.assign_simulated_splits(simulated, before, set(), CONFIG)

    held = before[before["heldout_group"].notna()]
    held_molecule = held.iloc[0]
    scaffold_held = before[before["scaffold_heldout"] & before["heldout_group"].notna()].iloc[0]
    train_row = before[before["split"] == SPLIT_TRAIN].iloc[0]
    added = pd.DataFrame(
        [
            # another spectrum of a held-out molecule, a new molecule on a held-out scaffold, two that train
            ("new0", held_molecule["ik14"], held_molecule["scaffold"], True, True),
            ("new1", "NEWMOLECULE1", scaffold_held["scaffold"], False, True),
            ("new2", train_row["ik14"], train_row["scaffold"], True, True),
            ("new3", "NEWMOLECULE3", "a scaffold nobody has", True, True),
        ],
        columns=["spectrum_uid", "ik14", "scaffold", "is_open_recorded", "test_grade"],
    )
    # The licence of an old spectrum changes in the new table; its split must not.
    relabelled = experimental.assign(is_open_recorded=~experimental["is_open_recorded"])
    after = splits.carry_over_experimental_splits(pd.concat([relabelled, added], ignore_index=True), before, set())

    old = after.set_index("spectrum_uid").loc[before["spectrum_uid"]]
    assert (old["split"].to_numpy() == before["split"].to_numpy()).all()
    assert (old["heldout_group"].fillna("").to_numpy() == before["heldout_group"].fillna("").to_numpy()).all()
    assert (old["scaffold_heldout"].to_numpy() == before["scaffold_heldout"].to_numpy()).all()
    new = after.set_index("spectrum_uid")
    assert new.at["new0", "split"] == held_molecule["heldout_group"]
    assert new.at["new1", "split"] == SPLIT_UNRELEASABLE  # held out by its scaffold, no open licence on record
    assert new.at["new1", "heldout_group"] == scaffold_held["heldout_group"]
    assert new.at["new2", "split"] == SPLIT_TRAIN and new.at["new3", "split"] == SPLIT_TRAIN

    more = pd.DataFrame(
        {
            "ik14": ["NEWMOLECULE1", "NEWMOLECULE3", "NEWSIM"],
            "scaffold": [scaffold_held["scaffold"], "a scaffold nobody has", "another new scaffold"],
            "decoder_grade": [True, True, False],
        }
    )
    sim_after = splits.carry_over_simulated_splits(
        pd.concat([simulated, more], ignore_index=True), sim_before, after, set()
    ).set_index("ik14")["sim_split"]
    assert (sim_after.loc[sim_before["ik14"]].to_numpy() == sim_before["sim_split"].to_numpy()).all()
    assert (sim_after == SIM_VAL).sum() == CONFIG.n_sim_val  # the monitor gets no new member
    assert sim_after["NEWMOLECULE1"] == "sim_heldout"
    assert sim_after["NEWMOLECULE3"] == SIM_TRAIN and sim_after["NEWSIM"] == "sim_other"
    # With the licences as they were, the carried-over tables pass the leak check.
    everything = pd.concat([experimental, added], ignore_index=True)
    plain = splits.carry_over_experimental_splits(everything, before, set())
    sim_plain = splits.carry_over_simulated_splits(
        pd.concat([simulated, more], ignore_index=True), sim_before, plain, set()
    )
    splits.check_no_leaks(plain, pd.concat([simulated, more], ignore_index=True), sim_plain)


def test_a_simulated_molecule_that_a_new_spectrum_holds_out_leaves_the_training_set():
    experimental, simulated = _tables()
    before = splits.assign_experimental_splits(experimental, set(), CONFIG)
    sim_before = splits.assign_simulated_splits(simulated, before, set(), CONFIG)
    scaffold_held = before[before["scaffold_heldout"] & before["heldout_group"].notna()].iloc[0]
    trained = sim_before.loc[sim_before["sim_split"] == SIM_TRAIN, "ik14"].iloc[0]
    # A measured spectrum is added for a molecule that pretraining saw, and it sits on a held-out scaffold.
    added = pd.DataFrame(
        [("new0", trained, scaffold_held["scaffold"], True, True)],
        columns=["spectrum_uid", "ik14", "scaffold", "is_open_recorded", "test_grade"],
    )
    after = splits.carry_over_experimental_splits(pd.concat([experimental, added], ignore_index=True), before, set())
    sim_after = splits.carry_over_simulated_splits(simulated, sim_before, after, set()).set_index("ik14")["sim_split"]
    assert sim_after[trained] == "sim_heldout"


def test_leak_check_catches_a_molecule_on_both_sides():
    experimental, simulated = _tables()
    exp_splits = splits.assign_experimental_splits(experimental, set(), CONFIG)
    sim_splits = splits.assign_simulated_splits(simulated, exp_splits, set(), CONFIG)
    leaked = sim_splits.copy()
    held = exp_splits.loc[exp_splits["split"] == "test_scaffold", "ik14"].iloc[0]
    leaked.loc[leaked["ik14"] == held, "sim_split"] = SIM_TRAIN
    with pytest.raises(splits.SplitLeakError):
        splits.check_no_leaks(exp_splits, simulated, leaked)

    broken = exp_splits.copy()
    broken.loc[broken["ik14"] == held, "split"] = SPLIT_TRAIN
    with pytest.raises(splits.SplitLeakError):
        splits.check_no_leaks(broken, simulated, sim_splits)


def test_max_tanimoto_to_training():
    queries = [np.array([1, 2, 3]), np.array([10, 11])]
    train = [np.array([1, 2, 3]), np.array([2, 3, 4])]
    result = splits.max_tanimoto_to_training(queries, train, n_bits=64)
    assert result[0] == pytest.approx(1.0) and result[1] == pytest.approx(0.0)
