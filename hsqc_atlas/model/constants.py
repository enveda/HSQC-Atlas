"""Constants shared by the data, model and evaluation code."""

# Peak ranges in ppm. Peaks outside are dropped at ingestion.
C_MIN_PPM, C_MAX_PPM = -10.0, 230.0
H_MIN_PPM, H_MAX_PPM = -1.0, 14.0

# Fingerprint used for the fingerprint head, the retrieval library and Tanimoto similarity.
FP_RADIUS = 2
FP_BITS = 4096

# Model input limits.
MAX_PEAKS = 80
MAX_TOKENS = 160

# Quality filters.
MIN_PEAKS = 3
MAX_HEAVY_ATOMS = 70
TRAIN_MIN_COVERAGE = 0.5
TEST_MIN_COVERAGE = 0.8
TEST_MAX_COVERAGE = 1.2
# Molecules above this size keep the source InChIKey: recomputing InChI for them is slow
# and they never train the decoder.
MAX_HEAVY_ATOMS_FOR_INCHI = 150

SOLVENT_CLASSES = (
    "unknown",
    "water",
    "mixed",
    "chloroform",
    "methanol",
    "dmso",
    "pyridine",
    "acetone",
    "benzene",
    "acetonitrile",
    "other",
)
SOLVENT_TO_ID = {name: i for i, name in enumerate(SOLVENT_CLASSES)}
UNKNOWN_SOLVENT_ID = SOLVENT_TO_ID["unknown"]

#: Share of the peak-matching score in the ranking of the candidates of one mass; the rest is the fingerprint
#: head. Chosen on `val_scaffold`, with the shift correction of the simulated references.
DEFAULT_PEAK_WEIGHT = 0.7

LITERATURE_SOURCES = ("HSQC-Atlas", "2DNMRGym")

# Experimental split labels.
SPLIT_TRAIN = "train"
SPLIT_TEST_SCAFFOLD = "test_scaffold"
SPLIT_VAL_SCAFFOLD = "val_scaffold"
SPLIT_TEST_RANDOM = "test_random"
SPLIT_UNRELEASABLE = "heldout_unreleasable"
#: Spectra of the structures of the optional exclusion list (``raw/excluded_structures.csv``).
SPLIT_EXCLUDED = "excluded"
#: Not a split of the table: the training spectra a run held out as queries for known compounds
#: (``data.known_holdout_fraction``, ``splits.known_compound_holdout``).
#: ``hsqc-model dereplicate --splits known_holdout``.
SPLIT_KNOWN_HOLDOUT = "known_holdout"
#: In a list of experimental splits: every split except the excluded spectra.
ALL_BUT_EXCLUDED = "*"
LOWGRADE_SUFFIX = "_lowgrade"

# Simulated split labels.
SIM_TRAIN = "sim_train"
SIM_VAL = "sim_val"
SIM_HELDOUT = "sim_heldout"
SIM_EXCLUDED = "sim_excluded"
SIM_OTHER = "sim_other"  # in the retrieval library, never trains the decoder

OPEN_RECORDED_CLASSES = ("permissive", "nc", "nd")
ASSUMED_OPEN_CLASS = "assumed_open"

SEED = 0
