"""Per-source InChIKey sets for the external NMR overlap (``notebooks/2_external_nmr_dbs/1``).

Each reader returns one row per source record and structure: ``record_id``, ``inchikey``,
``kind`` (``experimental`` / ``predicted`` / ``unlabelled``, the source's own label) and
``hsqc`` (the source holds 1H-13C HSQC data for it, a peak list or the raw spectrum).
``collapse`` turns that into the long set table (``source, inchikey, kind, hsqc, n_records``)
and ``funnel`` gives the counts in and out.

One rule for every source. Identity is the full InChIKey. The source's own full
InChIKey is used when it gives one; otherwise RDKit computes the key from the
source's own structure (InChI first, else SMILES or molblock). No salt stripping or
standardisation. HSQC is never derived from 1D lists.

Every source is read from its local copy under ``data/external_nmr_dbs/`` (:data:`ROOT`).
"""

from __future__ import annotations

import json
import re
import zipfile
from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pandas as pd
from rdkit import Chem, RDLogger

from hsqc_atlas.constants import external_nmr_dbs as ext
from hsqc_atlas.constants import paths
from hsqc_atlas.constants.hsqc_atlas import INCHIKEY_FULL_REGEX

RDLogger.DisableLog("rdApp.*")

RECORD_COLUMNS = ["record_id", "inchikey", "kind", "hsqc"]
FULL_RE = re.compile(INCHIKEY_FULL_REGEX)
HSQC_RE = re.compile(ext.HSQC_PATTERN, re.IGNORECASE)
ROOT = paths.DATA / ext.EXTERNAL_DIR  # one folder per source
REF = ROOT / ext.NMR_REFERENCE_TABLES  # HMDB / NP-MRD parsed tables


def _tsv(path: Path, **kw) -> pd.DataFrame:
    return pd.read_csv(path, sep="\t", dtype=str, keep_default_na=False, **kw)


# ---------------------------------------------------------------------------
# Full InChIKey
# ---------------------------------------------------------------------------
def full_key(value: object) -> str:
    """A full InChIKey as given, else '' (a first block alone is not a full key)."""
    s = str(value or "").strip().removeprefix("InChIKey=")
    return s if FULL_RE.match(s) else ""


def _key_one(item: tuple[str, str]) -> str:
    form, text = item
    if not text:
        return ""
    try:
        if form == "inchi":
            return full_key(Chem.inchi.InchiToInchiKey(text))
        mol = Chem.MolFromSmiles(text) if form == "smiles" else Chem.MolFromMolBlock(text)
        return full_key(Chem.MolToInchiKey(mol)) if mol is not None else ""
    except Exception:  # noqa: BLE001 -- RDKit raises assorted errors on bad input; a bad structure has no key
        return ""


def keys_from(values: Iterable[object], form: str) -> list[str]:
    """Full InChIKeys computed by RDKit from ``inchi``, ``smiles`` or ``molblock`` strings ('' when it fails)."""
    items = [(form, v if isinstance(v, str) else "") for v in values]
    if len(items) < 5000:
        return [_key_one(i) for i in items]
    with ProcessPoolExecutor(ext.RDKIT_WORKERS) as pool:
        return list(pool.map(_key_one, items, chunksize=1000))


def _fill(df: pd.DataFrame, form: str, column: str) -> pd.DataFrame:
    """Compute ``inchikey`` from ``column`` (``form``) where the source gave no valid full key."""
    todo = df["inchikey"].eq("") & df[column].astype(str).str.len().gt(0)
    if todo.any():
        df.loc[todo, "inchikey"] = keys_from(df.loc[todo, column], form)
    return df


def _records(df: pd.DataFrame) -> pd.DataFrame:
    out = df[RECORD_COLUMNS].copy()
    out["record_id"] = out["record_id"].astype(str)
    out["hsqc"] = out["hsqc"].astype(bool)
    return out


# ---------------------------------------------------------------------------
# Readers, one per source
# ---------------------------------------------------------------------------
def hsqc_atlas(structures_tsv: Path) -> pd.DataFrame:
    """This database: ``structures.tsv`` of notebook 1_overview/1 (one row per full InChIKey)."""
    df = pd.read_csv(structures_tsv, sep="\t", dtype=str, keep_default_na=False)
    df = df.assign(record_id=df["inchikey"], inchikey=df["inchikey"].map(full_key), kind="experimental", hsqc=True)
    return _records(df)


