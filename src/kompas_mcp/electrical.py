"""GOST 2.701 / 2.702 / 2.755 electrical schematic (E3) and element list (PE3) authoring.

Operates strictly on explicit writable drawing (.cdw) handles on the single-STA KOMPAS-3D
COM worker. Never implicitly saves or closes documents, enforces empty cell 6 (Масштаб) per
GOST 2.701, keeps element-list tables below the top-left inverted designation block
(y_top <= 274 mm on A4/A3 Form 1), and validates Ex-safety arcing-element placement inside
zones marked forbid_arcing=True.
"""

from __future__ import annotations

from collections.abc import Sequence
from itertools import pairwise
from typing import Any, Literal

from .backend import require
from .documents import _cast, _drawing_view, _finite
from .drawing_authoring import (
    _add_styled_text,
    _writable_drawing,
    configure_drawing_sheet,
    draw_table,
    draw_technical_requirements,
    sanitize_gost_text,
)
from .instrumentation import timed_phase

# KOMPAS-3D standard line style IDs (GRAPHIC_2023.LYT)
STYLE_THICK = 1       # Основная (wires, device outlines, contacts)
STYLE_THIN = 2        # Тонкая (auxiliary ticks, frames, twisted-pair braces)
STYLE_DASHDOT = 3     # Осевая
STYLE_DASH = 4        # Штриховая (zone boundaries, actuator mechanical links, box outlines)
STYLE_GROUP = 10      # Штрихпунктирная с двумя точками (enclosure / functional group contour)

# Standard GOST 2.701 Form 1 Element List (ПЭ3) column widths (sum = 185 mm on A4 portrait).
GOST_PE3_COL_WIDTHS: tuple[float, float, float, float] = (20.0, 110.0, 10.0, 45.0)
GOST_PE3_HEADERS: tuple[str, str, str, str] = ("Поз. обозн.", "Наименование", "Кол.", "Примечание")
GOST_PE3_SAFE_Y_TOP_MM = 274.0  # 4 mm below top-left inverted designation box (Y=278..292)

SUPPORTED_SYMBOLS: frozenset[str] = frozenset({
    "terminal",
    "junction_dot",
    "fuse",
    "breaker",
    "contact_no",
    "contact_nc",
    "pushbutton_no",
    "pushbutton_nc",
    "emergency_stop",
    "selector_2pos",
    "twisted_pair",
    "pe_earth",
    "cable_gland",
    "block",
    "zone_contour",
    "zone_separator",
})

ARCING_SYMBOLS: frozenset[str] = frozenset({"fuse", "breaker"})


def _seg(dc, x1: float, y1: float, x2: float, y2: float, style: int = STYLE_THICK) -> None:
    _finite(x1, y1, x2, y2)
    ls = require(dc.LineSegments.Add(), "add schematic line segment")
    ls.X1, ls.Y1, ls.X2, ls.Y2 = float(x1), float(y1), float(x2), float(y2)
    ls.Style = int(style)
    require(ls.Update(), "update schematic line segment")


def _rect(dc, x1: float, y1: float, x2: float, y2: float, style: int = STYLE_THICK) -> None:
    _seg(dc, x1, y1, x2, y1, style)
    _seg(dc, x2, y1, x2, y2, style)
    _seg(dc, x2, y2, x1, y2, style)
    _seg(dc, x1, y2, x1, y1, style)


def _circle(dc, xc: float, yc: float, r: float, style: int = STYLE_THICK) -> None:
    _finite(xc, yc, r)
    if r <= 0:
        raise ValueError("Circle radius must be positive")
    ci = require(dc.Circles.Add(), "add schematic circle")
    ci.Xc, ci.Yc, ci.Radius = float(xc), float(yc), float(r)
    ci.Style = int(style)
    require(ci.Update(), "update schematic circle")


