"""Workflow schematic (Figure 1 a, b): literature -> three extraction routes -> structure and QC -> HSQC-Atlas.

Shapes are drawn in millimetres on a fixed 180 x 100 mm canvas; the counts come in as a dict (``draw_workflow``).
"""

from __future__ import annotations

import matplotlib as mpl
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.figure import Figure
from matplotlib.patches import Circle, Ellipse, FancyArrowPatch, FancyBboxPatch, Polygon, Rectangle

from hsqc_atlas.constants.figures import GREY, GREY_LIGHT, GREY_PALE, MM, ORANGE, PURPLE, TEAL
from hsqc_atlas.utils.plotting import blend_with_white

SCHEMATIC_WIDTH_MM = 180.0
SCHEMATIC_HEIGHT_MM = 100.0
F_BODY, F_BOLD, F_SMALL, F_LETTER = 7.5, 7.5, 6.5, 11  # as large as fits the layout at 180 mm
INK = "#2A2A2A"
LW = 0.8
COUNT_KEYS = ("papers_read", "table", "text", "image", "records", "structures", "papers", "journals")


def draw_workflow(N: dict[str, int]) -> Figure:
    """Return the schematic for the counts ``N`` (keys ``COUNT_KEYS``): papers read, pairs per route, Atlas totals."""
    missing = [k for k in COUNT_KEYS if k not in N]
    if missing:
        raise KeyError(f"counts missing: {missing}")
    mpl.rcParams.update(
        {
            "mathtext.fontset": "custom",
            "mathtext.rm": "Liberation Sans",
            "mathtext.it": "Liberation Sans:italic",
            "mathtext.bf": "Liberation Sans:bold",
        }
    )
    ROUTES = [
        ("Table", TEAL, f"{N['table']:,} pairs"),
        ("Text", ORANGE, f"{N['text']:,} pairs"),
        ("Image", PURPLE, f"{N['image']:,} peaks"),
    ]
    W, H = SCHEMATIC_WIDTH_MM, SCHEMATIC_HEIGHT_MM
    fig = plt.figure(figsize=(W * MM, H * MM))
    ax = fig.add_axes([0, 0, 1, 1])

    ax.set_xlim(0, W)
    ax.set_ylim(0, H)
    ax.set_aspect("equal")
    ax.axis("off")
    dH, dC = r"$\delta_{\mathrm{H}}$", r"$\delta_{\mathrm{C}}$"

    def rbox(x, y, w, h, fc="white", ec=INK, lw=LW, r=1.2, z=2, ls="-"):
        p = FancyBboxPatch(
            (x, y), w, h, boxstyle=f"round,pad=0,rounding_size={r}", fc=fc, ec=ec, lw=lw, zorder=z, ls=ls
        )
        ax.add_patch(p)
        return p

    def text(x, y, s, size=F_BODY, ha="center", va="center", weight="normal", color="black", z=5, style="normal", **kw):
        return ax.text(
            x, y, s, fontsize=size, ha=ha, va=va, fontweight=weight, color=color, zorder=z, fontstyle=style, **kw
        )

    def arrow(p0, p1, color=INK, lw=LW, head=True, z=3, ms=5):
        a = FancyArrowPatch(
            p0,
            p1,
            arrowstyle="-|>" if head else "-",
            mutation_scale=ms,
            color=color,
            lw=lw,
            zorder=z,
            shrinkA=0,
            shrinkB=0,
        )
        ax.add_patch(a)
        return a

    def line(pts, color=INK, lw=LW, z=3):
        xs, ys = zip(*pts, strict=True)
        ax.plot(xs, ys, color=color, lw=lw, zorder=z, solid_joinstyle="round", solid_capstyle="round")

    def chevron(x0, x1, y, h, label, first=False):
        d = h * 0.45
        pts = [(x0, y), (x1 - d, y), (x1, y + h / 2), (x1 - d, y + h), (x0, y + h)]
        if not first:
            pts.insert(5, (x0 + d, y + h / 2))
        ax.add_patch(Polygon(pts, closed=True, fc=GREY_PALE, ec="white", lw=0.8, zorder=1))
        text((x0 + x1) / 2, y + h / 2, label, size=F_BODY, color=INK)

    def starburst(x, y, r, color, n=8, lw=1.2, z=6):
        for k in range(n):
            a = np.pi * k / n
            ax.plot(
                [x - r * np.cos(a), x + r * np.cos(a)],
                [y - r * np.sin(a), y + r * np.sin(a)],
                color=color,
                lw=lw,
                zorder=z,
                solid_capstyle="round",
            )

    def badge(x, y, color, s=3.6):
        rbox(x - s / 2, y - s / 2, s, s, fc="white", ec=color, lw=LW, r=0.8)
        starburst(x, y, s * 0.32, color)

    def magnifier(x, y, r=1.1, color=INK, lw=LW):
        ax.add_patch(Circle((x, y), r, fc="none", ec=color, lw=lw, zorder=5))
        line([(x + r * 0.72, y - r * 0.72), (x + r * 1.7, y - r * 1.7)], color=color, lw=lw * 1.6)

    def document_stack(x, y, w=7, h=8.5):
        for k, off in enumerate((1.6, 0.8, 0.0)):
            rbox(x + off, y + (1.6 - off), w, h, fc="white" if k == 2 else GREY_PALE, ec=INK, lw=LW, r=0.6, z=2 + k)
        for j, yy in enumerate(np.linspace(y + h - 2.0, y + 1.4, 5)):
            line([(x + 1.3, yy), (x + w - 1.3 - (1.5 if j == 0 else 0), yy)], color=INK, lw=0.6, z=6)

    def cylinder(x, y, w, h, color=INK):
        ry = w * 0.18
        ax.add_patch(Rectangle((x, y + ry), w, h - 2 * ry, fc="white", ec="none", zorder=3))
        line([(x, y + ry), (x, y + h - ry)], color=color, lw=LW, z=4)
        line([(x + w, y + ry), (x + w, y + h - ry)], color=color, lw=LW, z=4)
        ax.add_patch(Ellipse((x + w / 2, y + h - ry), w, 2 * ry, fc="white", ec=color, lw=LW, zorder=4))
        for yy in (y + ry, y + (h) / 2):
            ax.add_patch(mpl.patches.Arc((x + w / 2, yy), w, 2 * ry, theta1=180, theta2=360, ec=color, lw=LW, zorder=4))

    def magnet(x, y, w=10, h=9):
        # NMR magnet: body with rounded top, pipes on top, four legs
        rbox(x, y + 2.2, w, h - 3.2, fc="white", ec=INK, lw=LW * 1.3, r=2.2)
        line([(x + 1.0, y + 4.5), (x + w - 1.0, y + 4.5)], lw=LW)
        for dx in (0.28, 0.5, 0.72):
            line([(x + w * dx, y + h - 1.0), (x + w * dx, y + h + 1.5)], lw=LW * 1.3)
            ax.add_patch(Rectangle((x + w * dx - 0.6, y + h + 1.2), 1.2, 0.8, fc=INK, ec="none", zorder=4))
        for dx in (1.4, 3.3, w - 3.3, w - 1.4):
            line([(x + dx, y + 2.2), (x + dx, y)], lw=LW * 1.3)

    def spectrum_box(x, y, w, h, dots, hl=(), hl_color=PURPLE, lw=LW, labels=True):
        rbox(x, y, w, h, fc="white", ec=INK, lw=lw, r=0.4)
        for k, (fx, fy) in enumerate(dots):
            ax.add_patch(
                Circle((x + w * fx, y + h * fy), w * 0.035, fc=hl_color if k in hl else INK, ec="none", zorder=5)
            )
        if labels:
            text(x + w / 2, y - 1.3, "¹H (ppm)", size=F_SMALL, va="top", color=INK)
            text(x - 1.1, y + h / 2, "¹³C (ppm)", size=F_SMALL, rotation=90, ha="right", color=INK)

    def mini_table(
        x, y, cols, rows, colw, rowh, hl_cols=(), hl_color=TEAL, header=True, bold_header=False, size=F_SMALL
    ):
        """Draw a grid; rows are lists of strings; hl_cols get a coloured rounded box around their value."""
        xs = np.cumsum([0] + list(colw)) + x
        tot_w = xs[-1] - x
        n = len(rows) + (1 if header else 0)
        for i in range(n + 1):
            line([(x, y - i * rowh), (x + tot_w, y - i * rowh)], color=GREY, lw=0.5, z=4)
        for xx in xs:
            line([(xx, y), (xx, y - n * rowh)], color=GREY, lw=0.5, z=4)
        allrows = ([cols] if header else []) + rows
        for i, row in enumerate(allrows):
            yy = y - (i + 0.5) * rowh
            if header and i == 0:
                ax.add_patch(Rectangle((x, y - rowh), tot_w, rowh, fc=GREY_PALE, ec="none", zorder=3))
            for j, val in enumerate(row):
                cx = (xs[j] + xs[j + 1]) / 2
                if (not header or i > 0) and j in hl_cols and val not in ("…", "..."):
                    rbox(
                        cx - colw[j] * 0.36,
                        yy - rowh * 0.36,
                        colw[j] * 0.72,
                        rowh * 0.72,
                        fc=blend_with_white(hl_color, 0.85),
                        ec=hl_color,
                        lw=0.6,
                        r=0.5,
                        z=4,
                    )
                text(cx, yy, val, size=size, color=INK, z=6)

    def out_table(x, y, w, h, rows, color):
        """Extraction output: dH, dC two-column list in a rounded box edged in the route colour."""
        rbox(x, y, w, h, fc="white", ec=color, lw=LW, r=1.0)
        cx1, cx2 = x + w * 0.3, x + w * 0.7
        text(cx1, y + h - 2.0, dH, size=F_SMALL, color=INK)
        text(cx2, y + h - 2.0, dC, size=F_SMALL, color=INK)
        for i, (a, b) in enumerate(rows):
            yy = y + h - 5.0 - i * 3.0
            text(cx1, yy, a, size=F_SMALL, color=INK)
            text(cx2, yy, b, size=F_SMALL, color=INK)

    # ----------------------------------------------------------------------------- panel a
    text(2.5, 96.0, "a", size=F_LETTER, weight="bold", ha="left")
    cy = 95.0
    ch = 4.4
    x_edges = [7, 52, 93, 138, 178]
    for k, lab in enumerate(["Literature collection", "Extraction by source", "Structure and QC", "HSQC-Atlas"]):
        chevron(x_edges[k], x_edges[k + 1], cy - ch / 2, ch, lab, first=(k == 0))

    # literature column -------------------------------------------------------------
    lx = 26  # column centre
    magnet(14.5, 79.5, w=10, h=8.5)
    text(27.5, 85.2, "¹³C (ppm)", size=F_SMALL, rotation=90, ha="center", va="center", color=INK)
    spectrum_box(
        29.5,
        81.0,
        10.5,
        8.0,
        [(0.2, 0.15), (0.33, 0.35), (0.42, 0.5), (0.55, 0.42), (0.62, 0.68), (0.75, 0.78), (0.85, 0.88)],
        labels=False,
    )
    text(34.8, 80.0, "¹H (ppm)", size=F_SMALL, va="top", color=INK)
    text(lx, 75.2, "HSQC spectra", size=F_BOLD, weight="bold")
    arrow((lx, 73.3), (lx, 70.6))
    magnifier(15.2, 68.9)
    text(18.6, 68.6, "Keyword search", size=F_BOLD, weight="bold", ha="left")
    arrow((lx, 66.6), (lx, 64.0))
    document_stack(lx - 4.3, 54.5)
    text(lx, 52.6, f"{N['papers_read']:,} papers", size=F_BOLD, weight="bold")

    # route boxes ------------------------------------------------------------------
    bx, bw, bh = 59, 29, 9.0
    bys = {"Table": 79.5, "Text": 67.5, "Image": 55.5}
    busx = 50.5
    line([(39.5, 59.5), (busx, 59.5)])  # from the papers stack to the bus
    line([(busx, bys["Image"] + bh / 2), (busx, bys["Table"] + bh / 2)])
    for name, color, count in ROUTES:
        y0 = bys[name]
        rbox(bx, y0, bw, bh, fc=blend_with_white(color, 0.88), ec=color, lw=LW, r=1.5)
        arrow((busx, y0 + bh / 2), (bx, y0 + bh / 2))
        # icon
        ix, iy = bx + 3.0, y0 + 2.0
        rbox(ix, iy, 5.0, 5.0, fc="white", ec=color, lw=0.6, r=0.6, z=4)
        if name == "Table":
            for f in (0.33, 0.66):
                line([(ix + 0.9, iy + 5 * f), (ix + 4.1, iy + 5 * f)], color=color, lw=0.6, z=6)
                line([(ix + 5 * f, iy + 0.9), (ix + 5 * f, iy + 4.1)], color=color, lw=0.6, z=6)
            ax.add_patch(Rectangle((ix + 0.9, iy + 0.9), 3.2, 3.2, fc="none", ec=color, lw=0.6, zorder=6))
        elif name == "Text":
            for f in (0.28, 0.46, 0.64, 0.82):
                line(
                    [(ix + 1.0, iy + 5 * f), (ix + 4.0 - (1.0 if f == 0.28 else 0), iy + 5 * f)],
                    color=color,
                    lw=0.6,
                    z=6,
                )
        else:
            for fx, fy in ((0.3, 0.3), (0.5, 0.45), (0.7, 0.55), (0.4, 0.7), (0.65, 0.78)):
                ax.add_patch(Circle((ix + 5 * fx, iy + 5 * fy), 0.3, fc=color, ec="none", zorder=6))
            line([(ix + 0.8, iy + 4.2), (ix + 0.8, iy + 0.8), (ix + 4.2, iy + 0.8)], color=color, lw=0.6, z=6)
        text(bx + 10.5, y0 + bh * 0.66, name, size=F_BOLD, weight="bold", ha="left", color=color)
        text(bx + 10.5, y0 + bh * 0.32, count, size=F_BOLD, weight="bold", ha="left", color=INK)

    # structure and QC box ------------------------------------------------------------
    sx, sy, sw, sh = 97, 71.5, 42, 17.5
    rbox(sx, sy, sw, sh, fc=GREY_PALE, ec=GREY_LIGHT, lw=0.6, r=1.5, z=1)
    busx2 = 92.5
    line([(bx + bw, bys["Image"] + bh / 2), (busx2, bys["Image"] + bh / 2)])
    line([(bx + bw, bys["Text"] + bh / 2), (busx2, bys["Text"] + bh / 2)])
    line([(bx + bw, bys["Table"] + bh / 2), (busx2, bys["Table"] + bh / 2)])
    line([(busx2, bys["Image"] + bh / 2), (busx2, bys["Table"] + bh / 2)])
    arrow((busx2, bys["Table"] + bh / 2), (sx, bys["Table"] + bh / 2))
    # skeleton (decalin-like bicyclic with a methyl)
    hy = sy + sh - 5.5
    hr = 2.2

    def hexagon(cx, cy, r):
        pts = [
            (cx + r * np.cos(np.pi / 6 + k * np.pi / 3), cy + r * np.sin(np.pi / 6 + k * np.pi / 3)) for k in range(6)
        ]
        ax.add_patch(Polygon(pts, closed=True, fc="none", ec=INK, lw=LW, zorder=5))
        return pts

    hexagon(sx + 5.5, hy, hr)
    h2 = hexagon(sx + 5.5 + hr * np.sqrt(3), hy, hr)
    line([h2[0], (h2[0][0] + 1.6, h2[0][1] - 0.9)], lw=LW)
    arrow((sx + 12.5, hy), (sx + 16.0, hy))
    starburst(sx + 19.0, hy, 1.8, INK, lw=1.0)
    arrow((sx + 22.0, hy), (sx + 25.5, hy))
    rbox(sx + 26.0, hy - 2.2, 13.5, 4.4, fc="white", ec=GREY, lw=0.6, r=0.5)
    text(sx + 32.75, hy, "CC1CCC2...", size=F_SMALL, color=INK, family="monospace")
    # metadata tag
    ty = sy + 3.8
    tag = Polygon(
        [(sx + 13.5, ty - 1.3), (sx + 17.2, ty - 1.3), (sx + 17.2, ty + 1.3), (sx + 13.5, ty + 1.3), (sx + 12.2, ty)],
        closed=True,
        fc="white",
        ec=INK,
        lw=0.6,
        zorder=5,
    )
    ax.add_patch(tag)
    ax.add_patch(Circle((sx + 13.8, ty), 0.35, fc="none", ec=INK, lw=0.5, zorder=6))
    text(sx + 18.5, ty, "metadata", size=F_BODY, ha="left", color=INK)
    # QC box
    qx, qy, qw, qh = sx + 15.0, 58.5, 12.5, 6.0
    arrow((sx + sw / 2, sy), (sx + sw / 2, qy + qh))
    rbox(qx, qy, qw, qh, fc="white", ec=GREY, lw=0.6, r=1.0)
    magnifier(qx + 3.0, qy + qh / 2 + 0.3, r=1.0)
    text(qx + 6.5, qy + qh / 2, "QC", size=F_BOLD, weight="bold", ha="left", color=INK)
    # to the database
    busx3 = 143.0
    line([(qx + qw, qy + qh / 2), (busx3, qy + qh / 2), (busx3, 84.0)])
    line([(sx + sw, 84.0), (busx3, 84.0)])
    arrow((busx3, 84.0), (147.5, 84.0))

    # HSQC-Atlas ----------------------------------------------------------------------
    cylinder(154.0, 79.5, 10, 9.5)
    ry = 75.0
    for i, (num, lab) in enumerate(
        [
            (f"{N['records']:,}", f" ({dH}, {dC}) records"),
            (f"{N['structures']:,}", " unique structures"),
            (f"{N['papers']:,}", " papers"),
            (f"{N['journals']:,}", " journals"),
        ]
    ):
        yy = ry - i * 4.2
        t = text(148.0, yy, num, size=F_BOLD, weight="bold", ha="left", color=INK)
        fig.canvas.draw()
        bb = t.get_window_extent(fig.canvas.get_renderer()).transformed(ax.transData.inverted())
        text(bb.x1, yy, lab, size=F_BODY, ha="left", color=INK)

    # loop back ------------------------------------------------------------------------
    loop_y = 47.5
    line([(159.0, 59.0), (159.0, loop_y), (9.0, loop_y), (9.0, 59.5)])
    arrow((9.0, 59.0), (19.5, 59.0))
    # refresh icon on the loop
    rx = 93.0
    ax.add_patch(Circle((rx, loop_y), 2.3, fc="white", ec="none", zorder=4))
    for t1, t2, ang in ((20, 160, 160), (200, 340, 340)):
        ax.add_patch(mpl.patches.Arc((rx, loop_y), 2.6, 2.6, theta1=t1, theta2=t2, ec=INK, lw=LW * 1.3, zorder=6))
        a = np.deg2rad(ang)
        px, py = rx + 1.3 * np.cos(a), loop_y + 1.3 * np.sin(a)
        tri = Polygon(
            [
                (px + 0.6 * np.cos(a + np.pi / 2), py + 0.6 * np.sin(a + np.pi / 2)),
                (px - 0.6 * np.cos(a + np.pi / 2), py - 0.6 * np.sin(a + np.pi / 2)),
                (px + 0.9 * np.cos(a + np.pi), py + 0.9 * np.sin(a + np.pi)),
            ],
            closed=True,
            fc=INK,
            ec="none",
            zorder=6,
        )
        ax.add_patch(tri)

    # ----------------------------------------------------------------------------- panel b
    text(2.5, 40.5, "b", size=F_LETTER, weight="bold", ha="left")
    cols_x = [(7, 61), (66.5, 120.5), (126, 178)]
    for (x0, x1), (name, color, _) in zip(cols_x, ROUTES, strict=True):
        rbox(x0, 36.5, x1 - x0, 5.0, fc=blend_with_white(color, 0.88), ec=color, lw=LW, r=1.2)
        text((x0 + x1) / 2, 39.0, name, size=F_BOLD, weight="bold", color=color)

    # Table example
    x0 = cols_x[0][0]
    text(x0 + 0.5, 32.0, "Table 1", size=F_SMALL, style="italic", ha="left", color=INK)
    mini_table(
        x0 + 0.5,
        30.0,
        ["position", dC, dH],
        [["OCH₃", "56.8", "3.87"], ["2′", "75.0", "3.52"], ["…", "…", "…"], ["7″", "147.3", "7.57"]],
        colw=(10.5, 8.0, 8.0),
        rowh=4.2,
        hl_cols=(1, 2),
        hl_color=TEAL,
    )
    arrow((x0 + 28.0, 19.5), (x0 + 31.5, 19.5), color=INK)
    badge(x0 + 34.0, 19.5, TEAL)
    arrow((x0 + 36.5, 19.5), (x0 + 39.5, 19.5), color=INK)
    out_table(x0 + 40.0, 10.5, 14.0, 18.0, [("3.87", "56.8"), ("3.52", "75.0"), ("…", "…"), ("7.57", "147.3")], TEAL)

    # Text example
    x0 = cols_x[1][0]
    rbox(x0 + 0.5, 9.5, 26.0, 22.5, fc="white", ec=GREY, lw=0.6, r=1.0)
    lines_txt = [
        [("…two methines at δ", False)],
        [("44.53", True), (" and ", False), ("25.81", True), (",", False)],
        [("bound in the HSQC", False)],
        [("spectra to the", False)],
        [("protons at δ ", False), ("2.15", True)],
        [("and ", False), ("1.95", True), (", respectively.", False)],
    ]
    yy = 29.5
    for ln in lines_txt:
        xx = x0 + 2.0
        for seg, hl in ln:
            t = text(xx, yy, seg, size=F_SMALL, ha="left", color=INK, z=7)
            fig.canvas.draw()
            bb = t.get_window_extent(fig.canvas.get_renderer()).transformed(ax.transData.inverted())
            if hl:
                rbox(
                    bb.x0 - 0.4,
                    yy - 1.6,
                    bb.width + 0.8,
                    3.2,
                    fc=blend_with_white(ORANGE, 0.85),
                    ec=ORANGE,
                    lw=0.6,
                    r=0.5,
                    z=6,
                )
            xx = bb.x1
        yy -= 3.6
    arrow((x0 + 27.5, 20.5), (x0 + 31.0, 20.5))
    badge(x0 + 33.5, 20.5, ORANGE)
    arrow((x0 + 36.0, 20.5), (x0 + 39.0, 20.5))
    out_table(x0 + 39.5, 14.5, 14.0, 12.0, [("2.15", "44.53"), ("1.95", "25.81")], ORANGE)

    # Image example
    x0 = cols_x[2][0]
    rbox(x0 + 0.5, 9.5, 24.5, 22.5, fc="white", ec=GREY, lw=0.6, r=1.0)
    spectrum_box(
        x0 + 5.0,
        18.5,
        18.0,
        11.5,
        [(0.12, 0.15), (0.25, 0.3), (0.38, 0.45), (0.5, 0.52), (0.62, 0.65), (0.75, 0.75), (0.87, 0.88)],
        hl=(1, 3, 5),
        hl_color=PURPLE,
    )
    for k in range(3):
        line([(x0 + 3.0, 15.0 - k * 1.6), (x0 + 22.5 - (6 if k == 2 else 0), 15.0 - k * 1.6)], color=GREY_LIGHT, lw=0.6)
    arrow((x0 + 26.0, 20.5), (x0 + 29.0, 20.5))
    badge(x0 + 31.3, 20.5, PURPLE)
    arrow((x0 + 33.6, 20.5), (x0 + 36.6, 20.5))
    out_table(x0 + 37.0, 11.5, 14.5, 18.0, [("7.56", "147.3"), ("6.27", "115.0"), ("3.52", "75.0"), ("…", "…")], PURPLE)

    return fig