def hmdb() -> pd.DataFrame:
    """HMDB 5.0 NMR spectra (parsed tables). 1D: ``predicted`` = 'true' is predicted, empty is
    measured. 2D: all measured; HSQC by ``spectrum_type``."""
    comp = _tsv(REF / "hmdb_compounds.tsv", usecols=["accession", "inchikey", "smiles"])
    one = _tsv(REF / "nmr_one_d_spectra.tsv", usecols=["accession", "predicted"])
    two = _tsv(REF / "nmr_two_d_spectra.tsv", usecols=["accession", "spectrum_type"])
    one = one.assign(
        kind=one["predicted"].eq(ext.HMDB_PREDICTED_TRUE).map({True: "predicted", False: "experimental"}),
        hsqc=False,
    )
    two = two.assign(kind="experimental", hsqc=two["spectrum_type"].str.contains(HSQC_RE))
    spectra = pd.concat([one, two], ignore_index=True)
    comp = comp.assign(inchikey=comp["inchikey"].map(full_key))
    comp = _fill(comp, "smiles", "smiles")
    df = spectra.merge(comp[["accession", "inchikey"]], on="accession", how="left").fillna({"inchikey": ""})
    return _records(df.rename(columns={"accession": "record_id"}))


def npmrd() -> pd.DataFrame:
    """NP-MRD (parsed tables of the 2026-10 bulk files).

    experimental = author depositions (assignment tables, HSQC tables, peak lists);
    predicted = the nmrML files (every one flagged predicted); unlabelled = compounds whose
    only spectra are in the bulk peak-list files, which carry no experimental / predicted
    flag (most of a sample of those pages were predicted spectra).
    """
    comp = _tsv(REF / "npmrd_compounds.tsv", usecols=["np_id", "inchikey", "inchi"])
    dep_hsqc = set(_tsv(REF / "npmrd_deposited_hsqc.tsv", usecols=["np_id"])["np_id"])
    dep = (
        set(_tsv(REF / "npmrd_deposited_assignments.tsv", usecols=["np_id"])["np_id"])
        | set(_tsv(REF / "npmrd_deposited_peaks.tsv", usecols=["np_id"])["np_id"])
        | dep_hsqc
    )
    nmrml = _tsv(REF / "npmrd_nmrml_spectra.tsv", usecols=["np_id", "predicted"])
    assert set(nmrml["predicted"]) == {"true"}, set(nmrml["predicted"])
    pred = set(nmrml["np_id"])
    bulk = set(_tsv(REF / "npmrd_spectrum_files.tsv", usecols=["np_id"])["np_id"])
    rows = (
        [(n, "experimental", n in dep_hsqc) for n in dep]
        + [(n, "predicted", False) for n in pred]
        + [(n, "unlabelled", False) for n in bulk - dep - pred]
    )
    df = pd.DataFrame(rows, columns=["np_id", "kind", "hsqc"])
    comp = comp.assign(inchikey=comp["inchikey"].map(full_key))
    comp = _fill(comp, "inchi", "inchi")
    df = df.merge(comp[["np_id", "inchikey"]], on="np_id", how="left").fillna({"inchikey": ""})
    return _records(df.rename(columns={"np_id": "record_id"}))


_SD_FIELD = re.compile(r"^>\s*<([^>]+)>\n(.*?)(?=\n\n|\n>|\Z)", re.S | re.M)
_SD_SPECTRUM = re.compile(r"^(?:Spectrum|rawdata) (.+) (\d+)$")
_SD_INDEX = re.compile(r"(\d+):")


def nmrshiftdb2() -> pd.DataFrame:
    """NMRShiftDB2 ``nmrshiftdb2withsignals.sd`` (2026-03-15 release).

    One row per spectrum that holds a signal list or a raw-data file. A spectrum is
    predicted when its index is listed in a computational field (``Program``,
    ``NMRProgram`` ...); HSQC = an ``H,C-HSQC`` or ``H,C-ed. HSQC`` spectrum.
    """
    sd = (ROOT / ext.NMRSHIFTDB2_FILE).read_bytes().decode("utf-8", errors="replace").replace("\r\n", "\n")
    rows, mols = [], {}
    for block in sd.split("$$$$\n"):
        if not block.strip():
            continue
        fields = dict(_SD_FIELD.findall(block))
        nid = fields.get("nmrshiftdb2 ID", "").strip()
        mols[nid] = (full_key(fields.get("INChI key")), fields.get("INChI", "").strip(), block.split("\n> ", 1)[0])
        predicted = {int(i) for f in ext.NMRSHIFTDB2_PREDICTED_FIELDS for i in _SD_INDEX.findall(fields.get(f, ""))}
        spectra: dict[int, list] = {}
        for name, value in fields.items():
            if m := _SD_SPECTRUM.match(name):
                entry = spectra.setdefault(int(m.group(2)), [m.group(1), False])
                entry[1] |= bool(value.strip())
        for idx, (experiment, has_data) in spectra.items():
            if has_data:
                kind = "predicted" if idx in predicted else "experimental"
                rows.append((nid, kind, experiment in ext.NMRSHIFTDB2_HSQC_EXPERIMENTS))
    df = pd.DataFrame(rows, columns=["record_id", "kind", "hsqc"])
    key = pd.DataFrame.from_dict(mols, orient="index", columns=["inchikey", "inchi", "molblock"])
    key = _fill(key, "inchi", "inchi")
    key = _fill(key, "molblock", "molblock")
    df["inchikey"] = df["record_id"].map(key["inchikey"]).fillna("")
    df.attrs["n_molecules"] = len(mols)
    return _records(df)



