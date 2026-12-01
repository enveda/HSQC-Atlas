"""Venn diagrams, circular tree and Sankey in the figure-kit style (``hsqc_atlas.constants.figures``).

``venn3``: pyvenn's three equal circles (``venn._constants``): areas are not to scale. Overlaps are painted grey (no
blended colours), or, with ``overlaps="mix"``, the circles are translucent and their colours mix where they overlap
(1_overview/3).

``venn3_to_scale``: circle and region areas proportional to the counts, laid out by matplotlib-venn's cost-based
algorithm (Tretyakov, matplotlib-venn 1.1; it minimises the summed |log(1 + target) - log(1 + drawn)| over the seven
regions). Three circles cannot fit every set of seven areas, so the drawn areas are returned next to the true ones.
Counts that do not fit inside their region are printed outside with a leader line.
"""

from __future__ import annotations

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.patches import Circle, Wedge

from hsqc_atlas.constants.figures import (
    GREY,
    GREY_LIGHT,
    LINE_WIDTH,
    NOTE_SIZE,
    SANKEY_ALPHA,
    SANKEY_GAP,
    SANKEY_LABEL_GAP_MM,
    SANKEY_NODE_W,
    SANKEY_TIER_TINTS,
    VALUE_SIZE,
    VENN_ALPHA,
)
from hsqc_atlas.utils.plotting import blend_with_white, format_count, round_to_total, text_mm


def _size_mm(ax, text: str, size: float) -> tuple[float, float]:
    """Width and height of ``text`` at ``size`` pt, unrotated, in mm."""
    t = ax.text(0, 0, text, fontsize=size)
    box = t.get_window_extent(ax.figure.canvas.get_renderer())
    t.remove()
    return box.width / ax.figure.dpi * 25.4, box.height / ax.figure.dpi * 25.4


def _mm_axes(ax) -> None:
    """Data units = mm, origin at the axes centre."""
    pos, fig = ax.get_position(), ax.figure
    w, h = pos.width * fig.get_figwidth() * 25.4, pos.height * fig.get_figheight() * 25.4
    ax.set_xlim(-w / 2, w / 2)
    ax.set_ylim(-h / 2, h / 2)
    ax.set_aspect("equal")
    ax.axis("off")


def _upright(angle: float) -> float:
    """A text rotation turned by 180 degrees when it would read upside down."""
    a = angle % 360
    return a - 180 if 90 < a < 270 else a


_VENN3_IDS = ("100", "010", "110", "001", "101", "011", "111")  # matplotlib-venn's region order


def _text_box(ax, text: str, size: float, x: float, y: float, linespacing: float = 1.1):
    """The box (shapely, mm) of ``text`` centred at (x, y)."""
    from shapely.geometry import box

    t = ax.text(0, 0, text, fontsize=size, linespacing=linespacing)
    bb = t.get_window_extent(ax.figure.canvas.get_renderer())
    t.remove()
    w, h = bb.width / ax.figure.dpi * 25.4, bb.height / ax.figure.dpi * 25.4
    return box(x - w / 2, y - h / 2, x + w / 2, y + h / 2)


def _clear_spot(ax, text, size, start, direction, keep_out, taken, frame, step=0.25, linespacing=1.1, pad=1.5):
    """First centre along ``start`` + t * ``direction`` (t >= 0) where the text box is clear of ``keep_out``, at least
    ``pad`` mm from the ``taken`` boxes and inside ``frame``; None when the ray leaves the frame first."""
    from shapely.geometry import Point

    u = np.asarray(direction, float) / np.hypot(*direction)
    for t in np.arange(0, 200, step):
        x, y = np.asarray(start) + t * u
        b = _text_box(ax, text, size, x, y, linespacing)
        if not frame.contains(Point(x, y)):
            return None
        if frame.contains(b) and not b.intersects(keep_out) and not any(b.distance(o) < pad for o in taken):
            return (x, y), b
    return None


def _discs(c: np.ndarray, r: np.ndarray):
    """The three circles as shapely shapes, their union, and each region's shape by membership string."""
    from shapely.geometry import Point
    from shapely.ops import unary_union

    disc = [Point(*xy).buffer(rad, quad_segs=256) for xy, rad in zip(c, r, strict=False)]
    union = unary_union(disc)
    region = {}
    for logic in _VENN3_IDS:
        g = union
        for k, ch in enumerate(logic):
            g = g.intersection(disc[k]) if ch == "1" else g.difference(disc[k])
        region[logic] = g
    return disc, union, region


def sets_from_regions(regions: dict[str, int]) -> list[set]:
    """Three sets (members: integers) whose seven regions have these counts (``"100"`` ... ``"111"``, first set
    first), to draw a to-scale Venn from a saved region table."""
    sets, k = [set(), set(), set()], 0
    for logic, n in regions.items():
        ids = set(range(k, k + int(n)))
        k += int(n)
        for i, ch in enumerate(logic):
            if ch == "1":
                sets[i] |= ids
    return sets