def _arc(
    dc,
    xc: float,
    yc: float,
    r: float,
    a1_deg: float,
    a2_deg: float,
    *,
    direction: bool = True,
    style: int = STYLE_THICK,
) -> None:
    _finite(xc, yc, r, a1_deg, a2_deg)
    if r <= 0:
        raise ValueError("Arc radius must be positive")
    ar = require(dc.Arcs.Add(), "add schematic arc")
    ar.Xc, ar.Yc, ar.Radius = float(xc), float(yc), float(r)
    ar.Angle1, ar.Angle2 = float(a1_deg), float(a2_deg)
    ar.Direction = bool(direction)
    ar.Style = int(style)
    require(ar.Update(), "update schematic arc")


def _txt(
    k,
    view,
    text: str,
    x: float,
    y: float,
    *,
    height: float = 2.4,
    width_factor: float = 0.92,
    bold: bool = False,
) -> None:
    if not text:
        return
    _add_styled_text(
        k, view, text, x, y, height=height, width_factor=width_factor, bold=bold, sanitize=True
    )


def _merge_bbox(acc: list[float] | None, box: Sequence[float]) -> list[float]:
    if acc is None:
        return [float(box[0]), float(box[1]), float(box[2]), float(box[3])]
    return [
        min(acc[0], float(box[0])),
        min(acc[1], float(box[1])),
        max(acc[2], float(box[2])),
        max(acc[3], float(box[3])),
    ]


