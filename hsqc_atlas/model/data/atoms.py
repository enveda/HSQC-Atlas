"""Which atoms does each simulated peak belong to? Inferred from the simulated library itself.

The simulated library is a peak list per structure, without atoms. The simulated shift of a C-H group is
mostly a function of the atom's surroundings, so two things are estimated in turns: a table "surroundings of
an atom -> mean simulated shift" and the assignment "atom -> simulated peak" of every molecule. It starts
from a crude rule for the shift of an atom type.

Surroundings of an atom: its Morgan environments of radius 0 to 4 (RDKit, default atom invariants, no
chirality). A simulated peak list holds each distinct (13C, 1H) pair once, so several atoms can share a peak
and a CH2 can have two. The assignment is not verified against anything: no structure with a known
assignment is available.
"""

import logging
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd
from rdkit import Chem
from rdkit.Chem import rdFingerprintGenerator

from hsqc_atlas.model import chem, paths
from hsqc_atlas.model.data.peaks import C_COST_SCALE
from hsqc_atlas.model.data.store import MissingTableError, SpectrumSet

LOGGER = logging.getLogger(__name__)

#: Morgan environments of radius 0 to RADII - 1 describe an atom.
RADII = 5
DEFAULT_ROUNDS = 20
#: An environment's mean shift is used when this many other atoms share it.
MIN_OTHER_ATOMS = 2
HASH_COLUMNS = tuple(f"hash_{radius}" for radius in range(RADII))
ATOM_COLUMNS = ("sim_row", "peak", "atom", "n_h", *HASH_COLUMNS)
#: Shift added to the first guess per neighbour of an sp3 carbon: (element, 13C, 1H).
_HALOGEN_AND_SULFUR = (("S", 10.0, 1.0), ("Cl", 20.0, 2.0), ("Br", 10.0, 2.0), ("F", 55.0, 3.0), ("I", -15.0, 1.8))
_GENERATOR = None


def _generator() -> rdFingerprintGenerator.FingerprintGenerator64:
    global _GENERATOR  # noqa: PLW0603 - lazy singleton, the generator is not picklable
    if _GENERATOR is None:
        _GENERATOR = rdFingerprintGenerator.GetMorganGenerator(radius=RADII - 1, includeRedundantEnvironments=True)
    return _GENERATOR


def first_guess(atom: Chem.Atom) -> tuple[float, float]:
    """A crude (13C, 1H) shift of a C-H group from its atom type, only to start the assignment."""
    n_h = atom.GetTotalNumHs()
    neighbours = [n.GetSymbol() for n in atom.GetNeighbors()]
    n_o, n_n = neighbours.count("O"), neighbours.count("N")
    if atom.GetIsAromatic():
        return (140.0, 7.8) if any(symbol in "NOS" for symbol in neighbours) else (125.0, 7.2)
    hybridisation = atom.GetHybridization()
    if hybridisation == Chem.HybridizationType.SP2:
        if any(b.GetBondTypeAsDouble() == 2 and b.GetOtherAtom(atom).GetSymbol() == "O" for b in atom.GetBonds()):
            return 195.0, 9.7
        return (112.0, 5.0) if n_h == 2 else (128.0 + 15.0 * (n_o + n_n), 5.6 + 0.8 * (n_o + n_n))
    if hybridisation == Chem.HybridizationType.SP:
        return 72.0, 2.2
    carbon = {3: 15.0, 2: 28.0, 1: 38.0}.get(n_h, 30.0)
    proton = {3: 1.0, 2: 1.4, 1: 1.7}.get(n_h, 1.4)
    unsaturated = sum(
        1 for n in atom.GetNeighbors() if n.GetSymbol() == "C" and n.GetHybridization() != Chem.HybridizationType.SP3
    )
    carbon += 6.0 * unsaturated
    proton += 0.6 * unsaturated
    if n_o:
        carbon += 38.0 + 28.0 * (n_o - 1)
        proton += 2.2 + 1.2 * (n_o - 1)
    carbon += 22.0 * n_n
    proton += 1.3 * n_n
    for symbol, d_c, d_h in _HALOGEN_AND_SULFUR:
        count = neighbours.count(symbol)
        carbon += d_c * count
        proton += d_h * count
    return carbon, proton


def describe(smiles: str) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray] | None:
    """The C-H atoms of a structure: (atom index, number of hydrogens, first-guess shift, environment hashes).

    The atom index is RDKit's index in the molecule parsed from ``smiles``. The hashes have one column per
    radius and say which radius they are of; a radius RDKit reports no environment for repeats the one below.
    None for a structure that cannot be parsed or has no C-H group.
    """
    mol = Chem.MolFromSmiles(smiles) if smiles else None
    if mol is None:
        return None
    atoms = [a for a in mol.GetAtoms() if a.GetSymbol() == "C" and a.GetTotalNumHs() > 0]
    if not atoms:
        return None
    output = rdFingerprintGenerator.AdditionalOutput()
    output.AllocateBitInfoMap()
    _generator().GetSparseCountFingerprint(mol, additionalOutput=output)
    bits: dict[int, list[int]] = {}
    for bit, places in output.GetBitInfoMap().items():
        for atom_index, radius in places:
            bits.setdefault(atom_index, [0] * RADII)[radius] = bit
    hashes = np.zeros((len(atoms), RADII), dtype=np.int64)
    for i, atom in enumerate(atoms):
        last = 0
        for radius, bit in enumerate(bits[atom.GetIdx()]):
            last = bit if bit else last
            hashes[i, radius] = last * RADII + radius
    return (
        np.array([a.GetIdx() for a in atoms], dtype=np.int32),
        np.array([a.GetTotalNumHs() for a in atoms], dtype=np.int8),
        np.array([first_guess(a) for a in atoms], dtype=np.float64),
        hashes,
    )