def bmrb() -> pd.DataFrame:
    """BMRB metabolomics relational tables: ``bmse`` entries are measured, ``bmst`` entries
    are computed (theoretical) shifts. HSQC = an experiment named HSQC with 13C."""
    rel = ROOT / "bmrb" / "relational_tables"
    cc = pd.read_csv(rel / "Chem_comp.csv", dtype=str, keep_default_na=False, usecols=["Entry_ID", "InChI_code"])
    ex = pd.read_csv(rel / "Experiment.csv", dtype=str, keep_default_na=False, usecols=["Entry_ID", "Name"])
    hsqc_entries = set(ex.loc[ex["Name"].str.contains(HSQC_RE) & ex["Name"].str.contains("13C"), "Entry_ID"])
    cc = cc.assign(
        inchikey=keys_from(cc["InChI_code"], "inchi"),
        kind=cc["Entry_ID"].str.startswith("bmst").map({True: "predicted", False: "experimental"}),
        hsqc=cc["Entry_ID"].isin(hsqc_entries),
    )
    return _records(cc.rename(columns={"Entry_ID": "record_id"}))


def nmrxiv() -> pd.DataFrame:
    """nmrXiv public samples (API list pages): every molecule of a sample; HSQC from the
    sample's ``experiment_types``."""
    rows = []
    for page in sorted((ROOT / "nmrxiv" / "samples").rglob("*"), key=lambda f: f.as_posix()):
        if not page.is_file():
            continue
        for s in json.loads(page.read_bytes())["data"]:
            if not s.get("is_public"):
                continue
            types = [t for t in s.get("experiment_types") or [] if isinstance(t, str)]
            hsqc = any(HSQC_RE.search(t) and "13C" in t for t in types)
            for mol in s.get("molecules") or [{}]:  # a sample without molecules stays as a record with no key
                rows.append(
                    {
                        "record_id": s.get("identifier") or f"id:{s['id']}",  # one public sample has no identifier
                        "inchikey": full_key(mol.get("standard_inchi_key")) or full_key(mol.get("inchi_key")),
                        "inchi": mol.get("standard_inchi") or mol.get("inchi") or "",
                        "smiles": mol.get("canonical_smiles") or mol.get("smiles") or mol.get("absolute_smiles") or "",
                        "kind": "experimental",
                        "hsqc": hsqc,
                    }
                )
    df = pd.DataFrame(rows)
    df = _fill(df, "inchi", "inchi")
    df = _fill(df, "smiles", "smiles")
    return _records(df)


def nmrbank() -> pd.DataFrame:
    """NMRBank (NMRExtractor), the one-row-per-unique-SMILES file; key from ``Standardized SMILES``."""
    z = zipfile.ZipFile(ROOT / "nmrbank" / ext.NMRBANK_STRUCTURES_ZIP)
    (member,) = z.namelist()
    df = pd.read_csv(z.open(member), dtype=str, keep_default_na=False, usecols=["Standardized SMILES"])
    df = df.assign(
        record_id=df.index.astype(str),
        inchikey=keys_from(df["Standardized SMILES"], "smiles"),
        kind="experimental",
        hsqc=False,
    )
    return _records(df)


def nmrextractor_check(nmrbank_keys: set[str]) -> pd.DataFrame:
    """NMRExtractor train / test files: structures, and how many are already in NMRBank."""
    out, every = [], set()
    base = ROOT / ext.NMREXTRACTOR_DATA_PREFIX
    for path in sorted(base.rglob("*.csv"), key=lambda f: f.as_posix()):
        df = pd.read_csv(path, dtype=str, keep_default_na=False, usecols=["SMILES"])
        keys = {k for k in keys_from(df["SMILES"], "smiles") if k}
        every |= keys
        out.append(
            {
                "file": path.relative_to(base).as_posix(),
                "rows": len(df),
                "unique_inchikey": len(keys),
                "in_nmrbank": len(keys & nmrbank_keys),
            }
        )
    out.append(
        {
            "file": "all files (union)",
            "rows": sum(r["rows"] for r in out),
            "unique_inchikey": len(every),
            "in_nmrbank": len(every & nmrbank_keys),
        }
    )
    return pd.DataFrame(out).assign(not_in_nmrbank=lambda d: d["unique_inchikey"] - d["in_nmrbank"])


