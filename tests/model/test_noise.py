"""Noise statistics and augmentation invariants."""

import numpy as np
import pytest

from hsqc_atlas.model.constants import C_MAX_PPM, C_MIN_PPM, H_MAX_PPM, H_MIN_PPM, MAX_PEAKS, MIN_PEAKS
from hsqc_atlas.model.data import noise

SIMULATED = np.array([[20.0, 1.0], [30.0, 1.5], [30.0, 2.0], [70.0, 4.0], [120.0, 7.0]], dtype=np.float32)


def test_pair_statistics_counts_merge_missing_and_extra():
    # The experiment merges the CH2 pair at 30 ppm, lacks the 120 ppm peak and has one stray peak.
    experimental = np.array([[20.5, 1.02], [30.2, 1.75], [70.0, 4.0], [200.0, 9.5]], dtype=np.float32)
    stats = noise.pair_statistics(experimental, SIMULATED)
    assert stats.n_ch2_pairs_merged == 1 and stats.n_ch2_pairs_kept == 0
    assert stats.missing_fraction == pytest.approx(1 / 4)  # 120 ppm peak, out of 4 effective peaks
    assert stats.extra_fraction == pytest.approx(1 / 4)
    assert len(stats.residual_c) == 3
    assert noise.pair_statistics(experimental[:0], SIMULATED) is None


def test_fit_recovers_laplace_scales():
    rng = np.random.default_rng(0)
    stats = []
    for _ in range(300):
        simulated = np.stack([rng.uniform(10, 150, 12), rng.uniform(0.5, 8, 12)], axis=1).astype(np.float32)
        experimental = simulated + np.stack([rng.laplace(0, 1.0, 12), rng.laplace(0, 0.1, 12)], axis=1)
        stats.append(noise.pair_statistics(experimental.astype(np.float32), simulated))
    model = noise.fit_noise_model(stats)
    assert not model.is_fallback and model.n_spectra == 300
    assert model.laplace_scale_c == pytest.approx(1.0, rel=0.25)
    assert model.laplace_scale_h == pytest.approx(0.1, rel=0.25)
    with pytest.raises(ValueError):
        noise.fit_noise_model([])


@pytest.mark.parametrize("seed", range(20))
def test_augmentation_keeps_spectra_valid(seed):
    rng = np.random.default_rng(seed)
    n = int(rng.integers(3, 120))
    spectrum = np.stack([rng.uniform(0, 200, n), rng.uniform(0, 10, n)], axis=1).astype(np.float32)
    donor = np.stack([rng.uniform(0, 200, 10), rng.uniform(0, 10, 10)], axis=1).astype(np.float32)
    for out in (
        noise.augment_simulated(spectrum, rng, noise.NoiseModel(), donor=donor),
        noise.augment_experimental(spectrum, rng),
    ):
        assert MIN_PEAKS <= len(out) <= MAX_PEAKS
        assert out[:, 0].min() >= C_MIN_PPM and out[:, 0].max() <= C_MAX_PPM
        assert out[:, 1].min() >= H_MIN_PPM and out[:, 1].max() <= H_MAX_PPM


def test_clean_simulation_only_rounds():
    config = noise.AugmentConfig(merge=False, jitter=False, drop=False, extra=False)
    out = noise.augment_simulated(SIMULATED, np.random.default_rng(0), noise.NoiseModel(), config, donor=SIMULATED)
    np.testing.assert_allclose(out, SIMULATED, atol=0.05)


def _carbon_split(config: noise.AugmentConfig) -> float:
    """Largest 13C distance, over 50 draws, between two peaks that start on the same carbon."""
    spectrum = np.array([[30.0, 1.2], [30.0, 1.9], [70.0, 3.5], [120.0, 7.1]], dtype=np.float32)
    rng = np.random.default_rng(0)
    outs = [noise.augment_simulated(spectrum, rng, noise.NoiseModel(), config) for _ in range(50)]
    return max(abs(float(out[0, 0] - out[1, 0])) for out in outs)


def test_jitter_per_carbon_keeps_a_ch2_pair_on_one_carbon():
    only_jitter = dict(merge=False, drop=False, extra=False)
    assert _carbon_split(noise.AugmentConfig(**only_jitter, jitter_per_carbon=True)) == 0.0
    # The default (one offset per peak) pulls the pair apart.
    assert _carbon_split(noise.AugmentConfig(**only_jitter)) > 0.5
