"""The HSQC-Atlas data release: its tables and their columns.

One record is one structure (full InChIKey). A structure has one or more peak lists (``spectra``), each read from
one paper by one route; a peak list has its HSQC cross-peaks (``hsqc_peaks``). Papers and plant sources are their
own tables. Only records in scope are released (``constants.scope``: a plant with a GBIF taxon ID, a journal article
with an open licence, not a discarded structure); every HSQC-level pair in scope is kept, also those of compounds
without a structure (their ``inchikey`` is empty).

Built by ``scripts/zenodo/build_release.py`` from HSQC-Atlas v1 and the scope tables of ``1_overview/1``.
"""

from __future__ import annotations

RELEASE_NAME = "HSQC-Atlas_v1"
RELEASE_DATE = "2026-11-27"
DATASET_LICENCE = "CC BY-SA 4.0"  # share-alike: the compilation holds CC BY-SA articles
DATASET_LICENCE_URL = "https://creativecommons.org/licenses/by-sa/4.0/"
CONTACT = "the corresponding author of the article"
ZENODO_DOI = "10.5281/zenodo.24566285"  # concept DOI: resolves to the latest version
CITATION_DATASET = f"Dataset: HSQC-Atlas v1, Zenodo, 2026. DOI: {ZENODO_DOI} (https://doi.org/{ZENODO_DOI})."
ARTICLE_DOI = "10.26434/chemrxiv.15012960/v1"
CITATION_ARTICLE = (
    "Article: Debnath S, Domingo-Fernández D, Bhandare S, Macherla V, Gottumukkala S, Allen A, Misra BB. "
    "HSQC-Atlas: A literature-mined database of experimental HSQC data for plant natural products. "
    f"ChemRxiv, 2026. DOI: {ARTICLE_DOI} (https://doi.org/{ARTICLE_DOI})."
)
RELEASE_DIR = "zenodo"  # under data/

# coverage of a peak list = distinct 13C shifts (rounded to 0.01 ppm) / carbons bearing a hydrogen in its structure;
# its tier is the first row whose lower bound (inclusive) the coverage reaches, from the top
COVERAGE_DECIMALS = 2
COVERAGE_TIERS = (("over", 1.2, False), ("complete", 0.8, True), ("partial", 0.5, True), ("low", 0.0, True))
# (name, lower bound, inclusive): over > 1.2; complete 0.8-1.2; partial 0.5-0.8; low < 0.5
SPECTRUM_ID_PREFIX = "S"
SPECTRUM_ID_DIGITS = 6

# file name -> columns, in this order
STRUCTURES = "structures.csv"  # one row per full InChIKey
SPECTRA = "spectra.csv"  # one row per peak list
HSQC_PEAKS = "hsqc_peaks.csv"  # one row per HSQC cross-peak
PAPERS = "papers.csv"  # one row per paper
ORGANISMS = "organisms.csv"  # one row per plant source

COLUMNS = {
    STRUCTURES: [
        "inchikey",
        "inchi",
        "smiles_final",
        "pubchem_cid",
        "npclassifier_pathway",
        "npclassifier_superclass",
        "npclassifier_class",
        "stereo_only_novel",
    ],
    SPECTRA: [
        "spectrum_id",
        "compound_id",
        "inchikey",
        "route",
        "paper_id",
        "organism_id",
        "compound_name_as_printed",
        "molecular_formula",
        "structure_confidence",
        "hsqc_type",
        "coverage_tier",
    ],
    HSQC_PEAKS: [
        "spectrum_id",
        "peak_index",
        "position_label",
        "dC_ppm",
        "dH_ppm",
        "dH_multiplicity",
        "J_Hz",
        "carbon_type",
        "pair_source",
        "evidence_tier",
        "hsqc_evidence",
        "extraction_confidence",
        "solvent",
        "solvent_source",
        "field_1H_MHz",
        "field_13C_MHz",
        "reference_standard",
        "instrument_vendor",
    ],
    PAPERS: ["paper_id", "doi", "title", "journal", "publisher", "year", "license_category"],
    ORGANISMS: [
        "organism_id",
        "paper_id",
        "organism_as_printed",
        "family",
        "genus",
        "species",
        "authority",
        "plant_part",
        "voucher",
        "gbif_taxon_id",
        "gbif_class",
        "gbif_order",
        "gbif_family",
        "gbif_genus",
        "gbif_species",
    ],
}

