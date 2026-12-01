"""COCONUT (plants only): the COCONUT 2.0 SDF structures whose organism is a GBIF plant (``constants.public_dbs``).

Every structure is keyed on its full InChIKey, computed by RDKit from its molblock.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from hsqc_atlas.constants import paths
from hsqc_atlas.constants import public_dbs as PDB


def np_dump_names() -> set[str]:
    """Every GBIF query name the COCONUT dump needs (``utils.annotation.gbif_names``)."""
    return {n for ns in _coconut().names for n in ns} - {""}


def _coconut() -> pd.DataFrame:
    import zipfile

    from hsqc_atlas.utils.annotation import species_name

    with zipfile.ZipFile(paths.DATA / "public_dbs" / PDB.NP_DUMP_SNAPSHOT / PDB.COCONUT_DUMP) as z:
        d = pd.read_csv(z.open(PDB.COCONUT_CSV), usecols=PDB.COCONUT_COLUMNS, dtype=str, keep_default_na=False)
    full = d.standard_inchi_key.str.strip()
    cache: dict[str, str] = {}
    names = [
        [cache.setdefault(o, species_name(o)) for o in s.split(PDB.COCONUT_ORGANISM_SEP) if o.strip()] if s else []
        for s in d.organisms
    ]
    return pd.DataFrame(
        {
            "inchikey": full.where(full.str.match(PDB.INCHIKEY_FULL_REGEX), ""),
            "np": d.np_classifier_pathway.str.strip() != "",
            "names": names,
        }
    )


def _sdf_key(molblock: str) -> str:
    from rdkit import Chem, RDLogger

    RDLogger.DisableLog("rdApp.*")
    try:
        mol = Chem.MolFromMolBlock(molblock)
        return Chem.MolToInchiKey(mol) if mol is not None else ""
    except Exception:  # noqa: BLE001 -- RDKit raises assorted errors on bad input; a bad structure has no key
        return ""


def coconut_sdf_keys(cache: Path) -> pd.DataFrame:
    """One row per COCONUT SDF record: identifier and the RDKit InChIKey of its molblock ('' when RDKit fails).
    Computed once (``PDB.NP_WORKERS`` processes) and cached in ``cache``."""
    import re
    import zipfile
    from concurrent.futures import ProcessPoolExecutor

    if cache.exists():
        return pd.read_parquet(cache)
    with zipfile.ZipFile(paths.DATA / "public_dbs" / PDB.NP_DUMP_SNAPSHOT / PDB.COCONUT_SDF_DUMP) as z:
        sd = z.read(PDB.COCONUT_SDF).decode("utf-8", errors="replace").replace("\r\n", "\n")
    ids, mols = [], []
    for block in sd.split("$$$$\n"):
        if not block.strip():
            continue
        m = re.search(r"^>\s*<identifier>.*\n(.+)", block, re.M)
        ids.append(m.group(1).strip() if m else "")
        mols.append(block.split("\n> ", 1)[0])
    del sd
    with ProcessPoolExecutor(PDB.NP_WORKERS) as pool:
        keys = list(pool.map(_sdf_key, mols, chunksize=2000))
    out = pd.DataFrame({"identifier": ids, "inchikey": keys})
    out.to_parquet(cache, index=False)
    return out


def coconut_sdf_plant_nps(gbif_names: pd.DataFrame, cache: Path) -> tuple[dict[str, set[str]], dict[str, int]]:
    """COCONUT structures (full InChIKey) with the structures of the SDF and the labels of the CSV (joined on the
    identifier; ``constants.public_dbs``): ``plant_nps`` (an NPClassifier pathway and a plant organism) and ``plant``
    (a plant organism, any structure: "COCONUT (plants only)"), and the counts in and out."""
    from hsqc_atlas.constants import annotation as AN

    g = gbif_names[gbif_names.query_family == ""]
    plant = set(g.query_name[g.how.isin(AN.GBIF_MATCHED_HOW) & (g.usage_key != "") & (g.kingdom == "Plantae")])
    sdf = coconut_sdf_keys(cache)
    full = sdf.inchikey.str.strip()
    sdf["inchikey"] = full.where(full.str.match(PDB.INCHIKEY_FULL_REGEX), "")
    import zipfile

    with zipfile.ZipFile(paths.DATA / "public_dbs" / PDB.NP_DUMP_SNAPSHOT / PDB.COCONUT_DUMP) as z:
        ids = pd.read_csv(
            z.open(PDB.COCONUT_CSV), usecols=["identifier", "standard_inchi_key"], dtype=str, keep_default_na=False
        )
    lab = _coconut().assign(identifier=ids.identifier.to_numpy(), csv_key=lambda x: x.inchikey)
    lab["plant"] = [any(n in plant for n in ns) for ns in lab.names]
    d = sdf.merge(lab[["identifier", "np", "plant", "csv_key"]], on="identifier", how="left")
    matched = d.np.notna()
    d[["np", "plant"]] = d[["np", "plant"]].fillna(False).astype(bool)
    ok = d[d.inchikey != ""]
    s = ok.groupby("inchikey").agg(np=("np", "any"), plant=("plant", "any"))
    out = {"plant_nps": set(s.index[s.np & s.plant]), "plant": set(s.index[s.plant])}
    ledger = dict(
        records=len(d),
        records_with_key=len(ok),
        records_matched_to_csv=int(matched.sum()),
        records_key_differs_from_csv=int((matched & (d.inchikey != "") & (d.inchikey != d.csv_key.fillna(""))).sum()),
        structures=len(s),
        with_pathway=int(s.np.sum()),
        with_plant=int(s.plant.sum()),
        plant_nps=len(out["plant_nps"]),
    )
    return out, ledger
