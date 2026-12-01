"""COCONUT (plants only), the second set of the Figure 1 Venn (``notebooks/1_overview/3``).

The public COCONUT 2.0 dumps (structures and organisms) in ``data/public_dbs/<NP_DUMP_SNAPSHOT>/``. Identity is the
full InChIKey, as in notebook 1.
"""

from __future__ import annotations

INCHIKEY_FULL_REGEX = r"^[A-Z]{14}-[A-Z]{10}-[A-Z]$"

NP_WORKERS = 56  # processes computing the COCONUT InChIKeys

# ---------------------------------------------------------------------------
# COCONUT (plants only). COCONUT's own public dump carries its organisms (data/public_dbs/<NP_DUMP_SNAPSHOT>/). A
# structure is a plant structure when at least one of its organisms, matched in the GBIF backbone as for HSQC-Atlas
# (species, else genus; kingdom Plantae with a usage key; utils.annotation.gbif_names), is a plant.
# ---------------------------------------------------------------------------
NP_DUMP_SNAPSHOT = "np_dbs_2026-11-05"
# COCONUT 2.0, November 2026 release (CSV); Chandrasekhar, V. et al. COCONUT 2.0. Nucleic Acids Res. 53, D634 (2025),
# doi:10.1093/nar/gkae1063; https://coconut.s3.uni-jena.de/prod/downloads/2026-11/coconut_csv-11-2026.zip
COCONUT_DUMP = "coconut_csv-11-2026.zip"
COCONUT_CSV = "coconut_csv-11-2026.csv"
COCONUT_COLUMNS = ["identifier", "standard_inchi_key", "np_classifier_pathway", "organisms"]
COCONUT_ORGANISM_SEP = "|"
# COCONUT 2.0, November 2026 release, SDF "2D lite" (structure + identifier only): the structures used for the COCONUT
# Venn (https://coconut.s3.uni-jena.de/prod/downloads/2026-11/coconut_sdf_2d_lite-11-2026.zip). InChIKey computed by
# RDKit from each molblock (InChI first, else the molblock); NPClassifier pathway and organisms are not in the SDF, so
# they come from the CSV above, joined on the COCONUT identifier.
COCONUT_SDF_DUMP = "coconut_sdf_2d_lite-11-2026.zip"
COCONUT_SDF = "coconut_sdf_2d_lite-11-2026.sdf"
COCONUT_SDF_KEYS = "coconut_sdf_keys.parquet"  # cache of the RDKit keys (identifier, inchikey), data/output/1_overview/


DATABASES = ("HSQC-Atlas", "COCONUT", "LOTUS", "PubChem")  # display order
