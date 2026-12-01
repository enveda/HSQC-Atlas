"""Figure style: canvas sizes, palette, typography, resolution and output formats.

Follows the manuscript figure kit ("kit" below): Nature canvas widths, 0.5 pt lines, its palette and panel labels; its
5 to 8 pt text is scaled by ``TEXT_SCALE``. Arial (Liberation Sans where Arial is not installed, bundled in
``assets/fonts/``) and all text black. Every figure is saved as PNG on a fixed canvas (no tight crop) at ``DPI`` (300);
the journal set ``JOURNAL_FIGURES`` at ``JOURNAL_DPI`` (1000).
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Canvas
# ---------------------------------------------------------------------------
MM = 1 / 25.4  # inches per millimetre
FIG_WIDTH_MM = 180  # Nature double column (kit)
FIG_WIDTH_ONE_MM = min(FIG_WIDTH_MM, 89 * 2.0)  # one-panel figures: the double column, since the text is 2x

# ---------------------------------------------------------------------------
# Typography
# ---------------------------------------------------------------------------
# Arial; Liberation Sans (bundled in assets/fonts/, SIL OFL) has Arial's letter widths and stands in where Arial is not
# installed. First one installed wins.
FONT_FAMILY = ["Arial", "Liberation Sans", "DejaVu Sans"]
TEXT_COLOR = "black"
# Text in every figure is 2x the kit's sizes, as large as fits without overlap. Every size below is the kit's size times
# TEXT_SCALE; layout lengths that hold text scale with it.
TEXT_SCALE = 2.0
FONT_SIZE = 6 * TEXT_SCALE  # body, axis labels (kit 6 pt)
TICK_SIZE = 5.5 * TEXT_SCALE
VALUE_SIZE = 5.2 * TEXT_SCALE  # numbers printed on bars (kit 5.2 pt)
NOTE_SIZE = 5 * TEXT_SCALE  # notes under a figure
PANEL_LETTER_SIZE = 8 * TEXT_SCALE
PANEL_TITLE_SIZE = 6.5 * TEXT_SCALE
LINE_WIDTH = 0.5
NOTE_LINE_MM = 2.3 * TEXT_SCALE  # height of one note line
NOTE_CHARS_PER_MM = 0.93 / TEXT_SCALE  # characters of note text per mm of width (Arial)

# ---------------------------------------------------------------------------
# Palette (kit)
# ---------------------------------------------------------------------------
PINK = "#D272A2"  # this database / all routes
TEAL = "#66AEA2"  # table source
ORANGE = "#E0995E"  # text source
PURPLE = "#9070AE"  # image source
COUNT_GREY = "#4A4A4A"  # bracketed counts beside a name or share (Figure 1)
GREY = "#9E9E9E"
GREY_LIGHT = "#C8C8C8"
PANEL_LETTER_SIZE_BIG = 11 * TEXT_SCALE  # larger panel letters (Figure 1)
SUBSET_TINT = 0.55  # a containing set drawn as its colour mixed with white (top-10 behind top-1)

ROUTE_COLORS = {"B": TEAL, "A": PURPLE, "C": ORANGE}  # Table, Image, Text
ALL_ROUTES_COLOR = PINK
# Categories with no route meaning (NP pathway, plant class, vendor): the Okabe-Ito colour-blind-safe set
# (Wong, B. Nat. Methods 8, 441 (2011)), black left out
CATEGORY_COLORS = ("#0072B2", "#E69F00", "#009E73", "#CC79A7", "#56B4E9", "#D55E00", "#F0E442")
DB_COLORS = {
    "HSQC-Atlas": PINK,
    "COCONUT (plants only)": CATEGORY_COLORS[0],
    "Experimental HSQC databases": CATEGORY_COLORS[2],
}  # one colour per set of the Figure 1 Venn
VENN_BIG_TEXT = 1.75  # Venn numbers at 18.2 pt; larger would not fit the overlap regions
VENN_ALPHA = 0.4  # translucent Venn circles whose colours mix where they overlap (1_overview/3)
VENN_CALLOUT_GAP_MM = 5  # a count that does not fit its to-scale region sits this far outside the circles
# Sankey (Figure 1 a, b): node width and the gap between nodes as a share of the axes height,
# flows in the route colour at this opacity, the right-hand nodes (confidence tiers) in the greys of the tier legend
SANKEY_NODE_W = 0.045
SANKEY_GAP = 0.05
SANKEY_LABEL_GAP_MM = 1.0  # node to its label, at least
SANKEY_ALPHA = 0.55
SANKEY_TIER_TINTS = (0.0, 0.45, 0.75)

# ---------------------------------------------------------------------------
# Layout
# ---------------------------------------------------------------------------
BAR_PITCH_MM = 4.6 * TEXT_SCALE  # one row of a bar chart
# Multi-panel figures: every panel of a figure gets the same cell, the same white space between cells, axes of one
# height at the same place in each cell and one bar thickness (utils.panels.grid)
PANEL_EDGE_MM = 1.0  # canvas edge to the grid
PANEL_GAP_X_MM = 6.0  # white space between two panel columns
PANEL_GAP_Y_MM = 5.0  # white space between two panel rows

# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
DPI = 300  # every figure except the journal set below
FIGURE_FORMATS = ("png",)  # PNG only
# The figures for journal submission, saved at JOURNAL_DPI; ``utils.plotting.save_figure`` picks the dpi by the stem
JOURNAL_DPI = 1000
JOURNAL_FIGURES = frozenset(
    {
        "5_overview_panel",
        "1_upset_structure_sources",
        "2_metadata_completeness",
        "2_top_n_by_confidence",
        "3_prediction_retrieval_panel",
        "8_workflow_schematic",
    }
)


# Circular plant tree (GBIF order > family > genus, every genus a leaf, the top-10 NP superclasses as rings):
# radii (mm) of order nodes, family nodes and genus leaves, ring width, the 12 o'clock gap (deg), the canvas height
PLANT_TREE_RADII_MM = (5, 14, 42)
PLANT_TREE_RING_MM = 2.4
PLANT_TREE_GAP_DEG = 10
PLANT_TREE_HEIGHT_MM = 225
PLANT_TREE_HEAT_CMAP = "viridis_r"  # ring cells on one log scale from yellow (1 structure) to violet (the most)
PLANT_TREE_HEAT_BAR_MM = (
    40,
    3,
)  # the colour scale bar of the rings (width, height), in the free top-left corner of the tree axes


PINK_MID = "#DE96BA"


GREY_DARK = "#6E6E6E"  # public references and predictions


GREY_PALE = "#E8E8E8"


# Experimental HSQC peaks of the example spectrum (4_prediction_vs_experiment/2 A), a green kept apart from the Table
# teal
NMR_GREEN = "#31A354"


# UpSet (every intersection shown: columns wrap into stacked strips at a fixed pitch)
UPSET_PITCH_MM = 2.6  # one intersection column


UPSET_PITCH_MAX_MM = 6.5  # widest column when a short row is spread over the canvas


UPSET_TOP_N = 20  # intersections drawn in the external-NMR UpSet plots; all kept in the table


UPSET_ROW_MM = 2.6  # one set row of the dot matrix


UPSET_BAR_MM = 22  # height of the intersection bars of one strip


UPSET_SETBAR_MM = 22  # width of the set-size bars (first strip only)


UPSET_STRIP_GAP_MM = 6  # between strips


UPSET_DOT_PT2 = 6  # matrix dot area (points^2)


# Stacked UpSet (2_external_nmr_dbs/2 c): colour per category of ``external_nmr_dbs.UPSET_STACK_CATEGORIES``;
# measured data in blues (HSQC darker), predictions in the kit's grey. Bottom segment first.
UPSET_STACK_COLORS = {"HSQC": "#0072B2", "other NMR, experimental": "#56B4E9", "predicted only": GREY_DARK}
# The colour key of the stacked UpSet: the highlight-only entry, then one short name per category, on one row
# (an empty lead-in draws none)
UPSET_KEY_ONLY = "{highlight} only"
UPSET_KEY_LEAD = ""
UPSET_STACK_LABELS = {
    "HSQC": "experimental HSQC",
    "other NMR, experimental": "other experimental NMR",
    "predicted only": "predicted only",
}
