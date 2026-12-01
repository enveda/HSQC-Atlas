"""Scaffold-disjoint splits of the experimental table and the matching simulated split.

The unit is the scaffold: every spectrum of a connectivity and every connectivity of a held-out
scaffold sits on one side. Test and validation spectra are drawn only from spectra with a recorded
open licence, so the benchmark can be published and does not move if an assumed-open paper turns
out to be protected.
"""

import logging
import zlib
from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np
import pandas as pd

from hsqc_atlas.model.constants import (
    LOWGRADE_SUFFIX,
    SEED,
    SIM_EXCLUDED,
    SIM_HELDOUT,
    SIM_OTHER,
    SIM_TRAIN,
    SIM_VAL,
    SPLIT_EXCLUDED,
    SPLIT_TEST_RANDOM,
    SPLIT_TEST_SCAFFOLD,
    SPLIT_TRAIN,
    SPLIT_UNRELEASABLE,
    SPLIT_VAL_SCAFFOLD,
)

LOGGER = logging.getLogger(__name__)

HELD_OUT_SPLITS = (SPLIT_TEST_SCAFFOLD, SPLIT_VAL_SCAFFOLD, SPLIT_TEST_RANDOM)


class SplitLeakError(RuntimeError):
    """A molecule or scaffold sits on both sides of a split."""


@dataclass(frozen=True)
class SplitConfig:
    n_test_scaffold: int = 2000
    n_val_scaffold: int = 1000
    n_test_random: int = 1000
    n_sim_val: int = 5000
    max_connectivities_per_heldout_scaffold: int = 50
    seed: int = SEED


def assign_experimental_splits(
    experimental: pd.DataFrame, excluded_ik14: set[str], config: SplitConfig | None = None
) -> pd.DataFrame:
    """Label every experimental spectrum with its split.

    Args:
        experimental: needs spectrum_uid, ik14, scaffold, is_open_recorded, test_grade.
        excluded_ik14: connectivities to keep out of every training and held-out set (an optional exclusion list).

    Returns:
        A copy of the key columns plus ``split``, ``heldout_group`` (which held-out set the molecule
        belongs to, whatever the licence or grade of the individual spectrum) and
        ``scaffold_heldout`` (the scaffold itself was assigned to test_scaffold or val_scaffold).
    """
    config = config or SplitConfig()
    rng = np.random.default_rng(config.seed)
    table = experimental[["spectrum_uid", "ik14", "scaffold", "is_open_recorded", "test_grade"]].copy()
    table["is_excluded"] = table["ik14"].isin(excluded_ik14)
    table["eligible"] = table["is_open_recorded"] & table["test_grade"] & ~table["is_excluded"]

    pool = table[~table["is_excluded"]]
    per_scaffold = pool.groupby("scaffold").agg(
        n_connectivities=("ik14", "nunique"),
    )
    eligible_per_scaffold = pool[pool["eligible"]].groupby("scaffold")["ik14"].nunique()
    per_scaffold["n_eligible"] = eligible_per_scaffold.reindex(per_scaffold.index).fillna(0).astype(int)

    # Large scaffolds stay in training; scaffolds with no eligible molecule would only remove training data.
    candidates = per_scaffold[
        (per_scaffold["n_connectivities"] <= config.max_connectivities_per_heldout_scaffold)
        & (per_scaffold["n_eligible"] > 0)
    ]
    order = rng.permutation(np.sort(candidates.index.to_numpy()))
    scaffold_group: dict[str, str] = {}
    targets = [(SPLIT_TEST_SCAFFOLD, config.n_test_scaffold), (SPLIT_VAL_SCAFFOLD, config.n_val_scaffold)]
    position = 0
    for name, target in targets:
        total = 0
        while total < target and position < len(order):
            scaffold = order[position]
            scaffold_group[scaffold] = name
            total += int(candidates.at[scaffold, "n_eligible"])
            position += 1
        if total < target:
            LOGGER.warning("%s holds %s eligible connectivities, fewer than the target %s", name, total, target)

    table["scaffold_heldout"] = table["scaffold"].isin(scaffold_group)
    table["heldout_group"] = table["scaffold"].map(scaffold_group)
    # One connectivity can have two tautomeric SMILES with different scaffolds; keep all its rows together.
    by_ik14 = table.dropna(subset=["heldout_group"]).sort_values("heldout_group").drop_duplicates("ik14")
    table["heldout_group"] = table["ik14"].map(by_ik14.set_index("ik14")["heldout_group"])
    table.loc[table["is_excluded"], "heldout_group"] = None

    remaining = table[table["heldout_group"].isna() & table["eligible"]]
    random_candidates = np.sort(remaining["ik14"].unique())
    n_random = min(config.n_test_random, len(random_candidates))
    random_ik14 = set(rng.choice(random_candidates, size=n_random, replace=False))
    is_random = table["heldout_group"].isna() & table["ik14"].isin(random_ik14)
    table.loc[is_random, "heldout_group"] = SPLIT_TEST_RANDOM

    split = pd.Series(SPLIT_TRAIN, index=table.index, dtype=object)
    held = table["heldout_group"].notna()
    released = held & table["is_open_recorded"]
    split[released & table["test_grade"]] = table.loc[released & table["test_grade"], "heldout_group"]
    split[released & ~table["test_grade"]] = (
        table.loc[released & ~table["test_grade"], "heldout_group"] + LOWGRADE_SUFFIX
    )
    split[held & ~table["is_open_recorded"]] = SPLIT_UNRELEASABLE
    split[table["is_excluded"]] = SPLIT_EXCLUDED
    table["split"] = split
    table.loc[table["is_excluded"], "heldout_group"] = SPLIT_EXCLUDED
    return table.drop(columns=["eligible"])


