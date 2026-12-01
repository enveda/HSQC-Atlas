"""Candidate generation, library retrieval and the shared scoring function.

Every candidate, whether the decoder wrote it or the fingerprint head retrieved it, gets the same
two numbers: the decoder's log-likelihood per token of its SMILES and the mean per-bit
log-likelihood of its fingerprint under the fingerprint head. Their weighted sum ranks one list.

A molecular formula, when one is known, is applied after the model has run: the library is also searched among
the structures of that formula,
and the ranked list either keeps only candidates of that formula (``filter``) or puts them first
(``prefer``). The model itself does not see the formula. A measured m/z with a list of possible adducts
works the same way: it becomes neutral-mass windows (``mass.MassWindows``) and every structure whose
mass falls in one counts as a match.

The structures of a mass are ranked by peak matching and the fingerprint head together (``Predictor.rank_by_mass``).
"""

import json
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import torch

from hsqc_atlas.model import chem, paths
from hsqc_atlas.model.baseline import (
    NO_MEASURED,
    OPEN_TRAINING,
    MeasuredSelection,
    Reference,
    load_reference,
)
from hsqc_atlas.model.constants import (
    DEFAULT_PEAK_WEIGHT,
    FP_BITS,
    MAX_TOKENS,
    SIM_TRAIN,
    SIM_VAL,
    SOLVENT_TO_ID,
    SPLIT_TRAIN,
    UNKNOWN_SOLVENT_ID,
)
from hsqc_atlas.model.correction import load_shift_correction
from hsqc_atlas.model.data.dataset import collate_spectra, collate_tokens
from hsqc_atlas.model.data.peaks import PEAK_DISTANCES, clean_peaks, similarity_of_distance
from hsqc_atlas.model.data.solvent import classify_solvent
from hsqc_atlas.model.data.store import Library, load_library
from hsqc_atlas.model.data.tokenizer import SmilesTokenizer
from hsqc_atlas.model.mass import DEFAULT_PPM, MassWindows, resolve_adducts
from hsqc_atlas.model.model.network import HSQCModel, ModelConfig, refuse_removed_options
from hsqc_atlas.model.model.search import beam_search, score_sequences, sequence_lengths

LOGGER = logging.getLogger(__name__)

# Log-likelihood per token given to library structures the decoder cannot score (unknown token or too long).
UNSCORABLE_LOGP_PER_TOKEN = -10.0
DEFAULT_ALPHA = 10.0
ALPHA_FILE = "alpha.json"
#: How a known molecular formula changes a ranked list.
FORMULA_MODES = ("ignore", "filter", "prefer")
#: How a candidate of a mass ranking was placed.
RANKED_BY_BOTH = "peak matching and fingerprint head"
RANKED_BY_FINGERPRINT = "fingerprint head (no reference spectrum)"
RANKED_BY_MODEL = "model"
#: With fewer candidates than this that have both scores, their correlation is not estimated.
_MIN_PAIRS = 10


def _standardise(values: np.ndarray) -> np.ndarray:
    """Zero mean and unit spread over the finite entries; NaN stays NaN; a constant column becomes 0."""
    finite = np.isfinite(values)
    out = np.full(len(values), np.nan)
    if finite.any():
        spread = values[finite].std()
        out[finite] = (values[finite] - values[finite].mean()) / spread if spread > 0 else 0.0
    return out


def combine_peak_and_fingerprint(
    peak_distance: np.ndarray, fingerprint_score: np.ndarray, peak_weight: float = DEFAULT_PEAK_WEIGHT
) -> np.ndarray:
    """One score per candidate of a query, higher is better, from peak matching and the fingerprint head.

    Both scores are standardised within the candidates and mixed as
    ``peak_weight * peak + (1 - peak_weight) * fingerprint``. A candidate without a reference spectrum
    (``peak_distance`` NaN) gets the peak score its fingerprint score predicts: the fingerprint score
    times the correlation of the two scores over the candidates that have both (0 with too few of them
    to estimate it, never negative). That keeps a missing spectrum from being an advantage; such a
    candidate can still win, but only on a clearly better fingerprint score.

    Args:
        peak_distance: assignment distance to the closest reference spectrum, lower is better.
        fingerprint_score: fingerprint . logits of the fingerprint head, higher is better.
        peak_weight: 0 ranks by the fingerprint head alone, 1 by peak matching alone.
    """
    if not 0.0 <= peak_weight <= 1.0:
        raise ValueError(f"peak_weight must be between 0 and 1, not {peak_weight!r}")
    fingerprint = _standardise(np.asarray(fingerprint_score, dtype=np.float64))
    peak = _standardise(-np.asarray(peak_distance, dtype=np.float64))
    both = np.isfinite(peak)
    correlation = 0.0
    if both.sum() >= _MIN_PAIRS and peak[both].std() > 0 and fingerprint[both].std() > 0:
        correlation = float(np.clip(np.corrcoef(peak[both], fingerprint[both])[0, 1], 0.0, 1.0))
    filled = np.where(both, np.nan_to_num(peak), correlation * fingerprint)
    return peak_weight * filled + (1 - peak_weight) * fingerprint