def venn3_scale_layout(sets: list[set], names: list[str]) -> dict:
    """The to-scale layout of ``venn3_to_scale`` (matplotlib-venn cost-based): ``centres`` and ``radii`` in layout
    units, ``table``, one row per region with its count, its share of all and the share its drawn area takes, and
    ``cost_transform``, the transform of the cost that was kept (see the comment below)."""
    from matplotlib_venn.layout.venn3.cost_based import LayoutAlgorithm

    counts = {}
    for logic in _VENN3_IDS:
        ins = [sets[i] for i in range(3) if logic[i] == "1"]
        outs = [sets[i] for i in range(3) if logic[i] == "0"]
        counts[logic] = len(set.intersection(*ins) - set().union(*outs))
    from matplotlib_venn.layout.venn3.cost_based import WeightedAggregateCost

    sizes, total = [counts[k] for k in _VENN3_IDS], sum(counts.values())
    best = None
    # the cost sums |f(1 + target) - f(1 + drawn)| over the seven regions; the optimiser can stall at its starting
    # layout (circles just touching) with the default f = log, so f = log, identity and sqrt are tried and the layout
    # whose largest region error (drawn share against true share) is smallest is kept
    for transform, f in (("log", np.log1p), ("linear", lambda x: x), ("sqrt", np.sqrt)):
        try:
            lay = LayoutAlgorithm(cost_fn=WeightedAggregateCost(transform_fn=f))(sizes)
        except Exception:  # noqa: BLE001 - a transform the optimiser cannot solve is skipped
            continue
        c = np.array([[p.x, p.y] for p in lay.centers], float)
        r = np.asarray(lay.radii, float)
        _, _, region = _discs(c, r)
        drawn_total = sum(g.area for g in region.values())
        table = pd.DataFrame(
            [
                dict(
                    region=k,
                    **{"in": " & ".join(n for n, b in zip(names, k, strict=False) if b == "1")},
                    structures=counts[k],
                    share_pct=round(100 * counts[k] / total, 2),
                    drawn_pct=round(100 * region[k].area / drawn_total, 2),
                )
                for k in _VENN3_IDS
            ]
        )
        err = float((table.share_pct - table.drawn_pct).abs().max())
        if best is None or err < best[0]:
            best = (err, dict(centres=c, radii=r, table=table, cost_transform=transform))
    return best[1]


def venn3_to_scale(
    ax,
    sets: list[set],
    names: list[str],
    colors: list[str],
    size: float = VALUE_SIZE,
    width_mm: float = 100,
    gap_mm: float = 5,
    name_deg: tuple[float, float, float] | None = None,
    layout: dict | None = None,
    bold: bool = False,
    show: set[str] | None = None,
    lead_color: str = "black",
    offset_mm: tuple[float, float] = (0.0, 0.0),
) -> pd.DataFrame:
    """Three-set Venn with areas to scale (matplotlib-venn cost-based layout, see the module note), translucent
    circles whose colours mix where they overlap. ``ax`` is turned into a mm frame centred on the axes; the circles
    span ``width_mm`` at their widest. Each region's count sits inside its region when the text fits there; otherwise
    outside the circles, ``gap_mm`` clear of them, with a leader line to the region (or, for a region with no drawn
    area, to where its sets meet). Each set is named with its size outside its circle, on the side away from the
    middle of the diagram, or towards ``name_deg`` (degrees, counter-clockwise from 3 o'clock) when given. Leader
    lines do not cross each other or pass near another region's point. ``layout``: a ``venn3_scale_layout`` result
    for these sets, to reuse. ``bold``: every number bold (the counts and each set's n). ``show``: the
    regions ("100", "110" ...) whose count is printed (None: all);
    ``lead_color``: colour of the leader lines and their dots; ``offset_mm``: the circles moved
    off the axes centre by (x, y) mm, to leave room for a name on one side. Returns that layout's region
    table with where each count is printed ("not shown" for a region left out by ``show``)."""
    from shapely.geometry import LineString, Point, box
    from shapely.ops import nearest_points, polylabel

    _mm_axes(ax)
    x0, x1 = ax.get_xlim()
    y0, y1 = ax.get_ylim()
    frame = box(x0, y0, x1, y1)
    weight = "bold" if bold else "normal"
    layout = layout or venn3_scale_layout(sets, names)
    table = layout["table"].copy()
    counts = dict(zip(table.region, table.structures, strict=False))
    c, r = layout["centres"], layout["radii"]
    lo, hi = (c - r[:, None]).min(axis=0), (c + r[:, None]).max(axis=0)
    scale = width_mm / (hi - lo).max()
    c, r = (c - (lo + hi) / 2) * scale + np.asarray(offset_mm), r * scale
    for (x, y), rad, col in zip(c, r, colors, strict=False):
        ax.add_patch(Circle((x, y), rad, facecolor=col, alpha=VENN_ALPHA, edgecolor="none", zorder=1))
    disc, union, region = _discs(c, r)
    mid = np.array(union.centroid.coords[0])
    taken, where, callouts = [], {}, []
    # counts that fit inside their region
    for logic in _VENN3_IDS:
        g = region[logic]
        text = format_count(counts[logic])
        if show is not None and logic not in show:
            where[logic] = "not shown"
            continue
        where[logic] = "outside"
        if g.area > 1e-6:
            part = g if g.geom_type == "Polygon" else max(g.geoms, key=lambda q: q.area)
            p = polylabel(part, tolerance=0.05)
            b = _text_box(ax, text, size, p.x, p.y)
            if b.buffer(0.6).within(g):
                ax.text(p.x, p.y, text, fontsize=size, fontweight=weight, ha="center", va="center", zorder=5)
                taken.append(b)
                where[logic] = "inside"
            else:
                callouts.append((logic, text, np.array([p.x, p.y])))
        else:  # no drawn area: point at where the sets that hold it come closest to leaving the others
            inside = disc[0].union(disc[1]).union(disc[2])
            for k, ch in enumerate(logic):
                if ch == "1":
                    inside = inside.intersection(disc[k])
            outs = [k for k, ch in enumerate(logic) if ch == "0"]
            if outs and not inside.is_empty:
                pts = np.array(inside.exterior.coords)
                depth = np.max([r[k] - np.hypot(*(pts - c[k]).T) for k in outs], axis=0)
                callouts.append((logic, text, pts[np.argmin(depth)]))
            else:  # all three sets, but the circles share no point: where two of them meet closest to the third
                best = None
                for i, j, k in ((0, 1, 2), (0, 2, 1), (1, 2, 0)):
                    pair = disc[i].intersection(disc[j])
                    if pair.is_empty:
                        continue
                    pts = np.array(pair.exterior.coords)
                    d = np.hypot(*(pts - c[k]).T) - r[k]
                    if best is None or d.min() < best[0]:
                        best = (d.min(), pts[np.argmin(d)])
                callouts.append((logic, text, best[1] if best else mid))
    # set names, outside each circle on the side away from the middle
    keep_out = union.buffer(1.5)
    for k in range(3):
        u = c[k] - mid
        pref = np.rad2deg(np.arctan2(u[1], u[0])) if np.hypot(*u) > 0.05 * r[k] else 90.0
        if name_deg is not None:
            pref = name_deg[k]
        text = f"{names[k]}\nn = {format_count(len(sets[k]))}"
        best = None
        # nearest the preferred side, then the shortest way out of the circles; when no spot is clear within 90 degrees
        # of it (a small axes, a set whose circle sits at the frame), every direction
        for devs in (np.arange(-90, 91, 5), np.arange(-180, 180, 5)):
            for dev in devs:
                v = np.array([np.cos(np.deg2rad(pref + dev)), np.sin(np.deg2rad(pref + dev))])
                spot = _clear_spot(ax, text, size, c[k] + r[k] * v, v, keep_out, taken, frame, step=0.5)
                if spot is None:
                    continue
                cost = np.hypot(*(np.array(spot[0]) - c[k])) - r[k] + 0.2 * abs(dev)
                if best is None or cost < best[0]:
                    best = (cost, spot)
            if best is not None:
                break
        if best is None:
            raise ValueError(f"no room for the name of {names[k]}: widen the axes")
        (x, y), b = best[1]
        lines = text.split("\n")
        pitch = (b.bounds[3] - b.bounds[1]) / len(lines)
        for i, ln in enumerate(lines):  # the last line, "n = ...", bold when asked
            ax.text(
                x,
                y + (b.bounds[3] - b.bounds[1]) / 2 - (i + 0.5) * pitch,
                ln,
                fontsize=size,
                ha="center",
                va="center",
                fontweight=weight if i == len(lines) - 1 else "normal",
                zorder=5,
            )
        taken.append(b)
    # counts that do not fit: the shortest clear leader, trying every direction
    keep_out = union.buffer(gap_mm)
    leads = []
    for logic, text, anchor in callouts:
        others = [Point(*a) for lg, _, a in callouts if lg != logic]
        best = None
        for ang in np.arange(0, 360, 5):
            u = np.array([np.cos(np.deg2rad(ang)), np.sin(np.deg2rad(ang))])
            spot = _clear_spot(ax, text, size, anchor, u, keep_out, taken, frame, step=0.5)
            if spot is None:
                continue
            (x, y), b = spot
            end = nearest_points(b, Point(*anchor))[0]
            lead = LineString([anchor, (end.x, end.y)])
            # clear of the other regions' points by 1.5 mm, or by half the way to a point closer than 3 mm (two tiny
            # regions whose points almost touch)
            if (
                any(lead.intersects(o) for o in taken)
                or any(lead.intersects(o) for o in leads)
                or any(lead.distance(o) < min(1.5, 0.5 * o.distance(Point(*anchor))) for o in others)
            ):
                continue
            if best is None or lead.length < best[2].length:
                best = ((x, y), b, lead)
        if best is None:
            raise ValueError(f"no room for the count of region {logic}: widen the axes")
        (x, y), b, lead = best
        ax.text(x, y, text, fontsize=size, fontweight=weight, ha="center", va="center", zorder=5)
        ax.plot(*np.array(lead.coords).T, color=lead_color, lw=LINE_WIDTH, zorder=4, solid_capstyle="butt")
        ax.plot(*anchor, "o", color=lead_color, ms=1.2, zorder=4)
        taken.append(b)
        leads.append(lead)
    table["count_printed"] = table.region.map(where)
    return table