def carry_over_experimental_splits(
    experimental: pd.DataFrame, previous: pd.DataFrame, excluded_ik14: set[str]
) -> pd.DataFrame:
    """Splits of a new measured table that keep every held-out molecule and scaffold of ``previous``.

    Nothing is drawn. A spectrum that was in ``previous`` keeps its row. A new spectrum of a molecule that is
    held out goes to that molecule's group; a new molecule on a held-out scaffold goes to the scaffold's group;
    everything else new trains. The licence and the grade of a new spectrum decide its split inside a group,
    as in ``assign_experimental_splits``. So the benchmark does not move when spectra are added.

    Args:
        experimental: needs spectrum_uid, ik14, scaffold, is_open_recorded, test_grade.
        previous: the splits table this one continues (``assign_experimental_splits`` or this function).
    """
    kept = ["spectrum_uid", "ik14", "scaffold", "is_open_recorded", "test_grade"]
    table = experimental[kept].copy()
    table["is_excluded"] = table["ik14"].isin(excluded_ik14)
    carried = previous.set_index("spectrum_uid")[["split", "heldout_group", "scaffold_heldout"]]
    known = table["spectrum_uid"].isin(carried.index).to_numpy()

    held = previous[previous["heldout_group"].isin(HELD_OUT_SPLITS)]
    group_of_molecule = held.drop_duplicates("ik14").set_index("ik14")["heldout_group"]
    scaffold_held = previous[previous["scaffold_heldout"] & previous["heldout_group"].isin(HELD_OUT_SPLITS)]
    group_of_scaffold = scaffold_held.drop_duplicates("scaffold").set_index("scaffold")["heldout_group"]

    group = table["ik14"].map(group_of_molecule)
    group = group.where(group.notna(), table["scaffold"].map(group_of_scaffold))
    split = pd.Series(SPLIT_TRAIN, index=table.index, dtype=object)
    held_out = group.notna()
    released = held_out & table["is_open_recorded"]
    split[released & table["test_grade"]] = group[released & table["test_grade"]]
    split[released & ~table["test_grade"]] = group[released & ~table["test_grade"]] + LOWGRADE_SUFFIX
    split[held_out & ~table["is_open_recorded"]] = SPLIT_UNRELEASABLE
    split[table["is_excluded"]] = SPLIT_EXCLUDED
    group = group.where(~table["is_excluded"], SPLIT_EXCLUDED)

    table["scaffold_heldout"] = table["scaffold"].isin(set(group_of_scaffold.index))
    table["heldout_group"] = group.where(group.notna(), None)
    table["split"] = split
    # A spectrum that was there before keeps exactly what it had.
    for column in ("split", "heldout_group", "scaffold_heldout"):
        before = table["spectrum_uid"].map(carried[column])
        table[column] = before.where(known, table[column].astype(object))
    table["scaffold_heldout"] = table["scaffold_heldout"].astype(bool)
    LOGGER.info(
        "splits carried over: %s spectra kept their row, %s are new (%s of them held out)",
        int(known.sum()),
        int((~known).sum()),
        int((~known & (table["split"] != SPLIT_TRAIN)).sum()),
    )
    return table