@dataclass
class MassRanking:
    """The library structures that fit one query's mass, best first."""

    rows: np.ndarray  # library rows
    score: np.ndarray  # combined score, descending
    # Distance to the closest reference spectrum. NaN without a reference.
    peak_distance: np.ndarray
    fingerprint_score: np.ndarray


#: Added to a library setting's name for the retrieval among structures of the query's formula.
FORMULA_SUFFIX = "+formula"


class CheckpointError(RuntimeError):
    """A checkpoint is missing or does not have the expected content."""


@dataclass
class QueryCandidates:
    """All candidates of one query with the quantities every read-out needs.

    ``retrieval_rank`` maps a library setting name to the rank of each candidate in the
    fingerprint retrieval under that setting (-1 when it was not retrieved). When the query came
    with a molecular formula, ``formula_match`` says which candidates have it and
    ``retrieval_rank`` also holds, under ``<setting>+formula``, the retrieval among the library
    structures of that formula.
    """

    ik14: list[str]
    smiles: list[str]
    logp_per_token: np.ndarray
    ll_fp: np.ndarray
    generated: np.ndarray
    in_library: np.ndarray
    fp_bits: list[np.ndarray]
    retrieval_rank: dict[str, np.ndarray]
    n_beam: int
    n_beam_valid: int
    formula: list[str | None] | None = None
    formula_match: np.ndarray | None = None

    def _match(self, formula_mode: str) -> np.ndarray | None:
        """Which candidates have the query's formula, or None when the formula is ignored."""
        if formula_mode not in FORMULA_MODES:
            raise ValueError(f"formula_mode must be one of {FORMULA_MODES}, not {formula_mode!r}")
        if formula_mode == "ignore":
            return None
        if self.formula_match is None:
            raise ValueError(f"formula_mode {formula_mode!r} needs a molecular formula for the query")
        return self.formula_match

    def _ranked(self, eligible: np.ndarray, score: np.ndarray, formula_mode: str) -> np.ndarray:
        match = self._match(formula_mode)
        if formula_mode == "filter":
            eligible = eligible & match
        order = np.argsort(-np.where(eligible, score, -np.inf), kind="stable")[: int(eligible.sum())]
        if formula_mode == "prefer":
            order = np.concatenate([order[match[order]], order[~match[order]]])
        return order

    def combined_order(self, setting: str, alpha: float, formula_mode: str = "ignore") -> np.ndarray:
        """Candidate indices of the combined read-out, best first."""
        eligible = self.generated | (self.retrieval_rank[setting] >= 0)
        if self._match(formula_mode) is not None:
            eligible = eligible | (self.retrieval_rank[setting + FORMULA_SUFFIX] >= 0)
        return self._ranked(eligible, self.logp_per_token + alpha * self.ll_fp, formula_mode)

    def decoder_order(self, formula_mode: str = "ignore") -> np.ndarray:
        """Candidate indices of the decoder-only read-out, best first."""
        return self._ranked(self.generated, self.logp_per_token, formula_mode)

    def retrieval_order(self, setting: str, formula_mode: str = "ignore") -> np.ndarray:
        """Candidate indices of the retrieval-only read-out, best first.

        With a formula, the structures of that formula come from a search of their own, so a match
        that the plain top of the library misses is still found.
        """

        def by_rank(key: str) -> np.ndarray:
            rank = self.retrieval_rank[key]
            retrieved = np.flatnonzero(rank >= 0)
            return retrieved[np.argsort(rank[retrieved], kind="stable")]

        if self._match(formula_mode) is None:
            return by_rank(setting)
        matching = by_rank(setting + FORMULA_SUFFIX)
        if formula_mode == "filter":
            return matching
        rest = by_rank(setting)
        return np.concatenate([matching, rest[~np.isin(rest, matching)]])


