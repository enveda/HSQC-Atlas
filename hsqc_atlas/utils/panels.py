"""Multi-panel figures (``notebooks/1_overview/4``): a strict grid of panels laid out in mm (``grid``, ``cell_axes``,
``check_cells``), and one function per chart type that draws into a given axes. The charts are the ones of
``1_overview/1`` and ``2``, drawn from the numbers tables
those notebooks write, in the figure-kit style (``constants.figures``)."""

from __future__ import annotations

from dataclasses import dataclass

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.patches import Patch
from matplotlib.ticker import FuncFormatter, MaxNLocator

from hsqc_atlas.constants.figures import (
    FONT_SIZE,
    GREY,
    MM,
    NOTE_LINE_MM,
    NOTE_SIZE,
    PANEL_EDGE_MM,
    PANEL_GAP_X_MM,
    PANEL_GAP_Y_MM,
    PANEL_LETTER_SIZE,
    PANEL_TITLE_SIZE,
    SUBSET_TINT,
    TICK_SIZE,
    VALUE_SIZE,
)
from hsqc_atlas.utils.plotting import axes_mm, blend_with_white, format_count, note_lines, text_mm, wrap_note

PT_MM = 25.4 / 72  # mm per point


def title_mm() -> float:
    """Height kept for a figure or panel title at the top."""
    return PANEL_TITLE_SIZE * PT_MM * 1.3 + 2.5


def legend_mm(rows: int = 1) -> float:
    """Height of a legend of ``rows`` rows above the axes."""
    return rows * TICK_SIZE * PT_MM * 1.75 + 1.0 if rows else 0.0


def xaxis_mm() -> float:
    """Height below the axes for the x tick labels and the x label."""
    return (TICK_SIZE + FONT_SIZE) * PT_MM * 1.45 + 2.0


def note_mm(note: str, W: float) -> float:
    return 2.5 + NOTE_LINE_MM * note_lines(note, W) if note else 2.0


def one_figure(
    W: float, plot_h: float, left: float, right: float, title: str, note: str, legend_rows: int = 0, xaxis: bool = True
):
    """A one-panel figure: title at the top (an empty title: no title band), legend room, the axes (``plot_h`` mm
    high), x axis room, the note. Returns fig, ax, the axes width (mm) and the canvas height (mm)."""
    top = (title_mm() if title else 1.0) + legend_mm(legend_rows)
    bottom = (xaxis_mm() if xaxis else 1.0) + note_mm(note, W)
    H = top + plot_h + bottom
    fig = plt.figure(figsize=(W * MM, H * MM))
    ax = axes_mm(fig, W, H, left, right, bottom, top)
    if title:
        fig.text(2 / W, 1 - 1.5 / H, title, fontsize=PANEL_TITLE_SIZE, ha="left", va="top")
    if note:
        fig.text(2 / W, 1.5 / H, wrap_note(note, W), fontsize=NOTE_SIZE, ha="left", va="bottom")
    return fig, ax, W - left - right, H


def pct(v: float, total: float) -> str:
    p = 100 * v / total if total else 0
    return "<0.1%" if 0 < p < 0.05 else f"{p:.1f}%"


@dataclass
class Cell:
    """One panel's designated area (x0, y0, w, h: mm from the canvas's bottom left) and its axes inside it."""

    x0: float
    y0: float
    w: float
    h: float
    ax_left: float
    ax_bottom: float
    ax_w: float
    ax_h: float


