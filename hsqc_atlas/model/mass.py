"""From a measured m/z to the neutral masses a structure may have.

Mass spectrometry gives the m/z of an ion, not a formula. The neutral mass depends on the ion type
(the adduct), which is often not known for sure, so a query carries one m/z and a list of possible
adducts. Each adduct gives one neutral-mass window; a structure is a candidate when its monoisotopic
mass falls in any of them. A dimer ion such as [2M+H]+ points at half the mass.

A wrong formula removes the true structure from the candidates, which is why the input is an m/z with several
adducts and not a single formula.

Masses are monoisotopic and computed from the formula of ``chem.formula_of_mol``, which leaves the
charge out. A structure drawn with a net charge is therefore off by one electron mass per charge
(about 2 ppm at 300 Da).
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

from rdkit import Chem

from hsqc_atlas.model import chem

ELECTRON_MASS = 0.000548579909
DEFAULT_PPM = 5.0
IonMode = Literal["positive", "negative"]
ION_MODES: tuple[IonMode, ...] = ("positive", "negative")


@dataclass(frozen=True)
class Adduct:
    """A singly charged ion: how many molecules it holds, the atoms it gains (negative counts: loses), its charge."""

    added: Mapping[str, int]
    charge: int
    molecules: int = 1

    @property
    def shift(self) -> float:
        """Mass of the ion minus the mass of the neutral molecules in it."""
        table = Chem.GetPeriodicTable()
        atoms = sum(table.GetMostCommonIsotopeMass(element) * count for element, count in self.added.items())
        return atoms - self.charge * ELECTRON_MASS


def _adduct(charge: int, molecules: int = 1, **added: int) -> Adduct:
    return Adduct(added=MappingProxyType(added), charge=charge, molecules=molecules)


#: Every ion type a query may name. Add new ones here.
ADDUCTS: Mapping[str, Adduct] = MappingProxyType(
    {
        "[M+H]+": _adduct(+1, H=1),
        "[M+Na]+": _adduct(+1, Na=1),
        "[M+NH4]+": _adduct(+1, N=1, H=4),
        "[M-H2O+H]+": _adduct(+1, H=-1, O=-1),
        "[2M+H]+": _adduct(+1, 2, H=1),
        "[2M+Na]+": _adduct(+1, 2, Na=1),
        "[2M+NH4]+": _adduct(+1, 2, N=1, H=4),
        "[M+K]+": _adduct(+1, K=1),
        "[M-H]-": _adduct(-1, H=-1),
        "[M+HCOOH-H]-": _adduct(-1, C=1, H=1, O=2),
        "[2M-H]-": _adduct(-1, 2, H=-1),
        "[M+Cl]-": _adduct(-1, Cl=1),
        "[M+CH3COOH-H]-": _adduct(-1, C=2, H=3, O=2),
        "[M-H2O-H]-": _adduct(-1, H=-3, O=-1),
    }
)

#: The ions allowed when a query names only its ion mode: the most common ones of each mode. The first of each
#: mode is the ion evaluation takes as the true one. The other entries of ``ADDUCTS`` have to be named.
DEFAULT_ADDUCTS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "positive": ("[M+H]+", "[M+Na]+", "[M+NH4]+", "[M-H2O+H]+", "[2M+H]+", "[2M+Na]+", "[2M+NH4]+"),
        "negative": ("[M-H]-", "[M+HCOOH-H]-", "[2M-H]-"),
    }
)


def _check_ion_mode(ion_mode: str) -> int:
    if ion_mode not in ION_MODES:
        raise ValueError(f"ion_mode must be one of {ION_MODES}, not {ion_mode!r}")
    return 1 if ion_mode == "positive" else -1


def adducts_of(ion_mode: str) -> tuple[str, ...]:
    """The default adducts of one ion mode, the plain protonated or deprotonated ion first."""
    _check_ion_mode(ion_mode)
    return DEFAULT_ADDUCTS[ion_mode]


def known_adducts(ion_mode: str) -> tuple[str, ...]:
    """Every adduct of one ion mode that a query may name, the default ones included."""
    sign = _check_ion_mode(ion_mode)
    return tuple(name for name, adduct in ADDUCTS.items() if adduct.charge == sign)


def resolve_adducts(ion_mode: str | None = None, adducts: Iterable[str] | None = None) -> tuple[str, ...]:
    """The adducts a query allows: the named ones, or the default ones of the ion mode when none is named.

    Raises:
        ValueError: when neither is given, an adduct is unknown, or an adduct has the other polarity.
    """
    named = tuple(dict.fromkeys(adducts or ()))
    unknown = [name for name in named if name not in ADDUCTS]
    if unknown:
        raise ValueError(f"unknown adducts {unknown}; known: {list(ADDUCTS)}")
    if ion_mode is None:
        if not named:
            raise ValueError("an m/z needs an ion mode (positive or negative) or a list of adducts")
        return named
    allowed = known_adducts(ion_mode)
    wrong = [name for name in named if name not in allowed]
    if wrong:
        raise ValueError(f"{wrong} are not {ion_mode}-mode adducts; those are {list(allowed)}")
    return named or adducts_of(ion_mode)


def monoisotopic_mass(formula: str) -> float:
    """Monoisotopic mass of a neutral formula written by ``chem.formula_of_mol`` or ``chem.parse_formula``."""
    table = Chem.GetPeriodicTable()
    return sum(
        table.GetMostCommonIsotopeMass(element) * count for element, count in chem.formula_counts(formula).items()
    )


def mz_of(neutral_mass: float, adduct: str) -> float:
    """The m/z at which a molecule of this monoisotopic mass shows up as the given adduct."""
    return ADDUCTS[adduct].molecules * neutral_mass + ADDUCTS[adduct].shift


@dataclass(frozen=True)
class MassWindows:
    """Neutral-mass intervals a structure may fall in; ``formula in windows`` tests a formula's mass."""

    intervals: tuple[tuple[float, float], ...]

    @classmethod
    def from_mz(cls, mz: float, adducts: Iterable[str], ppm: float = DEFAULT_PPM) -> "MassWindows":
        """One window per adduct, ``ppm`` of the measured m/z on either side (half of that for a dimer's molecule)."""
        if not mz > 0:
            raise ValueError(f"an m/z must be positive, not {mz!r}")
        if not ppm > 0:
            raise ValueError(f"the mass tolerance must be positive, not {ppm!r} ppm")
        tolerance = mz * ppm * 1e-6
        ions = [ADDUCTS[name] for name in resolve_adducts(adducts=adducts)]
        return cls(
            tuple(
                ((mz - ion.shift - tolerance) / ion.molecules, (mz - ion.shift + tolerance) / ion.molecules)
                for ion in ions
            )
        )

    def __bool__(self) -> bool:
        return bool(self.intervals)

    def contains_mass(self, mass: float) -> bool:
        return any(low <= mass <= high for low, high in self.intervals)

    def __contains__(self, formula: object) -> bool:
        return isinstance(formula, str) and self.contains_mass(monoisotopic_mass(formula))