def check_ex_arcing_placement(
    zones: Sequence[dict[str, Any]],
    symbols: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Pure validation: flag arcing symbols (fuse/breaker) placed inside forbid_arcing zones."""
    restricted: list[tuple[str, float, float, float, float]] = []
    for z in zones:
        if not z.get("forbid_arcing"):
            continue
        x1, y1, x2, y2 = float(z["x1"]), float(z["y1"]), float(z["x2"]), float(z["y2"])
        restricted.append((str(z.get("title") or z.get("id") or "Ex zone"), min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)))

    warnings: list[dict[str, Any]] = []
    for idx, sym in enumerate(symbols):
        kind = str(sym.get("kind", "")).lower()
        if kind not in ARCING_SYMBOLS:
            continue
        sx, sy = float(sym["x"]), float(sym["y"])
        for z_name, zx1, zy1, zx2, zy2 in restricted:
            if zx1 <= sx <= zx2 and zy1 <= sy <= zy2:
                warnings.append({
                    "code": "ex_arcing_in_restricted_zone",
                    "symbol_index": idx,
                    "symbol_kind": kind,
                    "tag": str(sym.get("tag", "")),
                    "position": [sx, sy],
                    "zone": z_name,
                    "message": (
                        f"Arcing element {sym.get('tag') or kind!r} at ({sx}, {sy}) is inside "
                        f"forbid_arcing zone {z_name!r}; move protection to the safe zone."
                    ),
                })
    return warnings


def _render_symbol(k, view, dc, sym: dict[str, Any]) -> tuple[str, list[float]]:
    kind = str(sym.get("kind", "")).lower()
    if kind not in SUPPORTED_SYMBOLS:
        raise ValueError(f"Unsupported electrical symbol kind: {kind!r}. Supported: {sorted(SUPPORTED_SYMBOLS)}")

    if kind == "terminal":
        x, y = float(sym["x"]), float(sym["y"])
        r = float(sym.get("radius", 1.15))
        _circle(dc, x, y, r, STYLE_THICK)
        lbl = str(sym.get("label", ""))
        if lbl:
            _txt(k, view, lbl, x + float(sym.get("label_dx", -1.8)), y + float(sym.get("label_dy", 1.6)), height=float(sym.get("font_height", 2.2)))
        return kind, [x - r, y - r, x + r, y + r]

    if kind == "junction_dot":
        x, y = float(sym["x"]), float(sym["y"])
        r = float(sym.get("radius", 0.65))
        for scale in (0.28, 0.62, 1.0):
            _circle(dc, x, y, r * scale, STYLE_THICK)
        return kind, [x - r, y - r, x + r, y + r]

    if kind in ("fuse", "breaker"):
        x, y = float(sym["x"]), float(sym["y"])
        w = float(sym.get("width", 10.0))
        h = float(sym.get("height", 4.0))
        x1, x2 = x - w / 2, x + w / 2
        _rect(dc, x1, y - h / 2, x2, y + h / 2, STYLE_THICK)
        if kind == "fuse":
            _seg(dc, x1, y, x2, y, STYLE_THIN)
        else:
            # Circuit breaker diagonal trip mark inside housing
            _seg(dc, x1 + 2.0, y - h / 2 + 0.6, x2 - 2.0, y + h / 2 - 0.6, STYLE_THICK)
        tag = str(sym.get("tag", ""))
        rating = str(sym.get("rating", ""))
        if tag:
            _txt(k, view, tag, x1 - 1.5, y + h / 2 + 1.0, height=2.4)
        if rating:
            _txt(k, view, rating, x1 + 1.0, y - h / 2 - 3.2, height=2.3)
        return kind, [x1, y - h / 2, x2, y + h / 2]

    if kind in ("contact_no", "contact_nc", "pushbutton_no", "pushbutton_nc", "emergency_stop"):
        x, y = float(sym["x"]), float(sym["y"])
        span = float(sym.get("span", 10.0))
        x1, x2 = x, x + span
        is_nc = kind in ("contact_nc", "pushbutton_nc", "emergency_stop")
        if is_nc:
            _seg(dc, x2, y, x2, y + 3.2, STYLE_THICK)
            _seg(dc, x1, y, x2 + 1.0, y + 2.6, STYLE_THICK)
        else:
            _seg(dc, x1, y, x2 - 0.5, y + 3.8, STYLE_THICK)

        top_y = y + 3.8
        if kind in ("pushbutton_no", "pushbutton_nc", "emergency_stop"):
            xm = 0.5 * (x1 + x2)
            y_stem_top = y + 7.2
            _seg(dc, xm, y + 2.0, xm, y_stem_top, STYLE_DASH)
            if kind == "emergency_stop":
                _arc(dc, xm, y_stem_top, 2.8, 0.0, 180.0, direction=True, style=STYLE_THICK)
                _seg(dc, xm - 2.8, y_stem_top, xm + 2.8, y_stem_top, STYLE_THICK)
                # Latching V-notch per GOST 2.755
                _seg(dc, xm, y + 4.8, xm + 1.8, y + 5.6, STYLE_THIN)
                _seg(dc, xm + 1.8, y + 5.6, xm, y + 6.4, STYLE_THIN)
                top_y = y_stem_top + 2.8
            else:
                _seg(dc, xm - 2.6, y_stem_top, xm + 2.6, y_stem_top, STYLE_THICK)
                _seg(dc, xm - 2.6, y_stem_top, xm - 2.6, y_stem_top - 1.3, STYLE_THICK)
                _seg(dc, xm + 2.6, y_stem_top, xm + 2.6, y_stem_top - 1.3, STYLE_THICK)
                top_y = y_stem_top

        c1 = str(sym.get("contact_left", ""))
        c2 = str(sym.get("contact_right", ""))
        if c1:
            _txt(k, view, c1, x1 - 2.8, y - 3.2, height=2.1)
        if c2:
            _txt(k, view, c2, x2 + 0.6, y - 3.2, height=2.1)
        tag = str(sym.get("tag", ""))
        if tag:
            _txt(
                k,
                view,
                tag,
                x1 + float(sym.get("tag_dx", -22.0)),
                y + float(sym.get("tag_dy", 2.2)),
                height=2.25,
            )
        desc = str(sym.get("description", ""))
        if desc:
            _txt(
                k,
                view,
                desc,
                x2 + float(sym.get("desc_dx", 14.0)),
                y + float(sym.get("desc_dy", -2.0)),
                height=2.3,
            )
        return kind, [x1, y - 3.2, x2, top_y]

    if kind == "selector_2pos":
        x = float(sym["x"])
        y_top = float(sym["y"])
        y_bot = float(sym.get("y_second", y_top - 20.0))
        span = float(sym.get("span", 10.0))
        x1, x2 = x, x + span
        for yp, cl, cr in (
            (y_top, str(sym.get("c1_left", "13")), str(sym.get("c1_right", "14"))),
            (y_bot, str(sym.get("c2_left", "23")), str(sym.get("c2_right", "24"))),
        ):
            _seg(dc, x1, yp, x2 - 0.5, yp + 3.6, STYLE_THICK)
            if cl:
                _txt(k, view, cl, x1 - 2.8, yp - 3.1, height=2.1)
            if cr:
                _txt(k, view, cr, x2 + 0.6, yp - 3.1, height=2.1)
        xm = 0.5 * (x1 + x2)
        _seg(dc, xm, min(y_top, y_bot) + 2.0, xm, max(y_top, y_bot) + 7.2, STYLE_DASH)
        top_ref = max(y_top, y_bot)
        _seg(dc, xm - 2.4, top_ref + 6.0, xm + 2.4, top_ref + 8.4, STYLE_THICK)
        _seg(dc, xm, top_ref + 4.4, xm + 1.6, top_ref + 5.2, STYLE_THIN)
        _seg(dc, xm + 1.6, top_ref + 5.2, xm, top_ref + 6.0, STYLE_THIN)
        tag = str(sym.get("tag", ""))
        if tag:
            _txt(k, view, tag, x1 + float(sym.get("tag_dx", -20.0)), top_ref + 2.2, height=2.25)
        return kind, [x1, min(y_top, y_bot) - 3.1, x2, top_ref + 8.4]

    if kind == "twisted_pair":
        x = float(sym["x"])
        y_top = float(sym["y_top"])
        y_bot = float(sym["y_bot"])
        if y_top <= y_bot:
            raise ValueError("twisted_pair requires y_top > y_bot")
        _seg(dc, x - 1.2, y_top + 0.8, x + 1.2, y_top + 0.8, STYLE_THIN)
        _seg(dc, x + 1.2, y_top + 0.8, x - 1.2, y_bot - 0.8, STYLE_THIN)
        _seg(dc, x - 1.2, y_bot - 0.8, x + 1.2, y_bot - 0.8, STYLE_THIN)
        return kind, [x - 1.2, y_bot - 0.8, x + 1.2, y_top + 0.8]

    if kind == "pe_earth":
        x, y = float(sym["x"]), float(sym["y"])
        _seg(dc, x, y, x, y - 3.2, STYLE_THICK)
        _seg(dc, x - 3.2, y - 3.2, x + 3.2, y - 3.2, STYLE_THICK)
        _seg(dc, x - 2.1, y - 4.4, x + 2.1, y - 4.4, STYLE_THICK)
        _seg(dc, x - 1.0, y - 5.6, x + 1.0, y - 5.6, STYLE_THICK)
        if sym.get("circled"):
            _circle(dc, x, y - 3.4, 4.4, STYLE_THIN)
        lbl = str(sym.get("label", ""))
        if lbl:
            _txt(k, view, lbl, x - 6.0, y - 9.5, height=2.1)
        return kind, [x - 4.4, y - 7.8, x + 4.4, y]

    if kind == "cable_gland":
        x = float(sym["x"])
        y_top = float(sym["y_top"])
        y_bot = float(sym["y_bot"])
        if y_top <= y_bot:
            raise ValueError("cable_gland requires y_top > y_bot")
        yc = 0.5 * (y_top + y_bot)
        ry = 0.5 * (y_top - y_bot) + 2.2
        _rect(dc, x - 2.4, yc - ry, x + 2.4, yc + ry, STYLE_THIN)
        tag = str(sym.get("tag", ""))
        spec = str(sym.get("spec", ""))
        if tag:
            _txt(k, view, tag, x - 2.0, yc + ry + 1.4, height=2.4)
        if spec:
            _txt(k, view, spec, x - 3.5, yc - ry - 3.6, height=2.0, width_factor=0.88)
        return kind, [x - 2.4, yc - ry, x + 2.4, yc + ry]

    if kind == "block":
        x1, y1, x2, y2 = float(sym["x1"]), float(sym["y1"]), float(sym["x2"]), float(sym["y2"])
        if x1 >= x2 or y1 >= y2:
            raise ValueError("block requires x1 < x2 and y1 < y2")
        style = int(sym.get("style", STYLE_THICK))
        _rect(dc, x1, y1, x2, y2, style)
        tag = str(sym.get("tag", ""))
        if tag:
            _txt(k, view, tag, x2 - 9.0, y2 - 5.2, height=3.0)
        lines = sym.get("lines") or ([] if not sym.get("title") else [str(sym["title"])])
        line_step = float(sym.get("line_step", 4.0))
        y_cur = y2 - 6.0
        for ln in lines:
            _txt(k, view, str(ln), x1 + 4.0, y_cur, height=float(sym.get("font_height", 2.4)))
            y_cur -= line_step
        return kind, [x1, y1, x2, y2]

    if kind == "zone_contour":
        x1, y1, x2, y2 = float(sym["x1"]), float(sym["y1"]), float(sym["x2"]), float(sym["y2"])
        if x1 >= x2 or y1 >= y2:
            raise ValueError("zone_contour requires x1 < x2 and y1 < y2")
        style = int(sym.get("style", STYLE_DASH))
        _rect(dc, x1, y1, x2, y2, style)
        title = str(sym.get("title", ""))
        subtitle = str(sym.get("subtitle", ""))
        if title:
            _txt(k, view, title, x1 + 3.0, y2 - 4.8, height=float(sym.get("font_height", 2.4)))
        if subtitle:
            _txt(k, view, subtitle, x1 + 3.0, y2 - 8.5, height=2.1)
        return kind, [x1, y1, x2, y2]

    # zone_separator
    x1, y1, x2, y2 = float(sym["x1"]), float(sym["y1"]), float(sym["x2"]), float(sym["y2"])
    _seg(dc, x1, y1, x2, y2, int(sym.get("style", STYLE_DASH)))
    left_lbl = str(sym.get("left_label", ""))
    right_lbl = str(sym.get("right_label", ""))
    if left_lbl:
        _txt(
            k,
            view,
            left_lbl,
            float(sym.get("left_label_x", x1 - 88.0)),
            float(sym.get("left_label_y", max(y1, y2) - 16.0)),
            height=2.8,
        )
    if right_lbl:
        _txt(
            k,
            view,
            right_lbl,
            float(sym.get("right_label_x", x1 + 8.0)),
            float(sym.get("right_label_y", max(y1, y2) - 3.5)),
            height=2.9,
        )
    return kind, [min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)]


@timed_phase("native.electrical.draw_symbol")
def draw_electrical_symbol(
    k,
    drawing_handle: str,
    symbol: dict[str, Any],
    *,
    view_number: int = 0,
) -> dict:
    """Draw one GOST 2.721 / 2.755 electrical symbol onto an open writable drawing (.cdw)."""
    _writable_drawing(k, drawing_handle)
    view = _drawing_view(k, drawing_handle, view_number)
    dc = _cast(k, view, "IDrawingContainer")
    kind, bbox = _render_symbol(k, view, dc, symbol)
    return {
        "kind": kind,
        "bbox": bbox,
        "view_number": int(view_number),
    }


@timed_phase("native.electrical.draw_wires")
def draw_wire_routes(
    k,
    drawing_handle: str,
    wires: Sequence[dict[str, Any]],
    *,
    view_number: int = 0,
) -> dict:
    """Draw electrical wire polylines with optional labels and filled junction dots.

    Each wire item has:
      points: [[x0, y0], [x1, y1], ...] (>= 2 points)
      style: optional KOMPAS line style (default 1 = thick)
      label: optional wire number/color label
      label_pos: optional [x, y] (defaults near midpoint of first segment)
      dots: optional list of [x, y] junction dots along the route
    """
    if not wires:
        raise ValueError("wires must be non-empty")
    _writable_drawing(k, drawing_handle)
    view = _drawing_view(k, drawing_handle, view_number)
    dc = _cast(k, view, "IDrawingContainer")

    segments = 0
    dots = 0
    labels = 0
    bbox: list[float] | None = None

    for w_idx, wire in enumerate(wires):
        pts = wire.get("points")
        if not isinstance(pts, Sequence) or len(pts) < 2:
            raise ValueError(f"Wire {w_idx} must contain at least 2 [x, y] points")
        style = int(wire.get("style", STYLE_THICK))
        for p_a, p_b in pairwise(pts):
            if len(p_a) != 2 or len(p_b) != 2:
                raise ValueError(f"Wire {w_idx} points must be [x, y] pairs")
            x1, y1, x2, y2 = float(p_a[0]), float(p_a[1]), float(p_b[0]), float(p_b[1])
            _seg(dc, x1, y1, x2, y2, style)
            segments += 1
            bbox = _merge_bbox(bbox, [min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)])
        for dot_pt in wire.get("dots") or ():
            if len(dot_pt) != 2:
                raise ValueError(f"Wire {w_idx} dot must be [x, y]")
            dx, dy = float(dot_pt[0]), float(dot_pt[1])
            for scale in (0.28, 0.62, 1.0):
                _circle(dc, dx, dy, 0.65 * scale, STYLE_THICK)
            dots += 1
        lbl = str(wire.get("label", ""))
        if lbl:
            lpos = wire.get("label_pos")
            if lpos is not None:
                lx, ly = float(lpos[0]), float(lpos[1])
            else:
                lx = 0.5 * (float(pts[0][0]) + float(pts[1][0]))
                ly = 0.5 * (float(pts[0][1]) + float(pts[1][1])) + 1.2
            _txt(k, view, lbl, lx, ly, height=float(wire.get("font_height", 2.1)), width_factor=0.9)
            labels += 1

    return {
        "wires": len(wires),
        "segments": segments,
        "dots": dots,
        "labels": labels,
        "bbox": bbox,
        "view_number": int(view_number),
    }


def _render_pe_tree(k, view, dc, pe_tree: dict[str, Any]) -> list[float]:
    """Draw a structured protective-earth (PE) & equipotential bonding diagram inside a frame."""
    x1, y1, x2, y2 = float(pe_tree["x1"]), float(pe_tree["y1"]), float(pe_tree["x2"]), float(pe_tree["y2"])
    if x1 >= x2 or y1 >= y2:
        raise ValueError("pe_tree requires x1 < x2 and y1 < y2")
    targets = list(pe_tree.get("targets") or ())
    if not targets:
        raise ValueError("pe_tree requires at least one target")

    _rect(dc, x1, y1, x2, y2, STYLE_THIN)
    title = str(pe_tree.get("title", "Система защитного заземления и уравнивания потенциалов (PE)"))
    _txt(k, view, title, x1 + 5.0, y2 - 6.0, height=2.7)

    x_earth = x1 + 12.0
    y_mid = 0.5 * (y1 + y2) + 8.0
    _render_symbol(k, view, dc, {"kind": "pe_earth", "x": x_earth, "y": y_mid - 10.0})
    _txt(k, view, str(pe_tree.get("earth_label", "Контур PE")), x_earth - 8.0, y_mid - 21.0, height=2.1)

    x_stud = x1 + 30.0
    x_bus = x1 + 70.0
    _seg(dc, x_earth, y_mid - 10.0, x_earth, y_mid, STYLE_THICK)
    _seg(dc, x_earth, y_mid, x_stud - 1.4, y_mid, STYLE_THICK)
    _circle(dc, x_stud, y_mid, 1.4, STYLE_THICK)
    stud_label = str(pe_tree.get("stud_label", "Наружный зажим PE"))
    _txt(k, view, stud_label, x_stud - 12.0, y_mid + 5.5, height=2.1)

    _seg(dc, x_stud + 1.4, y_mid, x_bus, y_mid, STYLE_THICK)
    _render_symbol(k, view, dc, {"kind": "junction_dot", "x": x_bus, "y": y_mid})
    bus_label = str(pe_tree.get("bus_label", "ПуГВ 1х4 мм2"))
    _txt(k, view, bus_label, x_stud + 8.0, y_mid - 6.5, height=2.0)

    n = len(targets)
    y_top_t = y2 - 18.0
    y_bot_t = y1 + 12.0
    step = 0.0 if n == 1 else (y_top_t - y_bot_t) / (n - 1)
    half_h = min(6.5, max(3.5, step * 0.32 if n > 1 else 6.5))
    ys = [y_top_t - idx * step for idx in range(n)]
    _seg(dc, x_bus, min(ys[-1], y_mid), x_bus, max(ys[0], y_mid), STYLE_THICK)

    x_box_l = x_bus + 16.0
    x_box_r = x2 - 5.0
    for yt, desc in zip(ys, targets, strict=True):
        _render_symbol(k, view, dc, {"kind": "junction_dot", "x": x_bus, "y": yt})
        _seg(dc, x_bus, yt, x_box_l, yt, STYLE_THICK)
        _rect(dc, x_box_l, yt - half_h, x_box_r, yt + half_h, STYLE_THIN)
        _txt(k, view, str(desc), x_box_l + 3.0, yt - 1.5, height=2.15, width_factor=0.9)

    return [x1, y1, x2, y2]


@timed_phase("native.electrical.build_schematic")
def build_electrical_schematic(
    k,
    drawing_handle: str,
    *,
    fmt: Literal["A4", "A3", "A2", "A1"] = "A3",
    horizontal: bool = True,
    sheet_number: int = 1,
    total_sheets: int = 1,
    stamp_cells: dict[str, str] | None = None,
    layout_library: str | None = None,
    zones: Sequence[dict[str, Any]] = (),
    blocks: Sequence[dict[str, Any]] = (),
    symbols: Sequence[dict[str, Any]] = (),
    wires: Sequence[dict[str, Any]] = (),
    pe_tree: dict[str, Any] | None = None,
    technical_requirements: Sequence[str] = (),
    tt_x_left: float = 228.0,
    tt_max_chars: int = 82,
    strict_ex_check: bool = False,
    view_number: int = 0,
) -> dict:
    """Build a complete GOST 2.701 / 2.702 electrical schematic sheet (E3) on an open .cdw.

    Automatically enforces GOST 2.701 empty cell 6 (Масштаб), runs Ex-safety arcing-element
    validation against zones with forbid_arcing=True, and never implicitly saves or closes.
    """
    all_symbols = list(symbols)
    ex_warnings = check_ex_arcing_placement(zones, all_symbols)
    if strict_ex_check and ex_warnings:
        raise ValueError(ex_warnings[0]["message"])

    # Configure sheet with Form 1 (sheet 1) or Form 2a (sheet > 1) and empty scale cell 6.
    layout_style = 1 if sheet_number == 1 else 7
    merged_stamp = dict(stamp_cells or {})
    if sheet_number == 1:
        merged_stamp["6"] = ""

    sheet_receipt = configure_drawing_sheet(
        k,
        drawing_handle,
        fmt=fmt,
        horizontal=horizontal,
        layout_style=layout_style,
        sheet_number=sheet_number,
        total_sheets=total_sheets,
        stamp_cells=merged_stamp,
        clear_cells=[6] if sheet_number == 1 else None,
        layout_library=layout_library,
    )

    view = _drawing_view(k, drawing_handle, view_number)
    dc = _cast(k, view, "IDrawingContainer")

    content_bbox: list[float] | None = None
    zones_drawn = 0
    for z in zones:
        z_spec = dict(z)
        z_spec.setdefault("kind", "zone_contour")
        _, box = _render_symbol(k, view, dc, z_spec)
        content_bbox = _merge_bbox(content_bbox, box)
        zones_drawn += 1

    blocks_drawn = 0
    for blk in blocks:
        b_spec = dict(blk)
        b_spec["kind"] = "block"
        _, box = _render_symbol(k, view, dc, b_spec)
        content_bbox = _merge_bbox(content_bbox, box)
        blocks_drawn += 1

    symbols_drawn = 0
    for sym in all_symbols:
        _, box = _render_symbol(k, view, dc, sym)
        content_bbox = _merge_bbox(content_bbox, box)
        symbols_drawn += 1

    wire_receipt = None
    if wires:
        wire_receipt = draw_wire_routes(k, drawing_handle, wires, view_number=view_number)
        if wire_receipt.get("bbox"):
            content_bbox = _merge_bbox(content_bbox, wire_receipt["bbox"])

    pe_bbox = None
    if pe_tree is not None:
        pe_bbox = _render_pe_tree(k, view, dc, pe_tree)
        content_bbox = _merge_bbox(content_bbox, pe_bbox)

    tt_receipt = None
    if technical_requirements:
        tt_receipt = draw_technical_requirements(
            k,
            drawing_handle,
            items=list(technical_requirements),
            stamp_form=1 if sheet_number == 1 else 2,
            x_left=tt_x_left,
            max_chars=tt_max_chars,
            font_height=2.2,
            line_step=3.5,
            view_number=view_number,
        )
        _txt(k, view, "Технические требования:", tt_x_left, tt_receipt["y_top"] + 2.5, height=2.7)

    return {
        "sheet": sheet_receipt,
        "scale_cleared": sheet_number == 1,
        "zones_drawn": zones_drawn,
        "blocks_drawn": blocks_drawn,
        "symbols_drawn": symbols_drawn,
        "wires": wire_receipt,
        "pe_tree_bbox": pe_bbox,
        "technical_requirements": tt_receipt,
        "ex_safety_warnings": ex_warnings,
        "content_bbox": content_bbox,
        "view_number": int(view_number),
    }


@timed_phase("native.electrical.build_element_list")
def build_element_list(
    k,
    drawing_handle: str,
    elements: Sequence[dict[str, Any]],
    *,
    fmt: Literal["A4", "A3"] = "A4",
    horizontal: bool = False,
    sheet_number: int = 1,
    total_sheets: int = 1,
    stamp_cells: dict[str, str] | None = None,
    layout_library: str | None = None,
    y_top: float = GOST_PE3_SAFE_Y_TOP_MM,
    row_height: float = 9.5,
    font_height: float = 2.3,
    footnotes: Sequence[str] = (),
    view_number: int = 0,
) -> dict:
    """Build a GOST 2.701 Form 1 Element List (ПЭ3) on an open writable drawing (.cdw).

    Places the standard 185 mm table (20 + 110 + 10 + 45 mm) cleanly below the top-left
    inverted designation block (default y_top=274.0 mm) and clears cell 6 (Масштаб).
    """
    if not elements:
        raise ValueError("elements must be non-empty")
    _finite(y_top, row_height, font_height)
    if row_height <= 0 or font_height <= 0:
        raise ValueError("row_height and font_height must be positive")

    layout_style = 1 if sheet_number == 1 else 7
    merged_stamp = dict(stamp_cells or {})
    if sheet_number == 1:
        merged_stamp["6"] = ""

    sheet_receipt = configure_drawing_sheet(
        k,
        drawing_handle,
        fmt=fmt,
        horizontal=horizontal,
        layout_style=layout_style,
        sheet_number=sheet_number,
        total_sheets=total_sheets,
        stamp_cells=merged_stamp,
        clear_cells=[6] if sheet_number == 1 else None,
        layout_library=layout_library,
    )

    rows: list[list[str]] = []
    for idx, item in enumerate(elements):
        des = sanitize_gost_text(str(item.get("designator", "")).strip())
        name = sanitize_gost_text(str(item.get("name", "")).strip())
        if not name:
            raise ValueError(f"Element {idx} must have a non-empty 'name'")
        qty = str(item.get("qty", "")).strip()
        note = sanitize_gost_text(str(item.get("note", "")).strip())
        rows.append([des, name, qty, note])

    table_receipt = draw_table(
        k,
        drawing_handle,
        x=20.0,
        y_top=float(y_top),
        col_widths=list(GOST_PE3_COL_WIDTHS),
        row_height=float(row_height),
        headers=list(GOST_PE3_HEADERS),
        rows=rows,
        font_height=float(font_height),
        view_number=view_number,
    )

    tt_receipt = None
    if footnotes:
        tt_receipt = draw_technical_requirements(
            k,
            drawing_handle,
            items=list(footnotes),
            stamp_form=1 if sheet_number == 1 else 2,
            x_left=22.0,
            max_chars=82,
            font_height=2.25,
            line_step=3.6,
            view_number=view_number,
        )

    return {
        "sheet": sheet_receipt,
        "scale_cleared": sheet_number == 1,
        "table": table_receipt,
        "elements_count": len(rows),
        "footnotes": tt_receipt,
        "view_number": int(view_number),
    }
