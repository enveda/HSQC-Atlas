"""The offline explorer: what the builder keeps, what it writes, and that nothing is filtered."""

import base64
import gzip
import json
import re

import pandas as pd
import pytest

from hsqc_atlas.explorer import cli, pack, records

from .snapshot import MOLS, make_release


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    return make_release(tmp_path_factory.mktemp("release"))


@pytest.fixture(scope="module")
def rs(data):
    return records.load(data)


def rec(rs, name):
    r = rs.records
    return r[r["name"] == name].iloc[0]


def test_keeps_every_peak_list(rs):
    assert len(rs.records) == 7 and set(rs.records.route) == {"Table", "Text", "Image"}
    assert rs.release == "HSQC-Atlas v1"


def test_no_structure_and_unreadable_structure_are_kept_and_flagged(rs):
    assert rec(rs, "partial structure").structure_status == "no structure"
    assert rec(rs, "ethanol").structure_status == "structure"
    mols, index, bad = pack.molecule_table(rs.records.smiles)
    assert bad == {"C(C": "SMILES RDKit cannot read"}


def test_peaks_position_fallback_and_acquisition(rs):
    ger = rec(rs, "geraniol")
    assert ger.n_pairs == 5 and [p[0] for p in ger.pairs][:2] == ["#1", "#2"], "Image peaks are named by their index"
    assert ger.solvent == "D2O" and ger.hsqc_type == "edited" and ger.field_1H == "500" and ger.vendor == "Bruker"
    assert rec(rs, "phenol").solvent == "CD3OD"
    assert rec(rs, "ethanol").pairs[0] == ("1", 58.0, 3.65, "CH", "d", "7")


def test_plant_source_named_or_every_source_of_the_article(rs):
    assert rec(rs, "ethanol").family == "Asphodelaceae"
    ala = rec(rs, "L-alanine")  # no organism named: both plant sources of its article
    assert ala.family == "Asphodelaceae;Lamiaceae" and ala.organism == "Aloe vera | Salvia miltiorrhiza"


def test_multi_values_and_cid(rs):
    assert rec(rs, "geraniol").pathway == "Alkaloids;Terpenoids"
    assert rec(rs, "ethanol").cid == "702;703"


def test_paper_without_a_row_and_doi_from_id(rs):
    data = pack.pack(rs, sampled=False)
    ids = data["papers"]["id"]
    assert "10.1000_x1" in ids and data["papers"]["doi"][ids.index("10.1000_x1")] == "10.1000/x1"
    assert data["papers"]["doi"][ids.index("10.1000_c1")] == "10.1000/c1", "a blank DOI is derived from the id"


def test_missing_table_and_column_are_reported_not_fatal(tmp_path):
    d = make_release(tmp_path)
    (d / "organisms.csv").unlink()
    p = d / "hsqc_peaks.csv"
    p.write_text(p.read_text().replace("solvent,", "solvnt,", 1))
    out = records.load(d)
    assert "organisms.csv" in out.report.missing_files
    assert "solvent" in out.report.missing_columns["hsqc_peaks.csv"]
    assert len(out.records) == 7 and (out.records.family == "").all()


def test_drawing_is_consistent():
    table, index, bad = pack.molecule_table(pd.Series(list(MOLS.values()) + ["C(C", ""]))
    assert bad == {"C(C": "SMILES RDKit cannot read"} and len(table) == len(MOLS)
    for dep in table.dep:
        w, h, xy, labels, bonds = dep
        n = len(xy) // 2
        assert len(labels.split("|")) == n and max(bonds[0::3] + bonds[1::3], default=0) < n
        assert all(0 <= xy[i] <= max(w, h) for i in range(len(xy)))
    ala = table.dep[index["C[C@H](N)C(=O)O"]]
    assert 6 in ala[4][2::3] or 7 in ala[4][2::3], "the stereocentre is drawn with a wedge or a dash"


def test_html_is_self_contained_and_roundtrips(rs, tmp_path):
    html = pack.write_html(pack.pack(rs, sampled=False), tmp_path / "x.html").read_text()
    assert not re.search(r'src=["\']https?://|url\(https?://|@import', html) and "<link" not in html
    b64 = re.search(r'<script id="atlas-data"[^>]*>(.*?)</script>', html, re.S).group(1)
    data = json.loads(gzip.decompress(base64.b64decode(b64)))
    assert data["meta"]["n_records"] == len(rs.records) == len(data["rec"]["pairs"])
    assert data["meta"]["n_peaks"] == sum(len(p) for p in data["rec"]["pairs"])
    assert data["rec"]["mol"].count(-1) == 2, "no structure and unreadable SMILES: no drawing"


def test_sample_shrinks_under_the_limit(data, tmp_path):
    out = cli.build(data, tmp_path / "s.html", sample=4)
    assert out.stat().st_size < 1_000_000
    assert "sample" in out.read_text()
