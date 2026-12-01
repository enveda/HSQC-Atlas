"""Tokenizer, batching and the properties the model must have."""

import numpy as np
import pytest
import torch

from hsqc_atlas.model.constants import FP_BITS, MAX_TOKENS
from hsqc_atlas.model.data.arrays import Ragged
from hsqc_atlas.model.data.dataset import (
    BatchConfig,
    BatchStream,
    TrainArrays,
    collate_spectra,
    collate_tokens,
    dense_fingerprint,
)
from hsqc_atlas.model.data.noise import NoiseModel
from hsqc_atlas.model.data.tokenizer import BOS_ID, EOS_ID, PAD_ID, SmilesTokenizer, split_smiles
from hsqc_atlas.model.model.network import HSQCModel, ModelConfig
from hsqc_atlas.model.model.search import beam_search, score_sequences, sequence_lengths

SMILES = [
    "CC(=O)Oc1ccccc1C(=O)O",
    "CN1CCC23c4c5ccc(O)c4OC2C(O)C=CC3C1C5",
    "CC(C)CC1NC(=O)C(Cc2ccccc2)NC1=O",
    "O=C(O)c1cc(Cl)ccc1Br",
    "C[N+](C)(C)CC(=O)[O-]",
    "C1CC1C%10CCCCC%10",
]


def _tokenizer() -> SmilesTokenizer:
    return SmilesTokenizer.build(SMILES, min_count=1)


def _tiny_model(vocab_size: int) -> HSQCModel:
    torch.manual_seed(0)
    config = ModelConfig(
        vocab_size=vocab_size,
        d_model=64,
        n_heads=4,
        d_ff=128,
        n_encoder_layers=2,
        n_decoder_layers=2,
        dropout=0.0,
        fp_hidden=64,
    )
    return HSQCModel(config).eval()


def _spectra(n: int, seed: int = 0) -> list[np.ndarray]:
    rng = np.random.default_rng(seed)
    return [
        np.stack([rng.uniform(0, 200, k), rng.uniform(0, 10, k)], axis=1).astype(np.float32)
        for k in rng.integers(3, 12, size=n)
    ]


def test_tokenizer_round_trip():
    tokenizer = _tokenizer()
    for smiles in SMILES:
        ids = tokenizer.encode(smiles)
        assert ids[0] == BOS_ID and ids[-1] == EOS_ID
        assert tokenizer.decode(ids) == smiles
    assert split_smiles("C%10Br[N+]Cl") == ["C", "%10", "Br", "[N+]", "Cl"]
    assert tokenizer.encode("C[Se]C") is None  # token not in the vocabulary


def test_encoder_ignores_peak_order_and_padding():
    model = _tiny_model(len(_tokenizer()))
    spectrum = _spectra(1)[0]
    shuffled = spectrum[np.random.default_rng(1).permutation(len(spectrum))]
    batch = collate_spectra([spectrum, shuffled, _spectra(1, seed=5)[0][:3]], np.array([3, 3, 0]))
    with torch.no_grad():
        memory, _ = model.encode(batch["peaks"], batch["peak_mask"], batch["solvent"])
        alone = collate_spectra([spectrum], np.array([3]))
        memory_alone, _ = model.encode(alone["peaks"], alone["peak_mask"], alone["solvent"])
    torch.testing.assert_close(memory[0, 0], memory[1, 0], atol=1e-5, rtol=0)
    torch.testing.assert_close(memory[0, 0], memory_alone[0, 0], atol=1e-5, rtol=0)


def test_solvent_changes_the_encoding():
    model = _tiny_model(len(_tokenizer()))
    spectrum = _spectra(1)[0]
    batch = collate_spectra([spectrum, spectrum], np.array([0, 3]))
    with torch.no_grad():
        memory, _ = model.encode(batch["peaks"], batch["peak_mask"], batch["solvent"])
    assert not torch.allclose(memory[0, 0], memory[1, 0])


