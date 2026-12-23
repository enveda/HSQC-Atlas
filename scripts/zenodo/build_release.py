"""Build the HSQC-Atlas data release (the tables of ``constants.zenodo``) from the database.

Reads the database (``paths.ATLAS_LOCAL``) and the scope tables written by ``notebooks/1_overview/1``
(``scope_pairs.parquet``, ``scope_compounds.tsv``, ``scope_organisms.tsv``, ``structures.tsv``) and the NPClassifier
labels of ``1_overview/2`` (``npclassifier_gnps2.tsv``); run those notebooks first. Writes
``data/zenodo/HSQC-Atlas_v1/`` (five CSV files, README.md and LICENSE.txt; the tables and their columns are
described in ``constants.zenodo``) and prints the counts in and out. ``--readme-only`` rewrites README.md from the
tables already in the folder.

Rules (the same as the figures):
- rows: every HSQC-level pair in scope (``scope_pairs.in_scope``); its peak list is a compound of the Table or Text
  route, or one figure of the Image route;
- structure: the compound's structure as counted in ``1_overview/1`` (``scope_compounds.counted``), empty otherwise;
  SMILES = ``structures.tsv`` (one per full InChIKey); InChI computed with RDKit from that SMILES;
- NPClassifier pathway / superclass / class: the GNPS2 NPClassifier labels of that SMILES (as in Figure 1e, Figure 2);
- PubChem CID: a CID the database stored for a compound of the structure, kept only when PubChem's InChIKey for that
  CID is the structure's full InChIKey;
- reference standard and vendor (Table route): per compound, every acquisition record of its pairs, else the
  paper's; several values joined with " | " (Supp. Fig. 2 counts a field only when it has one value);
  Image solvent: the figure, else its caption, else the paper's one solvent (as Supp. Fig. 2);
- organisms: the record's own organism, else every organism of its paper (``utils.scope.links``), with GBIF; one row
  per GBIF taxon named in a paper (the Table route's printed row kept over the Image route's gate row);
- values: a J_Hz cell holding the row's own 1H shift is emptied; the two spectrometer-frequency cells are put in
  the right column by their value (``constants.zenodo.FREQ_1H_MIN``), a row whose article gives only the 13C
  frequency keeps an empty 1H cell; every multi-value cell is joined with " | ";
  two GBIF backbone cells that are wrong in the backbone itself are set by hand (``constants.zenodo.GBIF_CELL_FIXES``);
- papers: journal from the Crossref record of the DOI (``data/zenodo/crossref_works.tsv``), else the database's.

    uv run python scripts/zenodo/build_release.py [--offline]
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

import numpy as np
import pandas as pd
from rdkit import Chem, RDLogger
from rdkit.Chem.rdMolDescriptors import CalcMolFormula

from hsqc_atlas.constants import external_nmr_dbs as X
from hsqc_atlas.constants import hsqc_atlas as M
from hsqc_atlas.constants import metadata as MD
from hsqc_atlas.constants import paths
from hsqc_atlas.constants import public_dbs as PDB
from hsqc_atlas.constants import structures as STR
from hsqc_atlas.constants import zenodo as Z
from hsqc_atlas.utils.exp_db import _acquisition_fields
from hsqc_atlas.utils.metadata import paper_journals
from hsqc_atlas.utils.structures import pubchem_by_cid

RDLogger.DisableLog("rdApp.*")

SNAP = paths.ATLAS_LOCAL / M.ATLAS_SNAPSHOT
OV = paths.OUTPUT / "1_overview"
WORK = paths.DATA / Z.RELEASE_DIR
OUT = WORK / Z.RELEASE_NAME
LETTER = re.compile("[A-Za-z]")
NUMBER = re.compile(r"\d+(?:\.\d+)?")
SEP = Z.MULTI_VALUE_SEP


def read(route: str, sheet: str, **kw) -> pd.DataFrame:
    return pd.read_csv(SNAP / M.ROUTE_DIR[route] / sheet, **{**M.READ_CSV_KW, **kw})


def tsv(name: str) -> pd.DataFrame:
    return pd.read_csv(OV / name, sep="\t", **M.READ_CSV_KW)


def join(values) -> str:
    return SEP.join(sorted({str(v).strip() for v in values} - {""}))


def normalise(cell: str) -> str:
    """One ' | ' between the distinct values of a cell that the database wrote with ';', '/' or '|'."""
    return join(re.split(Z.RAW_SEPARATORS, str(cell))) if cell else ""


def formula_of(smiles: str) -> str:
    m = Chem.MolFromSmiles(smiles) if smiles else None
    return CalcMolFormula(m) if m is not None else ""


def image_solvent(img: str, cap: str, pap: str) -> tuple[str, str]:
    img, cap, pap = img.strip(), cap.strip(), pap.strip()
    if LETTER.search(img):
        return img, Z.SOLVENT_FROM_FIGURE
    if LETTER.search(cap):
        return cap, Z.SOLVENT_FROM_CAPTION
    if LETTER.search(pap) and ";" not in pap:
        return pap, Z.SOLVENT_FROM_PAPER
    return "", ""


def fix_frequencies(h: pd.Series, c: pd.Series) -> tuple[pd.Series, pd.Series]:
    """Put every number of the two frequency cells in the right column: values at or above
    :data:`constants.zenodo.FREQ_1H_MIN` are 1H frequencies, the others 13C. A row with only 13C values keeps an
    empty 1H cell. Several magnets are joined with ' | '. Left as they are: cells where a value lies in
    :data:`constants.zenodo.FREQ_AMBIGUOUS`. Two cells that hold the same 1H value (one of the two is wrong, which
    one is not decidable) are both emptied."""
    new_h, new_c = [], []
    for a, b in zip(h, c, strict=True):
        va = [float(x) for x in NUMBER.findall(str(a))]
        vb = [float(x) for x in NUMBER.findall(str(b))]
        if not va and not vb:
            new_h.append(a)
            new_c.append(b)
            continue
        if any(Z.FREQ_AMBIGUOUS[0] <= v <= Z.FREQ_AMBIGUOUS[1] for v in va + vb):
            new_h.append(a)
            new_c.append(b)
            continue
        if len(va) == 1 and len(vb) == 1 and va == vb and va[0] >= Z.FREQ_1H_MIN:
            new_h.append("")
            new_c.append("")
            continue
        hi = sorted({v for v in va + vb if v >= Z.FREQ_1H_MIN})
        lo = sorted({v for v in va + vb if v < Z.FREQ_1H_MIN})
        new_h.append(" | ".join(f"{v:g}" for v in hi))
        new_c.append(" | ".join(f"{v:g}" for v in lo))
    return pd.Series(new_h, index=h.index), pd.Series(new_c, index=c.index)


def blank_j_equal_to_shift(j: pd.Series, dh: pd.Series) -> pd.Series:
    """Empty the J_Hz cell where it holds the row's own 1H shift."""
    jn = pd.to_numeric(j, errors="coerce")
    dhn = pd.to_numeric(dh, errors="coerce")
    own = jn.notna() & dhn.notna() & np.isclose(jn, dhn, atol=Z.J_IS_SHIFT_TOL)
    return j.where(~own, "")


