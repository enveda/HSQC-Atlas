"""UpSet plots in the HSQC figure-kit style.

Columns are intersections, largest first. ``top`` keeps the largest N (20 for the
external-NMR plots), always including the
"only in the highlighted set" column as the kit does; without ``top`` every
intersection is drawn and long rows wrap into stacked strips. A short row is spread
over the canvas width. Bars are on a log scale with each value printed. One set is
highlighted (this database): pink = structures only in it, light pink = in it and
in at least one other set, dark grey = not in it.

Stacked bars (``categories``): every structure in a column is counted once, in one category,
and the bar is split by colour. The bar's height is still the column total on the log
scale; the split inside it is each category's share of that total (a log axis cannot
stack counts end to end). The set-size bars split the same way (``set_categories``).
A column holding only the highlighted set keeps the plain pink bar.

Layout is in millimetres on a fixed canvas. Every text-bound length (row height,
column pitch, bar heights, header, colour key) follows the kit's text scale
(``TEXT_SCALE`` in ``constants.figures``, 1 when absent), so the plot grows with its text.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
from matplotlib.figure import Figure
from matplotlib.patches import Rectangle
from matplotlib.text import Text
from matplotlib.ticker import NullLocator

from hsqc_atlas.constants import figures as kit
from hsqc_atlas.constants.figures import (
    FIG_WIDTH_MM,
    GREY_DARK,
    GREY_LIGHT,
    GREY_PALE,
    MM,
    NOTE_SIZE,
    PANEL_LETTER_SIZE,
    PANEL_TITLE_SIZE,
    PINK,
    PINK_MID,
    TICK_SIZE,
    UPSET_BAR_MM,
    UPSET_DOT_PT2,
    UPSET_KEY_LEAD,
    UPSET_KEY_ONLY,
    UPSET_PITCH_MAX_MM,
    UPSET_PITCH_MM,
    UPSET_ROW_MM,
    UPSET_SETBAR_MM,
    UPSET_STACK_LABELS,
    UPSET_STRIP_GAP_MM,
    VALUE_SIZE,
)
from hsqc_atlas.utils.plotting import format_count, text_mm

S = getattr(kit, "TEXT_SCALE", 1.0)  # the kit's text scale; every text-bound length below follows it
MARGIN_MM = 2.0  # canvas edge
HEADER_MM = 5.0 * S  # panel letter + title
KEY_ROW_MM = 4.5 * S  # one row of the colour key
KEY_BOX_MM = 2.0 * S  # colour square of the key
KEY_GAP_S = 3.0  # gap between key entries, in S
MATRIX_GAP_MM = 1.0 * S  # between the bars and the dot matrix
VALUE_PAD_MM = 1.5 * S  # room beyond the longest value label
VALUE_FONT = VALUE_SIZE * 0.92  # numbers on the UpSet bars (a little under the kit's bar-value size)
ROW_MM = UPSET_ROW_MM * S
BAR_MM = UPSET_BAR_MM * S
SETBAR_MM = UPSET_SETBAR_MM * (1 + (S - 1) / 2)  # bars grow half as fast as the text, to keep room for the columns
PITCH_MM = UPSET_PITCH_MM * S
PITCH_MAX_MM = UPSET_PITCH_MAX_MM * S
PITCH_MIN_MM = VALUE_FONT * 1.2 * 25.4 / 72 + 0.3 * S  # narrowest column of a top-N row: its rotated value fits
STRIP_GAP_MM = UPSET_STRIP_GAP_MM * S
DOT_PT2 = UPSET_DOT_PT2 * S**2
PT_MM = 25.4 / 72  # one point in mm
NOTE_SPACING = 1.25  # line spacing of the note


def intersections(sets: dict[str, set[str]], categories: dict[str, str] | None = None) -> pd.DataFrame:
    """Exclusive intersections: one row per combination of sets, ``members`` (tuple of bools in the
    order of ``sets``) and ``n``, largest first (ties: fewer sets first). With ``categories`` (structure
    key -> category) one more column per category holds that part of ``n``; a key with no category
    goes to ``"(none)"``."""
    labels = list(sets)
    parts = [pd.DataFrame({"key": list(v), "bit": 1 << i}) for i, v in enumerate(sets.values())]
    mask = pd.concat(parts, ignore_index=True).groupby("key")["bit"].sum()
    counts = mask.value_counts()
    out = pd.DataFrame({"mask": counts.index, "n": counts.to_numpy()})
    out["degree"] = out["mask"].map(lambda m: bin(m).count("1"))
    out = out.sort_values(["n", "degree", "mask"], ascending=[False, True, True], ignore_index=True)
    out["members"] = out["mask"].map(lambda m: tuple(bool(m >> i & 1) for i in range(len(labels))))
    cols = ["members", "n", "degree"]
    if categories is not None:
        cat = mask.index.to_series().map(categories).fillna("(none)")
        by = pd.crosstab(mask.to_numpy(), cat.to_numpy())
        for c in by.columns:
            out[c] = out["mask"].map(by[c]).fillna(0).astype(int)
        cols += list(by.columns)
    return out[cols]


def shown(
    sets: dict[str, set[str]], highlight: str, top: int | None, categories: dict[str, str] | None = None
) -> pd.DataFrame:
    """Every intersection with ``shown`` = drawn: the ``top`` largest, the highlight-only column
    swapped in for the last one when it is not among them (kit rule); all of them when ``top`` is None."""
    table = intersections(sets, categories)
    hi = list(sets).index(highlight)
    only = table["members"].map(lambda m: m[hi] and sum(m) == 1)
    keep = pd.Series(top is None or table.index < top, index=table.index)
    if top is not None and only.any() and not (keep & only).any():
        keep.loc[top - 1] = False
        keep |= only
    return table.assign(shown=keep)


def key_entries(highlight: str, category_colors: dict[str, str] | None = None) -> list[tuple[str | None, str]]:
    """(colour, text) of the colour key: the kit's three (plain plot) or pink, a lead-in (colour None: plain text that
    starts a new row) and one short name per category (stacked)."""
    if category_colors:
        lead = [(None, UPSET_KEY_LEAD)] if UPSET_KEY_LEAD else []
        return [(PINK, UPSET_KEY_ONLY.format(highlight=highlight)), *lead] + [
            (c, UPSET_STACK_LABELS.get(k, k)) for k, c in category_colors.items()
        ]
    return [
        (PINK, f"only in {highlight}"),
        (PINK_MID, f"in {highlight} and other sources"),
        (GREY_DARK, f"not in {highlight}"),
    ]


def _key(entries: list[tuple[str | None, str]], width_mm: float) -> list[tuple[str | None, str, float, int]]:
    """Colour key entries (colour, text, x mm, row), wrapped onto more rows when wider than the canvas."""
    out, x0 = [], MARGIN_MM + 3.4 * S
    x, row = x0, 0
    for (color, text), w in zip(entries, text_mm([t for _, t in entries], TICK_SIZE), strict=False):
        span = w if color is None else KEY_BOX_MM + 0.6 * S + w
        if (color is None or x + span > width_mm - MARGIN_MM) and x > x0:
            x, row = x0, row + 1
        out.append((color, text, x, row))
        x += span + (1.5 if color is None else KEY_GAP_S) * S  # a lead-in sits close to its first entry
    return out


def _geometry(
    sets: dict[str, set[str]], entries: list[tuple[str, str]], width_mm: float, n_cols: int, header: bool = True
) -> dict:
    labels = list(sets)
    label_mm = max(text_mm(labels, TICK_SIZE)) + 1.5 * S
    x0 = MARGIN_MM + SETBAR_MM + label_mm + 1.0 * S
    room = width_mm - x0 - MARGIN_MM
    if n_cols <= room // PITCH_MIN_MM:  # one row: spread over the width
        per_strip, pitch = n_cols, min(PITCH_MAX_MM, room / n_cols)
    else:  # wrapped strips at the standard pitch
        per_strip, pitch = int(room // PITCH_MM), PITCH_MM
    n_strips = math.ceil(n_cols / per_strip)
    matrix_mm = len(labels) * ROW_MM
    strip_mm = BAR_MM + MATRIX_GAP_MM + matrix_mm
    key_mm = (max(r for *_, r in _key(entries, width_mm)) + 1) * KEY_ROW_MM
    header_mm = HEADER_MM if header else 0.0
    height = header_mm + key_mm + n_strips * strip_mm + (n_strips - 1) * STRIP_GAP_MM
    return dict(
        header_mm=header_mm,
        x0=x0,
        per_strip=per_strip,
        pitch=pitch,
        n_strips=n_strips,
        matrix_mm=matrix_mm,
        strip_mm=strip_mm,
        key_mm=key_mm,
        height=height,
    )


def wrap(note: str, width_mm: float) -> list[str]:
    """The note as lines that fit ``width_mm`` at ``NOTE_SIZE`` (each line measured as printed)."""
    words = note.split()
    widths = text_mm(words + ["a b"], NOTE_SIZE)
    space = widths[-1] - 2 * text_mm(["a"], NOTE_SIZE)[0]
    room = (width_mm - 2 * MARGIN_MM) * 0.98
    lines, line, used = [], [], 0.0
    for word, w in zip(words, widths, strict=False):
        extra = w + (space if line else 0)
        if line and used + extra > room:
            lines.append(" ".join(line))
            line, used = [word], w
        else:
            line.append(word)
            used += extra
    if line:
        lines.append(" ".join(line))
    return lines


def note_height(note: str, width_mm: float) -> float:
    # matplotlib's line height is 1.2 x the font size, times the line spacing
    return len(wrap(note, width_mm)) * NOTE_SIZE * 1.2 * NOTE_SPACING * PT_MM + 2.0 * S


def upset_height(
    sets: dict[str, set[str]],
    highlight: str,
    note: str = "",
    top: int | None = None,
    width_mm: float = FIG_WIDTH_MM,
    category_colors: dict[str, str] | None = None,
    header: bool = True,
) -> float:
    """Canvas height (mm) for one UpSet panel and its note; ``header`` False: no letter and title row."""
    n_cols = int(shown(sets, highlight, top)["shown"].sum())
    g = _geometry(sets, key_entries(highlight, category_colors), width_mm, n_cols, header)
    return g["height"] + (note_height(note, width_mm) if note else 0) + 2 * MARGIN_MM


def _axes(fig: Figure, W: float, H: float, x: float, y_top: float, w: float, h: float):
    """Axes at ``x`` mm from the left and ``y_top`` mm from the top, ``w`` x ``h`` mm."""
    return fig.add_axes((x / W, 1 - (y_top + h) / H, w / W, h / H))


def _log_top(value: float, length_mm: float, size: float, low: float = 0.7) -> float:
    """Log-axis end that leaves room for ``value``'s printed label beyond the longest bar."""
    fill = 1 - (text_mm([format_count(value)], size)[0] + VALUE_PAD_MM) / length_mm
    return 10 ** (math.log10(low) + (math.log10(value) - math.log10(low)) / fill)