def assign(predicted: np.ndarray, n_h: np.ndarray, peaks: np.ndarray) -> np.ndarray:
    """Peak index of each atom (first column) and of its second hydrogen (second column, -1 when none).

    Every atom takes the closest peak; a CH2 also takes the peak of the same carbon shift that is next closest
    in 1H, when there is one. Then every peak without an atom takes over the atom that loses least by moving,
    from the atoms whose own peak has more than one atom.

    Args:
        predicted: expected (13C, 1H) shift of each atom, shape (n_atoms, 2).
        n_h: hydrogens on each atom.
        peaks: the molecule's simulated peak list, shape (n_peaks, 2), at least one peak.
    """
    d_c = (predicted[:, None, 0] - peaks[None, :, 0]) / C_COST_SCALE
    cost = np.sqrt(d_c * d_c + (predicted[:, None, 1] - peaks[None, :, 1]) ** 2)
    first = cost.argmin(axis=1)
    second = np.full(len(first), -1)
    same_carbon = peaks[:, 0][None, :] == peaks[first, 0][:, None]
    for i in np.flatnonzero(n_h == 2):
        others = np.flatnonzero(same_carbon[i])
        others = others[others != first[i]]
        if len(others):
            second[i] = others[np.abs(peaks[others, 1] - peaks[first[i], 1]).argmin()]
    for _ in range(len(peaks)):
        covered = np.zeros(len(peaks), dtype=bool)
        covered[first] = True
        covered[second[second >= 0]] = True
        free = np.flatnonzero(~covered)
        if len(free) == 0:
            break
        movable = np.bincount(first, minlength=len(peaks))[first] > 1
        if not movable.any():
            break
        extra = cost[:, free] - cost[np.arange(len(first)), first][:, None]
        extra[~movable] = np.inf
        atom, which = np.unravel_index(extra.argmin(), extra.shape)
        first[atom] = free[which]
        second[atom] = -1
    return np.stack([first, second], axis=1)


def _assign_block(block: tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]) -> np.ndarray:
    """``assign`` for a run of molecules; offsets are relative to the block."""
    predicted, n_h, atom_start, peaks, peak_start = block
    out = np.empty((len(predicted), 2), dtype=np.int64)
    for m in range(len(atom_start) - 1):
        a, b = atom_start[m], atom_start[m + 1]
        out[a:b] = assign(predicted[a:b], n_h[a:b], peaks[peak_start[m] : peak_start[m + 1]])
    return out


