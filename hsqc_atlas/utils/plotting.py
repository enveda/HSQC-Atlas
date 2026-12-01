"""Manuscript figure style and saving.

Call :func:`use_manuscript_style` once at the top of a notebook, then save
every figure with :func:`save_figure` instead of displaying it inline.
The helpers below the style are taken from the manuscript figure kit; see ``hsqc_atlas.constants.figures``.
"""

from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib import font_manager
from matplotlib.axes import Axes
from matplotlib.colors import to_hex, to_rgb
from matplotlib.figure import Figure
from matplotlib.gridspec import SubplotSpec

from hsqc_atlas.constants import paths
from hsqc_atlas.constants.figures import (
    DPI,
    FIGURE_FORMATS,
    FONT_FAMILY,
    FONT_SIZE,
    JOURNAL_DPI,
    JOURNAL_FIGURES,
    LINE_WIDTH,
    TEXT_COLOR,
    TICK_SIZE,
)


def use_manuscript_style() -> None:
    """Register the bundled fonts and set the kit's font, sizes and line widths, all text black."""
    for ttf in sorted(paths.FONT_DIR.glob("*.ttf")):
        font_manager.fontManager.addfont(str(ttf))
    plt.rcParams.update(
        {
            "font.family": "sans-serif",
            "font.sans-serif": FONT_FAMILY,
            "font.size": FONT_SIZE,
            "axes.titlesize": FONT_SIZE,
            "axes.labelsize": FONT_SIZE,
            "xtick.labelsize": TICK_SIZE,
            "ytick.labelsize": TICK_SIZE,
            "legend.fontsize": TICK_SIZE,
            "legend.frameon": False,
            "legend.handlelength": 1.2,
            "legend.borderaxespad": 0.2,
            "axes.linewidth": LINE_WIDTH,
            "axes.edgecolor": TEXT_COLOR,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.labelpad": 2,
            "axes.titlepad": 3,
            "xtick.major.width": LINE_WIDTH,
            "ytick.major.width": LINE_WIDTH,
            "xtick.major.size": 2,
            "ytick.major.size": 2,
            "xtick.major.pad": 1.5,
            "ytick.major.pad": 1.5,
            "xtick.color": TEXT_COLOR,
            "ytick.color": TEXT_COLOR,
            "text.color": TEXT_COLOR,
            "axes.labelcolor": TEXT_COLOR,
            "axes.titlecolor": TEXT_COLOR,
            "xtick.labelcolor": TEXT_COLOR,
            "ytick.labelcolor": TEXT_COLOR,
            "legend.labelcolor": TEXT_COLOR,
            "lines.linewidth": 0.8,
            "patch.linewidth": LINE_WIDTH,
            "mathtext.default": "regular",
            "pdf.fonttype": 42,  # keep PDF text editable
            "svg.fonttype": "none",
        }
    )


def save_figure(fig: plt.Figure, stem: str | Path, dpi: int | None = None, tight: bool = False) -> list[Path]:
    """Save ``fig`` in each of ``FIGURE_FORMATS`` (PNG only), close it, return the paths.

    The canvas is kept at its set size (the kit's mm widths) unless ``tight`` is given. ``dpi`` None: ``JOURNAL_DPI``
    for a stem in ``JOURNAL_FIGURES``, else ``DPI``.
    """
    stem = Path(stem)
    if dpi is None:
        dpi = JOURNAL_DPI if stem.name in JOURNAL_FIGURES else DPI
    stem.parent.mkdir(parents=True, exist_ok=True)
    written = []
    for ext in FIGURE_FORMATS:
        out = stem.with_suffix(f".{ext}")
        fig.savefig(out, dpi=dpi, bbox_inches="tight" if tight else None)
        written.append(out)
    plt.close(fig)
    return written


# ---------------------------------------------------------------------------
# Kit helpers
# ---------------------------------------------------------------------------
def blend_with_white(color: str, fraction: float) -> str:
    """Return ``color`` mixed with white; ``fraction`` = 0 keeps the colour, 1 gives white."""
    r, g, b = to_rgb(color)
    return to_hex((r + (1 - r) * fraction, g + (1 - g) * fraction, b + (1 - b) * fraction))


