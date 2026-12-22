"""The offset check: ranks per offset and the choice of the offset on queries that are not read."""

import numpy as np
import pytest

from hsqc_atlas.model.offset_check import rank_with_offsets, split_half


def test_the_offset_moves_a_wrong_candidate_with_an_experimental_reference_down():
    # The true structure has a simulated reference only; the wrong one is a little closer to an experimental one.
    simulated = np.array([0.20, np.nan])
    measured = np.array([np.nan, 0.15])
    fingerprint = np.array([1.0, 1.0])

    assert rank_with_offsets(simulated, measured, fingerprint, 0, (0.0, 0.1)) == [1, 0]


def test_candidates_with_the_same_score_keep_their_order():
    simulated = np.array([0.2, 0.2, 0.9])
    measured = np.full(3, np.nan)
    fingerprint = np.array([1.0, 1.0, 0.0])

    assert rank_with_offsets(simulated, measured, fingerprint, 0, (0.0,)) == [0]
    assert rank_with_offsets(simulated, measured, fingerprint, 1, (0.0,)) == [1]


def test_split_half_reads_the_accuracy_on_the_queries_that_did_not_choose():
    # Every query is right with one of the two offsets only, half of them with each: whichever half chooses, the
    # offset it prefers is the worse one for the other half, so the accuracy is below that of a fixed offset.
    known = np.array([[True, False], [False, True]] * 50)
    result = split_half(known, np.zeros((10, 2), dtype=bool), (0.0, 0.1))

    assert result.mean < 50.0
    assert result.low <= result.mean <= result.high
    assert sum(result.chosen.values()) == pytest.approx(1.0)


def test_a_tie_goes_to_the_smaller_offset():
    known = np.ones((20, 3), dtype=bool)
    result = split_half(known, np.ones((5, 3), dtype=bool), (0.0, 0.1, 0.2))

    assert result.chosen == {0.0: 1.0}
    assert (result.mean, result.low, result.high) == (100.0, 100.0, 100.0)