def _decades(top: float) -> list[float]:
    return [10.0**k for k in range(int(math.floor(math.log10(top))) + 1)]


def _log_segments(total: float, parts: list[int], low: float) -> list[tuple[float, float]]:
    """(bottom, top) of each part of a bar from ``low`` to ``total`` on a log axis, each part's
    length its share of the whole; the parts must sum to ``total``."""
    if sum(parts) != total:
        raise ValueError(f"parts {parts} do not sum to the bar total {total}")
    out, done = [], 0
    for p in parts:
        b = low * (total / low) ** (done / total)
        done += p
        out.append((b, low * (total / low) ** (done / total)))
    return out


def overlaps(fig: Figure) -> list[tuple[str, str]]:
    """Pairs of visible texts whose boxes overlap (tick labels outside the axis limits skipped)."""
    fig.draw_without_rendering()
    r = fig.canvas.get_renderer()
    hidden = set()
    for a in fig.axes:
        for axis, lim in ((a.xaxis, a.get_xlim()), (a.yaxis, a.get_ylim())):
            for tick in axis.get_major_ticks():
                if not min(lim) - 1e-9 <= tick.get_loc() <= max(lim) + 1e-9:
                    hidden |= {id(tick.label1), id(tick.label2)}
    boxes = [
        (t.get_text()[:30], t.get_window_extent(r))
        for t in fig.findobj(Text)
        if t.get_text().strip() and t.get_visible() and id(t) not in hidden
    ]
    out = []
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            a, b = boxes[i][1], boxes[j][1]
            if a.x0 < b.x1 - 0.5 and b.x0 < a.x1 - 0.5 and a.y0 < b.y1 - 0.5 and b.y0 < a.y1 - 0.5:
                out.append((boxes[i][0], boxes[j][0]))
    return out


