# HSQC-Atlas: an open database of experimental HSQC NMR spectra of plant natural products

`hsqc-atlas` holds the code behind the HSQC-Atlas study: the notebooks that count, describe and compare the database
and draw its figures, the retrieval benchmark against predicted HSQC spectra, and `hsqc_atlas.model`, a neural model that
ranks candidate structures for an HSQC peak list.

The data needed to reproduce the study can be found on [Zenodo](https://doi.org/10.5281/zenodo.24566285).
Supplementary Table S3, the prompts the pipeline sent to language models, is in
[`supplementary/table_s3/`](supplementary/table_s3/README.md).

## Citation

If you use this code or the database, please cite:

> Sirsha Debnath, Daniel Domingo-Fernández, Shweta Bhandare, Venkat Macherla, Subbaraju Gottumukkala, August Allen,
> Biswapriya B Misra. **HSQC-Atlas: A literature-mined database of experimental HSQC data for plant natural products.**
> ChemRxiv (2026). DOI: [10.26434/chemrxiv.15012960/v1](https://doi.org/10.26434/chemrxiv.15012960/v1).

```bibtex
@article{hsqc_atlas,
  title     = {{HSQC-Atlas}: A literature-mined database of experimental {HSQC} data for plant natural products},
  author    = {Debnath, Sirsha and Domingo-Fern{\'a}ndez, Daniel and Bhandare, Shweta and Macherla, Venkat and
               Gottumukkala, Subbaraju and Allen, August and Misra, Biswapriya B},
  journal   = {ChemRxiv},
  year      = {2026},
  doi       = {10.26434/chemrxiv.15012960/v1},
  url       = {https://doi.org/10.26434/chemrxiv.15012960/v1},
  note      = {Preprint}
}
```

## Methods

HSQC-Atlas collects experimental HSQC peak lists (paired 13C and 1H shifts) with their structures and metadata from the
natural-product literature, through three extraction routes: tables, text and images. Every analysis uses records
from a plant with a GBIF taxon ID, in a journal article with an open licence (CC BY, CC BY-SA, CC BY-ND or CC0);
structures that are not natural products of the plant (synthetic compounds, extraction artefacts the article names,
products of in-vitro enzymatic reactions, mass-spectrometry fragment ions and a few derivatives; listed in
`hsqc_atlas/constants/scope.py`) are left out with their compounds and peak lists; other derivatives an article prepared
from an isolated compound are kept when it reports their HSQC data. A structure is the parent compound: the counter-ion
of a salt is not kept, and a racemate is registered without absolute configuration. After the scope, rows that are not
the article's own cross-peaks are left out as well (`hsqc_atlas/constants/scope.py`: duplicate rows, exchangeable protons
and statistics or solvent lines, shifts outside the C-H range, and the rows the database flags in its `row_flag`
column), and in the released tables a J_Hz cell holding the row's own shift is emptied and spectrometer frequencies are
put in the right column. A structure is a full InChIKey
(stereochemistry included) in every count and comparison; only the retrieval benchmark matches on the InChIKey first
block (the skeleton), so a query counts as found when any stereoisomer of its structure ranks within k.

| Part | What it does |
| --- | --- |
| **Figure 1** | Papers and HSQC pairs per extraction route and their extraction confidence and evidence tier (Sankeys); distinct structures per route; NMR solvent; the plant taxonomy of the sources with the top NP superclasses; overlap with COCONUT (plants only) and the experimental HSQC databases. |
| **External NMR databases** | Structure overlap with the other NMR databases (UpSet plot) and the metadata completeness of the experimental HSQC databases (Supplementary Figure 2). |
| **Retrieval benchmark** | Every experimental peak list is a query against MestReNova-predicted HSQC spectra of the COCONUT plant natural products and the HSQC-Atlas structures, ranked by the Hungarian peak distance of [NMR-Networking](https://github.com/enveda/NMR-Networking) among the candidates within ± 5 ppm of the query structure's mass (the molecular formula gives a similar result); top-k accuracy per route, extraction confidence and NP superclass. |
| **Predicted vs experimental** | Experimental HSQC against the MestReNova prediction of the same structure: peak counts and shift differences, with the retrieval accuracy, in one figure. |
| **Structure model** (`hsqc_atlas.model`) | A set encoder over the HSQC peaks with a fingerprint head, pretrained on predicted spectra of the COCONUT plant molecules and fine-tuned on measured spectra; it ranks a structure library together with peak matching against shift-corrected predicted references, optionally filtered by a molecular formula or an m/z. |

## Requirements

- Python 3.12
- [uv](https://docs.astral.sh/uv/) for environment management
- The model additionally needs PyTorch (a GPU for training; inference runs on CPU)

## Getting Started

```bash
# The analysis notebooks
make project-setup
# or simply
uv sync --all-groups

# Add the structure model (PyTorch)
make model-setup
# or simply
uv sync --all-groups --extra model

# The workflow schematic (1_overview/5) is rendered from HTML with a headless browser, once:
uv run playwright install chromium-headless-shell
```

Download `HSQC-Atlas_v1_reproduce` from Zenodo and unpack it into `data/` (see [Data](#data)).

## Usage

Rank candidate structures for one HSQC peak list (`13C:1H` pairs in ppm) with a trained model:

```bash
uv run hsqc-model predict --run paper_fp_ft_plants_v1 \
    --peaks "19.5:1.07|75.5:4.67|120.2:5.35" --solvent CDCl3 \
    --mz 187.0976 --ion-mode negative
```

It prints the top candidates (`-k` for more) with their peak-matching distance. With `--mz` and `--ion-mode` the library
is restricted to structures whose common adducts fit the mass within `--ppm` (default 5); `--formula C10H16O` restricts it
to one molecular formula instead.

## Explore the database offline

The database opens in a browser from **one HTML file**: no server, no internet, nothing to install to read it.

```bash
uv sync --all-groups                  # once
uv run hsqc-explorer build            # or: make explorer; reads data/zenodo/HSQC-Atlas_v1/, takes about a minute
# -> data/output/explorer/hsqc_atlas_explorer.html (about 5 MB): double-click it, or
open data/output/explorer/hsqc_atlas_explorer.html      # macOS; xdg-open on Linux
```

Needs the Zenodo archive `HSQC-Atlas_v1` unpacked in `data/zenodo/` (see [Data](#data)) and a current Chrome, Edge, Firefox or Safari.

![Browse: search, filter and sort the peak lists](assets/explorer_browse.png)

![A record: structure, HSQC plot and peak table](assets/explorer_record.png)

Search by name, formula, organism, DOI or InChIKey; filter by NPClassifier class, plant family, solvent, journal or
extraction confidence; open a record for its structure, HSQC plot, peaks and article; download the filtered records or
their peaks as CSV; or paste a `13C:1H` peak list to rank the records by the distance of the retrieval benchmark.

A record is one peak list (a row of `spectra.csv`) with its structure, article, plant sources and peaks (the column
meanings are in `hsqc_atlas/constants/zenodo.py`). Every row of the
five tables is kept: confidence, evidence tier and whether there is a structure are facets, not filters. A missing table
or column is reported by the build and on the page's About tab, not fatal. `uv run hsqc-explorer build --sample 400`
(or `make explorer-sample`) writes a small file under 1 MB to `explorer/`, which fits the size rule for committed files.

## Repository structure

```text
hsqc_atlas/            # the Python package
├── constants/             # paths, scope rules, figure style, benchmark settings
├── utils/                 # counting, annotation (GBIF, NPClassifier, PubChem), charts, panels, retrieval benchmark
├── explorer/              # the offline explorer: builder (CLI hsqc-explorer) and the page (web/)
└── model/                 # the structure model: data, network, training, dereplication, paper figure
    └── configs/           # pretraining, fine-tuning and the scored rows of the model figure
notebooks/             # the analysis, run in order (see below)
scripts/               # the peak-list lookup of the retrieval benchmark (hours on many cores); the data release
tests/                 # pytest suite
assets/fonts/          # Liberation Sans, Arial's stand-in (SIL Open Font License)
supplementary/table_s3/ # Supplementary Table S3: the language-model prompts of the pipeline, their tables and SHA-256 sums
data/                  # inputs and intermediates (not git-tracked)
figures/               # the figures (not git-tracked)
```

## Reproducing the study

### Notebooks

Run them in the order below; later notebooks read tables written by earlier ones. Each writes its tables to
`data/output/<folder>/` and its figures to `figures/<folder>/`.

| Notebook | Purpose | Figures |
| --- | --- | --- |
| `1_overview/1_route_counts` | Scope flags; papers, HSQC pairs, compounds and structures per route. | `1_structures_per_route` (Figure 1 c) |
| `1_overview/2_metadata_distributions` | NMR solvent; the plant taxonomy of the sources. | `2_solvent` (1 d), `3_plant_tree` (1 e) |
| `1_overview/3_public_db_overlap` | HSQC-Atlas, COCONUT (plants only) and the experimental HSQC databases. | `4_venn_hsqc_databases` (1 f) |
| `1_overview/4_figure_panel` | Figure 1. | `5_overview_panel`, `6_sankey_papers_confidence` (1 a), `7_sankey_pairs_evidence_tier` (1 b) |
| `1_overview/5_workflow_schematic` | Workflow schematic: literature → three routes → structure and QC → HSQC-Atlas, one example per route. | `8_workflow_schematic` |
| `2_external_nmr_dbs/1_structure_sets` | One structure list per external NMR database. | |
| `2_external_nmr_dbs/2_upset_and_metadata_completeness` | Overlap with the other NMR databases; metadata completeness. | `1_upset_structure_sources`, `2_metadata_completeness` |
| `3_top_n_recovery/1_retrieval_benchmark` | The retrieval benchmark (candidates within ± 5 ppm of the query structure's mass). | `1_top_n_by_route`, `2_top_n_by_confidence`, `3_top_n_by_np_superclass` |
| `3_top_n_recovery/2_retrieval_mass_formula_filter` | The candidate filters compared: none, mass windows (± 0.5 Da, 20, 10, 5 ppm) and the molecular formula. | (tables `2_counts.tsv`, `2_recovery_filtered.tsv`) |
| `4_prediction_vs_experiment/1_predicted_vs_experimental` | Predicted against experimental HSQC of the same structures. | `1_peaks_per_compound`, `2_shift_differences` |
| `4_prediction_vs_experiment/2_figure_panel` | The predicted-vs-experimental figure: an example compound, the two figures of `1` (b, c) and the top-k accuracy of `3_top_n_recovery/1` on the same spectra (d, e). | `3_prediction_retrieval_panel` |

The peak-list lookups of the benchmark run before `3_top_n_recovery/1`, in this order:
`uv run python scripts/top_n_recovery/run_lookup.py --subset coconut_atlas_v1` (every library structure scored), then
`uv run python scripts/top_n_recovery/export_coconut_plants_smiles.py` (the SMILES of the reference structures), then
`uv run python scripts/top_n_recovery/run_lookup_filtered.py` (the ranks among the mass- and formula-filtered candidates).

The HSQC-Atlas tables of the Zenodo record (structures, peak lists, HSQC cross-peaks, papers, plant sources) are built
after `1_overview/2` with `uv run python scripts/zenodo/build_release.py`. Each table, its columns and how the tables
join are described in `hsqc_atlas/constants/zenodo.py` (`TABLE_TEXT`, `COLUMN_TEXT`).

### Structure model

Every step is a subcommand of `hsqc-model`; set `HSQC_MODEL_DATA` to the data root of the step.

| Step | Command | Writes |
| --- | --- | --- |
| 0 | `add-atlas-release --release data/zenodo/HSQC-Atlas_v1 [--base <csv>]` | the measured table in `raw/`: one row per HSQC-Atlas peak list with a structure, next to the rows of the other collections when `--base` names their table |
| 1 | `ingest-experimental`, `ingest-simulated` | measured and predicted spectra tables |
| 2 | `build-library`, `split` | structure library with fingerprints; scaffold and random splits |
| 3 | `add-simulated-subset --name coconut_plants --file <list>` | the COCONUT plant molecules used for pretraining |
| 4 | `build-paper-data --source <root>` | the paper's data root: the measured spectra the paper uses, predicted spectra of the plant list and the measured compounds |
| 5 | `build-library`, `build-formulas`, `split`, `fit-noise` | library, formulas, splits and noise model of the paper root |
| 6 | `assign-atoms`, `fit-shift-correction` | the shift correction of the predicted references |
| 7 | `train --config fp_only_plants` | pretraining on predicted spectra (GPU) |
| 8 | `train --config paper_finetune` | fine-tuning on measured spectra |
| 9 | `link-data-root`, `fit-shift-correction` with `--measured-fraction` / `--exclude-source` / `--known-holdout-fraction` | the data roots of the ablations |
| 10 | `paper-score`, `paper-summary`, `paper-figure` | the scored rows of `configs/paper_rows.yaml` (validation), their summary and figure |
| 11 | the same with `--manifest configs/paper_rows_test_scaffold.yaml` (and `..._test_random.yaml`), `paper-score --with-test-splits` | the rows of the test splits; the model figure of the paper is the one of `test_scaffold` |
| 12 | `paper-readouts` | the numbers of the supplementary text and of Supplementary Table 1 (intervals over scaffolds, accuracy by the source of the query and by its closest training compound); `--offset-compounds <csv>` adds the known compounds the offset was not chosen on |
| 13 | `offset-check --run paper_fp_ft_known_holdout_v1` | the known-compound accuracy with the offset chosen on the other half of the queries, in the data root of the known-compound rows (`data/model/paper_known`) |

An ablation is the fine-tune with one setting changed, e.g. `train --config paper_finetune --set run_name=paper_fp_ft_plants_seed1_v1 --set seed=1`;
`hsqc-model <command> --help` lists every option.

The test splits are scored once, after every setting is fixed on the validation rows, and nothing is chosen from them.
Each row file gets its own output folder, and `paper-readouts` finds the test folders by their names:

```bash
uv run hsqc-model paper-score --manifest hsqc_atlas/model/configs/paper_rows_test_scaffold.yaml --with-test-splits
uv run hsqc-model paper-summary --manifest hsqc_atlas/model/configs/paper_rows_test_scaffold.yaml \
    --output data/model/paper_section_test_scaffold
uv run hsqc-model paper-figure --folder data/model/paper_section_test_scaffold
HSQC_MODEL_DATA=data/model/paper uv run hsqc-model paper-readouts --folder data/model/paper_section
HSQC_MODEL_DATA=data/model/paper_known uv run hsqc-model offset-check --run paper_fp_ft_known_holdout_v1
```

### Data

The Zenodo record holds two archives. `HSQC-Atlas_v1` is the database itself: five CSV tables (structures, spectra, HSQC
cross-peaks, papers, plant sources; one header row, several values in a cell joined with ` | `; `J_Hz` keeps the
article's own separators), `README.md` (the tables, their columns and how they join) and `LICENSE.txt` (CC BY-SA 4.0);
the texts come from `hsqc_atlas/constants/zenodo.py`. `HSQC-Atlas_v1_reproduce` holds the inputs of the notebooks and
unpacks into `data/`:

| Path | Contents | Origin |
| --- | --- | --- |
| `data/hsqc_atlas/frozen_v1-2026-11-10/db/` | HSQC-Atlas v1: one folder per extraction route (papers, compounds, HSQC pairs, organisms, acquisition metadata, licences) | this study |
| `data/register/` | DOI, Crossref type and title of each paper | this study, from Crossref |
| `data/structure_recovery/vision_structures.tsv` | structures read from the papers' pages for compounds printed without one | this study |
| `data/public_dbs/HSQC-EXP-DB_2026-11-11/` | the structures (InChIKey) of the experimental HSQC spectra of the other databases, and whether each metadata field is filled | public databases |
| `data/public_dbs/np_dbs_2026-11-05/` | COCONUT 2.0 dumps (structures and organisms, release 2026-11) | [COCONUT](https://coconut.naturalproducts.net) (CC0) |
| `data/mnova/` | MestReNova-predicted HSQC of the HSQC-Atlas structures and of the COCONUT plant natural products | this study |
| `data/output/2_external_nmr_dbs/` | the structure sets of the external NMR databases (`inchikey_by_source.tsv`, `inchikey_funnel.tsv`) | written by `2_external_nmr_dbs/1` |
| `data/output/1_overview/` | GBIF, NPClassifier and PubChem answers and the COCONUT structure keys, as cached look-ups | public web services |
| `data/zenodo/crossref_works.tsv` | the journal of each paper, from the Crossref record of its DOI | this study, from Crossref |

`2_external_nmr_dbs/1` reads the external NMR databases themselves, which are not redistributed: download them into
`data/external_nmr_dbs/` from the sources and versions listed in `hsqc_atlas/constants/external_nmr_dbs.py`, or skip
the notebook and use its two tables from the archive. A look-up missing from a cache is fetched again (no credentials
needed).

The structure model reads its own data root (`HSQC_MODEL_DATA`, see `hsqc_atlas/model/paths.py`). Its `raw/` folder
holds the measured table (step 0 writes it from `data/zenodo/HSQC-Atlas_v1`, with the table of the other collections
when one is given), the predicted library (`hsqc_reference_library*.parquet`), the list of the COCONUT plant molecules
and, to keep the held-out compounds of the paper, `splits_frozen.parquet` and `sim_splits_frozen.parquet`.

## Development

```bash
make test      # uv run pytest -v
make lint      # uv run ruff check .
```

Notebooks are committed with outputs cleared (`nbstripout` pre-commit hook).

## License

Released under the [MIT License](LICENSE). © 2026 Enveda