def spektraris() -> pd.DataFrame:
    """Spektraris NMR flat files (terpenoid 1H / 13C from the literature)."""
    z = zipfile.ZipFile(ROOT / "spektraris" / "database_flatfiles.zip")
    df = pd.read_csv(
        z.open("record.tsv"),
        sep="\t",
        dtype=str,
        keep_default_na=False,
        encoding="latin-1",
        usecols=["lab_num", "inchi_key", "inchi_standard"],
    )
    df = df.assign(record_id=df["lab_num"], inchikey=df["inchi_key"].map(full_key), kind="experimental", hsqc=False)
    return _records(_fill(df, "inchi", "inchi_standard"))


def ilm_nmr_p31() -> pd.DataFrame:
    """Ilm-NMR-P31 (31P shifts from the literature); key from the OpenBabel canonical SMILES."""
    df = pd.read_csv(
        ROOT / "ilm_nmr_p31" / "Ilm-NMR-P31.csv",
        sep=" ",
        quotechar='"',
        dtype=str,
        keep_default_na=False,
        usecols=["num", "cansmi"],
    )
    df = df.assign(record_id=df["num"], inchikey=keys_from(df["cansmi"], "smiles"), kind="experimental", hsqc=False)
    return _records(df)


def nmrvit() -> pd.DataFrame:
    """NMRViT datasets: the teaching-lab set (1D, DEPT, COSY, HETCOR/HMQC, HMBC; no HSQC)
    and its HMDB measured-HSQC subset."""
    teach = pd.read_csv(ROOT / ext.NMRVIT_TEACHING_CSV, dtype=str, keep_default_na=False)
    teach = teach.assign(record_id="edu:" + teach["Compound/Filename"], smiles=teach["SMILES"], hsqc=False)
    hm = pd.read_parquet(ROOT / ext.NMRVIT_HMDB_HSQC_INDEX, columns=["database_id", "no_stereo_smiles"])
    hm = hm.assign(record_id="hmdb:" + hm["database_id"], smiles=hm["no_stereo_smiles"], hsqc=True)
    df = pd.concat([teach[["record_id", "smiles", "hsqc"]], hm[["record_id", "smiles", "hsqc"]]], ignore_index=True)
    df = df.assign(inchikey=keys_from(df["smiles"], "smiles"), kind="experimental")
    return _records(df)


def dept_coconut() -> pd.DataFrame:
    """DEPT-135 paper library: Mnova-predicted DEPT-135 for COCONUT (after the paper's clean-up)."""
    z = zipfile.ZipFile(ROOT / "dept_paper_zenodo" / "data_directory.zip")
    df = pd.read_parquet(z.open(ext.DEPT_LIBRARY_MEMBER), columns=["compound_id", "inchikey", "inchikey_14"])
    df = df.assign(record_id=df["compound_id"], inchikey=df["inchikey"].map(full_key), kind="predicted", hsqc=False)
    return _records(df)


# ---------------------------------------------------------------------------
# Long table and counts
# ---------------------------------------------------------------------------
def collapse(records: pd.DataFrame, source: str) -> pd.DataFrame:
    """One row per (source, inchikey, kind): ``hsqc`` if any record has HSQC; ``n_records`` = records."""
    ok = records[records["inchikey"].ne("")]
    out = ok.groupby(["inchikey", "kind"], as_index=False).agg(hsqc=("hsqc", "any"), n_records=("record_id", "nunique"))
    out.insert(0, "source", source)
    return out[["source", "inchikey", "kind", "hsqc", "n_records"]]


def funnel(records: pd.DataFrame, source: str) -> pd.DataFrame:
    """Counts in and out per kind: records, records with a full InChIKey, unique InChIKeys, and the HSQC subset."""
    rows = []
    for kind, g in records.groupby("kind", sort=False):
        keyed = g[g["inchikey"].ne("")]
        rows.append(
            {
                "source": source,
                "kind": kind,
                "records": g["record_id"].nunique(),
                "records_with_key": keyed["record_id"].nunique(),
                "records_no_key": g["record_id"].nunique() - keyed["record_id"].nunique(),
                "unique_inchikey": keyed["inchikey"].nunique(),
                "records_hsqc": g.loc[g["hsqc"], "record_id"].nunique(),
                "unique_inchikey_hsqc": keyed.loc[keyed["hsqc"], "inchikey"].nunique(),
            }
        )
    return pd.DataFrame(rows)