def carry_over_simulated_splits(
    simulated: pd.DataFrame, previous: pd.DataFrame, experimental_splits: pd.DataFrame, excluded_ik14: set[str]
) -> pd.DataFrame:
    """Simulated splits that keep ``previous`` and only place the molecules that are new.

    A new molecule is ``sim_heldout`` when it or its scaffold is held out in ``experimental_splits``,
    ``sim_excluded`` when it is on the exclusion list, ``sim_train`` when it is decoder grade and ``sim_other``
    otherwise. ``sim_val`` gets no new member, so the monitor of a run does not change.
    """
    held = experimental_splits[experimental_splits["heldout_group"].isin(HELD_OUT_SPLITS)]
    heldout_ik14 = set(held["ik14"])
    heldout_scaffolds = set(experimental_splits.loc[experimental_splits["scaffold_heldout"], "scaffold"])
    table = simulated[["ik14", "scaffold", "decoder_grade"]].copy()
    is_excluded = table["ik14"].isin(excluded_ik14)
    is_heldout = table["ik14"].isin(heldout_ik14) | table["scaffold"].isin(heldout_scaffolds)
    sim_split = pd.Series(SIM_OTHER, index=table.index, dtype=object)
    sim_split[table["decoder_grade"] & ~is_heldout & ~is_excluded] = SIM_TRAIN
    sim_split[is_heldout] = SIM_HELDOUT
    sim_split[is_excluded] = SIM_EXCLUDED
    before = table["ik14"].map(previous.set_index("ik14")["sim_split"])
    known = before.notna()
    # A molecule that was there keeps its split, unless a spectrum added since then holds it out.
    keep = known & ~((is_heldout | is_excluded) & before.isin([SIM_TRAIN, SIM_VAL]))
    sim_split[keep] = before[keep]
    moved = int((known & ~keep).sum())
    if moved:
        LOGGER.warning("%s simulated molecules left sim_train or sim_val because they are held out now", moved)
    LOGGER.info("simulated splits carried over: %s kept, %s new", int(keep.sum()), int((~known).sum()))
    table["sim_split"] = sim_split
    return table[["ik14", "sim_split"]]


