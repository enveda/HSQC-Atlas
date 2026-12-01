"""Experimental HSQC databases (HSQC-EXP-DB): the third set of the Figure 1 Venn.

HSQC-EXP-DB is one table of labelled experimental 1H-13C HSQC spectra from every source (HSQC-Atlas, 2DNMRGym, BMRB,
HMDB, PubChem 2D NMR, NP-MRD, FooDB, BMDB, MetaboMiner, MiMeDB). A spectrum is counted when it has a structure (SMILES,
standard InChI, InChIKey), is organic, 50-6,000 Da, has an NPClassifier class and a deposited peak list, and passes an
authenticity screen. The Venn takes the structures of the counted spectra of :data:`VENN_DATABASES` (every source but
HSQC-Atlas).
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# The table (counted spectra only, one row per spectrum)
# ---------------------------------------------------------------------------
BUILD = "2026-11-11"  # build date of the HSQC-EXP-DB table
TABLE_DIR = "HSQC-EXP-DB_2026-11-11"  # under data/public_dbs/
TABLE_NAME = "HSQC-EXP-DB_labelled_experimental_HSQC_spectra.csv"
TABLE_SEP = ","
COUNTED_COLUMN = "counted"  # "True" for every row (counted spectra only); checked as a guard
SOURCE_COLUMN = "source"
SCOPE_TRUE = "True"


# ---------------------------------------------------------------------------
# The 10 databases, HSQC-Atlas first, then by counted spectra, most first
# ---------------------------------------------------------------------------
DATABASES = (
    "HSQC-Atlas",
    "2DNMRGym",
    "BMRB",
    "HMDB",
    "PubChem-2DNMR",
    "NP-MRD",
    "FooDB",
    "BMDB",
    "MetaboMiner",
    "MiMeDB",
)
# Figure 1 F's third set: the distinct full InChIKeys of the counted spectra of these sources in the same table
# (HSQC, edited HSQC, HSQC-DEPT)
VENN_DATABASES = DATABASES[1:]
INCHIKEY_COLUMN = "inchikey_standardised"  # the table's full InChIKey of the standardised structure


ATLAS = "HSQC-Atlas"  # the source name HSQC-EXP-DB gives this database


# ---------------------------------------------------------------------------
# The 11 fields (column and kind as in the HSQC-EXP-DB metadata matrix)
# ---------------------------------------------------------------------------
# label on the figure -> (HSQC-EXP-DB column(s), kind): text = non-empty cell; flag = cell == "yes"; a tuple of
# columns = any of them
FIELDS = {
    "Peak list (peak count)": (("has_peak_list",), "flag"),
    "NMR solvent": (("solvent",), "text"),
    "Atom-level assignment": (("has_atom_assignment",), "flag"),
    "1H frequency (MHz)": (("h_freq_mhz",), "text"),  # the spectrometer frequency
    "1H multiplicity (s/d/t/m)": (("has_h_multiplicity",), "flag"),
    "J coupling": (("has_j_coupling",), "flag"),
    "13C frequency (MHz)": (("c_freq_mhz",), "text"),
    "Temperature (K)": (("temperature_k",), "text"),
    "Instrument vendor": (("instrument_vendor",), "text"),
    "Internal / shift reference standard": (("reference_standard",), "text"),
    "Carbon multiplicity (CH/CH2/CH3)": (("has_carbon_multiplicity",), "flag"),
}


FLAG_YES = "yes"

# ---------------------------------------------------------------------------
# The HSQC-Atlas row: computed for the spectra of this study (the queries of utils.top_n.build_queries: Table and
# Text every in-scope HSQC-level pair of the compound, Image the compound's figure with the most peaks), each field by
# the HSQC-EXP-DB rule for HSQC-Atlas
# ---------------------------------------------------------------------------
# carbon_type values that state a carbon multiplicity
CARBON_TYPES = frozenset(
    {
        "CH",
        "CH2",
        "CH3",
        "OCH3",
        "NCH3",
        "SCH3",
        "OCH2",
        "d",
        "t",
        "q",
        "methine",
        "oxymethine",
        "methylene",
        "oxymethylene",
        "methyl",
        "tertiary",
        "secondary",
        "primary",
    }
)
ACQUISITION_SHEET = "Acquisition.csv"  # Table route: instrument vendor and reference standard per acquisition
ACQ_PAPER_SCOPE = "paper"  # an acquisition row of scope "paper" gives the fallback for a table without its own
REFERENCE_PRINTED_CHARS = 120  # reference_as_printed is cut to this length when reference_standard is empty
SPECTRUM_FIELDS = (  # HSQC-EXP-DB columns of FIELDS, one per spectrum
    "has_peak_list",
    "solvent",
    "has_atom_assignment",
    "h_freq_mhz",
    "has_h_multiplicity",
    "has_j_coupling",
    "c_freq_mhz",
    "temperature_k",
    "instrument_vendor",
    "reference_standard",
    "has_carbon_multiplicity",
)


HEAT_TEXT_SWITCH = 55.0  # a value at or above this is printed white on the dark cells, below it black


CELL_MM = (10.0, 7.0)  # width, height of one cell


LABEL_WRAP = 100  # one line per column label: two lines overlap their neighbours at 45 degrees


LABEL_ROTATION = 45.0  # degrees; at 10 mm per column one 11 pt line clears the next


COLORBAR_TICKS = (0, 25, 50, 75, 100)


COLORBAR_LABEL = "Field completeness (%)"


# No numbers in the cells; 0 % light grey so an empty field reads as empty; light grey -> viridis teal -> violet,
# thin white lines between the cells
HEAT_CMAP = ("#e0e0e0", "#21918c", "#440154")


HEAT_CELL_LINES = "#ffffff"
