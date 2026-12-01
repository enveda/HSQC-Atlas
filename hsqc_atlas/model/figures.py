"""The figure of the model section of the HSQC-Atlas paper.

It is drawn from ``summary.csv`` and the per-query tables that ``paper_section.build_summary`` writes, and from
nothing else. Palette and style follow the other figures of the paper: magenta for measured data,
grey for simulated data and chance, teal, purple and orange for peak matching, the fingerprint model and the combined
ranking; Lato; bold panel letters; no top or right axis line; the value written at each bar.

matplotlib is imported when a figure is drawn.
"""

import logging
from pathlib import Path

import numpy as np
import pandas as pd

from hsqc_atlas.model import paths
from hsqc_atlas.model.dereplicate import NOT_FOUND
from hsqc_atlas.model.paper_section import CHANCE, RANKERS, SUMMARY_NAME, TABLES_FOLDER

LOGGER = logging.getLogger(__name__)

#: Full colour and its two lighter steps (top-5 and top-10 of a bar), as read from the paper's figures.
MAGENTA = ("#C577A0", "#DEB3CB", "#F0DDE7")
GREY = ("#AFAFAF", "#CACACA", "#E4E4E4")
TEAL = ("#77ACA2", "#B3D1CC", "#DAE9E6")
PURPLE = ("#8B71AA", "#BFB1D0", "#E0D9E8")
ORANGE = ("#D69C68", "#E8C8AA", "#F4E4D5")
#: Dark to light, for the legend boxes that say which step of a bar is top-1, top-5 and top-10 whatever its colour.
DEPTH = ("#6F6F6F", "#ABABAB", "#DCDCDC")
FONT_FOLDER = "fonts/lato"  # under the data root; `Lato-Regular.ttf` and `Lato-Bold.ttf` of Google Fonts
#: The paper's ranking: corrected simulated references and measured ones with an offset on their
#: distance, fine-tuned model.
PAPER_ROW = "ft_paper"
#: What the queries of a split are, for the panel titles and labels.
QUERY_NAMES = {
    "val_scaffold": "New scaffolds",
    "test_scaffold": "New scaffolds",
    "test_random": "New compounds",
}


class MissingFigureDataError(KeyError):
    """A panel asks for a row, ranker or mass setting that the summary does not hold."""


class Section:
    """The stored numbers of the section for one way the mass is known."""

    def __init__(self, folder: Path, formula_source: str = "exact") -> None:
        self.folder = folder
        self.formula_source = formula_source
        summary = pd.read_csv(folder / SUMMARY_NAME)
        self.summary = summary[summary["formula_source"] == formula_source].set_index(["id", "ranker"])
        if self.summary.empty:
            raise MissingFigureDataError(f"{folder / SUMMARY_NAME} has no row for the mass setting {formula_source!r}")

    def has(self, row: str) -> bool:
        return row in self.summary.index.get_level_values("id")

    def value(self, row: str, ranker: str, k: int = 1, column: str = "") -> float:
        """Top-k of one row and ranker in percent; ``column`` reads another column of the summary instead."""
        try:
            found = self.summary.loc[(row, ranker), column or f"top{k}"]
        except KeyError as error:
            raise MissingFigureDataError(f"the summary has no row {row!r} with the ranker {ranker!r}") from error
        return float(found) if column else 100.0 * float(found)

    def top_k(self, row: str, ranker: str) -> tuple[float, float, float]:
        return self.value(row, ranker, 1), self.value(row, ranker, 5), self.value(row, ranker, 10)

    @property
    def queries(self) -> str:
        """What the queries of the section's main rows are, by their split (``QUERY_NAMES``)."""
        return QUERY_NAMES[str(self.tag("ft_sim_corr", "split"))]

    def n(self, row: str) -> int:
        return int(self.summary.xs(row, level="id")["n"].iloc[0])

    def tag(self, row: str, name: str) -> object:
        return self.summary.xs(row, level="id")[name].iloc[0]

    def curve(self, row: str, ranker: str, ks: range) -> list[float]:
        """Top-k in percent for every k of ``ks``, from the per-query table of a row.

        Raises:
            MissingFigureDataError: for a row that is not in the summary; a table left over from an earlier
                manifest is not read.
        """
        if not self.has(row):
            raise MissingFigureDataError(f"the summary has no row {row!r}")
        table = pd.read_parquet(self.folder / TABLES_FOLDER / f"{row}.parquet")
        table = table[table["formula_source"] == self.formula_source]
        if ranker == CHANCE:
            candidates = table["n_candidates"].to_numpy(dtype=np.float64)
            return [100.0 * float(np.minimum(1.0, k / np.maximum(candidates, 1.0)).mean()) for k in ks]
        rank = table[RANKERS[ranker]].to_numpy()
        return [100.0 * float(((rank != NOT_FOUND) & (rank < k)).mean()) for k in ks]