def grid(
    W: float,
    ncol: int,
    nrow: int,
    plot_h: float,
    lefts,
    legend_rows: int = 0,
    xaxis: bool = True,
    top: float = 0.0,
    bottom: float = 0.0,
    gap_x: float = PANEL_GAP_X_MM,
    gap_y: float = PANEL_GAP_Y_MM,
) -> tuple[float, list[Cell]]:
    """A strict grid of panels: every cell the same width and height, the same white space between cells
    (``gap_x`` / ``gap_y``), and in every cell the title band, ``legend_rows`` of legend, axes ``plot_h`` mm high and
    the x axis band at the same place. ``lefts`` (one per column, or one for all) = room for the y tick labels, so the
    axes of one column share their left and right edges. ``top`` / ``bottom`` = room above (a figure legend) and below
    (the note). Returns the canvas height (mm) and the cells, read left to right, top to bottom."""
    lefts = list(lefts) if np.iterable(lefts) else [lefts] * ncol
    cw = (W - 2 * PANEL_EDGE_MM - (ncol - 1) * gap_x) / ncol
    foot = xaxis_mm() if xaxis else 1.0
    ch = title_mm() + legend_mm(legend_rows) + plot_h + foot
    H = top + 2 * PANEL_EDGE_MM + nrow * ch + (nrow - 1) * gap_y + bottom
    out = []
    for i in range(nrow):
        y0 = H - top - PANEL_EDGE_MM - (i + 1) * ch - i * gap_y
        for c in range(ncol):
            x0 = PANEL_EDGE_MM + c * (cw + gap_x)
            out.append(Cell(x0, y0, cw, ch, x0 + lefts[c], y0 + foot, cw - lefts[c], plot_h))
    return H, out


def cell_axes(fig, W: float, H: float, cell: Cell, letter: str, title: str, letter_size: float = PANEL_LETTER_SIZE):
    """Bold lowercase panel letter without a full stop ("a") and the title at the top left of ``cell``, both on one
    baseline; the cell's axes (kept on it for ``check_cells``). ``letter`` empty: the title alone (a figure with one
    plot has no panel letter). ``letter_size``: a larger letter for one figure (pt)."""
    base = cell.y0 + cell.h - 0.3 - letter_size * PT_MM * 0.75  # cap height of the letter below the cell top
    label = letter.lower() if letter else ""  # lowercase, no full stop
    t1 = fig.text(cell.x0 / W, base / H, label, fontsize=letter_size, fontweight="bold", ha="left", va="baseline")
    x_title = cell.x0 + (text_mm([label], letter_size, bold=True)[0] + 1.2 if letter else 0)
    t2 = fig.text(x_title / W, base / H, title, fontsize=PANEL_TITLE_SIZE, ha="left", va="baseline")
    ax = fig.add_axes((cell.ax_left / W, cell.ax_bottom / H, cell.ax_w / W, cell.ax_h / H))
    ax._panel_cell = (cell, [t1, t2])
    return ax


def bar_height(n_rows: int, plot_h: float, bar_mm: float) -> float:
    """Bar height in data units (one row = 1) that draws a ``bar_mm`` thick bar in axes ``plot_h`` mm high."""
    return min(0.86, bar_mm * n_rows / plot_h)


def check_cells(fig, stem: str, tol_mm: float = 0.3) -> list[str]:
    """Panels whose drawing (axes, ticks, labels, legend, printed values, letter, title) leaves their cell (printed as a
    warning)."""
    fig.draw_without_rendering()
    r, bad = fig.canvas.get_renderer(), []
    to_mm = 25.4 / fig.dpi
    for ax in fig.axes:
        if not hasattr(ax, "_panel_cell"):
            continue
        cell, texts = ax._panel_cell
        boxes = [ax.get_tightbbox(r)] + [t.get_window_extent(r) for t in texts]
        for b in boxes:
            x0, y0, x1, y1 = b.x0 * to_mm, b.y0 * to_mm, b.x1 * to_mm, b.y1 * to_mm
            if (
                x0 < cell.x0 - tol_mm
                or y0 < cell.y0 - tol_mm
                or x1 > cell.x0 + cell.w + tol_mm
                or y1 > cell.y0 + cell.h + tol_mm
            ):
                bad.append(
                    f"{texts[0].get_text()}: {x0 - cell.x0:+.1f} / {cell.x0 + cell.w - x1:+.1f} mm (left / right), "
                    f"{y0 - cell.y0:+.1f} / {cell.y0 + cell.h - y1:+.1f} mm (bottom / top)"
                )
                break
    if bad:
        print(f"WARNING {stem}: {len(bad)} panel(s) leave their cell: {bad}")
    return bad


def label_width(labels) -> float:
    return max(text_mm([str(x) for x in labels], TICK_SIZE)) + 2


