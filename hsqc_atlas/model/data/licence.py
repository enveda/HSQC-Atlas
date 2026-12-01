"""Licence class of each experimental spectrum.

For HSQC-Atlas the raw ``licence`` column does not hold the licence of the source paper; that licence is
inside ``notes`` as ``paper_license=<value>;``.
"""

import re

from hsqc_atlas.model.constants import ASSUMED_OPEN_CLASS, OPEN_RECORDED_CLASSES

_NC_SOURCES = frozenset({"2DNMRGym", "HMDB", "PubChem-2DNMR", "NP-MRD", "FooDB", "BMDB", "MiMeDB"})
_PERMISSIVE_SOURCES = frozenset(
    {"BMRB", "Edmond", "DeepSAT", "nmrshiftdb2", "nmrXiv", "Inverse-IMPRESSION", "Paper-Raw-Deposits-2"}
)
_PAPER_LICENCE_RE = re.compile(r"paper_license=([^;]*)")
_CC_BY_RE = re.compile(r"cc-?by([-a-z]*)")
_SEPARATORS_RE = re.compile(r"[\s_]+")


def classify_atlas_paper_licence(notes: object) -> str:
    """Licence class of an HSQC-Atlas row from its ``notes`` field."""
    match = _PAPER_LICENCE_RE.search(notes) if isinstance(notes, str) else None
    value = match.group(1).strip().lower() if match else ""
    value = value.replace("creativecommons.org/licenses/", "cc-")
    value = _SEPARATORS_RE.sub("-", value)
    cc = _CC_BY_RE.search(value)
    if cc:
        suffix = cc.group(1)
        if "nd" in suffix:
            return "nd"
        if "nc" in suffix:
            return "nc"
        return "permissive"
    if "cc0" in value or "public-domain" in value:
        return "permissive"
    if value in {"", "not-stated"}:
        # Papers with no licence record count as open for training (never as test spectra).
        return ASSUMED_OPEN_CLASS
    return "protected"


def classify_licence(source: str, licence: object, notes: object) -> str:
    """Return one of permissive, nc, nd, assumed_open, protected, unknown."""
    if source == "HSQC-Atlas":
        return classify_atlas_paper_licence(notes)
    if source in _NC_SOURCES:
        return "nc"
    if source in _PERMISSIVE_SOURCES:
        return "permissive"
    if source == "NMReDATA":
        return "permissive" if isinstance(licence, str) and licence.strip().lower() == "cc-by-4.0" else "unknown"
    return "unknown"


def paper_open(source: str, paper_licence: object) -> bool:
    """Whether a spectrum may be used for the paper model.

    An HSQC-Atlas spectrum only under an open licence that permits commercial use; a spectrum of any other
    source always. ``paper_licence`` is the licence code of the measured table; without one an HSQC-Atlas spectrum
    is not used.
    """
    if source != "HSQC-Atlas":
        return True
    return isinstance(paper_licence, str) and paper_licence.strip().upper() == "A"


def is_open_recorded(lic_class: str) -> bool:
    """True when an open licence is on record; only these spectra may be test spectra."""
    return lic_class in OPEN_RECORDED_CLASSES


def is_open(lic_class: str) -> bool:
    """True when the spectrum may train the open model."""
    return is_open_recorded(lic_class) or lic_class == ASSUMED_OPEN_CLASS