def cell_axes(
    fig: Figure,
    spec: SubplotSpec,
    *,
    left: float = 0.0,
    right: float = 0.0,
    bottom: float = 0.0,
    top: float = 0.0,
    **kwargs: object,
) -> Axes:
    """Add axes inside a grid cell, leaving the given fractions of the cell free for tick labels."""
    box = spec.get_position(fig)
    rect = (
        box.x0 + left * box.width,
        box.y0 + bottom * box.height,
        box.width * (1 - left - right),
        box.height * (1 - bottom - top),
    )
    return fig.add_axes(rect, **kwargs)


def format_count(value: float) -> str:
    """Format an integer count with thousands separators (2,170)."""
    return f"{int(round(value)):,}"


def round_to_total(values: pd.Series) -> pd.Series:
    """Whole numbers that add up to the rounded total (largest remainder): shares of a count, rounded one by one, can
    sum to one more or less than the count. Whole-number input is returned unchanged."""
    v = values.astype(float)
    floor = np.floor(v)
    short = int(round(v.sum())) - int(floor.sum())
    order = (v - floor).sort_values(ascending=False, kind="stable").index
    floor[order[:short]] += 1
    return floor.astype(int)


# ---------------------------------------------------------------------------
# Layout in millimetres, shared by the 1_overview figure notebooks
# ---------------------------------------------------------------------------
def axes_mm(fig: Figure, W: float, H: float, left: float, right: float, bottom: float, top: float) -> Axes:
    """Axes placed by margins in mm on a ``W`` x ``H`` mm canvas."""
    return fig.add_axes((left / W, bottom / H, 1 - (left + right) / W, 1 - (bottom + top) / H))


def wrap_note(note: str, W: float) -> str:
    """The note wrapped to a ``W`` mm wide figure at ``NOTE_SIZE`` (``NOTE_CHARS_PER_MM``)."""
    import textwrap

    from hsqc_atlas.constants.figures import NOTE_CHARS_PER_MM

    return textwrap.fill(note, width=int(W * NOTE_CHARS_PER_MM))


def note_lines(note: str, W: float) -> int:
    """Lines the note takes under a ``W`` mm wide figure (``wrap_note``); each is ``NOTE_LINE_MM`` high."""
    return wrap_note(note, W).count("\n") + 1 if note else 0


def text_mm(strings: list[str], size: float, bold: bool = False) -> list[float]:
    """Printed width of each string at ``size`` pt, in mm."""
    f = plt.figure()
    r = f.canvas.get_renderer()
    w = [
        f.text(0, 0, s, fontsize=size, fontweight="bold" if bold else "normal").get_window_extent(r).width
        / f.dpi
        * 25.4
        for s in strings
    ]
    plt.close(f)
    return w


def check_inside(fig: Figure, stem: str) -> list[str]:
    """Texts that run off the canvas (printed as a warning); tick labels beyond the axis limits are not drawn and
    are skipped."""
    import matplotlib

    if not hasattr(fig.canvas, "get_renderer"):  # headless run (nbconvert): give the figure an Agg canvas first
        from matplotlib.backends.backend_agg import FigureCanvasAgg

        FigureCanvasAgg(fig)
    fig.draw_without_rendering()  # axis labels and legends get their positions at draw time
    r, box, off, hidden = fig.canvas.get_renderer(), fig.bbox, [], set()
    for a in fig.axes:
        for axis, lim in ((a.xaxis, a.get_xlim()), (a.yaxis, a.get_ylim())):
            for tick in axis.get_major_ticks():
                if not min(lim) - 1e-9 <= tick.get_loc() <= max(lim) + 1e-9:
                    hidden |= {id(tick.label1), id(tick.label2)}
    for t in fig.findobj(matplotlib.text.Text):
        if t.get_text().strip() and t.get_visible() and id(t) not in hidden:
            e = t.get_window_extent(r)
            if e.x0 < box.x0 - 0.5 or e.y0 < box.y0 - 0.5 or e.x1 > box.x1 + 0.5 or e.y1 > box.y1 + 0.5:
                off.append(t.get_text()[:40])
    if off:
        print(f"WARNING {stem}: {len(off)} text(s) off the canvas: {off[:5]}")
    return off
