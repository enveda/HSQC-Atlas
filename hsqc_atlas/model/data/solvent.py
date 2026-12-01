"""Map free-text NMR solvent names to the eleven solvent classes of the model."""

import re

_WATER_RE = re.compile(r"d2o|h2o|water")
# Order matters only for reporting; a string matching two or more of these is a mixture.
_SOLVENT_RES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("chloroform", re.compile(r"cdcl3|chloroform")),
    ("methanol", re.compile(r"cd3od|meod|meoh|methanol")),
    ("dmso", re.compile(r"dmso")),
    ("pyridine", re.compile(r"c5d5n|pyridine")),
    ("acetone", re.compile(r"acetone")),
    ("benzene", re.compile(r"c6d6|benzene")),
    ("acetonitrile", re.compile(r"cd3cn|acetonitrile|mecn")),
)


def classify_solvent(raw: object) -> str:
    """Return the solvent class of a raw solvent string. Missing values are ``unknown``."""
    if not isinstance(raw, str):
        return "unknown"
    text = raw.strip().lower()
    if not text or text in {"nan", "none"}:
        return "unknown"
    if _WATER_RE.search(text):
        return "water"
    matches = [name for name, pattern in _SOLVENT_RES if pattern.search(text)]
    if len(matches) >= 2:
        return "mixed"
    if len(matches) == 1:
        return matches[0]
    return "other"
