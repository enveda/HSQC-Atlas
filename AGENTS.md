# AGENTS.md

## What
Code for the HSQC-Atlas study: analysis notebooks over the database (`notebooks/`), the shared package `hsqc_atlas/`
(constants, utilities) and the structure model `hsqc_atlas/model/` (CLI `hsqc-model`). The README describes the
study, the data and the run order.

## How
- Environment: `uv sync --all-groups` (Python 3.12); add `--extra model` for the structure model (PyTorch). The workflow schematic needs `uv run playwright install chromium-headless-shell` once.
  Add packages with `uv add`, never `pip install`.
- Tests: `make test`; lint: `make lint` (ruff B, E, F, I; line length 120).
- Paths come from `hsqc_atlas.constants.paths` (Atlas) and `hsqc_atlas.model.paths` (model, env `HSQC_MODEL_DATA`);
  no absolute paths in code or notebooks.
- Thresholds, tolerances and column lists live in `hsqc_atlas/constants/`, not in notebooks.

## Rules
- Notebooks are numbered and run in order; they read `data/` and write `data/output/` and `figures/` (not in git).
- Notebooks are committed with outputs cleared (nbstripout); no file over 1 MB is committed.
- Every count uses one scope: a plant with a GBIF taxon ID, in a journal article with an open licence
  (`hsqc_atlas/constants/scope.py`); records out of scope are flagged, never deleted. A cross-peak counts only when its compound has a usable
  structure. Structures that are not plant
  natural products (`scope.DISCARDED_STRUCTURES`) are out with their compounds and pairs.
- A structure is a full InChIKey (stereo included) in every count, figure and comparison; only the retrieval
  benchmark (`notebooks/3_top_n_recovery`, top-k accuracy) matches on the InChIKey-14.
- Model selection uses `val_scaffold` only; the test splits are scored once.