def environment_means(key: np.ndarray, target: np.ndarray, fallback: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Expected shift of every atom from the other atoms with the same environment.

    For each atom the mean shift of the other atoms that share its environment, read at the deepest radius
    that ``MIN_OTHER_ATOMS`` or more others share; ``fallback`` where no radius has enough.

    Args:
        key: environment id of each atom per radius, shape (n_atoms, RADII), ids shared across radii.
        target: the shift each atom has now, shape (n_atoms, 2).
        fallback: shape (n_atoms, 2).

    Returns:
        (expected shift, radius used per atom with -1 for the fallback)
    """
    expected = fallback.copy()
    depth = np.full(len(key), -1)
    n_keys = int(key.max()) + 1 if len(key) else 0
    for radius in range(key.shape[1]):
        column = key[:, radius]
        others = np.bincount(column, minlength=n_keys)[column] - 1
        enough = others >= MIN_OTHER_ATOMS
        for axis in (0, 1):
            total = np.bincount(column, weights=target[:, axis], minlength=n_keys)
            mean = (total[column] - target[:, axis]) / np.maximum(others, 1)
            expected[:, axis] = np.where(enough, mean, expected[:, axis])
        depth = np.where(enough, radius, depth)
    return expected, depth


def assign_atoms(simulated: SpectrumSet, *, rounds: int = DEFAULT_ROUNDS, workers: int = 1) -> pd.DataFrame:
    """Assign the C-H atoms of every simulated structure to its simulated peaks.

    Args:
        simulated: needs a ``smiles`` column; structures without peaks or without a C-H group are left out.
        rounds: how many times the table and the assignment are estimated in turns after the first guess.
        workers: processes for parsing the structures and for the assignment of each round.

    Returns:
        One row per (simulated row, peak, atom), sorted by them: ``sim_row``, ``peak`` (position in the
        structure's peak list), ``atom`` (RDKit atom index in the molecule of the stored SMILES), ``n_h`` and
        ``hash_0`` to ``hash_4`` (the atom's Morgan environments).
    """
    if rounds < 0:
        raise ValueError(f"rounds must be 0 or more, not {rounds}")
    lengths = simulated.peaks_c.lengths()
    rows = np.flatnonzero(lengths > 0)
    smiles = simulated.meta["smiles"].to_numpy()[rows].tolist()
    pool = Pool(workers, initializer=chem.silence_rdkit) if workers > 1 else None
    try:
        described = pool.map(describe, smiles, chunksize=2000) if pool else [describe(s) for s in smiles]
        kept = np.array([record is not None for record in described], dtype=bool)
        rows, records = rows[kept], [record for record in described if record is not None]
        if not records:
            raise ValueError("no simulated structure with peaks and a C-H group")
        atom_index = np.concatenate([record[0] for record in records])
        n_h = np.concatenate([record[1] for record in records])
        prior = np.concatenate([record[2] for record in records])
        hashes = np.concatenate([record[3] for record in records])
        atom_start = np.concatenate([[0], np.cumsum([len(record[0]) for record in records])])
        peaks = np.concatenate([simulated.peaks(int(row)) for row in rows]).astype(np.float64)
        peak_start = np.concatenate([[0], np.cumsum(lengths[rows])])
        _, key = np.unique(hashes, return_inverse=True)
        key = key.reshape(hashes.shape)
        LOGGER.info(
            "%s structures, %s C-H atoms, %s simulated peaks, %s environments",
            len(rows),
            len(atom_index),
            len(peaks),
            int(key.max()) + 1,
        )
        edges = np.unique(np.linspace(0, len(rows), max(1, workers * 4) + 1).astype(np.int64))
        predicted = prior
        assignment = np.zeros((len(atom_index), 2), dtype=np.int64)
        for round_ in range(rounds + 1):
            previous = assignment
            blocks = [
                (
                    predicted[atom_start[a] : atom_start[b]],
                    n_h[atom_start[a] : atom_start[b]],
                    atom_start[a : b + 1] - atom_start[a],
                    peaks[peak_start[a] : peak_start[b]],
                    peak_start[a : b + 1] - peak_start[a],
                )
                for a, b in zip(edges[:-1], edges[1:], strict=True)
            ]
            parts = pool.map(_assign_block, blocks, chunksize=1) if pool else [_assign_block(b) for b in blocks]
            assignment = np.concatenate(parts)
            # Peak indices are relative to the molecule; make them positions in ``peaks``.
            offset = np.repeat(peak_start[:-1], np.diff(atom_start))
            first, second = assignment[:, 0] + offset, assignment[:, 1] + offset
            has_second = assignment[:, 1] >= 0
            # A CH2 on two peaks sits at their mean 1H shift.
            proton = (peaks[first, 1] + peaks[np.where(has_second, second, first), 1]) / 2
            target = np.stack([peaks[first, 0], proton], axis=1)
            predicted, depth = environment_means(key, target, prior)
            error = np.abs(predicted - target)
            LOGGER.info(
                "round %s of %s: %.1f%% of the atoms changed peak; table against assigned peak, median 13C %.2f ppm "
                "(%.1f%% within 1 ppm), median 1H %.3f ppm; %.1f%% of the atoms read at radius %s",
                round_,
                rounds,
                100 * float((assignment[:, 0] != previous[:, 0]).mean()),
                float(np.median(error[:, 0])),
                100 * float((error[:, 0] < 1).mean()),
                float(np.median(error[:, 1])),
                100 * float((depth == RADII - 1).mean()),
                RADII - 1,
            )
    finally:
        if pool:
            pool.close()
            pool.join()

    sim_row = np.repeat(rows, np.diff(atom_start))
    frames = []
    for column in (0, 1):
        used = np.flatnonzero(assignment[:, column] >= 0)
        frame = {
            "sim_row": sim_row[used].astype(np.int32),
            "peak": assignment[used, column].astype(np.int32),
            "atom": atom_index[used],
            "n_h": n_h[used],
        }
        frame |= {name: hashes[used, radius] for radius, name in enumerate(HASH_COLUMNS)}
        frames.append(pd.DataFrame(frame))
    table = pd.concat(frames, ignore_index=True).sort_values(["sim_row", "peak", "atom"], ignore_index=True)
    covered = len(table.drop_duplicates(["sim_row", "peak"]))
    LOGGER.info("%.1f%% of %s simulated peaks have an atom", 100 * covered / len(peaks), len(peaks))
    return table


def save_atoms(table: pd.DataFrame, processed: Path | None = None) -> Path:
    path = (processed or paths.processed_dir()) / paths.SIMULATED_ATOMS
    table[list(ATOM_COLUMNS)].to_parquet(path, index=False, compression="zstd")
    LOGGER.info("wrote %s rows to %s", len(table), path)
    return path


def load_atoms(processed: Path | None = None) -> pd.DataFrame:
    path = (processed or paths.processed_dir()) / paths.SIMULATED_ATOMS
    if not path.exists():
        raise MissingTableError(f"{path} is missing; build it with `hsqc-model assign-atoms`")
    return pd.read_parquet(path, columns=list(ATOM_COLUMNS))