def test_beam_scores_match_teacher_forcing():
    tokenizer = _tokenizer()
    model = _tiny_model(len(tokenizer))
    batch = collate_spectra(_spectra(3), np.array([0, 1, 2]))
    with torch.no_grad():
        memory, padding = model.encode(batch["peaks"], batch["peak_mask"], batch["solvent"])
    tokens, log_probs, finished = beam_search(model, memory, padding, beam_size=4, max_tokens=24)
    assert tokens.shape[:2] == (3, 4) and (tokens[..., 0] == BOS_ID).all()
    assert (log_probs[:, :-1] >= log_probs[:, 1:]).all()  # beams come out best first
    for query in range(3):
        for beam in np.flatnonzero(finished[query].numpy()):
            sequence = tokens[query, beam]
            sequence = sequence[: int(sequence_lengths(sequence)) + 1].unsqueeze(0)
            total, count = score_sequences(model, memory[query : query + 1], padding[query : query + 1], sequence)
            assert total.item() == pytest.approx(log_probs[query, beam].item(), abs=1e-3)
            assert count.item() == sequence.size(1) - 1


def test_batch_stream_shapes():
    tokenizer = _tokenizer()
    spectra = _spectra(len(SMILES))
    tokens = [np.asarray(tokenizer.encode(s), dtype=np.int16) for s in SMILES]
    arrays = TrainArrays(
        peaks_c=Ragged.from_rows([s[:, 0] for s in spectra], dtype=np.float32),
        peaks_h=Ragged.from_rows([s[:, 1] for s in spectra], dtype=np.float32),
        tokens=Ragged.from_rows(tokens, dtype=np.int16),
        smiles=np.array(SMILES, dtype=object),
        library_row=np.arange(len(SMILES)),
        solvent_id=np.full(len(SMILES), 3),
        group_offsets=np.arange(len(SMILES) + 1),
    )
    fingerprints = Ragged.from_rows(
        [np.array([i, i + 1, 100], dtype=np.uint16) for i in range(len(SMILES))], dtype=np.uint16
    )
    stream = BatchStream(
        simulated=arrays,
        experimental=arrays,
        fingerprints=fingerprints,
        noise=NoiseModel(),
        tokenizer=tokenizer,
        config=BatchConfig(batch_size=8, experimental_fraction=0.5, randomize_smiles=True),
    )
    batch = next(iter(stream))
    assert batch["peaks"].shape[0] == 8 and batch["peaks"].shape[2] == 2
    assert batch["peak_mask"].any(dim=1).all()
    assert batch["tokens"].shape[0] == 8 and batch["tokens"].shape[1] <= MAX_TOKENS
    assert (batch["tokens"][:, 0] == BOS_ID).all()
    fingerprint = dense_fingerprint(batch["fingerprint_index"], 8)
    assert fingerprint.shape == (8, FP_BITS) and (fingerprint.sum(dim=1) == 3).all()
    assert (batch["solvent"][:4] == 0).all()  # simulated spectra never carry a solvent


@pytest.mark.slow
def test_model_overfits_a_small_set():
    tokenizer = _tokenizer()
    torch.manual_seed(0)
    config = ModelConfig(
        vocab_size=len(tokenizer),
        d_model=96,
        n_heads=4,
        d_ff=192,
        n_encoder_layers=2,
        n_decoder_layers=2,
        dropout=0.0,
        fp_hidden=64,
    )
    model = HSQCModel(config).train()
    spectra = _spectra(64)
    targets = [np.asarray(tokenizer.encode(SMILES[i % len(SMILES)]), dtype=np.int64) for i in range(64)]
    # Make every spectrum identify its target: the first peak encodes which SMILES it is.
    for i, spectrum in enumerate(spectra):
        spectrum[0] = (20.0 * (i % len(SMILES)) + 10.0, 1.0 + (i % len(SMILES)))
    batch = collate_spectra(spectra, np.zeros(64, dtype=np.int64))
    tokens = collate_tokens(targets)
    optimizer = torch.optim.AdamW(model.parameters(), lr=1e-3)
    for _ in range(300):
        logits, _ = model(batch["peaks"], batch["peak_mask"], batch["solvent"], tokens[:, :-1])
        loss = torch.nn.functional.cross_entropy(
            logits.reshape(-1, logits.size(-1)), tokens[:, 1:].reshape(-1), ignore_index=PAD_ID
        )
        optimizer.zero_grad()
        loss.backward()
        optimizer.step()
    model.eval()
    with torch.no_grad():
        memory, padding = model.encode(batch["peaks"], batch["peak_mask"], batch["solvent"])
        decoded, _, _ = beam_search(model, memory, padding, beam_size=1, max_tokens=MAX_TOKENS)
    correct = sum(tokenizer.decode(decoded[i, 0].tolist()) == SMILES[i % len(SMILES)] for i in range(64))
    assert correct / 64 > 0.95