# ---------------------------------------------------------------------------
# Two-set Venn. Same look as the three-set ones: translucent circles
# whose colours mix where they overlap, no outlines, each region's count printed, each set named with its size.
# ---------------------------------------------------------------------------
_VENN2_IDS = ("10", "01", "11")


# ---------------------------------------------------------------------------
# Circular tree: a radial cladogram of a three-level
# hierarchy (NPClassifier pathway > superclass > class), one leaf per class at equal angles, elbow branches (an arc at
# the parent's radius, a radial line to each child) in the colour of the top level, a bar per leaf (log scale) and
# the names written where they fit.
# ---------------------------------------------------------------------------
def radial_tree(
    ax,
    tree: pd.DataFrame,
    levels: list[str],
    colors: dict[str, str],
    radii: tuple[float, float, float],
    bar: tuple[float, float] | None,
    size: float = NOTE_SIZE,
    gaps: tuple[float, float] = (3.0, 1.0),
    lw: float = 0.6,
    ticks: tuple[int, ...] = (10, 100, 1000),
    inner_level: int = 1,
    leaf_lw: float | None = None,
    heat: pd.DataFrame | None = None,
    heat_ring: float = 2.4,
    heat_color: str = "#2B2B2B",
    end_gap_deg: float | None = None,
    ring_label_size: float | None = None,
    heat_min_shade: float = 0.3,
    leaf_min_n: int = 0,
    heat_cmap: str | None = None,
    weight_col: str | None = None,
    min_weight: float = 0.25,
    bar_split: pd.DataFrame | None = None,
    bar_split_colors: dict[str, str] | None = None,
    node_colors: dict[tuple, str] | None = None,
    ring_split: pd.DataFrame | None = None,
    ring_split_colors: dict[str, str] | None = None,
    ring_width: float = 4.0,
    heat_scale: str = "log",
    heat_vmax: float | None = None,
    level1_order: list | None = None,
    inner_names: bool = True,
    leaf_name_r: float | None = None,
    leaf_names_max: int | None = None,
    leaf_names_spread: bool = False,
) -> dict:
    """``tree``: one row per leaf, columns ``levels`` (3) and ``n``. ``weight_col``: a column of ``tree`` that sets
    each leaf's angular width in proportion (never below
    ``min_weight`` of an equal share); None: equal widths. ``bar_split``: a table (index = the leaf's levels, one column
    per category) that divides each leaf's bar into segments in proportion to its columns, coloured by
    ``bar_split_colors`` (a leaf with no category: one grey bar). ``node_colors``: the colour of each branch
    by its own key, ``(level1,)``, ``(level1, level2)`` or ``(level1, level2, leaf)``, falling back to ``colors`` by
    level 1.
    ``ring_split``: a table like ``bar_split`` drawn as one ring of ``ring_width`` mm outside the leaves (or outside the
    heat rings), each leaf's cell divided radially in proportion to its columns (a 100 % stacked bar, no count).
    ``heat_scale`` "linear": the heat cells run from 0 to ``heat_vmax`` (default the largest cell) linearly instead of
    log10(count); ``heat_colorbar(..., scale="linear")`` draws that scale. ``level1_order``: the level-1 groups in this
    order around the circle (e.g. orders grouped by class) instead of largest first; ``inner_names``
    False: no level names inside the tree; ``leaf_name_r``: the radius the
    leaf names start at (default just outside the outermost ring or bar); ``leaf_names_max``: only that many largest
    leaves are named, ties at the last place included (None: every leaf that fits);
    ``leaf_names_spread``: every one of those names is written, pushed apart along the circle just enough not to touch,
    with a thin grey line from its leaf to the name when it moved (so no named leaf loses its name to a neighbour).
    Returns ``spans``: the angular span (min, max,
    mid) of every level-1 and level-2 group. ``radii``: radius (mm) of the level-1 nodes,
    level-2 nodes and leaves (the root is the centre). ``bar``: inner and outer radius of the leaf bars, length
    log10(n + 1) on one scale, with reference circles at ``ticks`` (None: no bars). ``gaps``: empty leaf slots between
    level-1 and between level-2 groups; ``end_gap_deg``: the gap at 12 o'clock (default one level-1 gap). Leaves run
    clockwise from 12 o'clock, largest group first at every level. ``heat``: optional table (index = the leaf's levels,
    one column per ring, values = counts) drawn as rings just outside the leaves, inside out in column order, each cell
    shaded from ``heat_min_shade`` (one structure) to full ``heat_color`` (the largest cell) by log10(count) on one
    scale for all rings (empty cells pale), the rings numbered 1, 2 ... in the
    12 o'clock gap; with ``heat_cmap`` (a matplotlib colour map name) the cells take that map instead, from its start
    (one structure) to its end (the largest cell), and ``heat_colorbar`` draws the scale. Names: the ``inner_level``
    level (0 or 1) along its radius inside the tree, leaves outside the
    bars (or rings), largest first and only for leaves with n >= ``leaf_min_n``, each written only where it clears the
    ones already written and the axes.
    Returns the order, angles, which names were written and the heat scale maximum."""
    from matplotlib.collections import PatchCollection
    from matplotlib.patheffects import withStroke

    _mm_axes(ax)
    x0, x1 = ax.get_xlim()
    y0, y1 = ax.get_ylim()
    l1, l2, l3 = levels
    t = tree[tree.n > 0].copy()
    tot1 = t.groupby(l1).n.sum()
    tot2 = t.groupby([l1, l2]).n.sum()
    t["_t1"], t["_t2"] = t[l1].map(tot1), [tot2[(a, b)] for a, b in zip(t[l1], t[l2], strict=False)]
    if level1_order is not None:
        rank = {g: i for i, g in enumerate(level1_order)}
        t["_t1"] = -t[l1].map(rank).fillna(len(rank))
    t = t.sort_values(["_t1", l1, "_t2", l2, "n", l3], ascending=[False, True, False, True, False, True], kind="stable")
    if weight_col:
        wts = t[weight_col].to_numpy(float)
        wts = np.maximum(min_weight, wts * len(t) / max(wts.sum(), 1e-9))
    else:
        wts = np.ones(len(t))
    slots, pos, prev = 0.0, [], (None, None)
    for w_, a, b in zip(wts, t[l1], t[l2], strict=False):
        if prev[0] is not None:
            slots += gaps[0] if a != prev[0] else gaps[1] if b != prev[1] else 0
        pos.append(slots + w_ / 2)
        slots += w_
        prev = (a, b)
    if end_gap_deg is None:
        step = 360.0 / (slots + gaps[0])
        start = 90.0
    else:
        step = (360.0 - end_gap_deg) / slots
        start = 90.0 - end_gap_deg / 2
    t["ang"] = start - np.asarray(pos) * step
    t["half"] = wts * step / 2  # each leaf's angular half-width
    r1, r2, r3 = radii

    def pol(r, a):
        return r * np.cos(np.deg2rad(a)), r * np.sin(np.deg2rad(a))

    leaf_lw = lw if leaf_lw is None else leaf_lw

    def arc(r, a_from, a_to, col):
        if abs(a_from - a_to) < 1e-9:
            return
        a = np.linspace(a_from, a_to, max(2, int(abs(a_from - a_to) * 4)))
        ax.plot(r * np.cos(np.deg2rad(a)), r * np.sin(np.deg2rad(a)), color=col, lw=lw, solid_capstyle="butt", zorder=2)

    def spoke(ra, rb, a, col, w=lw):
        (xa, ya), (xb, yb) = pol(ra, a), pol(rb, a)
        ax.plot([xa, xb], [ya, yb], color=col, lw=w, solid_capstyle="butt", zorder=2)

    g2 = t.groupby([l1, l2], sort=False).ang.agg(["min", "max"])
    g2["mid"] = (g2["min"] + g2["max"]) / 2
    g1 = g2.groupby(level=0, sort=False).mid.agg(["min", "max"])
    g1["mid"] = (g1["min"] + g1["max"]) / 2

    def ncol(key):
        if node_colors is not None and key in node_colors:
            return node_colors[key]
        return colors.get(key[0], GREY)

    for a, row in g1.iterrows():
        col = ncol((a,))
        spoke(0, r1, row["mid"], col)
        arc(r1, row["min"], row["max"], col)
    for (a, b), row in g2.iterrows():
        col = ncol((a, b))
        spoke(r1, r2, row["mid"], col)
        arc(r2, row["min"], row["max"], col)
    for _, row in t.iterrows():
        spoke(r2, r3, row.ang, ncol((row[l1], row[l2], row[l3])), leaf_lw)
    r_out = r3
    heat_max = None
    if heat is not None:
        h = heat.reindex(pd.MultiIndex.from_frame(t[levels])).fillna(0)
        heat_max = float(heat_vmax if heat_vmax is not None else h.values.max())
        lmax_h = max(np.log10(heat_max), 1e-9)
        cmap = plt.get_cmap(heat_cmap) if heat_cmap else None
        patches, faces = [], []
        for k, colname in enumerate(h.columns):
            ra = r3 + 0.6 + k * heat_ring
            for ang, half, v in zip(t.ang, t.half, h[colname].to_numpy(), strict=False):
                if v <= 0:
                    continue
                patches.append(Wedge((0, 0), ra + heat_ring - 0.15, ang - half, ang + half, width=heat_ring - 0.3))
                f = min(v / heat_max, 1.0) if heat_scale == "linear" else np.log10(v) / lmax_h
                faces.append(
                    cmap(f) if cmap else blend_with_white(heat_color, 1 - (heat_min_shade + (1 - heat_min_shade) * f))
                )
            # the empty ring as a pale band, so every ring reads as one
            ax.add_patch(
                Wedge(
                    (0, 0),
                    ra + heat_ring - 0.15,
                    t.ang.min() - t.half.iloc[-1],
                    t.ang.max() + t.half.iloc[0],
                    width=heat_ring - 0.3,
                    facecolor="#F3F3F3",
                    edgecolor="none",
                    zorder=1,
                )
            )
        ax.add_collection(PatchCollection(patches, facecolors=faces, edgecolors="none", zorder=2))
        lab_size = ring_label_size or size
        for k in range(h.shape[1]):  # ring numbers in the 12 o'clock gap, odd ones left of 12, even ones right
            rm = r3 + 0.6 + (k + 0.5) * heat_ring
            side = 1 if k % 2 == 0 else -1
            xa, ya = pol(rm, 90 + side * 0.5)
            ax.text(xa, ya, str(k + 1), fontsize=lab_size, ha="right" if side > 0 else "left", va="center", zorder=4)
        r_out = r3 + 0.6 + h.shape[1] * heat_ring
    if ring_split is not None:  # one 100 % stacked ring outside the leaves (or the heat rings)
        rs = ring_split.reindex(pd.MultiIndex.from_frame(t[levels])).fillna(0)
        r_in = r_out + 0.6
        for i, (_, row) in enumerate(t.iterrows()):
            shares, r_from = rs.iloc[i], r_in
            a0, a1 = row.ang - row.half, row.ang + row.half
            if shares.sum() <= 0:
                ax.add_patch(
                    Wedge(
                        (0, 0),
                        r_in + ring_width,
                        a0,
                        a1,
                        width=ring_width,
                        facecolor=GREY_LIGHT,
                        edgecolor="none",
                        zorder=2,
                    )
                )
                continue
            for cat, sh in shares.items():
                if sh <= 0:
                    continue
                seg = ring_width * sh / shares.sum()
                ax.add_patch(
                    Wedge(
                        (0, 0),
                        r_from + seg,
                        a0,
                        a1,
                        width=seg,
                        facecolor=(ring_split_colors or {}).get(cat, GREY),
                        edgecolor="none",
                        zorder=2,
                    )
                )
                r_from += seg
        r_out = r_in + ring_width
    lmax = np.log10(t.n.max() + 1)

    def blen(n):
        return (bar[1] - bar[0]) * np.log10(n + 1) / lmax

    if bar is not None:
        split = bar_split.reindex(pd.MultiIndex.from_frame(t[levels])).fillna(0) if bar_split is not None else None
        for i, (_, row) in enumerate(t.iterrows()):
            a0, a1 = row.ang - 0.8 * row.half, row.ang + 0.8 * row.half
            if split is None or split.iloc[i].sum() <= 0:
                ax.add_patch(
                    Wedge(
                        (0, 0),
                        bar[0] + blen(row.n),
                        a0,
                        a1,
                        width=blen(row.n),
                        facecolor=colors.get(row[l1], GREY) if split is None else GREY_LIGHT,
                        edgecolor="none",
                        zorder=2,
                    )
                )
                continue
            shares, r_from, length = split.iloc[i], bar[0], blen(row.n)
            for cat, sh in shares.items():
                if sh <= 0:
                    continue
                seg = length * sh / shares.sum()
                ax.add_patch(
                    Wedge(
                        (0, 0),
                        r_from + seg,
                        a0,
                        a1,
                        width=seg,
                        facecolor=(bar_split_colors or {}).get(cat, GREY),
                        edgecolor="none",
                        zorder=2,
                    )
                )
                r_from += seg
        for k in ticks:  # reference circles of the bar scale, labelled at 12 o'clock in the gap before the first leaf
            if k <= t.n.max():
                ax.add_patch(Circle((0, 0), bar[0] + blen(k), facecolor="none", edgecolor=GREY_LIGHT, lw=0.3, zorder=1))
                xa, ya = pol(bar[0] + blen(k), 90 + 1.4 * step if end_gap_deg is None else 90.5)
                ax.text(xa, ya, format_count(k), fontsize=size * 0.8, ha="right", va="center", color="black", zorder=3)
        r_out = bar[1]
    halo = [withStroke(linewidth=2.2, foreground="white")]
    frame_w, frame_h = x1 - 0.5, y1 - 0.5

    def fits(a, r_start, w, h, taken, pad_deg):
        # the text, run radially out from r_start at angle a, inside the axes and clear (in angle) of `taken`
        xe, ye = pol(r_start + w, a)
        if abs(xe) + h / 2 > frame_w or abs(ye) + h / 2 > frame_h:
            return False
        need = np.rad2deg((h / 2) / max(r_start, 1e-6)) + pad_deg
        return all(abs(((a - o + 180) % 360) - 180) >= need + nd for o, nd in taken)

    written = {levels[inner_level]: [], l3: []}
    # inner names along the radius, ending just inside the leaves (largest first)
    taken = []
    if inner_level == 0:
        groups = [((a,), row) for a, row in g1.iterrows()]

        def size_of(key):
            return tot1[key[0]]

        r_floor = 1.0
    else:
        groups = list(g2.iterrows())

        def size_of(key):
            return tot2[key]

        r_floor = r1 + 1
    if not inner_names:
        groups = []
    for key, row in sorted(groups, key=lambda kv: -size_of(kv[0])):
        name = key[-1]
        w, h = _size_mm(ax, name, size)
        r_start = r3 - 1.5 - w
        if r_start < r_floor:
            continue
        span = abs(row["max"] - row["min"])
        need = np.rad2deg((h / 2) / r_start)
        if span + step < 2 * need or not fits(row["mid"], r_start, w, h, taken, 0.3):
            continue
        left = 90 < row["mid"] % 360 < 270
        xs, ys = pol(r_start, row["mid"])  # the name runs outward from r_start on both halves
        ax.text(
            xs,
            ys,
            name,
            fontsize=size,
            rotation=_upright(row["mid"]),
            rotation_mode="anchor",
            ha="right" if left else "left",
            va="center",
            path_effects=halo,
            zorder=4,
        )
        taken.append((row["mid"], need))
        written[levels[inner_level]].append(name)
    # leaf names outside the bars (or rings), largest first
    taken, r_lab = [], (r_out + 1.2 if leaf_name_r is None else leaf_name_r)
    cand = t[t.n >= leaf_min_n].sort_values("n", ascending=False, kind="stable")
    if leaf_names_max is not None and len(cand) > leaf_names_max:
        cand = cand[cand.n >= cand.n.iloc[leaf_names_max - 1]]  # ties at the last place stay in
    if leaf_names_spread:
        r_lab = r_out + 4.0 if leaf_name_r is None else leaf_name_r  # room for the connector lines
        c = cand.sort_values("ang", ascending=False)  # clockwise from 12 o'clock
        want = c.ang.to_numpy(float)
        half = np.array([np.rad2deg((_size_mm(ax, nm, size)[1] / 2) / r_lab) + 0.25 for nm in c[l3]])
        got = want.copy()
        for _ in range(500):  # push neighbours apart (one pass each way), then pull each back towards its leaf
            moved = False
            for i in range(1, len(got)):
                need = half[i - 1] + half[i]
                if got[i - 1] - got[i] < need - 1e-6:
                    mid = (got[i - 1] + got[i]) / 2
                    got[i - 1], got[i] = mid + need / 2, mid - need / 2
                    moved = True
            if not moved:
                break
        hi, lo = start, start - 360.0 + (end_gap_deg or 0.0)  # keep the names out of the 12 o'clock gap
        if len(got):
            got = np.clip(got, lo + half, hi - half)
            for i in range(1, len(got)):  # clipping may close a gap again: sweep once more from the top
                got[i] = min(got[i], got[i - 1] - half[i - 1] - half[i])
        for (_, row), a in zip(c.iterrows(), got, strict=False):
            left = 90 < a % 360 < 270
            xs, ys = pol(r_lab, a)
            ax.text(
                xs,
                ys,
                row[l3],
                fontsize=size,
                rotation=_upright(a),
                rotation_mode="anchor",
                ha="right" if left else "left",
                va="center",
                zorder=4,
            )
            if abs(a - row.ang) > 0.05:
                pts = np.array([pol(r_out + 0.4, row.ang), pol(r_out + 1.6, row.ang), pol(r_lab - 0.6, a)])
                ax.plot(pts[:, 0], pts[:, 1], color=GREY, lw=0.4, zorder=3, solid_capstyle="butt")
            written[l3].append(row[l3])
        cand = cand.iloc[:0]
    for _, row in cand.iterrows():
        w, h = _size_mm(ax, row[l3], size)
        if not fits(row.ang, r_lab, w, h, taken, 0.15):
            continue
        left = 90 < row.ang % 360 < 270
        xs, ys = pol(r_lab, row.ang)
        ax.text(
            xs,
            ys,
            row[l3],
            fontsize=size,
            rotation=_upright(row.ang),
            rotation_mode="anchor",
            ha="right" if left else "left",
            va="center",
            zorder=4,
        )
        taken.append((row.ang, np.rad2deg((h / 2) / r_lab)))
        written[l3].append(row[l3])
    return dict(order=t, step=step, written=written, heat_max=heat_max, spans={l1: g1, l2: g2}, r_out=r_out)


