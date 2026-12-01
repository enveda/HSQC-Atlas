"""Retrieval benchmark: every HSQC-Atlas compound's experimental HSQC peak list is queried against a library of
Mnova-predicted HSQC spectra, and the rank of its true structure is recorded.

Method: the default options of the HSQC molecular networking code (https://github.com/enveda/NMR-Networking; Stienstra,
C. M. et al. Structure Characterization with NMR Molecular Networking. Commun. Chem. 9, 28 (2026),
doi:10.1038/s42004-025-01839-x): the top-k lookup ranks the library by the modified Hungarian distance
(``similarity.DISTANCE_FUNCTION_PARAMS``: sigma_H 0.01, sigma_C 0.2, func_H 0.5, func_C 2.5, penalty 1.0, matching
'zero' = pad the smaller peak list with dummy slots at the threshold cost, no zone weighting). The candidates of a
query are the library structures whose neutral monoisotopic mass lies within ± 5 ppm of the query structure's (the
window an accurate mass measurement gives; RDKit, from the SMILES; ``CANDIDATE_FILTER``); ``3_top_n_recovery/2``
compares this with no filter, wider mass windows and the molecular formula, which gives a similar result. No reranking.
Identity InChIKey-14 (the one place HSQC-Atlas does not use the full InChIKey): a query is recovered when a record of
its InChIKey-14 ranks high enough, and every Mnova prediction of a query's InChIKey-14, whatever its stereo form, is in
the library.

Query = every HSQC-Atlas experimental peak list (``4_prediction_vs_experiment/queries_frozen_v1.parquet``);
reference = the Mnova predictions of COCONUT (plants only: a GBIF plant organism, any compound class; ``1_overview/3``)
plus the Mnova predictions of the HSQC-Atlas structures (latest run per structure). Stratified by
route, NP superclass (NPClassifier, ``1_overview/npclassifier_gnps2.tsv``; top 10) and extraction confidence (the tier
of most of a query's peaks; ties: the higher tier).
"""

from __future__ import annotations

from hsqc_atlas.constants import pred_vs_exp as P

DISTANCE_PARAMS = dict(
    sigma_H=0.01, sigma_C=0.2, func_H=0.5, func_C=2.5, penalty_factor=1.0
)  # DISTANCE_FUNCTION_PARAMS
MATCHING = "zero"  # modified_hungarian_distance default
TOP_N = (1, 3, 5, 10, 20, 50, 100)  # N at which recovery is reported
TOP_KEEP = 100  # candidate structures stored per query
COCONUT_PLANTS_FILE = "3_coconut_plants_only.tsv"  # 1_overview/3: inchikey, inchikey14
WORKERS = 60  # processes; one query per task
SHIFT_DECIMALS = 2  # a compound's duplicate pairs (same dH, dC to this precision) count once

BENCHMARK = "coconut_atlas_v1"  # the --subset name of run_lookup.py and the suffix of its outputs
# the Mnova peak tables under data/ (scripts/top_n_recovery/parse_mnova_zip.py)
PREDICTED_ATLAS_FILES = P.PREDICTED_FILES
PREDICTED_COCONUT_FILES = (
    "mnova/predicted_hsqc_coconut.parquet",
    "mnova/predicted_hsqc_coconut_batch05_rerun.parquet",
)
BENCHMARK_QUERIES = "4_prediction_vs_experiment/queries_frozen_v1.parquet"  # under data/output/
BENCHMARK_REFERENCE_FILE = "reference_coconut_atlas_v1.parquet"
TOP_N_MAIN = (1, 5, 10)
TOP_N_BY_ROUTE = (1, 3, 5)  # N shown in 1_top_n_by_route; every N stays in 1_recovery.tsv
ROUTE_LABELS_BY_ROUTE = ("Text", "Image", "Table")  # bar order of 1_top_n_by_route
CONFIDENCE_TIERS = ("High", "Medium", "Low")  # extraction_confidence of the pair sheets, in this order
NP_TOP = 10  # NP superclasses shown; the rest in the numbers table

# Candidate filters (scripts/top_n_recovery/run_lookup_filtered.py): the library is cut per query to the candidates
# whose neutral monoisotopic mass or molecular formula matches the query structure's, as a known accurate mass or
# formula from mass spectrometry would allow. Mass and formula come from the structure's SMILES (RDKit).
MASS_TOLERANCES_PPM = (5, 10, 20)  # |m_candidate - m_query| / m_query * 1e6, each level ranked separately
MASS_TOLERANCE_DA = 0.5  # the widest window; also the one run's candidate window
FILTER_LEVELS = ("none", "mass_0.5_Da", "mass_20_ppm", "mass_10_ppm", "mass_5_ppm", "formula")  # 3_top_n_recovery/2
CANDIDATE_FILTER = "mass_5_ppm"  # the level 3_top_n_recovery/1 and the prediction panel report; None = unfiltered
