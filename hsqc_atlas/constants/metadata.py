"""Metadata fields of HSQC-Atlas: vocabularies, guards, units and display groupings.

Used by ``notebooks/1_overview/2_metadata_distributions``. The solvent vocabulary and aliases and the value guards
are those of the HSQC-Atlas extraction pipeline; NPClassifier multi-labels count once per label. The top-N charts
(``TOP_N_*``) only group values for display and change none.
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Solvents (the extraction pipeline's vocabulary and aliases)
# ---------------------------------------------------------------------------
SOLVENT_VOCAB = {  # canonical: aliases as printed (order = display order of a mixture)
    "CDCl3": ["chloroform-d", "chloroform-d1", "CDCl₃", "deuterochloroform"],
    "CD3OD": ["methanol-d4", "MeOH-d4", "CD₃OD", "methanol-d₄", "CD3OH", "MeOD", "MeOH-d 4", "methanol-d4 (CD3OD)"],
    "DMSO-d6": ["DMSO-d₆", "(CD3)2SO", "d6-DMSO", "dimethyl sulfoxide-d6", "DMSO", "DMSO-d 6"],
    "D2O": ["deuterium oxide", "D₂O", "water-d2"],
    "C5D5N": ["pyridine-d5", "pyridine-d₅", "C5P5N", "d5-pyridine", "pyridine-d 5"],
    "acetone-d6": ["(CD3)2CO", "acetone-d₆", "d6-acetone", "aceton-d6", "CD3OCD3", "acetone-d 6"],
    "CD3CN": ["acetonitrile-d3", "CD₃CN"],
    "C6D6": ["benzene-d6", "benzene-d₆"],
    "CD2Cl2": ["dichloromethane-d2", "CD₂Cl₂"],
    "THF-d8": ["tetrahydrofuran-d8"],
    "TFA-d": ["trifluoroacetic acid-d"],
    "DMF-d7": ["DMF"],
}
SOLVENT_MIXTURES = (
    "CD3OD+D2O",
    "CDCl3+CD3OD",
    "DMSO-d6+D2O",
    "acetone-d6+D2O",
)  # mixture names of the extraction pipeline
# Printed forms in the Image and Text routes that the vocabulary does not spell out
SOLVENT_ALIASES_ADDED = {
    "CD3OD": ["CH3OH-d4", "CH3OD", "CD3OH-d4"],
    "acetone-d6": ["CD3COCD3", "Me2CO-d6", "C3D6O"],
    "C5D5N": [
        "C5D5 N",
        "pyridine",
        "Pyr",
        "py-d5",
    ],  # pyridine printed without deuteration, as the vocabulary allows for DMSO and DMF
    "CDCl3": ["CDC13"],  # a common misprint of CDCl3 (digit 1 for letter l)
}

# ---------------------------------------------------------------------------
# Value guards of the extraction pipeline; a value outside is not plotted
# ---------------------------------------------------------------------------
TEMPERATURE_RANGE_K = (173.0, 423.0)
FIELD_1H_RANGE_MHZ = (60.0, 1200.0)  # no 13C guard in the source: 13C is shown as reported

# Top-N charts: the largest N categories, x axis in % of every record with a value, the count in
# brackets; the rest are summed in the note under the figure and every count is kept in metadata_counts.tsv
TOP_N_FIELD = 5  # solvent, temperature, reference standard, 1H and 13C frequency, vendor
TOP_N_TAXON = 10  # NP superclass, plant order, family, genus (one bar split into the routes)

# Paper-level fields come from the haper register of HSQC-Atlas v1 (one row per paper), joined on the DOI
REGISTER_SNAPSHOT = (
    "library_register_frozen_v1-2026-11-10.tsv"  # inputs/library_register.tsv of HSQC-Atlas v1, in data/register/
)
