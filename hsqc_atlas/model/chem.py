"""Structure handling with RDKit: planar SMILES, connectivity key, scaffold and fingerprint.

Identity everywhere in this project is the first InChIKey block of the stereo-free, isotope-free
molecule (``ik14``). Truth and predictions must go through the same function so they are comparable.
The molecular formula follows the same rule: one function writes it for every structure.
"""

import logging
import re
from collections import Counter
from dataclasses import dataclass

import numpy as np
from rdkit import Chem, RDLogger
from rdkit.Chem import rdFingerprintGenerator
from rdkit.Chem.Scaffolds import MurckoScaffold

from hsqc_atlas.model.constants import FP_BITS, FP_RADIUS, MAX_HEAVY_ATOMS_FOR_INCHI

LOGGER = logging.getLogger(__name__)

_MORGAN_GENERATOR = None
_FORMULA_RE = re.compile(r"(?:[A-Z][a-z]?\d*)+")
_FORMULA_TOKEN_RE = re.compile(r"([A-Z][a-z]?)(\d*)")


def silence_rdkit() -> None:
    """Turn off RDKit's per-molecule warnings; call once in every process that parses SMILES."""
    RDLogger.DisableLog("rdApp.*")


def _morgan_generator():
    global _MORGAN_GENERATOR  # noqa: PLW0603 - lazy singleton, the generator is not picklable
    if _MORGAN_GENERATOR is None:
        _MORGAN_GENERATOR = rdFingerprintGenerator.GetMorganGenerator(radius=FP_RADIUS, fpSize=FP_BITS)
    return _MORGAN_GENERATOR


@dataclass(frozen=True)
class MolRecord:
    """Everything the pipeline needs to know about one structure."""

    smiles: str
    ik14: str | None
    scaffold: str | None
    n_heavy: int
    n_c_with_h: int
    fp_bits: np.ndarray  # sorted on-bit indices, uint16
    formula: str  # Hill notation, hydrogens included, charge left out


def planar_mol(smiles: str) -> Chem.Mol | None:
    """Parse a SMILES and return the stereo-free, isotope-free molecule, or None if RDKit rejects it."""
    if not isinstance(smiles, str) or not smiles:
        return None
    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        return None
    Chem.RemoveStereochemistry(mol)
    for atom in mol.GetAtoms():
        atom.SetIsotope(0)
    # Round-trip so the molecule we describe is exactly the one the canonical SMILES encodes.
    return Chem.MolFromSmiles(Chem.MolToSmiles(mol))


def planar_smiles(smiles: str) -> str | None:
    mol = planar_mol(smiles)
    return None if mol is None else Chem.MolToSmiles(mol)


def ik14_of_mol(mol: Chem.Mol) -> str | None:
    key = Chem.MolToInchiKey(mol)
    return key[:14] if key else None


def ik14_of_smiles(smiles: str) -> str | None:
    mol = planar_mol(smiles)
    return None if mol is None else ik14_of_mol(mol)


def _hill(counts: dict[str, int]) -> str:
    """Hill notation: carbon, hydrogen, then the other elements by symbol; without carbon, all by symbol."""
    present = {element: count for element, count in counts.items() if count > 0}
    first = [element for element in ("C", "H") if element in present] if "C" in present else []
    order = [*first, *sorted(element for element in present if element not in first)]
    return "".join(element if present[element] == 1 else f"{element}{present[element]}" for element in order)


def formula_of_mol(mol: Chem.Mol) -> str:
    """Molecular formula in Hill notation, hydrogens included and the charge left out.

    Stereochemistry and isotope labels do not change it, so any SMILES of a structure gives the
    formula of its ``ik14`` connectivity.
    """
    counts: Counter[str] = Counter()
    for atom in mol.GetAtoms():
        counts[atom.GetSymbol()] += 1
        counts["H"] += atom.GetTotalNumHs()
    return _hill(counts)