# route letter -> name written in spectra.route
ROUTE_NAME = {"B": "Table", "C": "Text", "A": "Image"}

# Image route: where a peak's solvent was read (the figure, else its caption, else the paper's one solvent)
SOLVENT_FROM_FIGURE = "figure"
SOLVENT_FROM_CAPTION = "caption"
SOLVENT_FROM_PAPER = "paper"
SOLVENT_FROM_PAIR = "pair"  # Table and Text routes: the solvent stored with the pair
MULTI_VALUE_SEP = " | "  # several distinct values in one cell
RAW_SEPARATORS = r"\s*[;/|]\s*"  # separators of the database cells, rewritten to MULTI_VALUE_SEP
MULTI_VALUE_COLUMNS = ("solvent", "field_1H_MHz", "field_13C_MHz", "reference_standard", "instrument_vendor")
CROSSREF_CACHE = "crossref_works.tsv"  # under data/zenodo/: journal and years of each DOI from Crossref
# Crossref titles that abbreviate a journal also present under its full title (lower case -> the full title);
# with these, one journal is one name in ``papers.journal`` and in the journal count
JOURNAL_ALIASES = {"rsc adv.": "RSC Advances"}
# Spectrometer frequencies (MHz): the two frequency cells of a row are put in the right column
FREQ_1H_MIN = 250.0  # a value at or above this is a 1H frequency; below it a 13C frequency
FREQ_AMBIGUOUS = (195.0, 205.0)  # a printed 200 is a 200 MHz 1H instrument or the 13C of 800 MHz: left as it is
J_IS_SHIFT_TOL = 0.011  # a J_Hz cell this close to the row's own 1H shift holds the shift, not a coupling: emptied
# GBIF backbone cells that are wrong in the backbone itself (organism_id -> column -> value)
GBIF_CELL_FIXES = {
    "10.1021_acsomega.6c06069|org1": {"gbif_genus": "Moquiniastrum"},  # the backbone writes "Moquiniastrum gen"
    "10.3390_ph16010062|org1": {"gbif_species": "Ulva pertusa"},  # the backbone gives the genus as the species
}

# ---------------------------------------------------------------------------
# The tables and their columns, one line each (the description of the release)
# ---------------------------------------------------------------------------
TABLE_TEXT = {
    STRUCTURES: "One row per structure (full InChIKey, stereo included): the record of HSQC-Atlas.",
    SPECTRA: "One row per HSQC peak list: one compound of one paper (Table and Text routes) or one HSQC figure "
    "(Image route; one compound can have several figures). Joins structures on inchikey, papers on paper_id, "
    "organisms on organism_id.",
    HSQC_PEAKS: "One row per 1H-13C HSQC cross-peak. Joins spectra on spectrum_id.",
    PAPERS: "One row per source article.",
    ORGANISMS: "One row per plant source of an article (one GBIF taxon named in one article), with its GBIF backbone "
    "classification.",
}