def render_workflow(counts: dict[str, int], out_png, width_mm: float = 180.0, dpi: int = 300) -> None:
    """Render the workflow schematic from its HTML layout (``paths.SCHEMATIC_DIR / "workflow_schematic.html"``) to
    ``out_png``: the counts filled in (thousands separated), Arial from the bundled Liberation Sans, the figure
    ``width_mm`` wide at ``dpi``. Needs Playwright's Chromium (``uv sync --group figures``, then
    ``uv run playwright install chromium-headless-shell``)."""
    import io
    from concurrent.futures import ThreadPoolExecutor
    from pathlib import Path

    from PIL import Image
    from playwright.sync_api import sync_playwright

    from hsqc_atlas.constants import paths

    template = paths.SCHEMATIC_DIR / "workflow_schematic.html"
    html = template.read_text().format(**{k: f"{int(v):,}" for k, v in counts.items()})
    page_file = template.with_name("_render.html")  # beside the template, so the icons and fonts resolve
    page_file.write_text(html)

    def shoot() -> bytes:  # Playwright's sync API cannot run inside Jupyter's event loop: run it in a worker thread
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={"width": 1000, "height": 800})
            page.goto(page_file.resolve().as_uri())
            page.wait_for_load_state("networkidle")
            css_w = page.eval_on_selector("#figure", "e => e.getBoundingClientRect().width")
            scale = width_mm / 25.4 * dpi / css_w
            page.close()
            page = browser.new_page(viewport={"width": 1000, "height": 800}, device_scale_factor=scale)
            page.goto(page_file.resolve().as_uri())
            page.wait_for_load_state("networkidle")
            page.evaluate("document.fonts.ready")
            png = page.locator("#figure").screenshot()
            browser.close()
        return png

    try:
        with ThreadPoolExecutor(1) as pool:
            png = pool.submit(shoot).result()
    finally:
        page_file.unlink(missing_ok=True)
    Image.open(io.BytesIO(png)).convert("RGB").save(Path(out_png), dpi=(dpi, dpi))
