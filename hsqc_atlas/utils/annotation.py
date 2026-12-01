"""Cached look-ups against NPClassifier, the GBIF backbone (genus and species names), and the NPClassifier
tree (sources in ``constants.annotation``).

Each function takes the names to look up and a TSV cache path. Names already in the cache are not
asked again; new answers are appended as they arrive, so an interrupted run resumes where it stopped.
A request that still fails after the retries is left out of the cache and asked again next run.
"""

from __future__ import annotations

import csv
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

from hsqc_atlas.constants import annotation as A

NPC_COLUMNS = ["smiles", "pathway", "superclass", "class", "isglycoside", "queried_utc"]
NAME_COLUMNS = [
    "query_name",
    "query_family",
    "how",
    "match_type",
    "rank",
    "status",
    "usage_key",
    *A.GBIF_RANKS,
    "species",
    "queried_utc",
]


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_cache(cache: Path, columns: list[str]) -> pd.DataFrame:
    if cache.exists() and cache.stat().st_size:
        return pd.read_csv(cache, sep="\t", dtype=str, keep_default_na=False)
    return pd.DataFrame(columns=columns)


def _get(url: str, params: dict, timeout: int, retries: int) -> dict | None:
    for attempt in range(retries + 1):
        try:
            r = requests.get(url, params=params, timeout=timeout)
            if r.status_code == 200:
                return r.json()
        except (requests.RequestException, ValueError):
            pass
        if attempt < retries:
            time.sleep(2 ** (attempt + 1))
    return None


def _run(todo: list, query, cache: Path, columns: list[str], workers: int, label: str, progress_every: int) -> int:
    """Ask for every item in ``todo`` with ``workers`` threads, appending each answer to ``cache``."""
    cache.parent.mkdir(parents=True, exist_ok=True)
    new_file = not cache.exists() or cache.stat().st_size == 0
    lock, n_ok, n_fail, t0 = threading.Lock(), 0, 0, time.time()
    with open(cache, "a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=columns, delimiter="\t", lineterminator="\n")
        if new_file:
            w.writeheader()
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(query, item) for item in todo]
            for k, f in enumerate(as_completed(futures), 1):
                row = f.result()
                with lock:
                    if row is None:
                        n_fail += 1
                    else:
                        w.writerow(row)
                        fh.flush()
                        n_ok += 1
                if k % progress_every == 0 or k == len(todo):
                    rate = k / max(time.time() - t0, 1e-9)
                    print(
                        f"{label}: {k:,}/{len(todo):,} asked, {n_ok:,} cached, {n_fail:,} failed; "
                        f"{rate:.1f}/s, ~{(len(todo) - k) / max(rate, 1e-9) / 60:.0f} min left",
                        flush=True,
                    )
    return n_fail


def npclassifier(
    smiles: list[str],
    cache: str | Path,
    workers: int = A.NPCLASSIFIER_WORKERS,
    progress_every: int = 500,
    ask: bool = True,
) -> pd.DataFrame:
    """NPClassifier pathway / superclass / class for each SMILES; multi-labels joined by ``NPC_SEP``.

    A SMILES the service answers with no label at a level gets an empty string there (it is cached).
    ``ask=False`` reads the cache only (while another process is filling it).
    """
    cache = Path(cache)
    have = _read_cache(cache, NPC_COLUMNS)
    todo = sorted({s for s in smiles if s} - set(have.smiles))

    def query(smi):
        js = _get(A.NPCLASSIFIER_URL, {"smiles": smi}, A.NPCLASSIFIER_TIMEOUT_S, A.NPCLASSIFIER_RETRIES)
        if js is None:
            return None
        return dict(
            smiles=smi,
            pathway=A.NPC_SEP.join(js.get("pathway_results") or []),
            superclass=A.NPC_SEP.join(js.get("superclass_results") or []),
            **{"class": A.NPC_SEP.join(js.get("class_results") or [])},
            isglycoside=str(js.get("isglycoside", "")),
            queried_utc=_now(),
        )

    if todo and not ask:
        print(f"NPClassifier: {len(have):,} SMILES cached, {len(todo):,} not yet asked (cache read only)")
    elif todo:
        print(f"NPClassifier: {len(have):,} SMILES cached, {len(todo):,} to ask")
        _run(todo, query, cache, NPC_COLUMNS, workers, "NPClassifier", progress_every)
        have = _read_cache(cache, NPC_COLUMNS)
    return have[have.smiles.isin(set(smiles))].drop_duplicates("smiles").reset_index(drop=True)


