"""Export the SMILES of COCONUT (plants only), the reference set of the retrieval benchmark.

COCONUT (plants only): COCONUT 2.0 SDF structures (RDKit key) from an organism matched to a GBIF plant, any class
(``utils.public_dbs.coconut_sdf_plant_nps``; ``1_overview/3``). Writes one row per InChIKey-14 to
``data/output/3_top_n_recovery/coconut_plants_only_smiles.tsv``:

- ``smiles`` / ``inchikey``: the structure in the benchmark reference, i.e. what Mnova predicted: the COCONUT CSV
  ``canonical_smiles`` for COCONUT predictions, the HSQC-Atlas ``smiles_final`` for Atlas predictions. Several
  stereoisomers are joined with " | "; empty when not predicted.
- ``coconut_identifier`` / ``coconut_inchikey`` / ``coconut_smiles``: the COCONUT plant record of the structure with
  the lowest identifier; ``n_coconut_plant_records``, ``n_coconut_stereoisomers``.
"""

import zipfile

import pandas as pd

from hsqc_atlas.constants import hsqc_atlas as M
from hsqc_atlas.constants import paths
from hsqc_atlas.constants import public_dbs as PDB
from hsqc_atlas.constants import top_n as T
from hsqc_atlas.utils import public_dbs as P
from hsqc_atlas.utils.annotation import species_name

OVERVIEW = paths.OUTPUT / "1_overview"
OUT = paths.OUTPUT / "3_top_n_recovery" / "coconut_plants_only_smiles.tsv"


def coconut_plant_records(ik14: set[str]) -> pd.DataFrame:
    """Every COCONUT record whose SDF InChIKey-14 is in ``ik14`` and that names a GBIF plant (the rule of
    coconut_sdf_plant_nps)."""
    from hsqc_atlas.constants import annotation as AN

    g = pd.read_csv(OVERVIEW / "gbif_names.tsv", sep="\t", dtype=str, keep_default_na=False)
    g = g[g.query_family == ""]
    plant = set(g.query_name[g.how.isin(AN.GBIF_MATCHED_HOW) & (g.usage_key != "") & (g.kingdom == "Plantae")])
    sdf = P.coconut_sdf_keys(OVERVIEW / PDB.COCONUT_SDF_KEYS)
    sdf["inchikey"] = sdf.inchikey.str.strip()
    sdf = sdf[sdf.inchikey.str.match(PDB.INCHIKEY_FULL_REGEX) & sdf.inchikey.str[:14].isin(ik14)]
    with zipfile.ZipFile(paths.DATA / "public_dbs" / PDB.NP_DUMP_SNAPSHOT / PDB.COCONUT_DUMP) as z:
        csv = pd.read_csv(
            z.open(PDB.COCONUT_CSV),
            usecols=["identifier", "standard_inchi_key", "canonical_smiles", "organisms"],
            dtype=str,
            keep_default_na=False,
        )
    d = sdf.merge(csv, on="identifier")
    cache: dict[str, str] = {}
    d["plant"] = [
        any(cache.setdefault(o, species_name(o)) in plant for o in s.split(PDB.COCONUT_ORGANISM_SEP) if o.strip())
        for s in d.organisms
    ]
    return d[d.plant].drop(columns=["organisms", "plant"])