@dataclass(frozen=True)
class Prediction:
    """One ranked candidate returned to a user."""

    smiles: str
    ik14: str
    score: float
    in_library: bool
    generated: bool
    library_source: str | None
    formula: str | None = None
    formula_match: bool | None = None  # None when no formula was given
    peak_distance: float | None = None  # 0 is a perfect match, 2 the worst; None when peak matching was not used
    ranked_by: str = RANKED_BY_MODEL

    @property
    def peak_similarity(self) -> float | None:
        """``peak_distance`` as a similarity from 0 to 1 (1 is a perfect match), the number to show a user."""
        return None if self.peak_distance is None else similarity_of_distance(self.peak_distance)


def resolve_device(name: str = "auto") -> torch.device:
    if name != "auto":
        return torch.device(name)
    return torch.device("cuda" if torch.cuda.is_available() else "cpu")


def resolve_checkpoint(run: str | Path, which: str | None = None) -> Path:
    """Find a checkpoint from a run name, a run directory or a checkpoint file.

    Args:
        which: ``best`` or ``last``. By default ``best``, and ``last`` for a run that trained on the spectra its
            monitor scores (``selected_on_training_data``): its ``best.pt`` was picked on training data.
    """
    path = Path(run)
    if path.is_file():
        return path
    run_dir = path if path.is_dir() else paths.runs_dir() / str(run)
    found = [run_dir / name for name in ("best.pt", "last.pt") if (run_dir / name).exists()]
    if not found:
        raise CheckpointError(f"no checkpoint found for run {run!r} in {run_dir}")
    if which is None:
        which = "last" if len(found) == 2 and selected_on_training_data(stored_train_config(found[0])) else "best"
    return next((p for p in found if p.name == f"{which}.pt"), found[0])


def stored_train_config(checkpoint_path: Path) -> dict:
    """The training configuration stored in a checkpoint, read without loading the weights into memory."""
    return torch.load(checkpoint_path, map_location="cpu", weights_only=False, mmap=True).get("train_config", {})


def load_model(checkpoint_path: Path, device: torch.device) -> tuple[HSQCModel, SmilesTokenizer, dict]:
    checkpoint = torch.load(checkpoint_path, map_location="cpu", weights_only=False)
    for key in ("model", "model_config", "vocabulary"):
        if key not in checkpoint:
            raise CheckpointError(f"{checkpoint_path} has no {key!r} entry")
    refuse_removed_options({"model": checkpoint["model_config"]})
    model = HSQCModel(ModelConfig(**checkpoint["model_config"]))
    model.load_state_dict(checkpoint["model"])
    return model.to(device).eval(), SmilesTokenizer(checkpoint["vocabulary"]), checkpoint


def trained_with_solvent(train_config: dict) -> bool:
    """Whether a run saw real solvent classes in training.

    Simulated spectra always carry the `unknown` solvent, so a run without experimental spectra
    (pretraining) or with ``use_solvent`` off never trained the other solvent embeddings.
    """
    batch = train_config.get("batch", {})
    return batch.get("experimental_fraction", 0.5) > 0 and batch.get("use_solvent", True)


def measured_selection(train_config: dict) -> MeasuredSelection:
    """The measured spectra a run trained on; the open training spectra for a run that saw none (pretraining)."""
    if train_config.get("batch", {}).get("experimental_fraction", 0.5) <= 0:
        return OPEN_TRAINING
    data = train_config.get("data", {})
    return MeasuredSelection(
        tuple(data.get("experimental_splits", [SPLIT_TRAIN])),
        bool(data.get("open_only", True)),
        tuple(data.get("exclude_sources", [])),
        float(data.get("measured_fraction", 1.0)),
        float(data.get("known_holdout_fraction", 0.0)),
    )