def test_a_run_without_experimental_spectra_is_scored_without_solvent():
    from hsqc_atlas.model import paths
    from hsqc_atlas.model.inference import trained_with_solvent
    from hsqc_atlas.model.train import load_config

    pretrain = load_config(paths.resolve_config("fp_only_plants")).model_dump()
    finetune = load_config(paths.resolve_config("paper_finetune")).model_dump()
    assert not trained_with_solvent(pretrain)
    assert trained_with_solvent(finetune)
    solvent_off = load_config(paths.resolve_config("paper_finetune"), ["batch.use_solvent=false"]).model_dump()
    assert not trained_with_solvent(solvent_off)
    assert trained_with_solvent({})  # a checkpoint without a stored config is taken at its word


def test_the_measured_spectra_a_run_knows_come_from_its_stored_config():
    from hsqc_atlas.model import paths
    from hsqc_atlas.model.baseline import MeasuredSelection
    from hsqc_atlas.model.inference import measured_selection, selected_on_training_data
    from hsqc_atlas.model.train import load_config

    def config(name: str, *overrides: str) -> dict:
        return load_config(paths.resolve_config(name), list(overrides)).model_dump()

    every_split = ('data.experimental_splits=["*"]', "data.open_only=false")
    assert measured_selection({}) == MeasuredSelection()
    assert measured_selection(config("paper_finetune")) == MeasuredSelection()
    assert measured_selection(config("paper_finetune", *every_split)) == MeasuredSelection(
        splits=("*",), open_only=False
    )
    # A run that saw no measured spectrum knows none, whatever its data section says.
    assert measured_selection(config("fp_only_plants", 'data.experimental_splits=["*"]')) == MeasuredSelection()

    assert not selected_on_training_data({})
    assert not selected_on_training_data(config("fp_only_plants"))
    assert not selected_on_training_data(config("paper_finetune"))
    # Trains on sim_val and monitors it.
    assert selected_on_training_data(config("fp_only_plants", 'data.simulated_splits=["sim_train", "sim_val"]'))
    # Trains on val_scaffold and monitors it.
    assert selected_on_training_data(config("paper_finetune", *every_split))


def test_a_run_whose_best_checkpoint_was_picked_on_training_data_loads_its_last_one(tmp_path):
    from hsqc_atlas.model.inference import CheckpointError, resolve_checkpoint

    def run(name: str, train_config: dict, files: tuple[str, ...] = ("best.pt", "last.pt")):
        (tmp_path / name).mkdir()
        for file_name in files:
            torch.save({"train_config": train_config}, tmp_path / name / file_name)
        return tmp_path / name

    held_out = {"monitor": "val_scaffold", "data": {"experimental_splits": ["train"]}}
    trained_on_it = {"monitor": "val_scaffold", "data": {"experimental_splits": ["*"], "open_only": False}}
    assert resolve_checkpoint(run("open", held_out)).name == "best.pt"
    assert resolve_checkpoint(run("internal", trained_on_it)).name == "last.pt"
    assert resolve_checkpoint(tmp_path / "internal", "best").name == "best.pt"  # asked for by name
    assert resolve_checkpoint(tmp_path / "open", "last").name == "last.pt"
    assert resolve_checkpoint(run("only_best", trained_on_it, ("best.pt",))).name == "best.pt"
    assert resolve_checkpoint(tmp_path / "internal" / "best.pt").name == "best.pt"  # a file is taken as given
    (tmp_path / "empty").mkdir()
    with pytest.raises(CheckpointError, match="no checkpoint"):
        resolve_checkpoint(tmp_path / "empty")


