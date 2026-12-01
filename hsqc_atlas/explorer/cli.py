"""``hsqc-explorer build``: write the single-file offline explorer from the HSQC-Atlas release tables."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from hsqc_atlas.constants import explorer as X


def build(data: Path, out: Path, sample: int | None = None, seed: int = 0) -> Path:
    """Write the explorer for the tables in ``data`` to ``out``; with ``sample`` a small file (shrunk until it is
    under the 1 MB limit for committed files). The full build keeps every record."""
    from hsqc_atlas.explorer import pack, records

    rs = records.load(data)
    r = rs.report
    print(f"read {len(rs.records):,} peak lists from {data} ({rs.release})")
    for name, n in r.rows.items():
        print(f"  {name}: {n:,}")
    for name in r.missing_files:
        print(f"  WARNING table not found: {name}")
    for name, cols in r.missing_columns.items():
        print(f"  WARNING {name} has no column {', '.join(cols)} (blank in the page)")
    full = rs.records
    n = sample
    while True:
        if sample:
            rs.records = records.sample(full, n, seed)
        path = pack.write_html(pack.pack(rs, sampled=bool(sample)), out)
        size = path.stat().st_size
        if not sample or size <= X.SAMPLE_MAX_BYTES or n <= 20:
            break
        n = int(n * 0.8)
    print(f"wrote {path} ({size / 1e6:.2f} MB, {len(rs.records):,} records)")
    if sample and size > X.SAMPLE_MAX_BYTES:
        print(f"WARNING: over the {X.SAMPLE_MAX_BYTES:,}-byte limit for committed files")
    return path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="hsqc-explorer", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="write the explorer HTML")
    b.add_argument(
        "--data", type=Path, default=X.DATA_DIR, help="release tables folder (default: data/zenodo/HSQC-Atlas_v1/)"
    )
    b.add_argument(
        "--out",
        type=Path,
        help=f"output file (default: {X.OUT_DIR}/{X.OUT_FILE}; with --sample: {X.SAMPLE_DIR}/{X.SAMPLE_FILE})",
    )
    b.add_argument(
        "--sample",
        type=int,
        metavar="N",
        help="a small file of about N records (kept under 1 MB) that can be committed",
    )
    b.add_argument("--seed", type=int, default=0, help="seed of the sample")
    a = ap.parse_args(argv)
    if not (a.data / X.SPECTRA).is_file():
        sys.exit(f"{a.data / X.SPECTRA} not found: unpack the release tables into {a.data} (see the README, Data)")
    out = a.out or ((X.SAMPLE_DIR / X.SAMPLE_FILE) if a.sample else (X.OUT_DIR / X.OUT_FILE))
    build(a.data, out, a.sample, a.seed)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