def formula_of_smiles(smiles: str) -> str | None:
    """Molecular formula of a SMILES, or None when RDKit rejects it."""
    if not isinstance(smiles, str) or not smiles:
        return None
    mol = Chem.MolFromSmiles(smiles)
    return None if mol is None else formula_of_mol(mol)


def formula_counts(formula: str) -> dict[str, int]:
    """Atoms per element of a formula written by ``formula_of_mol`` or ``parse_formula``."""
    counts: Counter[str] = Counter()
    for element, digits in _FORMULA_TOKEN_RE.findall(formula):
        counts[element] += int(digits) if digits else 1
    return dict(counts)


def parse_formula(text: str) -> str:
    """Rewrite a formula a person typed (``C9H8O4``, ``O4 H8 C9``) the way ``formula_of_mol`` writes it.

    Raises:
        ValueError: when the text is not a neutral molecular formula of known elements.
    """
    compact = re.sub(r"\s+", "", text) if isinstance(text, str) else ""
    if not compact or not _FORMULA_RE.fullmatch(compact):
        raise ValueError(f"{text!r} is not a molecular formula; give the neutral formula, for example C9H8O4")
    table = Chem.GetPeriodicTable()
    counts: Counter[str] = Counter()
    for element, digits in _FORMULA_TOKEN_RE.findall(compact):
        try:
            table.GetAtomicNumber(element)
        except RuntimeError as error:
            raise ValueError(f"{text!r} contains {element!r}, which is not an element") from error
        count = int(digits) if digits else 1
        if count == 0:
            raise ValueError(f"{text!r} gives {element} a count of zero")
        counts[element] += count
    return _hill(counts)


def morgan_bits(mol: Chem.Mol) -> np.ndarray:
    fingerprint = _morgan_generator().GetFingerprint(mol)
    return np.fromiter(fingerprint.GetOnBits(), dtype=np.uint16)


def scaffold_of_mol(mol: Chem.Mol, ik14: str | None) -> str | None:
    """Murcko scaffold SMILES; acyclic molecules get a scaffold of their own so they never group."""
    scaffold = MurckoScaffold.MurckoScaffoldSmiles(mol=mol)
    if scaffold:
        return scaffold
    return f"acyclic:{ik14}" if ik14 else None


def describe(smiles: str, *, fallback_ik14: str | None = None) -> MolRecord | None:
    """Describe one structure, or return None when RDKit cannot parse it.

    Args:
        smiles: Any valid SMILES; stereo and isotopes are removed.
        fallback_ik14: Connectivity key to keep for molecules too large to recompute InChI for
            (more than ``MAX_HEAVY_ATOMS_FOR_INCHI`` heavy atoms). Those also get no scaffold.
    """
    mol = planar_mol(smiles)
    if mol is None:
        return None
    n_heavy = mol.GetNumHeavyAtoms()
    n_c_with_h = sum(1 for atom in mol.GetAtoms() if atom.GetAtomicNum() == 6 and atom.GetTotalNumHs() > 0)
    if n_heavy > MAX_HEAVY_ATOMS_FOR_INCHI and fallback_ik14:
        ik14, scaffold = fallback_ik14, f"large:{fallback_ik14}"
    else:
        ik14 = ik14_of_mol(mol)
        scaffold = scaffold_of_mol(mol, ik14)
    return MolRecord(
        smiles=Chem.MolToSmiles(mol),
        ik14=ik14,
        scaffold=scaffold,
        n_heavy=n_heavy,
        n_c_with_h=n_c_with_h,
        fp_bits=morgan_bits(mol),
        formula=formula_of_mol(mol),
    )


def random_smiles(smiles: str) -> str:
    """A random non-canonical SMILES of the same molecule (used for target augmentation)."""
    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        return smiles
    return Chem.MolToSmiles(mol, canonical=False, doRandom=True)


def tanimoto_bits(a: np.ndarray, b: np.ndarray) -> float:
    """Tanimoto similarity of two sorted on-bit index arrays."""
    if len(a) == 0 and len(b) == 0:
        return 0.0
    intersection = len(np.intersect1d(a, b, assume_unique=True))
    return intersection / (len(a) + len(b) - intersection)
