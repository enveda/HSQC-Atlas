"""What the analysis keeps: plant sources with a taxon ID, in journal articles with an open licence.

Every record's flags are in ``data/output/1_overview/scope_*.tsv`` (written by ``notebooks/1_overview/1``); every
count and chart uses only the records in scope.

**Plant with a taxon ID.** A record's organism is its own (Table route: ``organism_id`` -> ``Organisms.csv``). A
record that names no organism takes every organism named for its paper: the Table route's ``Organisms.csv`` rows of
that paper and the Image route's plant-gate organism (``Papers_gate.csv`` ``organism_final``). The Text route records
no organism, so its records always take the paper's organisms. An organism counts as a plant when its printed species
(else its genus, chosen by the printed family when GBIF has same-named genera) has an exact match in the GBIF backbone
(``utils.annotation.gbif_names``) in kingdom Plantae (which in GBIF also holds mosses, liverworts and red and green
algae); the GBIF usage key is its taxon ID. A genus name used in two kingdoms with no family to choose is not matched.
A record is in scope when it has at least one organism and every organism it has is a plant.

**Journal article.** The paper's Crossref type in the paper register (``crossref_type``) is ``journal-article``;
preprints (posted-content), supporting-information DOIs (component), proceedings articles and a blank type are out. A
paper missing from the register takes the ``work_type`` of the route's own Papers sheet (Table, then Text), which uses
the same Crossref words.

**Open licence.** The paper's licence (``Licenses.csv`` of each route) is CC BY, CC BY-SA or CC0 / public domain, an
open licence that allows reuse and derivative works.

**A natural product.** A structure in ``DISCARDED_STRUCTURES`` is not a plant natural product (read from its paper:
semi-synthetic derivatives, possible extraction artefacts, a synthetic compound, an enzymatic product, a
mass-spectrometry fragment ion); its compounds and their HSQC-level pairs are out.

**A structure.** An HSQC-level pair counts only when its compound has a usable structure (a SMILES with a valid
InChIKey that passes the structure checks, ``constants.structures``); the pairs of a compound without one are out
(``OUT_NO_STRUCTURE``), so every cross-peak belongs to one of the structures counted.

**A cross-peak.** After these rules an HSQC-level row is out when it repeats another row of its peak list (same
position, δC and δH), when it is not a cross-peak (an exchangeable proton OH / NH, a statistics line of a
shift-comparison table, a solvent or reference line) or when no C-H bond can give its shifts (δC outside
``DC_MIN``–``DC_MAX``, δH outside ``DH_MIN``–``DH_MAX``, on a digitised figure the TMS reference spot), and when the
database itself flags it (``ROW_FLAG_COLUMN`` of the pair sheets: a digitised spot that is not a peak, a row the
article's table does not print, a peak list that is not one compound or not the article's own, an article with a
correction notice, …; the cell holds the rule). A flagged row is out of scope with its reason, never deleted
(``utils.scope.row_reasons``).
"""

from __future__ import annotations

PLANT_KINGDOM = "Plantae"  # GBIF backbone kingdom (land plants and red and green algae)
# printed species name -> the name matched in GBIF, where the printed name is a homonym of another plant
# ('Rhus javanica L.' is the basionym of Brucea javanica; the sumac printed as Rhus javanica is Rhus chinensis)
ORGANISM_QUERY_OVERRIDES = {"Rhus javanica": "Rhus chinensis"}
GATE_ORGANISM_SEP = ";"  # Image Papers_gate.organism_final names several species as 'A b; C d'
ABBREVIATED_GENUS = r"^([A-Z])\.\s"  # 'O. laciniata' after 'Oenothera tetraptera' in the same gate string

ARTICLE_TYPE_KEEP = ("journal-article",)
ARTICLE_TYPE_FALLBACK_SHEETS = ("B", "C")  # routes whose Papers.csv carries work_type (route A has no Papers sheet)

LICENCE_SHEET = "Licenses.csv"  # one row per paper, in every route folder
LICENCE_COLUMN = "license_category"
LICENCE_KEPT = ("CC BY", "CC BY-SA", "CC0 / public domain")