def test_predictor_without_solvent_scores_every_query_as_unknown():
    import pandas as pd

    from hsqc_atlas.model import chem
    from hsqc_atlas.model.data.store import Library
    from hsqc_atlas.model.inference import Predictor

    tokenizer = _tokenizer()
    model = _tiny_model(len(tokenizer.vocabulary))
    smiles = SMILES[:4]
    table = pd.DataFrame({"smiles": smiles, "ik14": [chem.ik14_of_smiles(s) for s in smiles], "source": "test"})
    bits = [np.array([1 + i, 50 + i, 900 + i], dtype=np.uint16) for i in range(len(smiles))]
    library = Library(table=table, fingerprints=Ragged(np.concatenate(bits), np.arange(0, 3 * len(bits) + 1, 3)))
    spectra = _spectra(2)

    def fingerprint_scores(use_solvent: bool, solvent_id: int) -> np.ndarray:
        cpu = torch.device("cpu")
        predictor = Predictor(model, tokenizer, library, cpu, use_decoder=False, use_solvent=use_solvent)
        results = predictor.candidates(spectra, np.full(len(spectra), solvent_id))
        return np.concatenate([np.sort(r.ll_fp) for r in results])

    np.testing.assert_allclose(fingerprint_scores(False, 0), fingerprint_scores(False, 3))
    assert not np.allclose(fingerprint_scores(True, 0), fingerprint_scores(True, 3))


def test_a_share_of_the_simulated_molecules_is_fixed_and_nested():
    from types import SimpleNamespace

    import pandas as pd
    from pydantic import ValidationError

    from hsqc_atlas.model.constants import SIM_TRAIN
    from hsqc_atlas.model.train import DataSelection, simulated_mask

    n = 4000
    meta = pd.DataFrame(
        {
            "ik14": [f"MOLECULE{i:06d}" for i in range(n)],
            "sim_split": [SIM_TRAIN if i % 5 else "sim_val" for i in range(n)],
            "decoder_grade": [i % 7 != 0 for i in range(n)],
        }
    )
    simulated = SimpleNamespace(meta=meta)
    everything = simulated_mask(simulated, DataSelection())
    half = simulated_mask(simulated, DataSelection(simulated_fraction=0.5))
    quarter = simulated_mask(simulated, DataSelection(simulated_fraction=0.25))
    assert (everything == (meta["sim_split"].eq(SIM_TRAIN) & meta["decoder_grade"]).to_numpy()).all()
    assert not (quarter & ~half).any() and not (half & ~everything).any()  # nested
    assert 0.45 < half.sum() / everything.sum() < 0.55 and 0.21 < quarter.sum() / everything.sum() < 0.29
    # The choice follows the molecule, not its row: another order keeps the same molecules.
    shuffled = meta.sample(frac=1.0, random_state=0)
    again = simulated_mask(SimpleNamespace(meta=shuffled), DataSelection(simulated_fraction=0.5))
    assert set(shuffled["ik14"].to_numpy()[again]) == set(meta["ik14"].to_numpy()[half])
    for bad in (0.0, 1.5):
        with pytest.raises(ValidationError):
            DataSelection(simulated_fraction=bad)


def test_a_named_subset_limits_the_simulated_spectra_and_never_adds_one(tmp_path):
    from types import SimpleNamespace

    import pandas as pd
    from pydantic import ValidationError

    from hsqc_atlas.model.constants import SIM_TRAIN
    from hsqc_atlas.model.data.store import MissingTableError, load_simulated_subset, save_simulated_subset
    from hsqc_atlas.model.train import DataSelection, simulated_mask

    n = 200
    meta = pd.DataFrame(
        {
            "ik14": [f"MOLECULE{i:06d}" for i in range(n)],
            "sim_split": [SIM_TRAIN if i % 5 else "sim_heldout" for i in range(n)],
            "decoder_grade": [i % 7 != 0 for i in range(n)],
        }
    )
    simulated = SimpleNamespace(meta=meta)
    # Every third molecule, two names that are not in the table, and one duplicate.
    listed = [*meta["ik14"][::3], "NOTINTHETABLE1", "NOTINTHETABLE2", meta["ik14"][0]]
    save_simulated_subset("plants", listed, tmp_path)
    subset = load_simulated_subset("plants", tmp_path)
    assert len(subset) == len(set(listed))

    selection = DataSelection(simulated_subset="plants")
    everything = simulated_mask(simulated, DataSelection())
    limited = simulated_mask(simulated, selection, subset)
    assert (limited == (everything & meta["ik14"].isin(subset).to_numpy())).all()
    assert 0 < limited.sum() < everything.sum()
    # A held-out molecule of the list stays held out.
    assert not limited[(meta["sim_split"] == "sim_heldout").to_numpy()].any()

    with pytest.raises(ValueError, match="limited to the simulated subset"):
        simulated_mask(simulated, selection)  # the list was not passed: no silent run on everything
    with pytest.raises(MissingTableError, match="add-simulated-subset --name other"):
        load_simulated_subset("other", tmp_path)
    with pytest.raises(ValidationError):
        DataSelection(simulated_subset="../somewhere else")