def selected_on_training_data(train_config: dict) -> bool:
    """Whether a run trained on the spectra its monitor scores, so its ``best.pt`` was picked on training data."""
    monitor = train_config.get("monitor", SIM_VAL)
    if monitor == SIM_VAL:
        simulated_splits = train_config.get("data", {}).get("simulated_splits", [SIM_TRAIN])
        return SIM_VAL in simulated_splits and train_config.get("batch", {}).get("experimental_fraction", 0.5) < 1
    return measured_selection(train_config).covers(monitor)


class Predictor:
    """Runs the model and the library search for batches of spectra."""

    def __init__(
        self,
        model: HSQCModel,
        tokenizer: SmilesTokenizer,
        library: Library,
        device: torch.device,
        *,
        beam_size: int = 20,
        n_retrieve: int = 50,
        alpha: float = DEFAULT_ALPHA,
        use_decoder: bool = True,
        use_solvent: bool = True,
        reference: Reference | None = None,
        measured: MeasuredSelection = OPEN_TRAINING,
    ) -> None:
        self.model = model
        self.tokenizer = tokenizer
        self.library = library
        self.device = device
        self.beam_size = beam_size
        self.n_retrieve = n_retrieve
        self.alpha = alpha
        self.use_decoder = use_decoder
        # False for a model that only ever saw the `unknown` solvent in training: its other solvent
        # embeddings are still random, so every query is scored as `unknown`.
        self.use_solvent = use_solvent
        # Reference spectra for peak matching; None ranks with the model alone.
        self.reference = reference
        # The measured spectra the run trained on. A held-out split among them cannot score the run.
        self.measured = measured
        self._library_smiles = library.table["smiles"].to_numpy()
        self._library_ik14 = library.table["ik14"].to_numpy()
        self._library_formula = library.table["formula"].to_numpy() if "formula" in library.table else None
        self._token_cache: dict[int, np.ndarray | None] = {}
        self._describe_cache: dict[str, chem.MolRecord | None] = {}
        chem.silence_rdkit()

    @classmethod
    def load(
        cls,
        run: str | Path,
        *,
        device: str = "auto",
        library: Library | None = None,
        peak_matching: bool = False,
        shift_correction: bool = True,
        measured_references: bool = True,
        peak_distance: str = "assignment",
        measured_offset: float = 0.0,
        **kwargs,
    ) -> "Predictor":
        """Load a run's checkpoint.

        Args:
            peak_matching: also load the reference spectra (processed tables needed): every simulated spectrum
                and the measured spectra the run trained on (``measured_selection``).
            shift_correction: move the simulated reference spectra by the stored shift correction for the
                query's solvent (``hsqc-model fit-shift-correction``). On by default; it only applies with
                ``peak_matching``, and a missing correction file raises instead of ranking without it.
            measured_references: False compares with the simulated spectra alone, to measure what the measured
                references add. ``measured`` stays the run's own selection, so a split the run trained on is
                still refused.
            peak_distance: ``assignment`` is ``peaks.assignment_distance``. ``published`` is the modified
                Hungarian distance of NMR molecular networking with its published parameters, as a baseline.
            measured_offset: added to the distance of a measured reference before the closest reference of a
                candidate is taken (``baseline.combine_reference_kinds``). 0, the default, treats both kinds alike.

        Raises:
            ValueError: for an unknown ``peak_distance``.
        """
        if peak_distance not in PEAK_DISTANCES:
            raise ValueError(f"peak_distance must be one of {sorted(PEAK_DISTANCES)}, not {peak_distance!r}")
        checkpoint_path = resolve_checkpoint(run)
        torch_device = resolve_device(device)
        model, tokenizer, checkpoint = load_model(checkpoint_path, torch_device)
        alpha_path = checkpoint_path.parent / ALPHA_FILE
        if "alpha" not in kwargs and alpha_path.exists():
            kwargs["alpha"] = float(json.loads(alpha_path.read_text())["alpha"])
        decoder_weight = checkpoint.get("train_config", {}).get("decoder_weight", 1.0)
        kwargs.setdefault("use_decoder", decoder_weight > 0)
        kwargs.setdefault("use_solvent", trained_with_solvent(checkpoint.get("train_config", {})))
        kwargs.setdefault("measured", measured_selection(checkpoint.get("train_config", {})))
        library = library or load_library()
        references = kwargs["measured"] if measured_references else NO_MEASURED
        if peak_matching and "reference" not in kwargs:
            correction = load_shift_correction() if shift_correction else None
            kwargs["reference"] = load_reference(
                library,
                correction=correction,
                measured=references,
                distance=PEAK_DISTANCES[peak_distance],
                measured_offset=measured_offset,
            )
        return cls(model, tokenizer, library, torch_device, **kwargs)

    def fingerprint_logits(self, peak_lists: list[np.ndarray], solvent_ids: np.ndarray) -> np.ndarray:
        """Fingerprint-head logits of a batch of spectra (HSQC peaks per spectrum), shape (n, FP_BITS)."""
        if not self.use_solvent:
            solvent_ids = np.full(len(peak_lists), UNKNOWN_SOLVENT_ID, dtype=np.int64)
        batch = {k: v.to(self.device) for k, v in collate_spectra(peak_lists, solvent_ids).items()}
        with torch.no_grad():
            memory, _ = self.model.encode(batch["peaks"], batch["peak_mask"], batch["solvent"])
            return self.model.fingerprint_logits(memory).float().cpu().numpy()

    def rank_by_mass(
        self,
        peak_lists: list[np.ndarray],
        solvent_ids: np.ndarray,
        accepted: list[frozenset[str] | MassWindows],
        *,
        peak_weight: float = DEFAULT_PEAK_WEIGHT,
        excluded: np.ndarray | None = None,
    ) -> list[MassRanking]:
        """Rank, for each spectrum, the library structures that fit its mass.

        Peak matching against the reference spectra and the fingerprint head are combined as in
        ``combine_peak_and_fingerprint``. Without reference spectra (``self.reference`` is None) the
        fingerprint head ranks alone.

        Args:
            solvent_ids: the real solvent class of each query. A reference set with a shift correction always
                reads it, also when the model itself is scored with the ``unknown`` solvent.
            accepted: per query, the formulas or the neutral-mass windows its structure may have.
            excluded: boolean array over library rows that are left out, e.g. held-out structures.
        """
        if len(accepted) != len(peak_lists):
            raise ValueError(f"{len(accepted)} mass constraints for {len(peak_lists)} spectra")
        solvent_ids = np.asarray(solvent_ids)
        if len(solvent_ids) != len(peak_lists):
            raise ValueError(f"{len(solvent_ids)} solvent classes for {len(peak_lists)} spectra")
        logits = self.fingerprint_logits(peak_lists, solvent_ids)

        def distances(query: int, rows: np.ndarray) -> np.ndarray:
            if self.reference is None:
                return np.full(len(rows), np.nan)
            return self.reference.distances(peak_lists[query], rows, solvent_id=int(solvent_ids[query]))

        return self._mass_rankings(logits, accepted, distances, peak_weight, excluded)

    def _mass_rankings(
        self,
        logits: np.ndarray,
        accepted: list[frozenset[str] | MassWindows],
        distances: Callable[[int, np.ndarray], np.ndarray],
        peak_weight: float,
        excluded: np.ndarray | None,
    ) -> list[MassRanking]:
        """The candidates of each query's mass, ranked; ``distances(query, rows)`` is its peak matching."""
        rankings = []
        for query, (z, allowed) in enumerate(zip(logits, accepted, strict=True)):
            rows = self.library.rows_matching(allowed)
            if excluded is not None:
                rows = rows[~excluded[rows]]
            fingerprint = np.asarray(self.library.csr[rows].dot(z)).ravel()
            distance = distances(query, rows)
            score = combine_peak_and_fingerprint(distance, fingerprint, peak_weight)
            order = np.argsort(-score, kind="stable")
            rankings.append(MassRanking(rows[order], score[order], distance[order], fingerprint[order]))
        return rankings

    def _library_tokens(self, row: int) -> np.ndarray | None:
        if row not in self._token_cache:
            ids = self.tokenizer.encode(self._library_smiles[row])
            usable = ids is not None and len(ids) <= MAX_TOKENS
            self._token_cache[row] = np.asarray(ids, dtype=np.int64) if usable else None
        return self._token_cache[row]

    def _describe(self, smiles: str) -> chem.MolRecord | None:
        if smiles not in self._describe_cache:
            self._describe_cache[smiles] = chem.describe(smiles) if smiles else None
        return self._describe_cache[smiles]

    @torch.no_grad()
    def candidates(
        self,
        peak_lists: list[np.ndarray],
        solvent_ids: np.ndarray,
        library_masks: dict[str, np.ndarray | None] | None = None,
        formulas: list[frozenset[str] | MassWindows | None] | None = None,
    ) -> list[QueryCandidates]:
        """Generate and retrieve candidates for a batch of spectra.

        Args:
            peak_lists: one (n, 2) array of (13C, 1H) per query.
            solvent_ids: solvent class id per query.
            library_masks: library setting name to a boolean array over library rows that are
                excluded from retrieval in that setting (None excludes nothing).
            formulas: per query, the molecular formulas the structure may have (as ``chem.parse_formula``
                writes them), or the neutral-mass windows from a measured m/z, or None for a query
                without either.
        """
        library_masks = library_masks or {"full": None}
        if formulas is not None and len(formulas) != len(peak_lists):
            raise ValueError(f"{len(formulas)} formula sets for {len(peak_lists)} spectra")
        if not self.use_solvent:
            solvent_ids = np.full(len(peak_lists), UNKNOWN_SOLVENT_ID, dtype=np.int64)
        batch = {k: v.to(self.device) for k, v in collate_spectra(peak_lists, solvent_ids).items()}
        memory, memory_padding = self.model.encode(batch["peaks"], batch["peak_mask"], batch["solvent"])
        z = self.model.fingerprint_logits(memory).float().cpu().numpy()
        softplus_sum = np.logaddexp(0.0, z).sum(axis=1)

        library_scores = self.library.csr.dot(z.T)  # (n_library, n_queries): fingerprint . logits
        retrieved: dict[str, np.ndarray] = {}
        k = min(self.n_retrieve, len(self.library))
        for setting, mask in library_masks.items():
            scores = library_scores if mask is None else np.where(mask[:, None], -np.inf, library_scores)
            top = np.argpartition(-scores, k - 1, axis=0)[:k]
            order = np.argsort(-np.take_along_axis(scores, top, axis=0), axis=0, kind="stable")
            retrieved[setting] = np.take_along_axis(top, order, axis=0).T  # (n_queries, k)

        generated = self._generate(memory, memory_padding) if self.use_decoder else [([], 0, 0)] * len(peak_lists)
        results = []
        for i in range(len(peak_lists)):
            accepted = formulas[i] if formulas is not None and formulas[i] else None
            retrieved_rows = {setting: rows[i] for setting, rows in retrieved.items()}
            if accepted:
                same_formula = self.library.rows_matching(accepted)
                for setting, mask in library_masks.items():
                    rows = same_formula if mask is None else same_formula[~mask[same_formula]]
                    best = np.argsort(-library_scores[rows, i], kind="stable")[: self.n_retrieve]
                    retrieved_rows[setting + FORMULA_SUFFIX] = rows[best]
            results.append(
                self._merge(
                    hypotheses=generated[i][0],
                    n_beam=generated[i][1],
                    n_beam_valid=generated[i][2],
                    retrieved=retrieved_rows,
                    accepted_formulas=accepted,
                    library_scores=library_scores[:, i],
                    z=z[i],
                    softplus_sum=float(softplus_sum[i]),
                    memory=memory[i : i + 1],
                    memory_padding=memory_padding[i : i + 1],
                )
            )
        return results

    def _generate(
        self, memory: torch.Tensor, memory_padding: torch.Tensor
    ) -> list[tuple[list[tuple[chem.MolRecord, float]], int, int]]:
        """Beam search; returns per query the valid hypotheses as (record, log-likelihood per token)."""
        tokens, log_probs, finished = beam_search(
            self.model, memory, memory_padding, beam_size=self.beam_size, max_tokens=MAX_TOKENS
        )
        lengths = sequence_lengths(tokens).clamp(min=1)
        per_token = (log_probs / lengths).cpu().numpy()
        usable = (finished & torch.isfinite(log_probs)).cpu().numpy()
        tokens = tokens.cpu().numpy()
        out = []
        for i in range(tokens.shape[0]):
            best: dict[str, tuple[chem.MolRecord, float]] = {}
            n_valid = 0
            for j in np.flatnonzero(usable[i]):
                record = self._describe(self.tokenizer.decode(tokens[i, j].tolist()))
                if record is None or record.ik14 is None:
                    continue
                n_valid += 1
                if record.ik14 not in best or per_token[i, j] > best[record.ik14][1]:
                    best[record.ik14] = (record, float(per_token[i, j]))
            out.append((list(best.values()), int(tokens.shape[1]), n_valid))
        return out

    def _merge(
        self,
        *,
        hypotheses: list[tuple[chem.MolRecord, float]],
        n_beam: int,
        n_beam_valid: int,
        retrieved: dict[str, np.ndarray],
        accepted_formulas: frozenset[str] | MassWindows | None,
        library_scores: np.ndarray,
        z: np.ndarray,
        softplus_sum: float,
        memory: torch.Tensor,
        memory_padding: torch.Tensor,
    ) -> QueryCandidates:
        index: dict[str, int] = {}
        ik14, smiles, logp, fp_dot, generated, in_library, fp_bits = [], [], [], [], [], [], []
        formula: list[str | None] = []
        for record, per_token in hypotheses:
            index[record.ik14] = len(ik14)
            ik14.append(record.ik14)
            smiles.append(record.smiles)
            formula.append(record.formula)
            logp.append(per_token)
            fp_dot.append(float(z[record.fp_bits].sum()))
            generated.append(True)
            in_library.append(record.ik14 in self.library.row_of_ik14)
            fp_bits.append(record.fp_bits)

        new_rows = []
        for rows in retrieved.values():
            for row in rows:
                key = self._library_ik14[row]
                if key not in index:
                    index[key] = len(ik14)
                    ik14.append(key)
                    smiles.append(self._library_smiles[row])
                    formula.append(None if self._library_formula is None else self._library_formula[row])
                    logp.append(np.nan)
                    fp_dot.append(float(library_scores[row]))
                    generated.append(False)
                    in_library.append(True)
                    fp_bits.append(self.library.fingerprints.row(int(row)))
                    new_rows.append((index[key], int(row)))

        if new_rows and self.use_decoder:
            scorable = [(position, self._library_tokens(row)) for position, row in new_rows]
            with_tokens = [(position, tokens) for position, tokens in scorable if tokens is not None]
            for position, tokens in scorable:
                if tokens is None:
                    logp[position] = UNSCORABLE_LOGP_PER_TOKEN
            if with_tokens:
                token_batch = collate_tokens([tokens for _, tokens in with_tokens]).to(self.device)
                total, count = score_sequences(
                    self.model,
                    memory.expand(len(with_tokens), -1, -1),
                    memory_padding.expand(len(with_tokens), -1),
                    token_batch,
                )
                per_token = (total / count.clamp(min=1)).cpu().numpy()
                for (position, _), value in zip(with_tokens, per_token, strict=True):
                    logp[position] = float(value)
        elif new_rows:
            for position, _ in new_rows:
                logp[position] = 0.0  # fingerprint-only model: the fingerprint term alone ranks

        ranks = {}
        for setting, rows in retrieved.items():
            rank = np.full(len(ik14), -1, dtype=np.int64)
            for position, row in enumerate(rows):
                candidate = index[self._library_ik14[row]]
                if rank[candidate] < 0:
                    rank[candidate] = position
            ranks[setting] = rank

        return QueryCandidates(
            ik14=ik14,
            smiles=smiles,
            logp_per_token=np.asarray(logp, dtype=np.float64),
            ll_fp=(np.asarray(fp_dot, dtype=np.float64) - softplus_sum) / FP_BITS,
            generated=np.asarray(generated, dtype=bool),
            in_library=np.asarray(in_library, dtype=bool),
            fp_bits=fp_bits,
            retrieval_rank=ranks,
            n_beam=n_beam,
            n_beam_valid=n_beam_valid,
            formula=formula,
            formula_match=(
                np.asarray([value in accepted_formulas for value in formula], dtype=bool) if accepted_formulas else None
            ),
        )

    def predict(
        self,
        peaks: list[tuple[float, float]] | np.ndarray,
        solvent: str | None = None,
        k: int = 5,
        *,
        formula: str | list[str] | None = None,
        formula_mode: str = "prefer",
        mz: float | None = None,
        ion_mode: str | None = None,
        adducts: Iterable[str] | None = None,
        ppm: float = DEFAULT_PPM,
        peak_weight: float = DEFAULT_PEAK_WEIGHT,
    ) -> list[Prediction]:
        """Rank structures for one spectrum.

        Args:
            peaks: (13C, 1H) pairs in ppm.
            solvent: free-text solvent name, or None when unknown.
            k: number of candidates to return.
            formula: neutral molecular formula, or several; None when unknown. Give this only when the
                formula is certain: a wrong one pushes the true structure out of the list.
            formula_mode: ``prefer`` lists the matching candidates first, ``filter`` lists only those.
                Without a formula or an m/z the argument has no effect.
            mz: measured m/z of the ion, the usual input from mass spectrometry. Needs ``ion_mode``
                or ``adducts``, and excludes ``formula``.
            ion_mode: ``positive`` or ``negative``; allows every adduct of that mode (``mass.ADDUCTS``).
            adducts: the adducts the ion may be, to allow fewer than the whole ion mode.
            ppm: mass tolerance on the m/z.
            peak_weight: share of peak matching in the ranking of the structures that fit the mass.

        With a mass and reference spectra (``Predictor.load(..., peak_matching=True)``), the library
        structures that fit the mass are ranked by peak matching and the fingerprint head together and
        come first; ``prefer`` then fills the list with the model's own ranking of everything else.
        Without reference spectra, or without a mass, the model ranks alone.

        Raises:
            ValueError: for an empty spectrum, both a formula and an m/z, an m/z without ion mode or
                adducts, or an unknown formula mode or adduct.
        """
        spectrum = clean_peaks(np.asarray(peaks, dtype=np.float32).reshape(-1, 2))
        if len(spectrum) == 0:
            raise ValueError("no peak inside the accepted ppm ranges")
        solvent_id = SOLVENT_TO_ID.get(classify_solvent(solvent), UNKNOWN_SOLVENT_ID)
        given = [formula] if isinstance(formula, str) else list(formula or [])
        accepted: frozenset[str] | MassWindows = frozenset(chem.parse_formula(text) for text in given)
        if mz is not None:
            if accepted:
                raise ValueError("give a formula or an m/z, not both")
            accepted = MassWindows.from_mz(mz, resolve_adducts(ion_mode, adducts), ppm)
        elif ion_mode is not None or adducts is not None:
            raise ValueError("an ion mode or adducts were given without an m/z")
        if accepted and formula_mode not in ("prefer", "filter"):
            raise ValueError(f"formula_mode must be 'prefer' or 'filter', not {formula_mode!r}")
        mode = formula_mode if accepted else "ignore"
        sources = self.library.table["source"].to_numpy()
        predictions: list[Prediction] = []
        if accepted and self.reference is not None:
            ranking = self.rank_by_mass([spectrum], np.asarray([solvent_id]), [accepted], peak_weight=peak_weight)[0]
            for row, value, distance in zip(
                ranking.rows[:k], ranking.score[:k], ranking.peak_distance[:k], strict=True
            ):
                predictions.append(
                    Prediction(
                        smiles=str(self._library_smiles[row]),
                        ik14=str(self._library_ik14[row]),
                        score=float(value),
                        in_library=True,
                        generated=False,
                        library_source=str(sources[row]),
                        formula=None if self._library_formula is None else self._library_formula[row],
                        formula_match=True,
                        peak_distance=None if np.isnan(distance) else float(distance),
                        ranked_by=RANKED_BY_FINGERPRINT if np.isnan(distance) else RANKED_BY_BOTH,
                    )
                )
            if mode == "filter" or len(predictions) >= k:
                return predictions
        result = self.candidates([spectrum], np.asarray([solvent_id]), formulas=[accepted or None])[0]
        score = result.logp_per_token + self.alpha * result.ll_fp
        listed = {prediction.ik14 for prediction in predictions}
        for i in result.combined_order("full", self.alpha, mode):
            if len(predictions) >= k:
                break
            if result.ik14[i] in listed:
                continue
            row = self.library.row_of_ik14.get(result.ik14[i])
            predictions.append(
                Prediction(
                    smiles=result.smiles[i],
                    ik14=result.ik14[i],
                    score=float(score[i]),
                    in_library=bool(result.in_library[i]),
                    generated=bool(result.generated[i]),
                    library_source=None if row is None else str(sources[row]),
                    formula=result.formula[i],
                    formula_match=None if result.formula_match is None else bool(result.formula_match[i]),
                )
            )
        return predictions
