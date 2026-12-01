"""Structure identity: stereo and isotopes must not change the connectivity key."""

import numpy as np

from hsqc_atlas.model import chem
from hsqc_atlas.model.constants import FP_BITS


def test_planar_smiles_removes_stereo_and_isotopes():
    assert chem.planar_smiles("C[C@H](N)C(=O)O") == chem.planar_smiles("C[C@@H](N)C(=O)O")
    assert chem.planar_smiles("[13CH3]O") == "CO"
    assert chem.planar_smiles("not a smiles") is None


def test_describe_gives_consistent_identity():
    l_alanine, d_alanine = chem.describe("C[C@H](N)C(=O)O"), chem.describe("C[C@@H](N)C(=O)O")
    assert l_alanine.ik14 == d_alanine.ik14 == chem.ik14_of_smiles("CC(N)C(=O)O")
    assert l_alanine.n_heavy == 6 and l_alanine.n_c_with_h == 2
    assert l_alanine.scaffold == f"acyclic:{l_alanine.ik14}"
    assert l_alanine.fp_bits.max() < FP_BITS and np.all(np.diff(l_alanine.fp_bits) > 0)


def test_scaffold_groups_ring_systems():
    assert chem.describe("Cc1ccccc1").scaffold == chem.describe("CCc1ccccc1").scaffold == "c1ccccc1"


def test_tanimoto_bits():
    a, b = np.array([1, 2, 3], dtype=np.uint16), np.array([2, 3, 4], dtype=np.uint16)
    assert chem.tanimoto_bits(a, a) == 1.0
    assert chem.tanimoto_bits(a, b) == 0.5


def test_random_smiles_is_the_same_molecule():
    smiles = "CC(=O)Oc1ccccc1C(=O)O"
    assert chem.ik14_of_smiles(chem.random_smiles(smiles)) == chem.ik14_of_smiles(smiles)