def carbons_with_h(smiles: str) -> int:
    """Carbon atoms of ``smiles`` that bear at least one hydrogen."""
    mol = Chem.MolFromSmiles(smiles)
    return sum(1 for a in mol.GetAtoms() if a.GetAtomicNum() == 6 and a.GetTotalNumHs() > 0) if mol else 0


def coverage_tier(sp: pd.DataFrame, p: pd.DataFrame, structures: pd.DataFrame) -> pd.Series:
    """``Z.COVERAGE_TIERS`` name of each peak list of ``sp`` (index kept): its distinct 13C shifts in ``p`` over the
    hydrogen-bearing carbons of its structure; '' without a hydrogen-bearing carbon."""
    n_c = sp.inchikey.map({k: carbons_with_h(sm) for k, sm in structures[["inchikey", "smiles"]].to_numpy()})
    shifts = pd.to_numeric(p.dC_ppm, errors="coerce").round(Z.COVERAGE_DECIMALS)
    distinct = shifts.groupby(p.spectrum_id).nunique()
    cov = sp.spectrum_id.map(distinct).fillna(0) / n_c.where(n_c > 0)
    out = pd.Series("", index=sp.index)
    for name, low, inclusive in Z.COVERAGE_TIERS:
        hit = (cov >= low) if inclusive else (cov > low)
        out[hit & (out == "")] = name
    return out


