"""Filesystem layout of the repository.

Every notebook path is derived from :data:`ROOT`, which is resolved from this
file's own location so the pipeline runs from any checkout without editing
code. Set the ``HSQC_ATLAS_ROOT`` environment variable to point at a
different checkout (useful when the data lives on a mounted drive).
"""

from __future__ import annotations

import os
from pathlib import Path

# ---------------------------------------------------------------------------
# Repository root
# ---------------------------------------------------------------------------
# paths.py -> constants/ -> hsqc_atlas/ -> <repo root>
ROOT = Path(os.environ.get("HSQC_ATLAS_ROOT", Path(__file__).resolve().parents[2]))

FIGURES = ROOT / "figures"
ASSETS = ROOT / "assets"
FONT_DIR = ASSETS / "fonts"
SCHEMATIC_DIR = ASSETS / "schematic"  # the workflow schematic: HTML layout and its icons

# ---------------------------------------------------------------------------
# Inputs -- data/ (read-only to the notebooks)
# ---------------------------------------------------------------------------
DATA = ROOT / "data"
ZENODO = DATA / "zenodo"  # the released tables (structures, spectra, hsqc_peaks, papers, organisms)
ATLAS_LOCAL = DATA / "hsqc_atlas"  # local copies of HSQC-Atlas snapshots, one folder per snapshot

# ---------------------------------------------------------------------------
# Outputs -- data/output/
# ---------------------------------------------------------------------------
OUTPUT = DATA / "output"