def heat_colorbar(
    fig,
    W: float,
    H: float,
    x: float,
    y: float,
    w: float,
    h: float,
    vmax: float,
    cmap: str,
    size: float = NOTE_SIZE,
    label: str = "",
    ticks: tuple[int, ...] = (1, 10, 100, 1000),
    scale: str = "log",
    unit: str = "",
    vertical: bool = False,
    label_between: tuple[float, float] | None = None,
) -> tuple:
    """The colour scale of ``radial_tree``'s rings: a ``w`` x ``h`` mm bar with its lower-left corner at (``x``, ``y``)
    mm on a ``W`` x ``H`` mm canvas, ``cmap`` from 1 (left) to ``vmax`` (right) on a log10 scale, ticks under it at
    ``ticks`` up to ``vmax`` and at ``vmax`` itself, ``label`` above. ``vertical``: 1 at the bottom, ``vmax`` at the
    top, ticks on the left, ``label`` written level on the right, centred on the bar or, with ``label_between``
    (two scale values, None for ``vmax``, e.g. (10, None)), on the point half-way between them along the bar.
    Returns the axes and its texts."""
    ax = fig.add_axes((x / W, y / H, w / W, h / H))
    grad = np.linspace(0, 1, 256)
    ax.imshow(
        grad[:, None] if vertical else grad[None, :],
        aspect="auto",
        cmap=cmap,
        extent=(0, 1, 0, 1),
        interpolation="nearest",
        origin="lower",
    )
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.set_xticks([])
    ax.set_yticks([])
    for sp in ax.spines.values():
        sp.set_visible(False)
    lmax = max(np.log10(vmax), 1e-9)

    def pos(k: float) -> float:  # where value k sits along the bar (0 to 1)
        return k / vmax if scale == "linear" else np.log10(k) / lmax

    texts = []
    if scale == "linear":
        at = [k for k in ticks if k < vmax] + [vmax]
    else:
        at = [t for t in ticks if t <= vmax / 1.6] + [
            int(vmax)
        ]  # a tick too close to the end would overlap the end's label
    if vertical:  # tick lengths and gaps in mm, as fractions of the bar's width
        tick, gap = 1.2 / w, 0.6 / w
        for k in at:
            ax.plot([0, -tick], [pos(k)] * 2, color="black", lw=LINE_WIDTH, clip_on=False)
            texts.append(ax.text(-tick - gap, pos(k), format_count(k) + unit, fontsize=size, ha="right", va="center"))
        if label:
            yl = 0.5 if label_between is None else sum(pos(vmax if v is None else v) for v in label_between) / 2
            texts.append(ax.text(1 + 1.5 / w, yl, label, fontsize=size, ha="left", va="center", linespacing=1.15))
        return ax, texts
    for k in at:
        xp = pos(k)
        ax.plot([xp, xp], [0, -0.3], color="black", lw=LINE_WIDTH, clip_on=False)
        texts.append(ax.text(xp, -0.45, format_count(k) + unit, fontsize=size, ha="center", va="top"))
    if label:
        texts.append(ax.text(0, 1.2, label, fontsize=size, ha="left", va="bottom"))
    return ax, texts