def gbif_names(
    queries: list[tuple[str, str]],
    cache: str | Path,
    workers: int = A.GBIF_NAME_WORKERS,
    progress_every: int = 2000,
    ask: bool = True,
) -> pd.DataFrame:
    """GBIF backbone classification of each (organism name, printed family) pair (rules in ``constants.annotation``).

    ``query_name`` is 'Genus epithet' or 'Genus' (``species_name``). ``how`` says how it was matched: species, genus +
    family, genus; or 'genus in two kingdoms' / 'not found' (not matched, ranks empty). Cached; a re-run asks only for
    new names.
    """
    cache = Path(cache)
    have = _read_cache(cache, NAME_COLUMNS)
    todo = sorted({(n, f) for n, f in queries if n} - set(zip(have.query_name, have.query_family, strict=False)))

    def row(q, js, how):
        ok = how in A.GBIF_MATCHED_HOW
        return dict(
            query_name=q[0],
            query_family=q[1],
            how=how,
            match_type=js.get("matchType", ""),
            rank=js.get("rank", ""),
            status=js.get("status", ""),
            usage_key=str(js.get("usageKey", "")) if ok else "",
            **{r: (js.get(r) or "") if ok else "" for r in A.GBIF_RANKS},
            species=(js.get("species") or "") if ok else "",
            queried_utc=_now(),
        )

    def query(q):
        name, family = q
        if " " in name:
            js = _get(A.GBIF_MATCH_URL, {"name": name, "strict": "true"}, A.GBIF_TIMEOUT_S, A.GBIF_RETRIES)
            if js is None:
                return None
            if js.get("matchType") == "EXACT" and js.get("rank") in A.GBIF_SPECIES_RANKS:
                return row(q, js, "species")
        js = _get(
            A.GBIF_MATCH_URL,
            {"name": name.split()[0], "rank": "GENUS", "strict": "true", "verbose": "true"},
            A.GBIF_TIMEOUT_S,
            A.GBIF_RETRIES,
        )
        if js is None:
            return None
        cands = [
            c for c in [js, *js.get("alternatives", [])] if c.get("matchType") == "EXACT" and c.get("rank") == "GENUS"
        ]

        def best(cs):
            return sorted(cs, key=lambda c: (c.get("status") != "ACCEPTED", -(c.get("confidence") or 0)))[0]

        fam = A.FAMILY_ALTERNATIVE_NAMES.get(family, family)
        by_family = [c for c in cands if fam and c.get("family") == fam]
        if by_family:
            return row(q, best(by_family), "genus + family")
        if cands and len({c.get("kingdom") for c in cands}) == 1:
            return row(q, best(cands), "genus")
        return row(q, js, "genus in two kingdoms" if cands else "not found")

    if todo and not ask:
        print(f"GBIF names: {len(have):,} cached, {len(todo):,} not yet asked (cache read only)")
    elif todo:
        print(f"GBIF names: {len(have):,} cached, {len(todo):,} to ask")
        _run(todo, query, cache, NAME_COLUMNS, workers, "GBIF names", progress_every)
        have = _read_cache(cache, NAME_COLUMNS)
    return have.drop_duplicates(["query_name", "query_family"]).reset_index(drop=True)


_GENUS = re.compile(r"^[A-Z][a-z]+(?:-[a-z]+)?$")
_FAMILY = re.compile(r"^[A-Z][a-z]+(?:aceae|ae)$")


_QUALIFIERS = {"cf", "aff", "sp", "spp", "ssp", "subsp", "var", "nr", "nov", "gen", "unknown", "unidentified"}


def clean_genus(text: str) -> str:
    """The genus as a GBIF query: first word that is not a qualifier (cf., sp. ...), capitalised;
    anything that is not a Latin genus name -> ''."""
    for word in (text or "").strip().split():
        w = word.strip(".,;:()[]?")
        if w.lower() in _QUALIFIERS or not w:
            continue
        g = w.capitalize()
        return g if _GENUS.match(g) else ""
    return ""


_EPITHET = re.compile(r"^[a-z][a-z-]{2,}$")
_NOT_EPITHET = {
    "sp",
    "spp",
    "ssp",
    "cf",
    "aff",
    "var",
    "subsp",
    "nov",
    "and",
    "et",
    "from",
    "leaves",
    "roots",
    "seeds",
    "bark",
    "stems",
    "fruits",
    "flowers",
    "the",
    "of",
    "extract",
}


def species_name(text: str, genus: str = "", epithet: str = "") -> str:
    """'Genus epithet' (or 'Genus' when no species epithet is printed) as a GBIF query, from a printed organism name or
    from its genus and species columns; '' when no Latin genus is found."""
    words = [w.strip(".,;:()[]?") for w in str(text or "").split()]
    g = clean_genus(genus) or clean_genus(text)
    if not g:
        return ""
    e = str(epithet or "").strip().split()[0].lower() if str(epithet or "").strip() else ""
    if not e:
        rest = (
            words[words.index(next(w for w in words if w.capitalize() == g)) + 1 :]
            if any(w.capitalize() == g for w in words)
            else []
        )
        e = rest[0] if rest else ""
    name = f"{g} {e}" if _EPITHET.match(e) and e not in _NOT_EPITHET else g
    return A.PRINTED_NAME_OVERRIDES.get(name, name)


def clean_family(text: str) -> str:
    """The printed family as a GBIF hint: one capitalised word ending -aceae (or a classic name ending -ae)."""
    f = (text or "").strip().strip(".,;:()[]").capitalize()
    return f if _FAMILY.match(f) else ""
