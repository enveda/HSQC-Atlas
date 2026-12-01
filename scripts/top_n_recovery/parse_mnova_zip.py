"""Parse one zip of MestReNova (Mnova) HSQC predictions into a peak table (the layout of
``data/mnova/predicted_hsqc_v1-v4.parquet``: run, mol_num, inchikey, dH, dC, intensity; one row per predicted peak).

    uv run python scripts/top_n_recovery/parse_mnova_zip.py <zip> <out.parquet> [--prefix coconut]

Every run folder ``<something>/<run>/mol-N-hsqc.csv`` (columns f2_ppm, f1_ppm, intensity; f2 is 13C, f1 is 1H,
checked on the values) is read with its ``mol-N-hsqc.json``, whose ``molecule.name`` is the InChIKey.
``run`` = ``<prefix>_<run folder>``. Outputs without a peak are logged, not tabulated.
"""

from __future__ import annotations

import argparse
import collections
import io
import json
import re
import sys
import zipfile

import pandas as pd

PAT = re.compile(r"^(?:.*/)?([^/]+)/mol-(\d+)-hsqc\.csv$")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("zip")
    p.add_argument("out")
    p.add_argument("--prefix", default="coconut")
    a = p.parse_args()
    z = zipfile.ZipFile(a.zip)
    names = z.namelist()
    frames, n_out, n_empty, n_nojson, per_run = [], 0, 0, 0, collections.Counter()
    for n in names:
        m = PAT.match(n)
        if not m:
            continue
        run, mol = m.group(1), int(m.group(2))
        jn = n[:-4] + ".json"
        try:
            ik = json.loads(z.read(jn))["molecule"]["name"].strip()
        except KeyError:
            n_nojson += 1
            continue
        df = pd.read_csv(io.BytesIO(z.read(n)))
        n_out += 1
        per_run[run] += 1
        if df.empty:
            n_empty += 1
            continue
        frames.append(
            pd.DataFrame(
                {
                    "run": f"{a.prefix}_{run}",
                    "mol_num": mol,
                    "inchikey": ik,
                    "dH": df.f1_ppm.astype(float),
                    "dC": df.f2_ppm.astype(float),
                    "intensity": df.intensity.astype(float),
                }
            )
        )
        if n_out % 10000 == 0:
            print(f"{n_out:,} outputs read", file=sys.stderr, flush=True)
    out = pd.concat(frames, ignore_index=True)
    assert out.dH.max() < 20 and out.dC.max() > 20, "axes swapped?"
    out.to_parquet(a.out, index=False)
    print(
        f"outputs {n_out:,} (no json {n_nojson}, no peak {n_empty}); structures {out.inchikey.nunique():,}; "
        f"peaks {len(out):,}; "
        f"per run {dict(per_run)}; written {a.out}"
    )


if __name__ == "__main__":
    main()
