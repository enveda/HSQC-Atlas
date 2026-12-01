"""Predicted versus experimental HSQC (``notebooks/4_prediction_vs_experiment``): every HSQC-Atlas compound's
experimental peak list is matched to the Mnova prediction of the same structure by the Hungarian assignment, and the
peak counts, the shift differences of the matched peaks and the unmatched ("missing") peaks are reported per route.

The assignment is that of the HSQC similarity of NMR molecular networking (https://github.com/enveda/NMR-Networking;
Stienstra et al., Commun. Chem. 2026): ``modified_hungarian_distance`` with its default parameters, as in
``constants.top_n``: shifts scaled by sigma_H = 0.01 and sigma_C = 0.2 ppm, Euclidean cost, a peak pair matched when
its scaled distance is within T = sqrt((0.5 / 0.01)^2 + (2.5 / 0.2)^2) (0.5 ppm in 1H and 2.5 ppm in 13C at the
corners), the smaller list padded with dummy slots at cost T (matching 'zero'), solved with the Hungarian algorithm
(Kuhn 1955, Munkres 1957; ``scipy.optimize.linear_sum_assignment``). The assignment is read out as matched pairs (both
peaks real, within T), unmatched experimental peaks and unmatched predicted peaks; dH and dC differences are
experimental minus predicted. No solvent correction: Mnova predicts without a solvent.

Predictions: ``PREDICTED_FILES`` (``scripts/top_n_recovery/parse_mnova_zip.py``), matched to the compound by its full
InChIKey; a structure predicted in several runs takes the latest run.
"""

from __future__ import annotations

# Mnova peak tables of the HSQC-Atlas structures, under data/ (scripts/top_n_recovery/parse_mnova_zip.py); run names
# start with the run label of VERSION_ORDER
PREDICTED_FILES = (  # Mnova-predicted HSQC peak lists, one file per prediction batch, in VERSION_ORDER
    "mnova/predicted_hsqc_v1-v4.parquet",
    "mnova/predicted_hsqc_mws.parquet",
    "mnova/predicted_hsqc_v5.parquet",
    "mnova/predicted_hsqc_vrerun.parquet",
    "mnova/predicted_hsqc_vrerun2.parquet",
)
QUERIES_FILE = "queries_frozen_v1.parquet"  # under data/output/4_prediction_vs_experiment/ (utils.top_n.build_queries)
MATCHES_FILE = "matches.parquet"  # one row per matched or unmatched peak
PER_COMPOUND_FILE = "per_compound.tsv"  # one row per compound: counts, median differences
# run order; the latest run wins when a structure was predicted more than once
VERSION_ORDER = ("v1", "v2", "v3", "v4", "mws", "v5", "vrerun", "vrerun2")
ABS_DIFF_BINS_C = (0.0, 0.5, 1.0, 2.0, 3.0, 5.0, 10.0)  # |dC difference| bins of the error-rate tables (ppm)
ABS_DIFF_BINS_H = (0.0, 0.05, 0.1, 0.2, 0.3, 0.5, 1.0)  # |dH difference| bins (ppm)
HIST_RANGE_C = (-10.0, 10.0)  # dC difference axis of the distribution plots (ppm); beyond it counted in the note
HIST_RANGE_H = (-1.0, 1.0)  # dH difference axis (ppm)
HIST_BIN_C = 0.25
HIST_BIN_H = 0.025
PEAKS_MAX = 60  # peak-count axis; compounds with more peaks counted in the note
# Figure panel A, an example compound: costunolide, a common plant sesquiterpene lactone
# (doi:10.3390/separations9080211, compound 1, CDCl3), whose Mnova prediction is typical rather than best.
EXAMPLE_QUERY = "B|10.3390_separations9080211|1"
EXAMPLE_NAME = "Costunolide"  # compound_name_as_printed of the Compounds table