def _room(ax_w: float, xmax: float, value_strings, value_size: float = VALUE_SIZE) -> float:
    """x limit so that the longest value printed at the bar end stays inside the axes."""
    room = max(text_mm(list(value_strings), value_size)) + 1.5
    return xmax * ax_w / (ax_w - room) if ax_w > room + 2 else xmax * 2


def _style(ax, y, labels, ylim=None):
    ax.set_yticks(y, labels)
    ax.tick_params(axis="y", length=0)  # y axis line drawn in black; no tick marks on categories
    if ylim:
        ax.set_ylim(*ylim)


def axis_to_bars(ax, longest: float, xlabel: str | None = None, nbins: int = 4, fmt=None) -> float:
    """One x axis for every horizontal bar chart: the axis line runs from 0
    to the first tick at or after the longest bar (100 for 100 % bars) and stops there, the room beyond it is kept for
    the printed values; ticks only up to that end, four to five of them (``nbins`` = 4 intervals); the x label centred
    under the line. Returns the end."""
    loc = MaxNLocator(nbins, steps=[1, 2, 2.5, 5, 10])
    ticks = [t for t in loc.tick_values(0, longest) if t >= 0]
    end = min(t for t in ticks if t >= longest - 1e-9 * max(1, longest)) if longest > 0 else 1
    ax.set_xticks([t for t in ticks if t <= end])
    if fmt is not None:
        ax.xaxis.set_major_formatter(fmt)
    # the axes end far enough past the line's end for half of the end tick's label (it is centred on the tick)
    lo, hi = ax.get_xlim()
    ax_w = ax.get_position().width * ax.figure.get_figwidth() * 25.4
    half = text_mm([ax.xaxis.get_major_formatter()(end, len(ticks) - 1)], TICK_SIZE)[0] / 2 + 0.3
    need = lo + (end - lo) * ax_w / max(ax_w - half, 1)
    if hi < need:
        hi = need
        ax.set_xlim(lo, hi)
    ax.spines["bottom"].set_bounds(0, end)
    label = xlabel if xlabel is not None else ax.get_xlabel()
    ax.set_xlabel(label, x=(end / 2 - lo) / (hi - lo), ha="center")
    return end


def bars(
    ax, ax_w: float, labels, values, colors, xlabel: str, containing=None, bar_h: float = 0.72, nbins: int = 4
) -> None:
    """Horizontal bars with the count at the bar end; ``containing`` = the set each bar belongs to, drawn behind it in a
    lighter tint with its own count."""
    y = np.arange(len(labels))[::-1]
    top = containing if containing is not None else values
    xlim = _room(ax_w, max(top), [format_count(v) for v in top])
    if containing is not None:
        ax.barh(y, containing, color=[blend_with_white(c, SUBSET_TINT) for c in colors], height=bar_h, lw=0, zorder=1)
        for yi, v in zip(y, containing, strict=False):
            ax.text(v + xlim * 0.012, yi, format_count(v), va="center", fontsize=VALUE_SIZE)
    ax.barh(y, values, color=colors, height=bar_h, lw=0, zorder=2)
    for yi, v in zip(y, values, strict=False):
        ax.text(v + xlim * 0.012, yi, format_count(v), va="center", fontsize=VALUE_SIZE, zorder=4)
    _style(ax, y, labels, (-0.6, len(labels) - 0.4))
    ax.set_xlim(0, xlim)
    axis_to_bars(ax, max(top), xlabel, nbins=nbins, fmt=FuncFormatter(lambda v, _: format_count(v)))