# Why a record is out, first hit wins (one reason per record)
OUT_NOT_ARTICLE = "Not a journal article"
OUT_NOT_OPEN_LICENCE = "Licence not open"
OUT_NO_ORGANISM = "No organism named"
OUT_NO_GBIF = "Organism not in GBIF"
OUT_NOT_PLANT = "Organism not a plant"
OUT_NOT_NP = "Not a natural product (discarded)"  # DISCARDED_STRUCTURES
OUT_NO_STRUCTURE = "Compound without a usable structure"
IN_SCOPE = "In scope: plant, journal article, open licence"
# Rows that cannot be a cross-peak, applied after the paper and organism rules (first hit wins)
DC_MIN = 0.0  # chemical-shift limits of a one-bond C-H correlation (ppm)
DC_MAX = 215.0
DH_MIN = -0.5
DH_MAX = 10.6
TMS_DC_MAX = 2.5  # Image route: a spot within this window of (0, 0) is the TMS reference, not a cross-peak
TMS_DH_MAX = 0.25
# position labels that are not a cross-peak (Table and Text routes)
NON_PEAK_LABEL = r"(?i)^\s*(\d*[\-‐–]?\s*(OH|NH2?|N-H|O-H)(\s*[\-/]\s*\d+)?|MAE|RMSD|RMSE|R2|r²|TMS|solvent)\s*$"
OUT_DUPLICATE_ROW = "Duplicate row (same position, δC and δH in the peak list)"
OUT_NOT_A_PEAK = "Not a cross-peak (exchangeable proton, statistics line or solvent line)"
OUT_IMPOSSIBLE_SHIFT = "Shift outside the C-H range (or the TMS spot)"
ROW_REASONS = (OUT_DUPLICATE_ROW, OUT_NOT_A_PEAK, OUT_IMPOSSIBLE_SHIFT)
ROW_FLAG_COLUMN = "row_flag"  # pair sheets: the rule a stored row fails, else empty; its text is the row's reason

SCOPE_ORDER = (
    IN_SCOPE,
    OUT_NOT_ARTICLE,
    OUT_NOT_OPEN_LICENCE,
    OUT_NOT_PLANT,
    OUT_NO_GBIF,
    OUT_NO_ORGANISM,
    OUT_NOT_NP,
    OUT_NO_STRUCTURE,
    *ROW_REASONS,
)

# Structures that are not plant natural products (full InChIKey -> why): out with their compounds and pairs
DISCARDED_STRUCTURES = {
    "COKOFELYPQTMLA-KQJKUNMPSA-N": "enzymatic product (in vitro)",
    "SZEWFBFHTKYSNC-XJFOESAGSA-N": "not a compound: mass-spec fragment ion",
    "IGUUBPWLGDPRHI-UHFFFAOYSA-N": "possible extraction artefact (paper says so)",
    "ITSDKHSOQBLUKF-SREVYHEPSA-N": "possible extraction artefact (paper says so)",
    "NCMNDAQPVACKDP-DBMMFOAUSA-N": "possible extraction artefact (paper says so)",
    "QMWDTMGDGWBJFQ-FNORWQNLSA-N": "possible extraction artefact (paper says so)",
    "APYCROZRIKHHAT-NSHDSACASA-N": "semi-synthetic derivative",
    "BHDUFIBETZZHRB-UHFFFAOYSA-N": "semi-synthetic derivative",
    "KDNVWXLCUGHZPX-VHSXEESVSA-N": "semi-synthetic derivative",
    "MEHHWCZUWRWRPO-UHFFFAOYSA-N": "semi-synthetic derivative",
    "NVXIIMFOJJLTIX-GHMZBOCLSA-N": "semi-synthetic derivative",
    "ORGMDUSBMIJDLG-UHFFFAOYSA-N": "semi-synthetic derivative",
    "QJAYPZTYZVVURL-UHFFFAOYSA-N": "semi-synthetic derivative",
    "VRNWNLPKKCFBNQ-UHFFFAOYSA-N": "semi-synthetic derivative",
    "XIFRNGBKMDISHQ-UHFFFAOYSA-N": "semi-synthetic derivative",
    "ZTSLPWXMTJDOOQ-UHFFFAOYSA-N": "semi-synthetic derivative",
    "BYLCRGDVBVDVFT-UHFFFAOYSA-N": "synthetic",
    "IYQYXXOQUORLCJ-AGJHTDJMSA-N": "extraction artefact (paper says so)",
    "LVDUNBZXPLIQAA-UHFFFAOYSA-N": "synthetic",
    "NNOXBCSYEBYPFE-UHFFFAOYSA-N": "extraction artefact (paper says so)",
    "NNOXBCSYEBYPFE-YRLRHBCXSA-N": "extraction artefact (paper says so)",
    "RDZURFGITBQBFB-UHFFFAOYSA-N": "extraction artefact (paper says so)",
    "WTERNLDOAPYGJD-SFHVURJKSA-N": "synthetic",
}