def inchi_of(smiles: str) -> tuple[str, str]:
    m = Chem.MolFromSmiles(smiles)
    if m is None:
        return "", ""
    inchi = Chem.MolToInchi(m)
    return inchi, Chem.InchiToInchiKey(inchi) if inchi else ""


def main(offline: bool) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    sp = pd.read_parquet(OV / "scope_pairs.parquet")
    ins = sp[sp.in_scope]
    print(
        f"in-scope HSQC-level rows: {len(ins):,}; "
        + ", ".join(f"{Z.ROUTE_NAME[r]} {n:,}" for r, n in ins.route.value_counts().reindex(list(M.ROUTES)).items())
    )

    cmp = tsv("scope_compounds.tsv")
    counted = cmp[cmp.counted == "True"].assign(rk=lambda d: d.route + "#" + d.compound_key).set_index("rk")

    # ---- HSQC peaks, one frame per route -------------------------------------------------------------------
    pair_cols = [
        "pair_id",
        "paper_id",
        "compound_id",
        "acquisition_id",
        "position_label",
        "dC_ppm",
        "dH_ppm",
        "dH_multiplicity",
        "J_Hz",
        "carbon_type",
        "pair_source",
        "evidence_tier",
        "hsqc_evidence",
        "extraction_confidence",
        "solvent",
        "field_1H_MHz",
        "field_13C_MHz",
    ]
    by_id, by_paper = _acquisition_fields()
    peaks = []
    for r in ("B", "C"):
        n_in = ins.record[ins.route == r].value_counts()  # a repeated pair_id: as many rows as in scope
        p = read(r, M.PAIR_SHEET[r], usecols=pair_cols)
        p = p[p.groupby("pair_id").cumcount() < p.pair_id.map(n_in).fillna(0)].copy()
        if r == "B":
            p = p[
                p.pair_id.isin(
                    set(
                        read(r, M.PAIR_SHEET[r], usecols=["pair_id", "hsqc_level"])
                        .query("hsqc_level == @M.LEVEL_TRUE")
                        .pair_id
                    )
                )
            ]
            # per compound, as Supp. Fig. 2: every acquisition record of the compound's pairs, else the paper's
            acq = p.groupby("compound_id").acquisition_id.agg(lambda s: set(s) - {""})
            pid = p.groupby("compound_id").paper_id.first()
            for f in ("instrument_vendor", "reference_standard"):
                val = {
                    c: join(set().union(*(by_id[f].get(i, set()) for i in ids)) or by_paper[f].get(pid[c], set()))
                    for c, ids in acq.items()
                }
                p[f] = p.compound_id.map(val)
        else:
            lvl = read(r, M.PAIR_SHEET[r], usecols=["pair_id", "hsqc_level", "hsqc_level_reason"])
            ok = set(lvl.pair_id[(lvl.hsqc_level == M.LEVEL_TRUE) & (lvl.hsqc_level_reason == M.C_LEVEL_REASON)])
            p = p[p.pair_id.isin(ok)]
            p["instrument_vendor"] = p["reference_standard"] = ""
        assert len(p) == (ins.route == r).sum(), f"{r}: {len(p):,} rows vs {(ins.route == r).sum():,} in scope"
        p["solvent_source"] = p.solvent.map(lambda s: Z.SOLVENT_FROM_PAIR if s.strip() else "")
        p["route"], p["compound_key"], p["peak_list"], p["peak_index"] = r, p.compound_id, r + "#" + p.compound_id, ""
        peaks.append(p)
    a = read(
        "A",
        M.PAIR_SHEET["A"],
        usecols=[
            "fig_id",
            "peak_index",
            "paper_id",
            "compound_label",
            "verdict",
            "dH_ppm",
            "dC_ppm",
            "hsqc_type",
            "evidence_tier",
            "hsqc_evidence",
            "extraction_confidence",
            "solvent_in_image",
            "solvent_in_caption",
            "solvents_paper",
            "field_1H_MHz_paper",
            "field_13C_MHz_paper",
        ],
    )
    a = a[
        a.verdict.str.startswith(M.A_VERDICT_PREFIX)
        & (a.fig_id + "|" + a.peak_index).isin(set(ins.record[ins.route == "A"]))
    ].copy()
    assert len(a) == (ins.route == "A").sum()
    sv = [
        image_solvent(i, c, p)
        for i, c, p in zip(a.solvent_in_image, a.solvent_in_caption, a.solvents_paper, strict=True)
    ]
    a["solvent"], a["solvent_source"] = [s for s, _ in sv], [w for _, w in sv]
    a["field_1H_MHz"], a["field_13C_MHz"] = a.field_1H_MHz_paper, a.field_13C_MHz_paper
    a["route"], a["peak_list"] = "A", "A#" + a.fig_id
    a["compound_key"] = (a.paper_id + "|" + a.compound_label).where(a.compound_label != "", "")
    peaks.append(a)
    P = pd.concat(peaks, ignore_index=True).fillna("")
    # J_Hz cells that hold the shift, frequency cells in the right column, one separator for every multi-value cell
    P["J_Hz"] = blank_j_equal_to_shift(P.J_Hz, P.dH_ppm)
    P["field_1H_MHz"], P["field_13C_MHz"] = fix_frequencies(P.field_1H_MHz, P.field_13C_MHz)
    for col in Z.MULTI_VALUE_COLUMNS:
        P[col] = P[col].map(normalise)

    # ---- spectra (peak lists) ----------------------------------------------------------------------------------
    org_own = ins[ins.org_source == "own"].assign(pl=lambda d: d.route + "#" + d.compound_key)
    org_own = org_own.groupby("pl").organism_id.agg(join)
    SP = (
        P.groupby("peak_list", sort=False)
        .agg(
            route=("route", "first"),
            paper_id=("paper_id", "first"),
            compound_key=("compound_key", "first"),
            n_keys=("compound_key", "nunique"),
            hsqc_type=("hsqc_type", join),
        )
        .reset_index()
    )
    assert (SP.n_keys == 1).all(), "a peak list with two compounds"
    SP["route_order"] = SP.route.map({r: i for i, r in enumerate(M.ROUTES)})
    SP = SP.sort_values(["route_order", "paper_id", "compound_key", "peak_list"]).reset_index(drop=True)
    SP["spectrum_id"] = [f"{Z.SPECTRUM_ID_PREFIX}{i:0{Z.SPECTRUM_ID_DIGITS}d}" for i in range(1, len(SP) + 1)]
    rk = SP.route + "#" + SP.compound_key
    SP["compound_id"] = SP.compound_key
    SP["inchikey"] = rk.map(counted.inchikey).fillna("")
    SP["structure_confidence"] = rk.map(counted.structure_confidence).fillna("")
    SP["organism_id"] = SP.peak_list.map(org_own).fillna("")
    names = {"B": "compound_name_as_printed", "C": "compound_name_as_printed", "A": "name_in_paper"}
    SP["compound_name_as_printed"] = ""
    for r, nm in names.items():
        c = read(r, "Compounds.csv")
        c["compound_key"] = c.paper_id + "|" + c.compound_label if r == "A" else c.compound_id
        c = c.drop_duplicates("compound_key").set_index("compound_key")
        m = SP.route == r
        SP.loc[m, "compound_name_as_printed"] = SP.compound_key[m].map(c[nm]).fillna("")
    print(f"peak lists without a printed compound name: {int(SP.compound_name_as_printed.eq('').sum()):,}")
    SP.loc[SP.route != "A", "hsqc_type"] = ""
    SP["molecular_formula"] = SP.inchikey.map(
        {k: formula_of(sm) for k, sm in tsv("structures.tsv")[["inchikey", "smiles"]].to_numpy()}
    ).fillna("")
    P["spectrum_id"] = P.peak_list.map(SP.set_index("peak_list").spectrum_id)
    SP["coverage_tier"] = coverage_tier(SP, P, tsv("structures.tsv"))
    tiers = SP.coverage_tier[SP.inchikey != ""].value_counts().to_dict()
    print(f"coverage tiers of the peak lists with a structure: {tiers}")

    # ---- structures ---------------------------------------------------------------------------------------------
    st = tsv("structures.tsv")
    assert set(st.inchikey) == set(counted.inchikey), "structures.tsv and the counted compounds differ"
    ik = [inchi_of(s) for s in st.smiles]
    st["inchi"] = [i for i, _ in ik]
    st["inchikey_rdkit"] = [k for _, k in ik]
    bad = st[st.inchikey_rdkit != st.inchikey]
    print(
        f"structures {len(st):,}; InChI from the SMILES gives back the same full InChIKey for "
        f"{len(st) - len(bad):,} ({len(bad):,} differ)"
    )
    npc = tsv("npclassifier_gnps2.tsv").drop_duplicates("smiles").set_index("smiles")
    for col in ("pathway", "superclass", "class"):
        st[f"npclassifier_{col}"] = st.smiles.map(npc[col]).fillna("")
    # PubChem CIDs the database stored for the compounds of each structure, kept when PubChem gives the same key
    cid_col = {"B": "pubchem_cid", "C": "pubchem_cid", "A": "pubchem_cid"}
    cand = []
    for r in M.ROUTES:
        c = read(r, "Compounds.csv")
        c["compound_key"] = c.paper_id + "|" + c.compound_label if r == "A" else c.compound_id
        c = c.drop_duplicates("compound_key").set_index("compound_key")[cid_col[r]]
        k = counted[(counted.route == r) & (counted.structure_source == STR.SOURCE_OWN)]
        cand.append(pd.DataFrame(dict(inchikey=k.inchikey.to_numpy(), cid=k.compound_key.map(c).fillna("").to_numpy())))
    k = counted[counted.structure_source == STR.SOURCE_CID]
    cand.append(
        pd.DataFrame(
            dict(inchikey=k.inchikey.to_numpy(), cid=k.source_detail.str.extract(r"cid=(\d+)")[0].fillna("").to_numpy())
        )
    )
    cand = pd.concat(cand, ignore_index=True)
    cand["cid"] = cand.cid.str.split(r"[;,\s]+")
    cand = cand.explode("cid").assign(cid=lambda d: d.cid.str.strip())
    cand = cand[cand.cid.str.isdigit()].drop_duplicates()
    pc = pubchem_by_cid(cand.cid, WORK / "pubchem_cids.tsv", ask=not offline).set_index("cid")
    cand["pubchem_inchikey"] = cand.cid.map(pc.inchikey).fillna("")
    cand["same"] = cand.pubchem_inchikey == cand.inchikey
    print(
        f"PubChem CIDs stored for the structures: {cand.cid.nunique():,} on {cand.inchikey.nunique():,} structures; "
        f"PubChem gives the same full InChIKey for {cand.cid[cand.same].nunique():,} CIDs on "
        f"{cand.inchikey[cand.same].nunique():,} structures (kept); not returned by PubChem "
        f"{int((cand.pubchem_inchikey == '').sum()):,}"
    )
    st["pubchem_cid"] = st.inchikey.map(cand[cand.same].groupby("inchikey").cid.agg(join)).fillna("")
    # novel in stereochemistry only: the full InChIKey is in no other structure collection, its InChIKey-14 is
    sets = pd.read_csv(paths.OUTPUT / "2_external_nmr_dbs" / X.STRUCTURE_SETS_NAME, sep="\t", **M.READ_CSV_KW)
    known = set(sets.loc[sets.source != "hsqc_atlas", "inchikey"]) | set(
        pd.read_parquet(OV / PDB.COCONUT_SDF_KEYS, columns=["inchikey"]).inchikey
    )
    known.discard("")
    known14 = {k[:14] for k in known}
    st["stereo_only_novel"] = ~st.inchikey.isin(known) & st.inchikey.str[:14].isin(known14)
    print(
        f"structures in no other collection {int((~st.inchikey.isin(known)).sum()):,}; of these, InChIKey-14 known "
        f"(stereo_only_novel) {int(st.stereo_only_novel.sum()):,}"
    )
    st = st.rename(columns={"smiles": "smiles_final"}).sort_values("inchikey")

    # ---- papers -------------------------------------------------------------------------------------------------
    ids = set(ins.paper_id)
    lic = pd.concat([read(r, "Licenses.csv") for r in M.ROUTES]).drop_duplicates("paper_id").set_index("paper_id")
    title = pd.concat(
        [
            read("B", "Papers.csv", usecols=["paper_id", "title"]),
            read("C", "Papers.csv", usecols=["paper_id", "title"]),
            read("A", "Compounds.csv", usecols=["paper_id", "title"]),
            pd.read_csv(
                paths.DATA / "register" / MD.REGISTER_SNAPSHOT, sep="\t", usecols=["doi", "title"], **M.READ_CSV_KW
            ).assign(paper_id=lambda d: d.doi.str.replace("/", "_", regex=False))[["paper_id", "title"]],
        ]
    )  # the route's own title first, then the literature register
    title = title[title.title.str.strip() != ""].drop_duplicates("paper_id").set_index("paper_id").title
    PA = pd.DataFrame({"paper_id": sorted(ids)})
    for col in ("doi", "journal", "publisher", "year", "license_category"):
        PA[col] = PA.paper_id.map(lic[col]).fillna("")
    PA["title"] = PA.paper_id.map(title).fillna("")
    journal = paper_journals(SNAP, PA.paper_id)
    n_diff = int((PA.paper_id.map(journal) != PA.journal).sum())
    PA["journal"] = PA.paper_id.map(journal).fillna("")
    print(f"journals: {PA.journal[PA.journal != ''].nunique():,} ({n_diff:,} names differ from the database's)")
    print(f"papers {len(PA):,}; with a title {int((PA.title != '').sum()):,}")
    assert PA.paper_id.isin(lic.index).all(), "an in-scope paper without a Licenses.csv row"

    # ---- organisms ----------------------------------------------------------------------------------------------
    orgs = tsv("scope_organisms.tsv")
    own_ids = set(ins.organism_id[ins.org_source == "own"])
    pap_ids = set(ins.paper_id[ins.org_source == "paper"])
    ORG = orgs[orgs.org_key.isin(own_ids) | orgs.paper_id.isin(pap_ids)].drop_duplicates("org_key").copy()
    # one row per GBIF taxon named in a paper: a row a spectrum points at first, then the Table route's printed row
    n_all = len(ORG)
    ref = ORG[ORG.org_key.isin(own_ids)]  # every row a spectrum points at stays
    rest = ORG[~ORG.org_key.isin(own_ids)].assign(keep_order=lambda d: np.where(d.source == "table", 0, 1))
    taxon = pd.MultiIndex.from_arrays([rest.paper_id, rest.usage_key])
    rest = rest[~taxon.isin(pd.MultiIndex.from_arrays([ref.paper_id, ref.usage_key]))]
    rest = rest.sort_values(["paper_id", "usage_key", "keep_order", "org_key"])
    rest = rest.drop_duplicates(["paper_id", "usage_key"])
    ORG = pd.concat([ref, rest.drop(columns="keep_order")], ignore_index=True)
    print(f"plant sources: {n_all:,} organism rows -> {len(ORG):,} distinct paper and GBIF taxon")
    printed = read("B", "Organisms.csv").drop_duplicates("organism_id").set_index("organism_id")
    ORG["organism_id"] = ORG.org_key
    for col in ("family", "genus", "species", "authority", "plant_part", "voucher"):
        ORG[f"p_{col}"] = ORG.org_key.map(printed[col]).fillna("")
    ORG = ORG.rename(
        columns={
            "usage_key": "gbif_taxon_id",
            "class": "gbif_class",
            "order": "gbif_order",
            "family": "gbif_family",
            "genus": "gbif_genus",
            "species": "gbif_species",
        }
    )
    ORG = ORG.rename(
        columns={f"p_{c}": c for c in ("family", "genus", "species", "authority", "plant_part", "voucher")}
    )
    for oid, cells in Z.GBIF_CELL_FIXES.items():  # GBIF backbone cells that are wrong in the backbone itself
        for col, val in cells.items():
            ORG.loc[ORG.organism_id == oid, col] = val
    assert (ORG.plant == "True").all(), "a non-plant organism linked to an in-scope record"
    assert set(SP.organism_id) - {""} <= set(ORG.organism_id)
    ORG = ORG.sort_values(["paper_id", "organism_id"])

    # ---- write --------------------------------------------------------------------------------------------------
    SP["route"] = SP.route.map(Z.ROUTE_NAME)
    P = P.merge(SP[["peak_list"]], on="peak_list").sort_values(["spectrum_id"], kind="stable").reset_index(drop=True)
    frames = {Z.STRUCTURES: st, Z.SPECTRA: SP, Z.HSQC_PEAKS: P, Z.PAPERS: PA, Z.ORGANISMS: ORG}
    for name, df in frames.items():
        df[Z.COLUMNS[name]].to_csv(OUT / name, index=False)
        print(f"wrote {name}: {len(df):,} rows x {len(Z.COLUMNS[name])} columns")
    n_entries = SP[SP.inchikey != ""].drop_duplicates(["route", "compound_key"]).shape[0]
    print(
        f"peak lists with a structure {int((SP.inchikey != '').sum()):,}; entries (with a structure) {n_entries:,}; "
        f"papers {len(PA):,}; plant sources {len(ORG):,}"
    )
    write_licence()
    write_readme()