def shares(
    ax,
    counts: pd.DataFrame,
    tiers: list[str],
    row_labels: list[str],
    row_colors: list[str],
    tier_colors=None,
    legend_colors=None,
    legend_cols: int | None = None,
    bar_h: float = 0.66,
    ax_w: float | None = None,
) -> None:
    """One 100 % bar per row, segments = tiers (a lightness ramp of the row colour unless ``tier_colors`` maps a tier
    to a function of the row colour); n at the bar end (outside the axes, or inside them when ``ax_w`` (mm) is given,
    the x axis line then ending at 100 %); legend above."""
    sh = counts.div(counts.sum(axis=1), axis=0) * 100
    y = np.arange(len(sh))[::-1]
    ramp = [0.0, 0.45, 0.75, 0.88, 0.94][: len(tiers)]
    tc = tier_colors or {t: (lambda c, f=f: blend_with_white(c, f)) for t, f in zip(tiers, ramp, strict=False)}
    n_txt = [f"n = {format_count(n)}" for n in counts.sum(axis=1)]
    xlim = _room(ax_w, 100, n_txt) if ax_w else 100
    mm_per_pct = ax.get_position().width * ax.figure.get_figwidth() * 25.4 / xlim
    for yi, (_, row), rc in zip(y, sh.iterrows(), row_colors, strict=False):
        x0 = 0.0
        for t in tiers:
            v = float(row.get(t, 0.0))
            ax.barh(yi, v, left=x0, color=tc[t](rc), height=bar_h, lw=0)
            s = f"{v:.0f}%"
            if v > 0 and v * mm_per_pct >= text_mm([s], VALUE_SIZE)[0] + 1.0:  # printed only where it fits the segment
                ax.text(x0 + v / 2, yi, s, ha="center", va="center", fontsize=VALUE_SIZE)
            x0 += v
    for yi, s in zip(y, n_txt, strict=False):
        ax.text(100 + (xlim * 0.012 if ax_w else 1.5), yi, s, va="center", fontsize=VALUE_SIZE)
    _style(ax, y, row_labels, (-0.6, len(sh) - 0.4))
    ax.set_xlim(0, xlim)
    axis_to_bars(ax, 100, "Share (%)")  # ticks 0, 25, 50, 75, 100; the line ends at 100
    lc = legend_colors or {t: blend_with_white(GREY, f) for t, f in zip(tiers, ramp, strict=False)}
    ax.legend(
        handles=[Patch(color=lc[t], label=t) for t in tiers],
        loc="lower left",
        bbox_to_anchor=(0, 1.0),
        ncol=legend_cols or len(tiers),
        handlelength=0.8,
        handleheight=0.8,
        columnspacing=0.8,
    )


def top_bars(
    ax,
    ax_w: float,
    counts: pd.DataFrame,
    total: float,
    colors,
    xlabel: str,
    legend=None,
    row_colors=None,
    bar_h: float = 0.72,
    nbins: int = 4,
    count_color: str | None = None,
) -> None:
    """The rows of ``counts`` (categories x series) as stacked horizontal bars, x = % of ``total`` (every record with a
    value, drawn or not); 'share (count)' at the bar end, the bracketed count in ``count_color`` when given."""
    tot = counts.sum(axis=1).to_numpy(float)
    y = np.arange(len(counts))[::-1]
    base = np.zeros(len(counts))
    for col, c in zip(counts.columns, colors, strict=False):
        v = 100 * counts[col].to_numpy(float) / total
        ax.barh(y, v, left=base, color=row_colors if row_colors is not None else c, height=bar_h, lw=0)
        base += v
    vals = [f"{pct(v, total)} ({format_count(v)})" for v in tot]
    xlim = _room(ax_w, base.max(), vals)
    for yi, b, s in zip(y, base, vals, strict=False):
        if count_color is None:
            ax.text(b + xlim * 0.012, yi, s, va="center", fontsize=VALUE_SIZE)
            continue
        share, cnt = s.split(" ", 1)
        t = ax.text(b + xlim * 0.012, yi, share, va="center", fontsize=VALUE_SIZE)
        ax.annotate(" " + cnt, xy=(1, 0.5), xycoords=t, va="center", ha="left", fontsize=VALUE_SIZE, color=count_color)
    _style(ax, y, [str(i) for i in counts.index], (-0.6, len(counts) - 0.4))
    ax.set_xlim(0, xlim)
    axis_to_bars(ax, base.max(), xlabel, nbins=nbins, fmt=FuncFormatter(lambda v, _: f"{v:g}"))
    if legend:
        ax.legend(
            handles=legend,
            loc="lower left",
            bbox_to_anchor=(0, 1.0),
            ncol=len(legend),
            handlelength=0.8,
            handleheight=0.8,
            columnspacing=0.8,
        )