def test_the_known_compound_holdout_takes_one_spectrum_of_some_multi_spectrum_training_molecules():
    from types import SimpleNamespace

    import pandas as pd
    from pydantic import ValidationError

    from hsqc_atlas.model.constants import SPLIT_TRAIN, SPLIT_VAL_SCAFFOLD
    from hsqc_atlas.model.data.splits import known_compound_holdout
    from hsqc_atlas.model.train import DataSelection, experimental_mask

    n = 3000
    meta = pd.DataFrame(
        {
            "spectrum_uid": [f"S{i:05d}" for i in range(n)],
            # Molecules 0 to 999 have one spectrum, 1000 to 1999 have two.
            "ik14": [f"MOLECULE{(i if i < 1000 else 1000 + (i - 1000) // 2):06d}" for i in range(n)],
            "split": [SPLIT_VAL_SCAFFOLD if i % 50 == 0 else SPLIT_TRAIN for i in range(n)],
            "is_open": [i % 11 != 0 for i in range(n)],
            "train_grade": [i % 13 != 0 for i in range(n)],
            "n_peaks": 10,
            "n_heavy": 20,
            "coverage": 1.0,
        }
    )
    assert not known_compound_holdout(meta, 0.0).any()
    third, half = known_compound_holdout(meta, 1 / 3), known_compound_holdout(meta, 0.5)
    assert not (third & ~half).any()  # nested
    held = meta[half]
    eligible = meta[(meta["split"] == SPLIT_TRAIN) & meta["is_open"] & meta["train_grade"]]
    left = eligible[~eligible["spectrum_uid"].isin(held["spectrum_uid"])]
    assert held["ik14"].is_unique  # one spectrum per molecule
    assert held["spectrum_uid"].isin(eligible["spectrum_uid"]).all()
    assert held["ik14"].isin(left["ik14"]).all()  # the molecule keeps another training spectrum
    multi = eligible.groupby("ik14").size().ge(2).sum()
    assert 0.4 < len(held) / multi < 0.6
    # The choice follows the molecule and the spectrum, not the row order.
    shuffled = meta.sample(frac=1.0, random_state=0)
    assert set(shuffled["spectrum_uid"].to_numpy()[known_compound_holdout(shuffled, 0.5)]) == set(held["spectrum_uid"])

    experimental = SimpleNamespace(meta=meta)
    everything = experimental_mask(experimental, DataSelection())
    without = experimental_mask(experimental, DataSelection(known_holdout_fraction=0.5))
    assert (everything & ~without).sum() == len(held) and not (without & ~everything).any()
    for bad in (-0.1, 1.0):
        with pytest.raises(ValidationError):
            DataSelection(known_holdout_fraction=bad)
        with pytest.raises(ValueError, match="fraction"):
            known_compound_holdout(meta, bad)


@pytest.mark.parametrize("option", ["data.extra_simulated", "model.formula_token"])
def test_a_removed_option_is_read_when_switched_off_and_refused_when_switched_on(option):
    from hsqc_atlas.model import paths
    from hsqc_atlas.model.model.network import refuse_removed_options
    from hsqc_atlas.model.train import load_config

    config = paths.resolve_config("fp_only_plants")
    assert load_config(config, [f"{option}=false"]).data == load_config(config).data
    with pytest.raises(ValueError, match=f"`{option}` is switched on.*not part of this package"):
        load_config(config, [f"{option}=true"])
    # The configuration stored in a checkpoint, which a resumed run is checked against.
    section, key = option.split(".")
    refuse_removed_options({"run_name": "old", section: {key: False}})
    with pytest.raises(ValueError, match="cannot be trained or loaded with it"):
        refuse_removed_options({"run_name": "old", section: {key: True}})


def test_a_checkpoint_loads_with_the_removed_model_option_off_and_is_refused_with_it_on(tmp_path):
    from hsqc_atlas.model.inference import load_model

    tokenizer = _tokenizer()
    model = _tiny_model(len(tokenizer.vocabulary))

    def checkpoint(formula_token: bool):
        path = tmp_path / f"token_{formula_token}.pt"
        stored = {**model.config.model_dump(), "formula_token": formula_token}
        torch.save({"model": model.state_dict(), "model_config": stored, "vocabulary": tokenizer.vocabulary}, path)
        return path

    loaded, _, _ = load_model(checkpoint(False), torch.device("cpu"))
    assert loaded.config == model.config
    with pytest.raises(ValueError, match="`model.formula_token` is switched on.*not part of this package"):
        load_model(checkpoint(True), torch.device("cpu"))


