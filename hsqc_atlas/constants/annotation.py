"""External annotation services: NPClassifier (chemical class) and the GBIF backbone (taxonomy).

Both are queried one name at a time and cached on disk (``hsqc_atlas.utils.annotation``), so a
re-run only asks for what is not yet cached.

NPClassifier: Kim, H. W. et al. NPClassifier: a deep neural network-based structural classification
tool for natural products. J. Nat. Prod. 84, 2795-2807 (2021), doi:10.1021/acs.jnatprod.1c00399.
The authors' service on GNPS2; the Image route's labels came from the same service.

GBIF: GBIF Secretariat. GBIF Backbone Taxonomy (checklist dataset), doi:10.15468/39omei, through the
species-match API (https://techdocs.gbif.org/en/openapi/v1/species#/Searching%20names/matchNames).
"""

from __future__ import annotations

NPCLASSIFIER_URL = "https://npclassifier.gnps2.org/classify"  # GET ?smiles=...
NPCLASSIFIER_WORKERS = 4  # concurrent requests: a public academic service, kept light
NPCLASSIFIER_TIMEOUT_S = 60
NPCLASSIFIER_RETRIES = 3  # per SMILES, with 2, 4, 8 s back-off; still failing -> not cached, asked again next run
NPC_SEP = "|"  # a structure can carry several labels at one level (NPClassifier is multi-label)

GBIF_MATCH_URL = (
    "https://api.gbif.org/v1/species/match"  # GET ?name=<species or genus>&strict=true[&rank=GENUS&verbose=true]
)
GBIF_TIMEOUT_S = 30
GBIF_RETRIES = 3
GBIF_RANKS = ("kingdom", "phylum", "class", "order", "family", "genus")


# Organisms are matched on the printed species name (a genus-only match confuses genus names shared across kingdoms,
# e.g. Angelica, a plant and a wasp genus): GBIF species match, strict, no kingdom hint.
# A name with no species, or a species GBIF does not hold exactly, falls back to its genus: the same-named genera GBIF
# lists (verbose alternatives) are narrowed to the printed family; with no family match, the genus is taken only when
# every same-named genus is in one kingdom. An organism whose genus name stays in two kingdoms is not matched.
GBIF_NAME_WORKERS = 8
GBIF_SPECIES_RANKS = ("SPECIES", "SUBSPECIES", "VARIETY", "FORM", "INFRASPECIFIC_NAME")
# Alternative family names allowed by the botanical code (ICN Art. 18.5) and older names, read as GBIF's
FAMILY_ALTERNATIVE_NAMES = {
    "Compositae": "Asteraceae",
    "Cruciferae": "Brassicaceae",
    "Gramineae": "Poaceae",
    "Guttiferae": "Clusiaceae",
    "Labiatae": "Lamiaceae",
    "Leguminosae": "Fabaceae",
    "Palmae": "Arecaceae",
    "Umbelliferae": "Apiaceae",
    "Papilionaceae": "Fabaceae",
}
# Printed names that are a drug or plant-part name, not a Latin binomial, read as the species they come from (GBIF
# would match the first word as a genus of another group: 'Diaphragma' is a green alga)
PRINTED_NAME_OVERRIDES = {
    "Diaphragma juglandis": "Juglans regia",  # walnut septum (Diaphragma juglandis Fructus) of Juglans regia
}
GBIF_MATCHED_HOW = ("species", "genus + family", "genus")  # how a name was matched; anything else is not matched