def use_paper_style() -> str:
    """Set the matplotlib defaults of the paper's figures and return the font family in use.

    Lato is read from ``<data root>/fonts/lato`` when its files are there; otherwise the default sans-serif is
    used and a warning says so, because the figure then does not match the others.
    """
    import matplotlib
    from matplotlib import font_manager

    family = "DejaVu Sans"
    folder = paths.data_root() / FONT_FOLDER
    files = sorted(folder.glob("Lato-*.ttf")) if folder.is_dir() else []
    for file in files:
        font_manager.fontManager.addfont(str(file))
    if files:
        family = "Lato"
    else:
        LOGGER.warning("no Lato font files in %s; the figure is drawn with %s", folder, family)
    matplotlib.rcParams.update(
        {
            "font.family": family,
            "font.size": 10.5,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.linewidth": 0.8,
            "axes.labelsize": 11.5,
            "xtick.labelsize": 10.5,
            "ytick.labelsize": 10.5,
            "legend.frameon": False,
            "legend.fontsize": 10.5,
            "legend.handlelength": 0.9,
            "legend.handleheight": 0.9,
            "pdf.fonttype": 42,
            "svg.fonttype": "none",
            "figure.dpi": 150,
            "savefig.dpi": 300,
        }
    )
    return family


def _panel_letter(axis, letter: str) -> None:
    """The panel letter, lower case and bold, above the left edge of the panel."""
    axis.text(
        -0.02, 1.05, letter.lower(), transform=axis.transAxes, fontsize=21, fontweight="bold", ha="right", va="bottom"
    )


def _depth_legend(axis, ks: tuple[int, ...], **placement) -> None:
    """Boxes from dark to light that name the steps of a bar: top-1, top-5 and, with three steps, top-10."""
    from matplotlib.patches import Patch

    handles = [Patch(color=DEPTH[i], label=f"Top-{k}") for i, k in enumerate(ks)]
    legend = axis.legend(handles=handles, **placement)
    axis.add_artist(legend)


def _tiered_bars(axis, labels: list[str], values: list[tuple[float, float, float]], colours: list[tuple]) -> None:
    """Horizontal bars in three steps of one colour for top-1, top-5 and top-10, with the three numbers."""
    positions = np.arange(len(labels))[::-1]
    for position, (top1, top5, top10), colour in zip(positions, values, colours, strict=True):
        axis.barh(position, top10, color=colour[2], height=0.68)
        axis.barh(position, top5, color=colour[1], height=0.68)
        axis.barh(position, top1, color=colour[0], height=0.68)
        axis.text(top10 + 1.5, position, f"{top1:.0f} / {top5:.0f} / {top10:.0f}", va="center", ha="left")
    axis.set_yticks(positions, labels)
    axis.tick_params(axis="y", length=0)
    axis.set_xlim(0, 128)  # room right of 100 for the three numbers
    axis.set_xticks([0, 25, 50, 75, 100])
    axis.spines["bottom"].set_bounds(0, 100)
    axis.set_xlabel("Top-k accuracy (%)", x=100 / 128 / 2)
    # A band above the first bar holds the legend, inside the axes, so it never meets the panel title.
    axis.set_ylim(-0.55, len(labels) - 0.45 + 0.55)
    axis.spines["left"].set_bounds(-0.55, len(labels) - 0.45)
    _depth_legend(
        axis, (1, 5, 10), loc="upper left", bbox_to_anchor=(0.0, 1.02), ncols=3, borderaxespad=0.0, columnspacing=1.0
    )