# ---------------------------------------------------------------------------
# Sankey (Figure 1 a, b)
# ---------------------------------------------------------------------------
def sankey(
    ax,
    flows: pd.DataFrame,
    left_colors: dict[str, str],
    right_colors: dict[str, str] | None = None,
    size: float = VALUE_SIZE,
    node_w: float = SANKEY_NODE_W,
    gap: float = SANKEY_GAP,
    alpha: float = SANKEY_ALPHA,
    left_title: str = "",
    right_title: str = "",
    labels: dict[str, str] | None = None,
    count_below: bool = False,
    count_color: str = "black",
) -> pd.DataFrame:
    """Two-column Sankey: the rows of ``flows`` are the left nodes, its columns the right nodes, each value a band
    from one to the other, as thick as its share of the total. Bands take the left node's colour (translucent, so
    they mix where they cross); the right nodes a grey ramp (``SANKEY_TIER_TINTS``) unless ``right_colors`` names
    them. Every node is labelled with its name and total beside it; a band of zero is not drawn. The axes are
    turned off; x runs 0..1 between the two node columns, with room for the labels either side. ``labels`` maps a
    node name to the text written for it (a long name wrapped with a newline; the total follows its last line).
    ``count_below``: the total on the next line, in brackets; labels that
    would then touch are pushed apart, a short grey tick joining a moved label to its node; ``count_color``: the colour
    of that bracketed count.
    Returns the node table (side, name, total, share)."""
    labels = labels or {}
    f = flows.astype(float)
    total = f.to_numpy().sum()
    lt, rt = f.sum(axis=1), f.sum(axis=0)
    n_l, n_r = len(lt), len(rt)
    usable_l, usable_r = 1 - gap * (n_l - 1), 1 - gap * (n_r - 1)
    right_colors = right_colors or {
        t: blend_with_white(GREY, k) for t, k in zip(rt.index, SANKEY_TIER_TINTS, strict=False)
    }

    # node extents (top-down), heights proportional to the totals
    def extents(tot, usable):
        out, y = {}, 1.0
        for name, v in tot.items():
            h = usable * v / total
            out[name] = (y - h, y)
            y -= h + gap
        return out

    L, R = extents(lt, usable_l), extents(rt, usable_r)

    def node_labels(ext, tot, x_edge, ha):
        sign = -1 if ha == "right" else 1
        tot = round_to_total(tot)  # printed totals add up to the side's total (fractional flows would not)
        texts = {
            n: (
                f"{labels.get(n, n)}\n({format_count(tot[n])})"
                if count_below
                else f"{labels.get(n, n)}  {format_count(tot[n])}"
            )
            for n in ext
        }
        mids = {n: (y0 + y1) / 2 for n, (y0, y1) in ext.items()}
        ys = dict(mids)
        if count_below:  # push touching labels apart: top-down, then up from the axes bottom
            h_pt = ax.get_position().height * ax.figure.get_figheight() * 72
            half = {n: (texts[n].count("\n") + 1) * size * 1.2 / h_pt / 2 for n in ext}
            names = list(ext)
            for a, b in zip(names, names[1:], strict=False):
                ys[b] = min(ys[b], ys[a] - half[a] - half[b])
            ys[names[-1]] = max(ys[names[-1]], half[names[-1]] - 0.02)
            for a, b in zip(names[::-1], names[::-1][1:], strict=False):
                ys[b] = max(ys[b], ys[a] + half[a] + half[b])
        h_line = (
            size * 1.2 / (ax.get_position().height * ax.figure.get_figheight() * 72)
        )  # one text line, axes fraction
        w_ax = ax.get_position().width * ax.figure.get_figwidth() * 25.4  # axes width, mm
        x_span = 1 + 2 * node_w  # the x range the axes get below
        pad = max(0.02, SANKEY_LABEL_GAP_MM / w_ax * x_span)  # label clear of its node by at least this many mm
        for n in ext:
            moved = abs(ys[n] - mids[n]) > 0.02
            x_txt = x_edge + sign * (max(0.06, pad) if moved else pad)
            if moved:
                ax.plot(
                    [x_edge + sign * 0.005, x_txt - sign * 0.008],
                    [mids[n], ys[n]],
                    color=GREY,
                    lw=0.5,
                    solid_capstyle="butt",
                    clip_on=False,
                    zorder=3,
                )
            if not count_below:
                ax.text(x_txt, ys[n], texts[n], fontsize=size, ha=ha, va="center")
                continue
            # the name (black) and the bracketed count (``count_color``) as two texts, centred on each other
            name, cnt = texts[n].rsplit("\n", 1)
            k = name.count("\n") + 1
            w = max(text_mm([*name.split("\n"), cnt], size)) / w_ax * x_span
            xc = x_txt + sign * w / 2
            top = ys[n] + (k + 1) * h_line / 2
            ax.text(xc, top - k * h_line / 2, name, fontsize=size, ha="center", va="center", linespacing=1.0)
            ax.text(xc, top - k * h_line - h_line / 2, cnt, fontsize=size, ha="center", va="center", color=count_color)

    for name, (y0, y1) in L.items():
        ax.add_patch(
            plt.Rectangle((-node_w, y0), node_w, y1 - y0, facecolor=left_colors[name], edgecolor="none", zorder=3)
        )
    for name, (y0, y1) in R.items():
        ax.add_patch(plt.Rectangle((1, y0), node_w, y1 - y0, facecolor=right_colors[name], edgecolor="none", zorder=3))
    node_labels(L, lt, -node_w, "right")
    node_labels(R, rt, 1 + node_w, "left")
    # bands: each left node is split top-down in column order, each right node top-down in row order
    l_cur = {k: v[1] for k, v in L.items()}
    r_cur = {k: v[1] for k, v in R.items()}
    xs = np.linspace(0, 1, 60)
    ease = xs * xs * (3 - 2 * xs)  # smooth step, horizontal at both ends
    for lname in f.index:
        for rname in f.columns:
            v = f.loc[lname, rname]
            if v <= 0:
                continue
            hl, hr = usable_l * v / total, usable_r * v / total
            ly1, ry1 = l_cur[lname], r_cur[rname]
            ly0, ry0 = ly1 - hl, ry1 - hr
            top = ly1 + (ry1 - ly1) * ease
            bot = ly0 + (ry0 - ly0) * ease
            ax.fill_between(xs, bot, top, facecolor=left_colors[lname], alpha=alpha, edgecolor="none", lw=0, zorder=2)
            l_cur[lname], r_cur[rname] = ly0, ry0
    if left_title:
        ax.text(-node_w / 2, 1.04, left_title, fontsize=size, ha="center", va="bottom")
    if right_title:
        ax.text(1 + node_w / 2, 1.04, right_title, fontsize=size, ha="center", va="bottom")
    ax.set_xlim(-node_w, 1 + node_w)
    ax.set_ylim(0, 1.0 + (0.1 if left_title or right_title else 0))
    ax.axis("off")
    return pd.concat(
        [
            pd.DataFrame({"side": "left", "name": lt.index, "total": lt.to_numpy(), "share": lt.to_numpy() / total}),
            pd.DataFrame({"side": "right", "name": rt.index, "total": rt.to_numpy(), "share": rt.to_numpy() / total}),
        ]
    )