def draw_upset(
    fig: Figure,
    sets: dict[str, set[str]],
    highlight: str,
    letter: str,
    title: str,
    *,
    y_top: float = MARGIN_MM,
    note: str = "",
    top: int | None = None,
    categories: dict[str, str] | None = None,
    category_colors: dict[str, str] | None = None,
    set_categories: dict[str, dict[str, str]] | None = None,
) -> pd.DataFrame:
    """Draw one UpSet panel from ``y_top`` mm down; returns every intersection (``shown`` = drawn).

    Stacked bars: ``categories`` (structure key -> category) splits every column that is not
    highlight-only, in the order of ``category_colors`` (category -> colour, bottom first);
    ``set_categories`` (set label -> structure key -> category) splits the set-size bars of the
    sets other than ``highlight``. Every structure of a split bar must have a category."""
    W, H = (v / MM for v in fig.get_size_inches())
    stacked = categories is not None
    if stacked and not category_colors:
        raise ValueError("category_colors is needed with categories")
    order = list(category_colors) if stacked else []
    full = shown(sets, highlight, top, categories)
    table = full[full["shown"]].reset_index(drop=True)
    entries = key_entries(highlight, category_colors if stacked else None)
    header = bool(letter or title)  # no letter and no title: no header row
    g = _geometry(sets, entries, W, len(table), header)
    labels = list(sets)
    hi = labels.index(highlight)

    # header and colour key
    if header:
        fig.text(MARGIN_MM / W, 1 - (y_top + 3.6 * S) / H, letter, fontsize=PANEL_LETTER_SIZE, fontweight="bold")
        fig.text((MARGIN_MM + 3.4 * S) / W, 1 - (y_top + 3.5 * S) / H, title, fontsize=PANEL_TITLE_SIZE)
    for color, text, x, row in _key(entries, W):
        y = y_top + g["header_mm"] + row * KEY_ROW_MM + 2.6 * S
        if color is None:  # a lead-in: plain text, no colour square
            fig.text(x / W, 1 - (y - 0.1 * S) / H, text, fontsize=TICK_SIZE, va="bottom")
            continue
        fig.add_artist(
            Rectangle((x / W, 1 - y / H), KEY_BOX_MM / W, KEY_BOX_MM / H, transform=fig.transFigure, color=color, lw=0)
        )
        fig.text((x + KEY_BOX_MM + 0.6 * S) / W, 1 - (y - 0.1 * S) / H, text, fontsize=TICK_SIZE, va="bottom")

    # shared scales
    n_max = table["n"].max()
    log_top = _log_top(n_max, BAR_MM, VALUE_FONT)
    sizes = np.array([len(sets[s]) for s in labels])
    set_top = _log_top(sizes.max(), SETBAR_MM, VALUE_FONT)
    colors = [PINK if (m[hi] and sum(m) == 1) else PINK_MID if m[hi] else GREY_DARK for m in table["members"]]

    y = y_top + g["header_mm"] + g["key_mm"]
    for k in range(g["n_strips"]):
        cols = table.iloc[k * g["per_strip"] : (k + 1) * g["per_strip"]]
        n = len(cols)
        xs = np.arange(n)
        width = n * g["pitch"]

        # intersection bars
        ax = _axes(fig, W, H, g["x0"], y, width, BAR_MM)
        strip_colors = colors[k * g["per_strip"] : k * g["per_strip"] + n]
        for xi, (_, row), color in zip(xs, cols.iterrows(), strip_colors, strict=False):
            only = row["members"][hi] and sum(row["members"]) == 1
            if not stacked or only:
                ax.bar(xi, row["n"], width=0.62, color=color, lw=0)
                continue
            parts = [int(row.get(c, 0)) for c in order]
            for (b, t), c in zip(_log_segments(row["n"], parts, 0.7), order, strict=False):
                if t > b:
                    ax.bar(xi, t - b, bottom=b, width=0.62, color=category_colors[c], lw=0)
        ax.set_yscale("log")
        ax.set_ylim(0.7, log_top)
        ax.set_xlim(-0.5, n - 0.5)
        ticks = _decades(n_max)
        ax.yaxis.set_ticks(ticks, [format_count(t) for t in ticks])
        ax.yaxis.set_minor_locator(NullLocator())
        ax.set_xticks([])
        ax.spines["bottom"].set_visible(False)
        ax.set_ylabel("Structures (log scale)", labelpad=1)
        for xi, v in zip(xs, cols["n"], strict=False):
            ax.text(xi, v * 1.25, format_count(v), rotation=90, ha="center", va="bottom", fontsize=VALUE_FONT)

        # dot matrix
        ym = y + BAR_MM + MATRIX_GAP_MM
        mx = _axes(fig, W, H, g["x0"], ym, width, g["matrix_mm"])
        for j, members in enumerate(cols["members"]):
            rows = [i for i, m in enumerate(members) if m]
            mx.scatter([j] * len(labels), range(len(labels)), s=DOT_PT2, color=GREY_PALE, lw=0, zorder=1)
            if len(rows) > 1:
                mx.plot([j, j], [min(rows), max(rows)], color=GREY_DARK, lw=0.7 * S, zorder=2)
            mx.scatter(
                [j] * len(rows), rows, s=DOT_PT2, lw=0, zorder=3, color=[PINK if i == hi else GREY_DARK for i in rows]
            )
        mx.set_xlim(-0.5, n - 0.5)
        mx.set_ylim(len(labels) - 0.5, -0.5)
        mx.set_yticks(range(len(labels)), labels)
        mx.set_xticks([])
        mx.tick_params(axis="y", length=0, pad=1.5 * S)
        for side in ("left", "bottom", "top", "right"):
            mx.spines[side].set_visible(False)

        # set sizes (first strip)
        if k == 0:
            sx = _axes(fig, W, H, MARGIN_MM, ym, SETBAR_MM, g["matrix_mm"])
            for i, (label, size) in enumerate(zip(labels, sizes, strict=False)):
                if i == hi or not stacked:
                    sx.barh(i, size, height=0.6, lw=0, color=PINK if i == hi else GREY_LIGHT)
                    continue
                cat = pd.Series([set_categories[label][key] for key in sets[label]]) if set_categories else None
                if cat is None:
                    raise ValueError("set_categories is needed with categories")
                parts = [int((cat == c).sum()) for c in order]
                for (b, t), c in zip(_log_segments(int(size), parts, 0.7), order, strict=False):
                    if t > b:
                        sx.barh(i, t - b, left=b, height=0.6, lw=0, color=category_colors[c])
            sx.set_xscale("log")
            sx.set_xlim(set_top, 0.7)
            sx.set_ylim(len(labels) - 0.5, -0.5)
            sx.set_yticks([])
            sx.set_xticks([])
            for side in ("left", "bottom", "top"):
                sx.spines[side].set_visible(False)
            for i, v in enumerate(sizes):
                sx.text(v * 1.2, i, format_count(v), ha="right", va="center", fontsize=VALUE_FONT)
            # two lines: on one line the title runs past the left edge of the canvas
            sx.set_title("Structures\nper source", fontsize=TICK_SIZE, pad=1.5 * S, loc="right")
        y += g["strip_mm"] + STRIP_GAP_MM

    if note:
        y_note = y_top + g["height"] + 1.5 * S
        fig.text(
            MARGIN_MM / W,
            1 - y_note / H,
            "\n".join(wrap(note, W)),
            fontsize=NOTE_SIZE,
            va="top",
            linespacing=NOTE_SPACING,
        )
    return full.assign(
        sources=full["members"].map(lambda m: " + ".join(s for s, x in zip(labels, m, strict=False) if x))
    )