COLUMN_TEXT = {
    STRUCTURES: {
        "inchikey": "Standard InChIKey (full, stereo included); the key of the record",
        "inchi": "Standard InChI, computed with RDKit from smiles_final (gives back inchikey for every row)",
        "smiles_final": "Structure as SMILES",
        "pubchem_cid": "PubChem CID(s) stored for the compound whose PubChem InChIKey equals inchikey; empty when none",
        "npclassifier_pathway": "NPClassifier pathway of smiles_final (GNPS2 NPClassifier)",
        "npclassifier_superclass": "NPClassifier superclass of smiles_final",
        "npclassifier_class": "NPClassifier class of smiles_final",
        "stereo_only_novel": "True when the full InChIKey is in none of the compared structure collections (COCONUT "
        "and the NMR databases of the structure-set comparison) but its InChIKey-14 (the skeleton without "
        "stereochemistry) is in at least one; False otherwise",
    },
    SPECTRA: {
        "spectrum_id": "Identifier of the peak list in this release",
        "compound_id": "Identifier of the entry: one compound of one article read by one route (Table and Text: one "
        "entry = one peak list; Image: one entry can have several figures)",
        "inchikey": "Structure of the compound (structures.inchikey); empty when the compound has no usable structure",
        "route": "How the peak list was read: Table (NMR data tables), Text (article prose), Image (HSQC figures, "
        "digitised)",
        "paper_id": "Source article (papers.paper_id)",
        "organism_id": "The plant source named for this compound (organisms.organism_id); empty = every plant source "
        "of the article",
        "compound_name_as_printed": "Compound name as printed in the article; empty where the article names the "
        "compound only by a number or a class",
        "molecular_formula": "Molecular formula of the structure (RDKit, from smiles_final); empty when there is no "
        "structure",
        "structure_confidence": "Confidence of the structure (High, Low); empty when there is no structure",
        "hsqc_type": "Image route: standard or edited (multiplicity-edited) HSQC",
        "coverage_tier": "Coverage of the peak list: distinct 13C shifts (rounded to 0.01 ppm) divided by the number "
        "of hydrogen-bearing carbons of the structure; complete 80-120 %, partial 50-80 %, over above 120 %, low "
        "below 50 %; empty when the peak list has no structure",
    },
    HSQC_PEAKS: {
        "spectrum_id": "Peak list (spectra.spectrum_id)",
        "peak_index": "Image route: number of the peak in its figure",
        "position_label": "Atom position as printed (Table and Text routes)",
        "dC_ppm": "13C chemical shift (ppm)",
        "dH_ppm": "1H chemical shift (ppm)",
        "dH_multiplicity": "1H multiplicity as printed (s, d, t, m, ...)",
        "J_Hz": "Coupling constant(s) as printed (Hz; several values separated as printed). Empty where the cell "
        "held the row's own 1H shift",
        "carbon_type": "Carbon multiplicity as printed (CH, CH2, CH3, ...)",
        "pair_source": "How the 1H and 13C shifts were paired (same table row, across tables by position, from "
        "prose lists by position, or an HSQC statement in the prose)",
        "evidence_tier": "direct_hsqc_measured (HSQC cross-peak reported) or derived_assigned_1H_13C_pairs (paired "
        "from assigned 1H and 13C shifts of a paper that states HSQC was measured)",
        "hsqc_evidence": "Where the article shows that HSQC was measured",
        "extraction_confidence": "Confidence of the extracted pair (High, Medium, Low)",
        "solvent": "NMR solvent",
        "solvent_source": "Where the solvent was read: pair (stored with the pair), figure, caption, or paper (the "
        "article's one solvent; Image route only)",
        "field_1H_MHz": "1H spectrometer frequency (MHz) as printed; a value below 250 MHz is a 13C frequency and "
        "sits in field_13C_MHz; empty where the article gives only the 13C frequency; several magnets joined with "
        "' | '",
        "field_13C_MHz": "13C spectrometer frequency (MHz) as printed; several magnets joined with ' | '",
        "reference_standard": "Chemical-shift reference (Table route; per compound, else per article)",
        "instrument_vendor": "Spectrometer vendor (Table route; per compound, else per article)",
    },
    PAPERS: {
        "paper_id": "Article identifier (the DOI with / replaced by _)",
        "doi": "DOI",
        "title": "Title",
        "journal": "Journal (Crossref record of the DOI)",
        "publisher": "Publisher",
        "year": "Year of publication",
        "license_category": "Licence of the article",
    },
    ORGANISMS: {
        "organism_id": "Plant source identifier",
        "paper_id": "Article that names it (papers.paper_id)",
        "organism_as_printed": "Name as printed in the article",
        "family": "Family as printed (Table route)",
        "genus": "Genus as printed (Table route)",
        "species": "Species as printed (Table route)",
        "authority": "Taxonomic authority as printed (Table route)",
        "plant_part": "Plant part as printed (Table route)",
        "voucher": "Voucher specimen as printed (Table route)",
        "gbif_taxon_id": "GBIF backbone taxon key of the matched name",
        "gbif_class": "GBIF class",
        "gbif_order": "GBIF order",
        "gbif_family": "GBIF family",
        "gbif_genus": "GBIF genus",
        "gbif_species": "GBIF species (empty when the match is at genus level)",
    },
}
