"""The offline explorer (``hsqc_atlas.explorer``, CLI ``hsqc-explorer``): one HTML file that browses the database.

It reads the five tables of the HSQC-Atlas release in ``data/zenodo/HSQC-Atlas_v1/`` (described in ``constants.zenodo``)
and keeps **every** row: no scope, confidence or structure rule is applied, they are facets of the page. A record is
one peak list (a row of ``spectra.csv``); its structure, article, plant sources and peaks are joined on by key.

A column a table does not have gives a blank and is listed in the build report and on the page's About tab.
"""

from __future__ import annotations

from hsqc_atlas.constants import paths, zenodo

# ---------------------------------------------------------------------------
# Where things are
# ---------------------------------------------------------------------------
DATA_DIR = paths.ZENODO / zenodo.RELEASE_NAME
OUT_DIR = paths.OUTPUT / "explorer"
OUT_FILE = "hsqc_atlas_explorer.html"
SAMPLE_DIR = paths.ROOT / "explorer"  # the small file that is committed (the 1 MB rule)
SAMPLE_FILE = "hsqc_atlas_explorer_sample.html"
SAMPLE_MAX_BYTES = 1_000_000  # AGENTS.md: no committed file over 1 MB
RELEASE = zenodo.RELEASE_NAME.replace("_", " ")  # the release named on the page

# ---------------------------------------------------------------------------
# The tables and the columns read from each
# ---------------------------------------------------------------------------
STRUCTURES = "structures.csv"
SPECTRA = "spectra.csv"
PEAKS = "hsqc_peaks.csv"
PAPERS = "papers.csv"
ORGANISMS = "organisms.csv"

COLUMNS = {
    STRUCTURES: ["inchikey", "smiles_final", "pubchem_cid", "npclassifier_pathway", "npclassifier_superclass",
                 "npclassifier_class"],
    SPECTRA: ["spectrum_id", "inchikey", "route", "paper_id", "organism_id", "compound_name_as_printed",
              "molecular_formula", "structure_confidence", "hsqc_type"],
    PEAKS: ["spectrum_id", "peak_index", "position_label", "dC_ppm", "dH_ppm", "dH_multiplicity", "J_Hz", "carbon_type",
            "evidence_tier", "hsqc_evidence", "extraction_confidence", "solvent", "field_1H_MHz", "field_13C_MHz",
            "reference_standard", "instrument_vendor"],
    PAPERS: ["paper_id", "doi", "title", "journal", "publisher", "year"],
    ORGANISMS: ["organism_id", "paper_id", "organism_as_printed", "plant_part", "gbif_class", "gbif_order",
                "gbif_family", "gbif_genus", "gbif_species"],
}  # fmt: skip

SEP_IN = " | "  # how the release joins several values of one cell
MULTI_SEP = ";"  # how the page's multi-valued facets are joined (no value of the release contains it)
DISPLAY_SEP = " | "
NOT_STATED = "not stated"
NO_STRUCTURE = "no structure"
HAS_STRUCTURE = "structure"
UNREADABLE = "SMILES RDKit cannot read"

# ---------------------------------------------------------------------------
# Structure drawing (RDKit coordinates stored with the record; the page draws them as SVG)
# ---------------------------------------------------------------------------
BOND_UNITS = 40  # the mean bond length, in stored integer units
MAX_HEAVY_ATOMS = 200  # a structure larger than this is stored without a drawing