# ---------------------------------------------------------------------------
# Heat map of percentages (Supplementary Figure 2, ``2_external_nmr_dbs/2``): one cell per database x field, the
# value printed in every cell, a linear colour scale 0-100 % beside it
# ---------------------------------------------------------------------------
def _colormap(cmap):
    """A Matplotlib colour map from its name, or from a sequence of colours spread evenly over the scale."""
    return cmap if isinstance(cmap, str) else LinearSegmentedColormap.from_list("heat", list(cmap))


def heatmap(
    ax,
    M: np.ndarray,
    row_labels: list[str],
    col_labels: list[str],
    cmap,
    vmax: float = 100.0,
    size: float = VALUE_SIZE,
    text_switch: float = 55.0,
    wrap: int = 22,
    rotation: float = 45.0,
    values: bool = True,
    cell_lines: str | None = None,
) -> None:
    """``M`` (rows x columns, percentages) as coloured cells with the value printed ("0", "<1", else rounded), row
    labels on the left, column labels under the axes rotated ``rotation`` degrees and wrapped at ``wrap`` characters.
    Cells at or above ``text_switch`` are printed white (they are dark in a 0-to-dark colour map), the rest black.
    ``values`` False: colour only. ``cell_lines``: a colour for thin lines around every cell (a white-at-0 map needs
    them)."""
    import textwrap

    ax.imshow(M, cmap=_colormap(cmap), vmin=0, vmax=vmax, aspect="auto", interpolation="nearest")
    ax.set_xticks(range(M.shape[1]))
    ax.set_xticklabels(
        [textwrap.fill(c, wrap) for c in col_labels], rotation=rotation, ha="right", va="top", rotation_mode="anchor"
    )
    ax.set_yticks(range(M.shape[0]))
    ax.set_yticklabels(row_labels)
    ax.tick_params(length=0)
    for sp in ax.spines.values():
        sp.set_visible(False)
    if cell_lines:
        ax.hlines(np.arange(-0.5, M.shape[0]), -0.5, M.shape[1] - 0.5, color=cell_lines, lw=LINE_WIDTH)
        ax.vlines(np.arange(-0.5, M.shape[1]), -0.5, M.shape[0] - 0.5, color=cell_lines, lw=LINE_WIDTH)
    for i in range(M.shape[0] if values else 0):
        for j in range(M.shape[1]):
            v = float(M[i, j])
            s = "0" if v == 0 else ("<1" if v < 1 else f"{v:.0f}")
            ax.text(j, i, s, ha="center", va="center", fontsize=size, color="white" if v >= text_switch else "black")