def _spread_labels(values: list[float], gap: float) -> list[float]:
    """Heights for the labels of ``values`` so that no two are closer than ``gap``, each as near its value as
    the others allow, in the order given."""
    order = np.argsort(values)
    placed = np.array(values, dtype=np.float64)[order]
    for i in range(1, len(placed)):
        placed[i] = max(placed[i], placed[i - 1] + gap)
    shift = (np.array(values)[order] - placed).mean()
    out = np.empty(len(values))
    out[order] = placed + shift
    return out.tolist()


def panel_top_k(axis, section: Section) -> None:
    """A: top-k accuracy for k from 1 to 10, the Hungarian distance against simulated spectra and the full ranking.
    The Hungarian distance (our peak matching) is drawn without the shift correction, so that it uses no
    experimental spectrum. Higher is better. The axis starts at 80%."""
    ks = range(1, 11)
    lines = [
        ("Combined model", PAPER_ROW, "combined", ORANGE[0]),
        ("Hungarian distance, simulated spectra", "ft_sim_raw", "peak matching", TEAL[0]),
    ]
    curves = [section.curve(row, ranker, ks) for _, row, ranker, _ in lines]
    for (label, _, _, colour), y in zip(lines, curves, strict=True):
        axis.plot(list(ks), y, color=colour, marker="o", markersize=4.5, linewidth=1.8, label=label)
    for end, position, align in ((0, 0.72, "right"), (-1, 10.28, "left")):
        values = [curve[end] for curve in curves]
        heights = _spread_labels(values, 1.15)
        for value, height, (_, _, _, colour) in zip(values, heights, lines, strict=True):
            axis.text(position, height, f"{value:.1f}", va="center", ha=align, color=colour, fontweight="bold")
    axis.set_xlim(-0.2, 11.4)
    axis.set_xticks([1, 3, 5, 10])
    axis.set_ylim(80, 100.6)
    axis.set_yticks([80, 85, 90, 95, 100])
    axis.set_xlabel("k")
    axis.set_ylabel(f"Top-k accuracy (%), {section.queries.lower()} (n = {section.n(PAPER_ROW):,})")
    axis.legend(loc="lower right", borderaxespad=0.3)
    _panel_letter(axis, "A")


def panel_known(axis, section: Section) -> None:
    """B: a compound that is in the literature data, from simulated spectra alone to the full ranking: the
    Hungarian distance against simulated spectra (grey), then the three uses of the experimental spectra, added
    one after the other (magenta)."""
    rows = [
        ("Hungarian distance, simulated spectra", section.top_k("known_sim_raw", "peak matching"), GREY),
        ("+ shift correction", section.top_k("known_sim_corr", "peak matching"), MAGENTA),
        ("+ fingerprint model", section.top_k("known_sim_corr", "combined"), MAGENTA),
        ("+ experimental references", section.top_k("known_paper", "combined"), MAGENTA),
    ]
    _tiered_bars(axis, [r[0] for r in rows], [r[1] for r in rows], [r[2] for r in rows])
    axis.set_xlabel(f"Top-k accuracy (%), known compounds (n = {section.n('known_paper'):,})", x=100 / 128 / 2)
    _panel_letter(axis, "B")