def main() -> None:
    ik14 = set(pd.read_csv(OVERVIEW / T.COCONUT_PLANTS_FILE, sep="\t", dtype=str).inchikey14)
    rec = coconut_plant_records(ik14)
    rec["inchikey14"] = rec.inchikey.str[:14]
    first = rec.sort_values(["inchikey14", "identifier"]).drop_duplicates("inchikey14")
    per = rec.groupby("inchikey14").agg(
        n_coconut_plant_records=("identifier", "size"), n_coconut_stereoisomers=("inchikey", "nunique")
    )

    # SMILES of each full InChIKey: COCONUT CSV (its own key) first, then the HSQC-Atlas Compounds tables
    csv_all = pd.read_csv(
        zipfile.ZipFile(paths.DATA / "public_dbs" / PDB.NP_DUMP_SNAPSHOT / PDB.COCONUT_DUMP).open(PDB.COCONUT_CSV),
        usecols=["identifier", "standard_inchi_key", "canonical_smiles"],
        dtype=str,
        keep_default_na=False,
    )
    smi_coconut = (
        csv_all.sort_values("identifier")
        .drop_duplicates("standard_inchi_key")
        .set_index("standard_inchi_key")
        .canonical_smiles
    )
    snap = paths.ATLAS_LOCAL / M.ATLAS_SNAPSHOT
    atlas = []
    for route, key, key_own in (
        ("B", "inchikey", "inchikey_own"),
        ("C", "inchikey", "inchikey_own"),
        ("A", "final_inchikey", "final_inchikey_own"),
    ):
        c = pd.read_csv(
            snap / M.ROUTE_DIR[route] / "Compounds.csv",
            usecols=[key, "smiles_final", key_own, "smiles_final_own"],
            dtype=str,
            keep_default_na=False,
        )
        atlas.append(c[[key, "smiles_final"]].set_axis(["inchikey", "smiles_final"], axis=1))
        atlas.append(
            c[[key_own, "smiles_final_own"]].set_axis(["inchikey", "smiles_final"], axis=1)
        )  # the paper's own structure
    q = pd.read_parquet(paths.OUTPUT / T.BENCHMARK_QUERIES, columns=["inchikey", "smiles"])
    atlas.append(q.rename(columns={"smiles": "smiles_final"}))
    atlas = pd.concat(atlas)
    atlas = atlas[(atlas.inchikey != "") & (atlas.smiles_final != "")]
    smi_atlas = atlas.drop_duplicates("inchikey").set_index("inchikey").smiles_final

    ref = pd.read_parquet(
        paths.OUTPUT / "3_top_n_recovery" / T.BENCHMARK_REFERENCE_FILE, columns=["record_id", "inchikey", "inchikey14"]
    )
    ref = ref[ref.inchikey14.isin(ik14)].copy()
    ref["mnova_run"] = ref.record_id.str.split("|").str[0]
    from_coconut_run = ref.mnova_run.str.startswith("coconut_")
    ref["smiles"] = ref.inchikey.map(smi_coconut).where(from_coconut_run, ref.inchikey.map(smi_atlas))
    ref["smiles"] = ref.smiles.fillna(ref.inchikey.map(smi_coconut)).fillna(ref.inchikey.map(smi_atlas)).fillna("")
    ref["smiles_source"] = from_coconut_run.map({True: "COCONUT 2.0 CSV", False: "HSQC-Atlas v1 Compounds"})
    ref = ref.sort_values(["inchikey14", "inchikey"])
    agg = ref.groupby("inchikey14").agg(
        inchikey=("inchikey", " | ".join),
        smiles=("smiles", " | ".join),
        mnova_run=("mnova_run", " | ".join),
        smiles_source=("smiles_source", lambda s: " | ".join(dict.fromkeys(s))),
        n_reference_stereoisomers=("inchikey", "size"),
    )

    out = pd.DataFrame({"inchikey14": sorted(ik14)}).set_index("inchikey14")
    out = out.join(agg).join(
        first.set_index("inchikey14")[["identifier", "inchikey", "canonical_smiles", "standard_inchi_key"]].rename(
            columns={
                "identifier": "coconut_identifier",
                "inchikey": "coconut_inchikey",
                "canonical_smiles": "coconut_smiles",
                "standard_inchi_key": "coconut_csv_inchikey",
            }
        )
    )
    out = out.join(per)
    out.insert(0, "in_benchmark_reference", out.smiles.notna())
    out["n_reference_stereoisomers"] = out.n_reference_stereoisomers.fillna(0).astype(int)
    out = out.fillna("").reset_index()
    out.to_csv(OUT, sep="\t", index=False)

    print(f"structures (InChIKey-14): {len(out):,}")
    print(f"  in the benchmark reference (Mnova-predicted): {out.in_benchmark_reference.sum():,}")
    print(f"  not predicted: {(~out.in_benchmark_reference).sum():,}")
    missing = out.in_benchmark_reference & out.smiles.str.split(" \\| ").apply(lambda x: "" in x)
    print(f"  predicted SMILES missing: {missing.sum():,}")
    print(f"  more than one stereoisomer in the reference: {(out.n_reference_stereoisomers > 1).sum():,}")
    print(f"  with a COCONUT plant record: {(out.coconut_smiles != '').sum():,}")
    differs = (out.coconut_csv_inchikey != "") & (out.coconut_csv_inchikey.str[:14] != out.inchikey14)
    print(f"  COCONUT CSV key's first block differs from the SDF key's: {differs.sum():,}")
    print(out.smiles_source.value_counts().to_string())
    print(f"written: {OUT}")


if __name__ == "__main__":
    main()