def test_an_ablation_removes_measured_spectra_by_source_or_by_molecule_and_nothing_else():
    from types import SimpleNamespace

    import pandas as pd
    from pydantic import ValidationError

    from hsqc_atlas.model import paths
    from hsqc_atlas.model.baseline import MeasuredSelection
    from hsqc_atlas.model.constants import SPLIT_TRAIN, SPLIT_VAL_SCAFFOLD
    from hsqc_atlas.model.data.splits import measured_subset
    from hsqc_atlas.model.inference import measured_selection
    from hsqc_atlas.model.train import DataSelection, experimental_mask, load_config

    n = 4000
    meta = pd.DataFrame(
        {
            "spectrum_uid": [f"S{i:05d}" for i in range(n)],
            "ik14": [f"MOLECULE{i // 2:06d}" for i in range(n)],  # two spectra per molecule
            "source": ["HSQC-Atlas" if (i // 2) % 3 == 0 else "2DNMRGym" for i in range(n)],
            "split": [SPLIT_VAL_SCAFFOLD if (i // 2) % 20 == 0 else SPLIT_TRAIN for i in range(n)],
            "is_open": True,
            "train_grade": True,
            "n_peaks": 10,
            "n_heavy": 20,
            "coverage": 1.0,
        }
    )
    experimental = SimpleNamespace(meta=meta)
    everything = experimental_mask(experimental, DataSelection())
    assert measured_subset(meta).all()  # the default removes nothing
    assert everything.sum() == (meta["split"] == SPLIT_TRAIN).sum()

    without_atlas = experimental_mask(experimental, DataSelection(exclude_sources=["HSQC-Atlas"]))
    assert not (without_atlas & ~everything).any()
    assert set(meta.loc[without_atlas, "source"]) == {"2DNMRGym"}
    assert without_atlas.sum() == (everything & (meta["source"] == "2DNMRGym").to_numpy()).sum()

    quarter = experimental_mask(experimental, DataSelection(measured_fraction=0.25))
    half = experimental_mask(experimental, DataSelection(measured_fraction=0.5))
    assert not (quarter & ~half).any() and not (half & ~everything).any()  # nested
    assert 0.2 < quarter.sum() / everything.sum() < 0.3 and 0.45 < half.sum() / everything.sum() < 0.55
    kept = set(meta.loc[half, "ik14"])
    assert not kept & set(meta.loc[everything & ~half, "ik14"])  # the spectra of a molecule go together
    shuffled = meta.sample(frac=1.0, random_state=0)
    assert set(shuffled.loc[measured_subset(shuffled, fraction=0.5), "spectrum_uid"]) == set(
        meta.loc[measured_subset(meta, fraction=0.5), "spectrum_uid"]
    )  # the choice follows the molecule, not the row order

    # A misspelt source would remove nothing and report an ablation that did not happen.
    with pytest.raises(ValueError, match="no measured spectrum has the source"):
        measured_subset(meta, ["HSQC Atlas"])
    with pytest.raises(ValueError, match="fraction"):
        measured_subset(meta, fraction=0.0)
    with pytest.raises(ValidationError):
        DataSelection(measured_fraction=0.0)

    # The measured references of a run follow the same choice; the held-out spectra are never references.
    references = MeasuredSelection(exclude_sources=("HSQC-Atlas",), measured_fraction=0.5).mask(meta)
    both = experimental_mask(experimental, DataSelection(exclude_sources=["HSQC-Atlas"], measured_fraction=0.5))
    assert (references == both).all()
    assert (MeasuredSelection().mask(meta) == everything).all()
    stored = load_config(
        paths.resolve_config("paper_finetune"),
        ['data.exclude_sources=["HSQC-Atlas"]', "data.measured_fraction=0.5"],
    ).model_dump()
    assert measured_selection(stored) == MeasuredSelection(exclude_sources=("HSQC-Atlas",), measured_fraction=0.5)
    assert "without HSQC-Atlas" in measured_selection(stored).describe()
    assert "50% of the molecules" in measured_selection(stored).describe()