def assign_simulated_splits(
    simulated: pd.DataFrame,
    experimental_splits: pd.DataFrame,
    excluded_ik14: set[str],
    config: SplitConfig | None = None,
) -> pd.DataFrame:
    """Label every simulated connectivity: sim_train, sim_val, sim_heldout, sim_excluded or sim_other."""
    config = config or SplitConfig()
    rng = np.random.default_rng(config.seed + 1)
    held = experimental_splits[experimental_splits["heldout_group"].isin(HELD_OUT_SPLITS)]
    heldout_ik14 = set(held["ik14"])
    heldout_scaffolds = set(experimental_splits.loc[experimental_splits["scaffold_heldout"], "scaffold"])

    table = simulated[["ik14", "scaffold", "decoder_grade"]].copy()
    is_excluded = table["ik14"].isin(excluded_ik14)
    is_heldout = table["ik14"].isin(heldout_ik14) | table["scaffold"].isin(heldout_scaffolds)
    sim_split = pd.Series(SIM_OTHER, index=table.index, dtype=object)
    trainable = table["decoder_grade"] & ~is_heldout & ~is_excluded
    sim_split[trainable] = SIM_TRAIN
    trainable_index = table.index[trainable].to_numpy()
    n_val = min(config.n_sim_val, len(trainable_index) // 10)
    sim_split.loc[rng.choice(trainable_index, size=n_val, replace=False)] = SIM_VAL
    sim_split[is_heldout] = SIM_HELDOUT
    sim_split[is_excluded] = SIM_EXCLUDED
    table["sim_split"] = sim_split
    return table[["ik14", "sim_split"]]


def check_no_leaks(experimental_splits: pd.DataFrame, simulated: pd.DataFrame, simulated_splits: pd.DataFrame) -> None:
    """Raise SplitLeakError if any molecule or scaffold crosses a boundary it must not cross."""
    splits = experimental_splits
    train = splits[splits["split"] == SPLIT_TRAIN]
    held = splits[splits["split"] != SPLIT_TRAIN]
    shared_ik14 = set(train["ik14"]) & set(held["ik14"])
    if shared_ik14:
        raise SplitLeakError(f"{len(shared_ik14)} connectivities are in train and in a held-out set")

    heldout_scaffolds = set(splits.loc[splits["scaffold_heldout"], "scaffold"])
    shared_scaffolds = set(train["scaffold"]) & heldout_scaffolds
    if shared_scaffolds:
        raise SplitLeakError(f"{len(shared_scaffolds)} scaffolds are in train and in a scaffold-held-out set")

    evaluated = splits[splits["split"].isin(HELD_OUT_SPLITS)]
    if not evaluated["is_open_recorded"].all():
        raise SplitLeakError("a test or validation spectrum has no recorded open licence")

    sim = simulated[["ik14", "scaffold"]].merge(simulated_splits, on="ik14")
    sim_seen = sim[sim["sim_split"].isin((SIM_TRAIN, SIM_VAL))]
    heldout_ik14 = set(held["ik14"])
    if set(sim_seen["ik14"]) & heldout_ik14:
        raise SplitLeakError("a held-out connectivity is in the simulated training data")
    if set(sim_seen["scaffold"]) & heldout_scaffolds:
        raise SplitLeakError("a held-out scaffold is in the simulated training data")


def _unit_hash(keys: pd.Series, salt: str) -> np.ndarray:
    """A fixed pseudo-random number in [0, 1) per key, the same in every run and on every machine."""
    return np.fromiter((zlib.crc32(f"{salt}:{key}".encode()) for key in keys), dtype=np.uint32, count=len(keys)) / 2**32


def known_compound_holdout(meta: pd.DataFrame, fraction: float) -> np.ndarray:
    """One training spectrum of a share of the molecules that have several, as a mask over ``meta``.

    These spectra are queries for a compound the model knows: the molecule stays in training and in the
    reference set through its other spectra, and only this measurement is new. A scaffold split has no such
    query. Only open training-grade spectra of the training split count, a molecule needs at least
    two of them, and exactly one is taken from each chosen molecule. The choice is a hash of the ``ik14`` and of
    the ``spectrum_uid``, so a smaller share is a subset of a larger one and every machine picks the same spectra.

    Args:
        meta: the experimental table (``ik14``, ``spectrum_uid``, ``split``, ``is_open``, ``train_grade``).
        fraction: share of the eligible molecules that give up a spectrum; 0 holds out nothing.
    """
    if not 0.0 <= fraction < 1.0:
        raise ValueError(f"fraction must be at least 0 and below 1, not {fraction!r}")
    held_out = np.zeros(len(meta), dtype=bool)
    if fraction == 0:
        return held_out
    eligible = ((meta["split"] == SPLIT_TRAIN) & meta["is_open"] & meta["train_grade"]).to_numpy()
    spectra = meta.loc[eligible, ["ik14", "spectrum_uid"]].copy()
    spectra["position"] = np.flatnonzero(eligible)
    spectra = spectra[spectra.groupby("ik14")["ik14"].transform("size") >= 2]
    spectra = spectra[_unit_hash(spectra["ik14"], "known compound") < fraction]
    spectra["order"] = _unit_hash(spectra["spectrum_uid"], "known spectrum")
    chosen = spectra.sort_values(["ik14", "order", "spectrum_uid"]).drop_duplicates("ik14")
    held_out[chosen["position"].to_numpy()] = True
    return held_out


def measured_subset(meta: pd.DataFrame, exclude_sources: Iterable[str] = (), fraction: float = 1.0) -> np.ndarray:
    """The measured spectra an ablation keeps, as a mask over ``meta``.

    It is applied on top of the usual choice of training spectra, in the three places measured spectra are used:
    the fine-tune (``train.experimental_mask``), the measured references (``baseline.MeasuredSelection``) and the
    fit of the shift correction (``correction.matched_pairs``). It never changes a split or a query.

    Args:
        meta: the experimental table (``source``, ``ik14``).
        exclude_sources: sources whose spectra are left out, e.g. ``["HSQC-Atlas"]``.
        fraction: share of the molecules that are kept. The choice is a hash of the ``ik14``, so every spectrum
            of a molecule goes together, a smaller share is a subset of a larger one and every machine keeps
            the same molecules.

    Raises:
        ValueError: for a source that is not in the table (a misspelt name would silently remove nothing), or
            a fraction outside (0, 1].
    """
    if not 0.0 < fraction <= 1.0:
        raise ValueError(f"fraction must be above 0 and at most 1, not {fraction!r}")
    exclude = set(exclude_sources)
    keep = np.ones(len(meta), dtype=bool)
    if exclude:
        unknown = exclude - set(meta["source"].unique())
        if unknown:
            raise ValueError(f"no measured spectrum has the source {sorted(unknown)}; see the `source` column")
        keep &= ~meta["source"].isin(exclude).to_numpy()
    if fraction < 1:
        keep &= _unit_hash(meta["ik14"], "measured subset") < fraction
    return keep


def max_tanimoto_to_training(query_bits: list[np.ndarray], train_bits: list[np.ndarray], n_bits: int) -> np.ndarray:
    """Highest Tanimoto similarity of each query fingerprint to any training fingerprint."""
    from scipy import sparse  # local import keeps module import light

    def to_csr(rows: list[np.ndarray]) -> sparse.csr_matrix:
        lengths = np.fromiter((len(r) for r in rows), dtype=np.int64, count=len(rows))
        indptr = np.concatenate([[0], np.cumsum(lengths)])
        indices = np.concatenate(rows).astype(np.int32) if indptr[-1] else np.zeros(0, dtype=np.int32)
        return sparse.csr_matrix((np.ones(len(indices), dtype=np.float32), indices, indptr), shape=(len(rows), n_bits))

    if not query_bits or not train_bits:
        return np.zeros(len(query_bits), dtype=np.float32)
    queries, train = to_csr(query_bits), to_csr(train_bits)
    train_counts = np.asarray(train.sum(axis=1)).ravel()
    result = np.zeros(len(query_bits), dtype=np.float32)
    block = 512
    for start in range(0, queries.shape[0], block):
        chunk = queries[start : start + block]
        intersection = (chunk @ train.T).toarray()
        chunk_counts = np.asarray(chunk.sum(axis=1)).ravel()
        union = chunk_counts[:, None] + train_counts[None, :] - intersection
        with np.errstate(divide="ignore", invalid="ignore"):
            similarity = np.where(union > 0, intersection / union, 0.0)
        result[start : start + block] = similarity.max(axis=1)
    return result
