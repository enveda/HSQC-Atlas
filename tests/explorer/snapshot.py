"""A small synthetic release in the layout of ``data/`` (five tables) for the explorer tests: not real data."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
from rdkit import Chem

MOLS = {
    "ethanol": "CCO",
    "acetic acid": "CC(=O)O",
    "phenol": "Oc1ccccc1",
    "alanine": "C[C@H](N)C(=O)O",
    "geraniol": "CC(C)=CCC/C(C)=C/CO",
    "salt": "[Na+].[Cl-]",
}
PEAKS = {
    "ethanol": [("1", 58.0, 3.65), ("2", 18.3, 1.18)],
    "acetic acid": [("2", 20.8, 2.08)],
    "phenol": [("2", 115.5, 6.80), ("3", 129.9, 7.20), ("4", 120.9, 6.88)],
    "alanine": [("2", 51.2, 3.78), ("3", 17.0, 1.48)],
    "geraniol": [("1", 59.2, 4.15), ("2", 123.9, 5.41), ("4", 39.7, 2.05), ("5", 26.5, 2.10), ("6", 124.2, 5.09)],
}


def ik(smiles: str) -> str:
    return Chem.MolToInchiKey(Chem.MolFromSmiles(smiles))


def make_release(root: Path) -> Path:
    """Write the five tables to ``root`` and return it.

    Spectra: ethanol, acetic acid and phenol (Table; organism named), alanine (Text; no organism named, so every
    organism of its article), geraniol (Image; peaks by index, solvent from the caption), a compound with no
    structure, and one whose article is not in papers.csv.
    """
    root.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(
        [
            dict(
                inchikey=ik(MOLS[n]),
                inchi="",
                smiles_final=MOLS[n],
                pubchem_cid="702 | 703" if n == "ethanol" else "",
                npclassifier_pathway="Alkaloids | Terpenoids" if n == "geraniol" else "",
                npclassifier_superclass="",
                npclassifier_class="",
            )
            for n in ("ethanol", "acetic acid", "phenol", "alanine", "geraniol")
        ]
        + [
            dict(
                inchikey="AAAAAAAAAAAAAA-BBBBBBBBBB-C",
                inchi="",
                smiles_final="C(C",
                pubchem_cid="",
                npclassifier_pathway="",
                npclassifier_superclass="",
                npclassifier_class="",
            )
        ]
    ).to_csv(root / "structures.csv", index=False)
    spec, peaks = [], []

    def add(sid, name, route, paper, org, structure, plist, **kw):
        spec.append(
            dict(
                spectrum_id=sid,
                inchikey=structure,
                route=route,
                paper_id=paper,
                organism_id=org,
                compound_name_as_printed=name,
                molecular_formula="",
                structure_confidence="High" if structure else "",
                hsqc_type=kw.get("hsqc_type", ""),
            )
        )
        for i, (pos, dc, dh) in enumerate(plist):
            peaks.append(
                dict(
                    spectrum_id=sid,
                    peak_index=str(i + 1) if route == "Image" else "",
                    position_label="" if route == "Image" else pos,
                    dC_ppm=dc,
                    dH_ppm=dh,
                    dH_multiplicity="d",
                    J_Hz="7",
                    carbon_type="CH",
                    evidence_tier="direct_hsqc_measured",
                    hsqc_evidence="hsqc_stated",
                    extraction_confidence="High",
                    solvent=kw.get("solvent", "CDCl3"),
                    solvent_source="pair",
                    field_1H_MHz="500",
                    field_13C_MHz="",
                    reference_standard="",
                    instrument_vendor="Bruker",
                )
            )

    add("S1", "ethanol", "Table", "10.1000_a1", "10.1000_a1|org1", ik(MOLS["ethanol"]), PEAKS["ethanol"])
    add("S2", "acetic acid", "Table", "10.1000_a1", "10.1000_a1|org1", ik(MOLS["acetic acid"]), PEAKS["acetic acid"])
    add("S3", "phenol", "Table", "10.1000_c1", "10.1000_c1|org1", ik(MOLS["phenol"]), PEAKS["phenol"], solvent="CD3OD")
    add("S4", "L-alanine", "Text", "10.1000_a1", "", ik(MOLS["alanine"]), PEAKS["alanine"])
    add(
        "S5",
        "geraniol",
        "Image",
        "10.1000_a1",
        "",
        ik(MOLS["geraniol"]),
        PEAKS["geraniol"],
        solvent="D2O",
        hsqc_type="edited",
    )
    add("S6", "partial structure", "Table", "10.1000_c1", "10.1000_c1|org1", "", [("1", 30.0, 1.3)])
    add("S7", "unreadable", "Table", "10.1000_x1", "", "AAAAAAAAAAAAAA-BBBBBBBBBB-C", [("1", 31.0, 1.4)])
    pd.DataFrame(spec).to_csv(root / "spectra.csv", index=False)
    pd.DataFrame(peaks).to_csv(root / "hsqc_peaks.csv", index=False)
    pd.DataFrame(
        [
            dict(paper_id="10.1000_a1", doi="10.1000/a1", title="Paper A", journal="J A", publisher="P", year="2020"),
            dict(paper_id="10.1000_c1", doi="", title="Paper C", journal="J C", publisher="Q", year="2018"),
        ]
    ).to_csv(root / "papers.csv", index=False)
    og = [
        "organism_id",
        "paper_id",
        "organism_as_printed",
        "plant_part",
        "gbif_class",
        "gbif_order",
        "gbif_family",
        "gbif_genus",
        "gbif_species",
    ]
    pd.DataFrame(
        [
            [
                "10.1000_a1|org1",
                "10.1000_a1",
                "Aloe vera",
                "leaves",
                "Liliopsida",
                "Asparagales",
                "Asphodelaceae",
                "Aloe",
                "Aloe vera",
            ],
            [
                "10.1000_a1|org2",
                "10.1000_a1",
                "Salvia miltiorrhiza",
                "",
                "Magnoliopsida",
                "Lamiales",
                "Lamiaceae",
                "Salvia",
                "",
            ],
            [
                "10.1000_c1|org1",
                "10.1000_c1",
                "Ginkgo biloba",
                "",
                "Ginkgoopsida",
                "Ginkgoales",
                "Ginkgoaceae",
                "Ginkgo",
                "Ginkgo biloba",
            ],
        ],
        columns=og,
    ).to_csv(root / "organisms.csv", index=False)
    return root