def panel_learning(axis, section: Section) -> None:
    """C: the fingerprint model against the number of measured training spectra, top-1 and top-5."""
    points = [("pretrain_sim_raw", 0.0)] + [
        (row, float(section.tag(row, "training_spectra")))
        for row in ("frac12_sim_corr", "frac25_sim_corr", "frac50_sim_corr", "ft_sim_corr")
    ]
    x = [spectra / 1000.0 for _, spectra in points]
    ranker = "fingerprint model"
    for k, colour, label in ((5, PURPLE[1], "Top-5"), (1, PURPLE[0], "Top-1")):
        y = [section.value(row, ranker, k) for row, _ in points]
        axis.plot(x, y, color=colour, marker="o", markersize=5.5, linewidth=1.8, label=label)
        axis.text(x[0] - 0.6, y[0], f"{y[0]:.0f}", va="center", ha="right")
        axis.text(x[-1] + 0.6, y[-1], f"{y[-1]:.0f}", va="center", ha="left")
        # The run without simulated pretraining, at the same number of measured spectra.
        axis.plot(
            float(section.tag("scratch_sim_corr", "training_spectra")) / 1000.0,
            section.value("scratch_sim_corr", ranker, k),
            marker="s",
            markersize=7,
            markerfacecolor="white",
            markeredgecolor=colour,
            markeredgewidth=1.6,
            linestyle="none",
            label="No simulated pretraining" if k == 1 else None,
        )
    axis.set_xlim(-2.8, x[-1] + 3)
    axis.set_ylim(0, 100)
    axis.set_yticks([0, 25, 50, 75, 100])
    axis.set_xlabel("Experimental training spectra (thousands)")
    axis.set_ylabel("Top-k accuracy of the fingerprint model (%)")
    axis.legend(loc="lower right", borderaxespad=0.2)
    _panel_letter(axis, "C")


def panel_without_spectrum(axis, section: Section) -> None:
    """D: structures without a simulated spectrum, ranked by the fingerprint model. Peak matching cannot return
    them and is not drawn; the text of the section says so."""
    ks = range(1, 11)
    lines = [
        ("Fingerprint model", "ft_sim_corr", "fingerprint model", PURPLE[0], "-"),
        ("Fingerprint model,\nsimulated spectra only", "pretrain_sim_raw", "fingerprint model", PURPLE[1], "-"),
        ("Chance", "ft_sim_corr", CHANCE, GREY[0], "--"),
    ]
    for label, row, ranker, colour, style in lines:
        y = section.curve(row, ranker, ks)
        axis.plot(list(ks), y, color=colour, linestyle=style, marker="o", markersize=4.5, linewidth=1.8)
        axis.text(10.35, y[-1], f"{y[-1]:.0f}  {label}", va="center", ha="left", linespacing=1.1)
    axis.set_xlim(0.5, 17.5)
    axis.set_xticks([1, 3, 5, 10])
    axis.spines["bottom"].set_bounds(0.5, 10.3)
    axis.set_ylim(0, 100)
    axis.set_yticks([0, 25, 50, 75, 100])
    axis.set_xlabel("k", x=5.5 / 17)
    axis.set_ylabel("Top-k accuracy of the fingerprint model (%)")
    _panel_letter(axis, "D")


#: The figure of the section: four panels, each a point the measured data makes.
MAIN_PANELS = (panel_top_k, panel_known, panel_learning, panel_without_spectrum)


def _draw(panels, shape: tuple[int, int], size: tuple[float, float], margins: dict, section: Section, stem: Path):
    from matplotlib import pyplot

    figure, axes = pyplot.subplots(*shape, figsize=size)
    written = []
    try:
        for axis, panel in zip(axes.ravel(), panels, strict=True):
            panel(axis, section)
        figure.subplots_adjust(**margins)
        for suffix in (".png", ".pdf"):
            path = stem.with_suffix(suffix)
            figure.savefig(path)
            written.append(path)
            LOGGER.info("wrote %s", path)
    finally:
        pyplot.close(figure)
    return written


def draw_section_figure(folder: Path, output: Path | None = None, formula_source: str = "exact") -> list[Path]:
    """Draw the figure of the section, as PNG and PDF next to the summary.

    ``figure_model_section`` has the four panels (``output``, without a suffix, replaces the name). With an m/z
    the name ends in the mass setting.

    Raises:
        MissingFigureDataError: when a panel needs a row the summary does not hold; that figure is not saved.
    """
    import matplotlib

    matplotlib.use("Agg")
    use_paper_style()
    section = Section(folder, formula_source)
    suffix = "" if formula_source == "exact" else f"_{formula_source}"
    stem = output or folder / f"figure_model_section{suffix}"
    return _draw(
        MAIN_PANELS,
        (2, 2),
        (12.6, 9.6),
        {"left": 0.085, "right": 0.985, "top": 0.92, "bottom": 0.08, "wspace": 0.62, "hspace": 0.48},
        section,
        stem,
    )
