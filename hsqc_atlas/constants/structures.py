"""A structure for a compound that has HSQC data but none of its own.

1. **PubChem CID already stored.** The Text route looked each printed compound name up in PubChem and kept the CID,
   but no SMILES for these compounds. The SMILES, InChIKey and formula are fetched from PubChem by that CID. The Image
   route's stored CIDs are used only when the extraction pipeline confirmed them (``final_source`` not
   ``pubchem_only_unconfirmed``: those are mostly NMR solvents named in a caption). A fetched structure must pass the
   same rule as a structure read from the paper: a SMILES RDKit reads, a valid InChIKey, the printed formula not a
   mismatch (``utils.formula_check``) and no more positions than carbons; a compound whose printed name is an NMR
   solvent is not taken.
2. **Claude Opus 5.5 (vision)** on the paper's rendered pages (candidate pages, then every page): one structure per
   compound, ``data/structure_recovery/vision_structures.tsv`` (:data:`VISION_FILE`). Must pass the same rule as way 1.
3. **The same compound read by another route.** Same paper and the same compound label
   (``utils.formula_check.norm_label``); its HSQC pairs must agree within the cross-route tolerances
   (``utils.formula_check.CROSS_ROUTE_TOL``); the printed formula must not be a mismatch of the donor structure; two
   donor routes giving two structures is no link. Every share of agreeing pairs is counted (``LINK_SWEEP``); the
   share in ``LINK_LEVEL_APPLIED`` is applied.
"""

from __future__ import annotations

PUBCHEM_PROPERTY_URL = (
    "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/cid/{cids}/property/SMILES,InChIKey,MolecularFormula,Title/JSON"
)
PUBCHEM_BATCH = 100  # CIDs per request
PUBCHEM_PAUSE_S = 0.25  # PubChem asks for no more than 5 requests a second
PUBCHEM_TIMEOUT_S = 60
PUBCHEM_RETRIES = 3
CID_ROUTES = ("C", "A")  # routes whose Compounds sheet stores a PubChem CID
A_UNCONFIRMED = "pubchem_only_unconfirmed"  # Image Compounds.final_source not taken

SOURCE_OWN = "read from the paper"
SOURCE_CID = "PubChem by the stored CID"
SOURCE_OPUS = "Claude Opus 5.5 vision on the paper's pages"
VISION_FILE = "structure_recovery/vision_structures.tsv"  # under data/: one row per compound read
SOURCE_LINK = "the same compound read by another route"  # way 3, applied at LINK_LEVEL_APPLIED
LINK_LEVEL_APPLIED = 0.5  # "half the pairs agree", one level of LINK_SWEEP
LINK_SWEEP = (
    ("at least one pair agrees", 0.0),
    ("half the pairs agree", 0.5),
    ("80% of the pairs agree", 0.8),
    ("every pair agrees", 1.0),
)  # share of the compound's HSQC pairs with a pair of the other route within tolerance