def write_licence() -> None:
    """LICENSE.txt of the release."""
    (OUT / "LICENSE.txt").write_text(
        f"{Z.RELEASE_NAME.replace('_', ' ')} is released under {Z.DATASET_LICENCE}.\n{Z.DATASET_LICENCE_URL}\n\n"
        "The data compile values published in journal articles under Creative Commons licences; the licence of "
        "each source article is given in papers.csv (license_category). Credit the source article of any record "
        "you reuse.\n",
        encoding="utf-8",
    )
    print("wrote LICENSE.txt")


def write_readme(out: Path = OUT) -> None:
    """README.md of the release folder ``out``, counted from the tables in it: what it holds, how the tables join,
    one line per column."""
    rows = {t: len(pd.read_csv(out / t, usecols=[Z.COLUMNS[t][0]])) for t in Z.COLUMNS}
    sp = pd.read_csv(out / Z.SPECTRA, usecols=["route", "compound_id", "inchikey"], dtype=str, keep_default_na=False)
    n_entries = sp[sp.inchikey != ""].drop_duplicates(["route", "compound_id"]).shape[0]
    lines = [
        f"# {Z.RELEASE_NAME.replace('_', ' ')}",
        "",
        "Experimental 1H-13C HSQC data of plant natural products, read from open-access journal articles.",
        "",
        f"{rows[Z.STRUCTURES]:,} structures (full InChIKey) in {n_entries:,} entries, with {rows[Z.HSQC_PEAKS]:,} "
        f"1H-13C pairs (HSQC cross-peaks) in {rows[Z.SPECTRA]:,} peak lists from {rows[Z.PAPERS]:,} articles and "
        f"{rows[Z.ORGANISMS]:,} plant sources. An entry is one compound of one article read by one route, with a "
        "structure (`spectra.compound_id` with a non-empty `inchikey`); a peak list is one row of `spectra.csv` (one "
        "per compound in the Table and Text routes, one per HSQC figure in the Image route, with or without a "
        "structure); a plant source is one GBIF taxon named in one article.",
        "",
        "Every record comes from an organism of the GBIF kingdom Plantae (land plants and red and green algae) with "
        "a GBIF taxon ID, in a journal article whose licence allows reuse, including commercial (CC BY, CC BY-SA, "
        "CC0). Structures that are not natural products of the organism (synthetic compounds, extraction "
        "artefacts the article names, products of in-vitro enzymatic reactions and mass-spectrometry fragment ions) "
        "are not included; derivatives an article prepared from an isolated compound are included when the article "
        "reports their HSQC data. A structure is the parent compound: the counter-ion of a salt is not kept, and a "
        "racemate is registered without absolute configuration. Every peak list belongs to a released structure: peak "
        "lists of compounds without a usable structure are not included. Rows left out: duplicate cross-peaks, rows "
        "that are not a cross-peak "
        "(exchangeable protons, statistics lines), cross-peaks outside the range of a C-H bond, rows the printed "
        "table does not show, peak lists that describe a polysaccharide, a lignin or an extract rather than one "
        "compound, digitised spots of HSQC figures that are not cross-peaks (t1-noise streaks, specks, grid lines, "
        "axis marks, text and structure drawings), digitised figures whose axis calibration is in doubt or whose "
        "spots fit no frame of the PDF, peak lists whose stored structure contradicts the article, peak lists with a "
        "constant shift offset against public records, peak lists whose stereo drawing the article does not settle, "
        "cross-peaks whose shift pair lies outside the window of their carbon type, rows that hold the second shift "
        "of a CH or CH3 or sit at a streak position, comparison columns that repeat literature or calculated values, "
        "peak lists of a mixture of two compounds, and every record of an article under an expression of concern "
        "or with a correction notice that changes its structures or could not be read. A J_Hz cell is empty where the "
        "printed cell is not a coupling constant; a carbon_type cell is empty where it cannot be true for the shift "
        "pair; a position_label is empty where the printed label's prime marks were read as digits; both "
        "spectrometer-frequency cells are empty where the two cells held the same value.",
        "",
        "## Files",
        "",
        "| File | Rows | Contents |",
        "|---|---:|---|",
        *(f"| `{t}` | {rows[t]:,} | {Z.TABLE_TEXT[t]} |" for t in Z.COLUMNS),
        "",
        "Joins: `structures.inchikey` = `spectra.inchikey`; `spectra.spectrum_id` = `hsqc_peaks.spectrum_id`; "
        "`spectra.paper_id` = `papers.paper_id` = `organisms.paper_id`; `spectra.organism_id` = "
        "`organisms.organism_id`.",
        "",
        f"CSV, UTF-8, comma-separated, one header row. Where a cell holds several values they are joined with `{SEP}` "
        "(J_Hz keeps the article's own separators).",
    ]
    for t, cols in Z.COLUMN_TEXT.items():
        lines += ["", f"## `{t}`", "", "| Column | Meaning |", "|---|---|"]
        lines += [f"| `{c}` | {d} |" for c, d in cols.items()]
    lines += [
        "",
        "## How the data were produced",
        "",
        "The HSQC cross-peaks were read from the NMR tables, the text and the HSQC figures of the articles, the "
        "structures from the articles' names, drawings and PubChem records, and the plant sources from the articles' "
        "species names matched to the GBIF backbone. Every value kept passed the checks described above; the "
        "article each record comes from is given in `papers.csv`, so every value can be verified at its source.",
        "",
        "## Licence",
        "",
        f"This dataset is released under {Z.DATASET_LICENCE} ({Z.DATASET_LICENCE_URL}). It compiles data from "
        "articles published under Creative Commons licences (`papers.license_category`); please credit the source "
        "article of any record you reuse.",
        "",
        "## How to cite",
        "",
        f"{Z.CITATION_DATASET}",
        "",
        f"{Z.CITATION_ARTICLE}",
        "",
        "## Version",
        "",
        f"{Z.RELEASE_NAME.replace('_', ' ')}, {Z.RELEASE_DATE}. Contact: {Z.CONTACT}.",
    ]
    (out / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(
        f"wrote README.md ({out}): {rows[Z.STRUCTURES]:,} structures, {n_entries:,} entries, "
        f"{rows[Z.SPECTRA]:,} peak lists"
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--offline", action="store_true", help="read the PubChem cache only, ask PubChem for nothing")
    ap.add_argument("--readme-only", action="store_true", help="write README.md from the tables in the release folder")
    args = ap.parse_args()
    write_readme() if args.readme_only else main(args.offline)
