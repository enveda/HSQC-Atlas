"""Read the HSQC-Atlas release tables of ``data/zenodo/HSQC-Atlas_v1/`` into one record per peak list, with no filter.

A record is a row of ``spectra.csv`` with its peaks (``hsqc_peaks.csv``), its structure (``structures.csv``, joined on
``inchikey``; none when blank), its article (``papers.csv``) and its plant sources (``organisms.csv``: the one named
for the peak list, else every plant source of the article, as the release defines it). Nothing is dropped; a column or
table that is missing gives blanks and is listed in :class:`Report`.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from hsqc_atlas.constants import explorer as X


@dataclass
class Report:
    """What the build found: missing tables and columns, row counts."""

    missing_files: list[str] = field(default_factory=list)
    missing_columns: dict[str, list[str]] = field(default_factory=dict)
    rows: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return dict(missing_files=self.missing_files, missing_columns=self.missing_columns, rows=self.rows)


@dataclass
class RecordSet:
    records: pd.DataFrame  # one row per peak list; column ``pairs`` holds [(position, dC, dH, carbon type, mult, J)]
    papers: pd.DataFrame  # one row per article (index = paper_id)
    release: str  # the release name (constants.explorer.RELEASE)
    report: Report


def read_table(data: Path, name: str, report: Report) -> pd.DataFrame:
    """The columns of ``X.COLUMNS[name]`` as text; blank where the table lacks one, empty when the file is missing."""
    want = X.COLUMNS[name]
    path = data / name
    if not path.exists():
        report.missing_files.append(name)
        return pd.DataFrame({c: pd.Series(dtype=str) for c in want})
    df = pd.read_csv(path, usecols=lambda c: c in want, dtype=str, keep_default_na=False)
    lacking = [c for c in want if c not in df.columns]
    if lacking:
        report.missing_columns[name] = lacking
    for c in lacking:
        df[c] = ""
    report.rows[name] = len(df)
    return df[want].apply(lambda s: s.str.strip())


def mode(values) -> str:
    """The most common non-blank value (ties: the first in sort order); blank when there is none."""
    c = Counter(v for v in values if v != "")
    if not c:
        return ""
    top = max(c.values())
    return sorted(v for v, n in c.items() if n == top)[0]


def multi(value: str) -> str:
    """A release cell with several values (joined by `` | ``) as the page's multi-value text."""
    return X.MULTI_SEP.join(v.strip() for v in value.split(X.SEP_IN.strip()) if v.strip())


def joined(values, sep: str = X.MULTI_SEP) -> str:
    return sep.join(sorted(set(values) - {""}))


def load(data: Path) -> RecordSet:
    """Every peak list of ``data`` (the release folder) with its peaks, structure, plant sources and article."""
    report = Report()
    st, sp, pk, pa, og = (
        read_table(data, n, report) for n in (X.STRUCTURES, X.SPECTRA, X.PEAKS, X.PAPERS, X.ORGANISMS)
    )
    st = st[st.inchikey != ""].drop_duplicates("inchikey").set_index("inchikey")
    pa = pa[pa.paper_id != ""].drop_duplicates("paper_id").set_index("paper_id")
    pa["doi"] = pa.doi.where(pa.doi != "", pd.Series(pa.index.str.replace("_", "/", n=1), index=pa.index))
    org_by_id = {k: g for k, g in og[og.organism_id != ""].groupby("organism_id")}
    org_by_paper = {k: g for k, g in og[og.paper_id != ""].groupby("paper_id")}

    pk["dC"] = pd.to_numeric(pk.dC_ppm, errors="coerce")
    pk["dH"] = pd.to_numeric(pk.dH_ppm, errors="coerce")
    pk["pos"] = pk.position_label.where(pk.position_label != "", ("#" + pk.peak_index).where(pk.peak_index != "", ""))
    no_shift = pk.dC.isna() | pk.dH.isna()
    report.rows["peaks without a numeric shift (left out of the plot)"] = int(no_shift.sum())
    pk = pk[~no_shift]
    peaks = {k: g for k, g in pk.groupby("spectrum_id", sort=False)}
    empty = pk.iloc[0:0]
    blank = pd.Series("", index=X.COLUMNS[X.STRUCTURES][1:])

    rows = []
    for s in sp.itertuples(index=False):
        g = peaks.get(s.spectrum_id, empty)
        c = st.loc[s.inchikey] if s.inchikey in st.index else blank
        smiles = c.smiles_final
        o = org_by_id.get(s.organism_id) if s.organism_id in org_by_id else org_by_paper.get(s.paper_id)

        def col(name, o=o):
            return joined(o[name]) if o is not None else ""

        rows.append(
            dict(
                key=s.spectrum_id,
                route=s.route,
                name=s.compound_name_as_printed,
                formula_printed=s.molecular_formula,
                inchikey=s.inchikey,
                smiles=smiles,
                cid=multi(c.pubchem_cid),
                pathway=multi(c.npclassifier_pathway),
                superclass=multi(c.npclassifier_superclass),
                npclass=multi(c.npclassifier_class),
                structure_confidence=s.structure_confidence,
                structure_status=X.HAS_STRUCTURE if smiles else X.NO_STRUCTURE,
                hsqc_type=s.hsqc_type,
                paper=s.paper_id,
                organism=joined(o.organism_as_printed, X.DISPLAY_SEP) if o is not None else "",
                organism_class=col("gbif_class"),
                organism_order=col("gbif_order"),
                family=col("gbif_family"),
                genus=col("gbif_genus"),
                species=col("gbif_species"),
                plant_part=col("plant_part"),
                solvent=mode(g.solvent),
                field_1H=mode(g.field_1H_MHz),
                field_13C=mode(g.field_13C_MHz),
                reference=mode(g.reference_standard),
                vendor=mode(g.instrument_vendor),
                confidence=mode(g.extraction_confidence),
                evidence=mode(g.evidence_tier),
                hsqc_evidence=mode(g.hsqc_evidence),
                pairs=[
                    (p, round(float(dc), 3), round(float(dh), 3), ct, m, j)
                    for p, dc, dh, ct, m, j in zip(
                        g.pos, g.dC, g.dH, g.carbon_type, g.dH_multiplicity, g.J_Hz, strict=False
                    )
                ],
                n_pairs=len(g),
            )
        )
    return RecordSet(pd.DataFrame(rows), pa, X.RELEASE, report)


def sample(records: pd.DataFrame, n: int, seed: int = 0) -> pd.DataFrame:
    """A deterministic spread of ``n`` records over the routes, preferring records with a structure and 8+ peaks
    (only for the small file that is committed; the full build never samples)."""
    if n >= len(records):
        return records
    good = (records.structure_status == X.HAS_STRUCTURE) & (records.n_pairs >= 8)
    pool = records[good] if int(good.sum()) >= n else records
    per_route = max(1, n // max(1, pool.route.nunique()))
    picked = pd.concat([d.sample(min(len(d), per_route), random_state=seed) for _, d in pool.groupby("route")])
    if len(picked) < n:
        rest = pool.drop(picked.index)
        picked = pd.concat([picked, rest.sample(min(len(rest), n - len(picked)), random_state=seed)])
    return picked.sort_values(["route", "key"]).reset_index(drop=True)