def pct_colorbar(
    fig,
    W: float,
    H: float,
    x: float,
    y: float,
    w: float,
    h: float,
    cmap,
    label: str,
    ticks: tuple[int, ...] = (0, 25, 50, 75, 100),
    size: float = NOTE_SIZE,
) -> tuple:
    """A vertical ``w`` x ``h`` mm colour bar, lower-left corner at (``x``, ``y``) mm on a ``W`` x ``H`` mm canvas,
    ``cmap`` from 0 (bottom) to 100 (top) on a linear scale, ``ticks`` to its right, ``label`` rotated beside them."""
    ax = fig.add_axes((x / W, y / H, w / W, h / H))
    ax.imshow(
        np.linspace(1, 0, 256)[:, None],
        aspect="auto",
        cmap=_colormap(cmap),
        extent=(0, 1, 0, 100),
        interpolation="nearest",
    )
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 100)
    ax.set_xticks([])
    ax.yaxis.tick_right()
    ax.set_yticks(list(ticks))
    ax.tick_params(axis="y", labelsize=size, length=2, width=LINE_WIDTH, pad=1.5)
    for sp in ax.spines.values():
        sp.set_visible(False)
    t = ax.text(
        1 + 6 / w, 50, label, fontsize=size, rotation=90, ha="left", va="center", transform=ax.transData, clip_on=False
    )
    return ax, t
