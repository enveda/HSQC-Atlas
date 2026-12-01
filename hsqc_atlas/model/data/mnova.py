"""Predicted HSQC spectra of the MestReNova batch export, as rows of the simulated library.

The export writes one ``mol-N-hsqc.json`` per structure, with the molfile it was predicted from and the
predicted peaks (``f2_ppm`` is 13C, ``f1_ppm`` is 1H). The archives are read in place. The peaks carry no atom.
"""

import json
import logging
import re
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from rdkit import Chem

from hsqc_atlas.model import chem

LOGGER = logging.getLogger(__name__)

_PREDICTION_RE = re.compile(r"(^|/)mol-\d+-hsqc\.json$")
#: Folders the export leaves behind for its own bookkeeping; a JSON in them is not a result.
_SCRATCH_FOLDER = "_parallel_tmp"


class MnovaExportError(ValueError):
    """A prediction file of the export cannot be read."""


def read_prediction(payload: bytes | str) -> tuple[str | None, np.ndarray]:
    """SMILES of the predicted structure (None when the molfile cannot be read) and its peaks as (13C, 1H)."""
    try:
        document = json.loads(payload)
        peaks = np.array(
            [[float(peak["f2_ppm"]), float(peak["f1_ppm"])] for peak in document["peaks"]], dtype=np.float32
        ).reshape(-1, 2)
        molfile = document["molecule"]["molfile"]
    except (KeyError, TypeError, ValueError) as e:
        raise MnovaExportError("not a predicted HSQC of the MestReNova export") from e
    mol = Chem.MolFromMolBlock(molfile)
    return (Chem.MolToSmiles(mol) if mol is not None else None), peaks


def read_archives(archive_dir: Path) -> pd.DataFrame:
    """Every prediction of every ``*.zip`` in ``archive_dir``, in archive and member order.

    Returns:
        One row per prediction: ``archive``, ``member``, ``smiles`` (None without a readable structure),
        ``ik14``, ``peaks_c``, ``peaks_h``.
    """
    chem.silence_rdkit()
    archives = sorted(archive_dir.glob("*.zip"))
    if not archives:
        raise FileNotFoundError(f"no zip archive in {archive_dir}")
    rows = []
    for archive in archives:
        with zipfile.ZipFile(archive) as opened:
            members = [
                name for name in opened.namelist() if _PREDICTION_RE.search(name) and _SCRATCH_FOLDER not in name
            ]
            LOGGER.info("%s: %s predictions", archive.name, len(members))
            for member in members:
                smiles, peaks = read_prediction(opened.read(member))
                rows.append(
                    {
                        "archive": archive.name,
                        "member": member,
                        "smiles": smiles,
                        "ik14": chem.ik14_of_smiles(smiles) if smiles else None,
                        "peaks_c": peaks[:, 0],
                        "peaks_h": peaks[:, 1],
                    }
                )
    return pd.DataFrame(rows)


def read_folder(folder: Path) -> pd.DataFrame:
    """Every prediction that lies in ``folder`` as a file of its own (an unzipped export), in the order of N.

    Returns:
        The table of ``read_archives``, with the folder name as ``archive``.
    """
    chem.silence_rdkit()
    files = sorted(
        (path for path in folder.glob("mol-*-hsqc.json") if _PREDICTION_RE.search(path.name)),
        key=lambda path: int(path.name.split("-")[1]),
    )
    if not files:
        raise FileNotFoundError(f"no mol-N-hsqc.json in {folder}")
    rows = []
    for path in files:
        smiles, peaks = read_prediction(path.read_bytes())
        rows.append(
            {
                "archive": folder.name,
                "member": path.name,
                "smiles": smiles,
                "ik14": chem.ik14_of_smiles(smiles) if smiles else None,
                "peaks_c": peaks[:, 0],
                "peaks_h": peaks[:, 1],
            }
        )
    return pd.DataFrame(rows)


def library_rows(predictions: pd.DataFrame, source: str) -> tuple[pd.DataFrame, dict[str, int]]:
    """One row per molecule in the format of the simulated library, and what was left out.

    A molecule that was predicted several times (stereoisomers of one connectivity, or reruns) keeps its first
    prediction.

    Returns:
        (rows with ``inchikey14``, ``smiles``, ``source`` and ``hsqc_peaks`` as [1H, 13C] pairs, counts)
    """
    usable = predictions[predictions["ik14"].notna() & (predictions["peaks_c"].map(len) > 0)]
    first = usable.drop_duplicates("ik14", keep="first")
    counts = {
        "predictions": len(predictions),
        "without a readable structure": int(predictions["ik14"].isna().sum()),
        "without a peak": int((predictions["peaks_c"].map(len) == 0).sum()),
        "further predictions of a molecule that has one": len(usable) - len(first),
        "molecules": len(first),
    }
    rows = pd.DataFrame(
        {
            "inchikey14": first["ik14"].to_numpy(),
            "smiles": first["smiles"].to_numpy(),
            "source": source,
            "hsqc_peaks": [
                np.stack([h, c], axis=1).astype(np.float32).tolist()
                for c, h in zip(first["peaks_c"], first["peaks_h"], strict=True)
            ],
        }
    )
    return rows, counts


def write_library_rows(rows: pd.DataFrame, path: Path) -> None:
    """Write ``library_rows`` so ``ingest.read_simulated_parquet`` reads it like the main library."""
    table = pa.table(
        {
            "inchikey14": pa.array(rows["inchikey14"], type=pa.string()),
            "smiles": pa.array(rows["smiles"], type=pa.string()),
            "source": pa.array(rows["source"], type=pa.string()),
            "hsqc_peaks": pa.array(rows["hsqc_peaks"].tolist(), type=pa.list_(pa.list_(pa.float32()))),
        }
    )
    pq.write_table(table, path)
