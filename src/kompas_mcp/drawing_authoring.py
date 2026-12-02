"""ESKD/GOST drawing authoring helpers on the single-STA KOMPAS-3D COM worker.

Every COM operation operates on an explicit writable drawing handle, validates
finite geometry and non-empty projections, never implicitly saves or closes a
document, and returns verifiable native receipts.
"""

from __future__ import annotations

import logging
import os
import textwrap
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from .backend import require
from .documents import _cast, _document, _drawing_view, _finite
from .instrumentation import timed_phase

_LOG = logging.getLogger(__name__)


def _com_error_types() -> tuple[type[BaseException], ...]:
    base: list[type[BaseException]] = [AttributeError, OSError, RuntimeError, TypeError, ValueError]
    try:
        import pywintypes

        base.append(pywintypes.com_error)
    except ImportError:
        pass
    return tuple(base)


_COM_ERRORS = _com_error_types()


def _try_setattr(obj, prop: str, value) -> bool:
    if not hasattr(obj, prop):
        return False
    try:
        setattr(obj, prop, value)
    except _COM_ERRORS as exc:
        _LOG.debug("Optional KOMPAS property %s=%r skipped: %s", prop, value, exc)
        return False
    return True

DEFAULT_LYT_CANDIDATES = (
    r"C:\Program Files\ASCON\KOMPAS-3D v25\Sys\GRAPHIC_2023.LYT",
    r"C:\Program Files\ASCON\KOMPAS-3D v24\Sys\GRAPHIC_2023.LYT",
    r"C:\Program Files\ASCON\KOMPAS-3D v23\Sys\GRAPHIC_2023.LYT",
    r"C:\Program Files\ASCON\KOMPAS-3D v22\Sys\GRAPHIC.LYT",
)

# Canonical GOST 2.301 portrait dimensions (width_mm, height_mm) and SDK format constants.
SHEET_FORMATS: dict[str, tuple[float, float, str]] = {
    "A4": (210.0, 297.0, "ksFormatA4"),
    "A3": (297.0, 420.0, "ksFormatA3"),
    "A2": (420.0, 594.0, "ksFormatA2"),
    "A1": (594.0, 841.0, "ksFormatA1"),
}

# Characters that corrupt in KOMPAS GOST type A legacy SHX/TTF mapping inside CDW DrawingTexts.
GOST_TEXT_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    ("\u2014", "-"),  # em-dash -> hyphen (renders as □ in GOST type A)
    ("\u2013", "-"),  # en-dash -> hyphen
    ("\u00d7", "х"),  # multiplication sign -> Cyrillic х (renders as 4 in GOST type A)
    ("\u00d8", "диам. "),  # Latin O-stroke -> Russian diam. (renders as Ш in GOST type A)
)

# Recommended minimum paper-mm clearances for GOST linear dimensions by side of a view bbox.
# Bottom horizontal text sits ABOVE the dim line; right vertical text sits LEFT of the dim line.
GOST_DIM_BASE_CLEARANCE_MM: dict[str, float] = {
    "bottom": 11.0,
    "right": 12.0,
    "top": 7.0,
    "left": 8.0,
}
GOST_DIM_TIER_STEP_MM = 9.0


def sanitize_gost_text(text: str) -> str:
    """Replace Unicode symbols that render incorrectly in KOMPAS GOST type A DrawingTexts."""
    out = text
    for old, new in GOST_TEXT_REPLACEMENTS:
        out = out.replace(old, new)
    return out


def sheet_dimensions_mm(fmt: str, horizontal: bool) -> tuple[float, float]:
    """Return (width_mm, height_mm) for a GOST sheet format and orientation."""
    key = fmt.upper()
    if key not in SHEET_FORMATS:
        raise ValueError(f"Unsupported sheet format: {fmt!r}. Expected one of {sorted(SHEET_FORMATS)}")
    w, h, _ = SHEET_FORMATS[key]
    if horizontal:
        return (max(w, h), min(w, h))
    return (min(w, h), max(w, h))


def recommended_dimension_offset_mm(
    side: Literal["bottom", "top", "left", "right"], tier: int = 1,
) -> float:
    """Return minimum paper-mm offset from a view contour for GOST linear dimensions."""
    if side not in GOST_DIM_BASE_CLEARANCE_MM:
        raise ValueError(f"Unknown side: {side!r}")
    if tier < 1:
        raise ValueError("tier must be >= 1")
    return GOST_DIM_BASE_CLEARANCE_MM[side] + (tier - 1) * GOST_DIM_TIER_STEP_MM


def project_world_to_local(
    matrix: Sequence[float], point: Sequence[float],
) -> tuple[float, float]:
    """Project a 3D world point [x, y, z] into 2D view-local (u, v) via 4x4 row-major matrix."""
    if len(matrix) != 16 or len(point) != 3:
        raise ValueError("Expected 16-element ProjectionMatrix and 3-element 3D point")
    _finite(*matrix, *point)
    m = [float(v) for v in matrix]
    x, y, z = float(point[0]), float(point[1]), float(point[2])
    return (
        m[0] * x + m[1] * y + m[2] * z + m[3],
        m[4] * x + m[5] * y + m[6] * z + m[7],
    )


def world_to_paper(
    view_x: float,
    view_y: float,
    scale: float,
    matrix: Sequence[float],
    point: Sequence[float],
) -> tuple[float, float]:
    """Map a 3D world point directly into sheet paper coordinates (mm)."""
    _finite(view_x, view_y, scale)
    if scale <= 0:
        raise ValueError("View scale must be positive")
    u, v = project_world_to_local(matrix, point)
    return (float(view_x) + float(scale) * u, float(view_y) + float(scale) * v)


def resolve_layout_library(layout_library: str | None = None) -> str:
    """Resolve an explicit or installed KOMPAS GRAPHIC_2023.LYT library path."""
    if layout_library:
        return layout_library
    env_lyt = os.environ.get("KOMPAS_LYT_PATH")
    if env_lyt:
        return env_lyt
    for candidate in DEFAULT_LYT_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    return DEFAULT_LYT_CANDIDATES[0]


def _writable_drawing(k, handle: str):
    doc = _document(k, handle)
    if doc.ReadOnly or doc.DocumentType != k.constants["ksDocumentDrawing"]:
        raise ValueError("Expected a writable drawing (.cdw)")
    return doc, _cast(k, doc, "IKompasDocument2D")


def _disable_view_auto_label(k, view) -> None:
    try:
        vd = _cast(k, view, "IViewDesignation")
    except _COM_ERRORS as exc:
        _LOG.debug("IViewDesignation unavailable: %s", exc)
        return
    for prop in ("ShowName", "ShowScale", "ShowTurn", "ShowUnfold",
                 "ShowAngle", "ShowPage", "ShowZone"):
        _try_setattr(vd, prop, False)
    if hasattr(vd, "Update"):
        try:
            vd.Update()
        except _COM_ERRORS as exc:
            _LOG.debug("IViewDesignation.Update skipped: %s", exc)


def _disable_view_auto_axes_and_markers(k, view, *, project_threads: bool = True) -> None:
    try:
        ae = _cast(k, view, "IAssociationViewElements")
    except _COM_ERRORS as exc:
        _LOG.debug("IAssociationViewElements unavailable: %s", exc)
        return
    _try_setattr(ae, "ProjectThreads", bool(project_threads))
    for prop in (
        "ProjectAxis",
        "ProjectCentreMarks",
        "ProjectPoints",
        "ProjectSketches",
        "CreateAxis",
        "CreateCentresMarkers",
        "CreateCircularCentres",
        "CreateLinearCentres",
    ):
        _try_setattr(ae, prop, False)


def _strip_unclipped_markers(k, view) -> int:
    """Delete unclipped CentreMarkers/AxisLines that KOMPAS leaves outside LocalView crops."""
    removed = 0
    try:
        symbols = _cast(k, view, "ISymbols2DContainer")
    except _COM_ERRORS as exc:
        _LOG.debug("ISymbols2DContainer unavailable: %s", exc)
        return 0
    for coll_name in ("CentreMarkers", "AxisLines", "CircularsCentries", "LinearsCentries"):
        if not hasattr(symbols, coll_name):
            continue
        coll = getattr(symbols, coll_name)
        for idx in range(int(coll.Count) - 1, -1, -1):
            try:
                coll.Item(idx).Delete()
                removed += 1
            except _COM_ERRORS as exc:
                _LOG.debug("Skipped marker deletion %s[%d]: %s", coll_name, idx, exc)
    return removed


def _view_paper_bbox(k, doc, view) -> tuple[float, float, float, float]:
    d2_1 = _cast(k, doc, "IKompasDocument2D1")
    raw = list(d2_1.GetObjectsGabarit(view))
    if len(raw) >= 5 and raw[0]:
        return (float(raw[-4]), float(raw[-3]), float(raw[-2]), float(raw[-1]))
    vx, vy = float(view.X), float(view.Y)
    return (vx, vy, vx, vy)


def _center_view_in_box(
    k, doc, view, box: Sequence[float],
) -> tuple[float, float, float, float]:
    if len(box) != 4:
        raise ValueError("paper_box must contain [xmin, ymin, xmax, ymax]")
    _finite(*box)
    if box[0] >= box[2] or box[1] >= box[3]:
        raise ValueError("paper_box must be ordered [xmin < xmax, ymin < ymax]")
    bx1, by1, bx2, by2 = _view_paper_bbox(k, doc, view)
    dx = 0.5 * (box[0] + box[2]) - 0.5 * (bx1 + bx2)
    dy = 0.5 * (box[1] + box[3]) - 0.5 * (by1 + by2)
    if abs(dx) > 1e-6 or abs(dy) > 1e-6:
        view.X = float(view.X) + dx
        view.Y = float(view.Y) + dy
        view.Update()
    return _view_paper_bbox(k, doc, view)


@timed_phase("native.drawing.configure_sheet")
def configure_drawing_sheet(
    k,
    drawing_handle: str,
    *,
    fmt: Literal["A4", "A3", "A2", "A1"] = "A3",
    horizontal: bool = True,
    layout_style: int = 1,
    sheet_number: int = 1,
    total_sheets: int = 1,
    stamp_cells: dict[str, str] | None = None,
    clear_cells: list[int] | None = None,
    layout_library: str | None = None,
    sheet_index: int = 0,
) -> dict:
    """Configure GOST sheet format, stamp style, manual Лист/Листов numbering, and stamp cells.

    Disables KOMPAS automatic single-sheet numbering via IDrawingDocumentSettings so
    multi-file sheet numbers (cells 7 and 8) persist across Save/SaveAs. Does not save.
    """
    if sheet_number < 1 or total_sheets < 1 or sheet_number > total_sheets:
        raise ValueError("sheet_number and total_sheets must be >= 1 with sheet_number <= total_sheets")
    if layout_style < 0 or sheet_index < 0:
        raise ValueError("layout_style and sheet_index must be nonnegative")
    width_mm, height_mm = sheet_dimensions_mm(fmt, horizontal)
    _, _, fmt_const = SHEET_FORMATS[fmt.upper()]

    _doc, d2 = _writable_drawing(k, drawing_handle)
    sheet = require(d2.LayoutSheets.Item(sheet_index), "get layout sheet")
    current_lyt = str(getattr(sheet, "LayoutLibraryFileName", "") or "")
    if layout_library is not None or not current_lyt:
        lyt = resolve_layout_library(layout_library)
        sheet.LayoutLibraryFileName = lyt
    else:
        lyt = current_lyt
    sheet.LayoutStyleNumber = int(layout_style)
    sheet.Format.Format = k.constants[fmt_const]
    sheet.Format.VerticalOrientation = not bool(horizontal)
    require(sheet.Update(), "update layout sheet")

    # Lock manual sheet numbering so KOMPAS does not overwrite cell 7 / cell 8 on SaveAs.
    numbering_locked = False
    try:
        stg = _cast(k, d2.DocumentSettings, "IDrawingDocumentSettings")
        stg.SheetAutoNumber = False
        stg.SheetFirstNumber = int(sheet_number)
        stg.SheetAutoCount = False
        stg.SheetsCount = int(total_sheets)
        numbering_locked = True
    except _COM_ERRORS as exc:
        _LOG.debug("IDrawingDocumentSettings unavailable: %s", exc)
        numbering_locked = False

    stamp = sheet.Stamp
    cleared: list[int] = []
    for cid in clear_cells or ():
        if stamp.IsCellPresent(int(cid)):
            stamp.Clear(int(cid))
            cleared.append(int(cid))

    applied: dict[str, str] = {}
    # Apply explicit numbering cells automatically when present unless overridden in stamp_cells.
    merged_cells: dict[int, str] = {}
    if sheet_number == 1:
        merged_cells[7] = str(sheet_number) if total_sheets > 1 else ""
        merged_cells[8] = str(total_sheets)
    else:
        merged_cells[7] = str(sheet_number)
    for raw_id, text in (stamp_cells or {}).items():
        cid = int(raw_id)
        if cid <= 0:
            raise ValueError(f"Stamp cell ID must be positive: {raw_id!r}")
        merged_cells[cid] = str(text)

    skipped_missing: list[int] = []
    for cid, text in merged_cells.items():
        if stamp.IsCellPresent(cid):
            stamp.Text(cid).Str = text
            applied[str(cid)] = text
        else:
            skipped_missing.append(cid)

    require(stamp.Update(), "update stamp")
    readback = {
        "cell_7": stamp.Text(7).Str if stamp.IsCellPresent(7) else None,
        "cell_8": stamp.Text(8).Str if stamp.IsCellPresent(8) else None,
    }
    return {
        "format": fmt.upper(),
        "horizontal": bool(horizontal),
        "paper_mm": [width_mm, height_mm],
        "layout_library": lyt,
        "layout_style": int(layout_style),
        "sheet_number": int(sheet_number),
        "total_sheets": int(total_sheets),
        "numbering_locked": numbering_locked,
        "applied_cells": applied,
        "cleared_cells": cleared,
        "skipped_missing_cells": skipped_missing,
        "readback": readback,
    }


@timed_phase("native.drawing.create_assoc_view")
def create_associative_view(
    k,
    drawing_handle: str,
    source_path: str,
    *,
    name: str,
    scale: float = 0.2,
    x: float = 100.0,
    y: float = 150.0,
    angle: float = 0.0,
    projection_matrix: list[float] | None = None,
    projection_name: str = "#Пользовательская",
    paper_box: list[float] | None = None,
    hidden_lines: bool = False,
    tangent_edges: bool = False,
    threads: bool = True,
    unfold: bool = False,
    visible: bool = True,
    draft_projection: bool = False,
    suppress_auto_label: bool = True,
    suppress_auto_markers: bool = True,
) -> dict:
    """Create a native arbitrary associative view with exact projection and optional box centering."""
    _finite(scale, x, y, angle)
    if scale <= 0:
        raise ValueError("scale must be positive")
    if projection_matrix is not None:
        if len(projection_matrix) != 16:
            raise ValueError("projection_matrix must have 16 finite floats")
        _finite(*projection_matrix)
    source = Path(source_path).expanduser()
    if not source.is_absolute() or not source.is_file():
        raise ValueError("source_path must be an existing absolute model path")

    doc, d2 = _writable_drawing(k, drawing_handle)
    views = d2.ViewsAndLayersManager.Views
    v_raw = require(views.Add(k.constants["vt_Arbitrary"]), "add arbitrary view")
    view = _cast(k, v_raw, "IView")
    view.Name = name
    view.X = float(x)
    view.Y = float(y)
    view.Scale = float(scale)
    view.Angle = float(angle)
    view.Visible = bool(visible)
    view.Current = True

    assoc = _cast(k, view, "IAssociationView")
    assoc.SourceFileName = str(source)
    assoc.UseOcclusion = bool(draft_projection)
    assoc.VisibleLinesStyle = k.constants["ksCSNormal"]
    assoc.HiddenLinesVisible = bool(hidden_lines)
    if hidden_lines:
        assoc.HiddenLinesStyle = k.constants["ksCSDashed"]
    assoc.BendLinesVisible = False
    assoc.BreakLinesVisible = False
    _try_setattr(assoc, "TangentVisibleEdgesVisible", bool(tangent_edges))
    _try_setattr(assoc, "Unfold", bool(unfold))
    if projection_matrix is not None:
        assoc.ProjectionName = "#Пользовательская"
        assoc.ProjectionMatrix = [float(v) for v in projection_matrix]
    else:
        assoc.ProjectionName = projection_name

    if suppress_auto_markers:
        _disable_view_auto_axes_and_markers(k, view, project_threads=threads)
    if suppress_auto_label:
        _disable_view_auto_label(k, view)

    require(assoc.Update(), f"update associative view {name}")
    assoc.Rebuild()
    if suppress_auto_label:
        _disable_view_auto_label(k, view)
    view.Update()

    object_count = int(view.ObjectCount)
    if visible and object_count <= 0:
        raise RuntimeError(f"Associative view {name!r} projected zero objects")

    bbox = (
        _center_view_in_box(k, doc, view, paper_box)
        if paper_box is not None
        else _view_paper_bbox(k, doc, view)
    )
    return {
        "view": k.pack(view),
        "view_number": int(view.Number),
        "name": str(view.Name),
        "x": float(view.X),
        "y": float(view.Y),
        "scale": float(view.Scale),
        "visible": bool(view.Visible),
        "object_count": object_count,
        "paper_bbox": list(bbox),
        "projection_matrix": [float(v) for v in assoc.ProjectionMatrix],
    }


@timed_phase("native.drawing.create_section_view")
def create_section_view(
    k,
    drawing_handle: str,
    parent_view_number: int,
    *,
    name: str,
    label: str,
    p1_local: list[float],
    p2_local: list[float],
    paper_box: list[float],
    scale: float = 2.0,
    arrow_pos: bool = True,
    section_only: bool = False,
    crop_radius_local: float | None = None,
    crop_target_world: list[float] | None = None,
    crop_center_local: list[float] | None = None,
    strip_unclipped_markers: bool = True,
    suppress_auto_label: bool = True,
) -> dict:
    """Create a native associative section view driven by ICutLine with optional circular crop.

    Supports exact 3D crop targeting via `crop_target_world` (projected through the section
    view's own ProjectionMatrix) and strips unclipped CentreMarkers/AxisLines that KOMPAS
    otherwise leaves outside the LocalView circle.
    """
    if len(p1_local) != 2 or len(p2_local) != 2 or len(paper_box) != 4:
        raise ValueError("Expected 2D p1_local/p2_local and 4-element paper_box")
    _finite(*p1_local, *p2_local, *paper_box, scale)
    if scale <= 0 or paper_box[0] >= paper_box[2] or paper_box[1] >= paper_box[3]:
        raise ValueError("scale must be positive and paper_box must be ordered")
    if not label.strip():
        raise ValueError("Section label cannot be blank")
    if crop_radius_local is not None:
        _finite(crop_radius_local)
        if crop_radius_local <= 0:
            raise ValueError("crop_radius_local must be positive")
    if crop_target_world is not None:
        if len(crop_target_world) != 3:
            raise ValueError("crop_target_world must have 3 finite coordinates")
        _finite(*crop_target_world)
    if crop_center_local is not None:
        if len(crop_center_local) != 2:
            raise ValueError("crop_center_local must have 2 finite coordinates")
        _finite(*crop_center_local)

    doc, d2 = _writable_drawing(k, drawing_handle)
    parent = _drawing_view(k, drawing_handle, parent_view_number)
    parent.Current = True
    parent.Update()
    parent_assoc = _cast(k, parent, "IAssociationView")
    symbols = _cast(k, parent, "ISymbols2DContainer")
    cut_line = require(symbols.CutLines.Add(), "add cut line")
    cut_line.Points = [float(p1_local[0]), float(p1_local[1]),
                       float(p2_local[0]), float(p2_local[1])]
    cut_line.ArrowPos = bool(arrow_pos)
    _try_setattr(cut_line, "AutoSorted", False)
    try:
        cut_line.Text.Str = label
    except _COM_ERRORS as exc:
        _LOG.debug("CutLine.Text.Str=%r skipped: %s", label, exc)
    _try_setattr(cut_line, "AdditionalText", "")
    require(cut_line.Update(), f"update cut line {label}")

    views = d2.ViewsAndLayersManager.Views
    sv_raw = require(views.Add(k.constants["vt_Section"]), "add section view")
    sv = _cast(k, sv_raw, "IView")
    sv.Name = name
    sv.Scale = float(scale)
    pcx = 0.5 * (paper_box[0] + paper_box[2])
    pcy = 0.5 * (paper_box[1] + paper_box[3])
    sv.X = pcx
    sv.Y = pcy
    sv.Current = True

    sav = _cast(k, sv, "IAssociationView")
    sav.SourceFileName = str(parent_assoc.SourceFileName)
    sav.BaseObject = cut_line
    sav.UseOcclusion = False
    sav.HiddenLinesVisible = False
    sav.Section = bool(section_only)
    _try_setattr(sav, "Unfold", False)
    _disable_view_auto_axes_and_markers(k, sv, project_threads=True)
    if suppress_auto_label:
        _disable_view_auto_label(k, sv)

    require(sav.Update(), f"update section view {name}")
    sav.Rebuild()
    if suppress_auto_label:
        _disable_view_auto_label(k, sv)
    sv.Update()

    stripped = 0
    if crop_radius_local is not None:
        if crop_center_local is not None:
            cx_l, cy_l = float(crop_center_local[0]), float(crop_center_local[1])
        elif crop_target_world is not None:
            cx_l, cy_l = project_world_to_local(
                [float(v) for v in sav.ProjectionMatrix], crop_target_world
            )
        else:
            b_now = _view_paper_bbox(k, doc, sv)
            cx_l = ((0.5 * (b_now[0] + b_now[2])) - float(sv.X)) / float(sv.Scale)
            cy_l = ((0.5 * (b_now[1] + b_now[3])) - float(sv.Y)) / float(sv.Scale)

        sv.Current = True
        sv.Update()
        dc = _cast(k, sv, "IDrawingContainer")
        circ = require(dc.Circles.Add(), "add local crop circle")
        circ.Xc = cx_l
        circ.Yc = cy_l
        circ.Radius = float(crop_radius_local)
        circ.Style = 1
        require(circ.Update(), "update local crop circle")
        require(sav.CreateLocalView(circ), "create local view from circle")
        sav.Local = True
        _try_setattr(sav, "CenterLinesVisible", False)
        for _ in range(2):
            sav.Scale = float(scale)
            sav.X = pcx - float(scale) * cx_l
            sav.Y = pcy - float(scale) * cy_l
            sav.Update()
            if _ == 0:
                sav.Rebuild()
        if strip_unclipped_markers:
            stripped = _strip_unclipped_markers(k, sv)
        if suppress_auto_label:
            _disable_view_auto_label(k, sv)
        sv.Update()
        rp = float(scale) * float(crop_radius_local)
        bbox: tuple[float, float, float, float] = (pcx - rp, pcy - rp, pcx + rp, pcy + rp)
    else:
        if strip_unclipped_markers:
            stripped = _strip_unclipped_markers(k, sv)
        bbox = _center_view_in_box(k, doc, sv, paper_box)

    object_count = int(sv.ObjectCount)
    if object_count <= 0:
        raise RuntimeError(f"Section view {name!r} projected zero objects")
    return {
        "view": k.pack(sv),
        "cut_line": k.pack(cut_line),
        "view_number": int(sv.Number),
        "name": str(sv.Name),
        "label": label,
        "scale": float(sv.Scale),
        "local_crop": crop_radius_local is not None,
        "object_count": object_count,
        "stripped_markers": stripped,
        "paper_bbox": list(bbox),
    }


def draw_position_leader(
    k,
    drawing_handle: str,
    *,
    point_x: float,
    point_y: float,
    shelf_x: float,
    shelf_y: float,
    position_text: str,
    shelf_direction: Literal["right", "left"] = "right",
    arrow_type: Literal["dot", "arrow"] = "dot",
    view_number: int = 0,
    min_left_border_x: float = 20.0,
) -> dict:
    """Draw a native GOST position leader (ksDrPosLeader) in paper or view coordinates."""
    _finite(point_x, point_y, shelf_x, shelf_y, min_left_border_x)
    if not position_text.strip():
        raise ValueError("position_text cannot be blank")
    if view_number == 0 and shelf_direction == "left" and shelf_x < min_left_border_x + 8.0:
        raise ValueError(
            f"Left-facing shelf at shelf_x={shelf_x} risks crossing left GOST border "
            f"X={min_left_border_x} (keep shelf_x >= {min_left_border_x + 8.0})"
        )

    view = _drawing_view(k, drawing_handle, view_number)
    symbols = _cast(k, view, "ISymbols2DContainer")
    raw = require(symbols.Leaders.Add(k.constants["ksDrPosLeader"]), "add position leader")
    pl = _cast(k, raw, "IPositionLeader")
    branches = _cast(k, raw, "IBranchs")
    branches.X0 = float(shelf_x)
    branches.Y0 = float(shelf_y)
    branches.AddBranchByPoint(0, float(point_x), float(point_y))
    if hasattr(pl, "ShelfDirection"):
        pl.ShelfDirection = k.constants["ksLSRight" if shelf_direction == "right" else "ksLSLeft"]
    if hasattr(pl, "ArrowType"):
        pl.ArrowType = k.constants["ksPoint" if arrow_type == "dot" else "ksArrow"]
    clean_pos = sanitize_gost_text(str(position_text))
    pl.Positions.Str = clean_pos
    require(_cast(k, raw, "IDrawingObject").Update(), f"update position leader {clean_pos}")
    return {
        "object": k.pack(raw),
        "position_text": clean_pos,
        "point": [float(point_x), float(point_y)],
        "shelf": [float(shelf_x), float(shelf_y)],
        "shelf_direction": shelf_direction,
        "view_number": int(view_number),
    }


def _add_styled_text(
    k,
    view,
    text: str,
    x: float,
    y: float,
    *,
    height: float = 3.5,
    font_name: str = "GOST type A",
    italic: bool = True,
    bold: bool = False,
    width_factor: float = 1.0,
    sanitize: bool = True,
):
    dc = _cast(k, view, "IDrawingContainer")
    dt = require(dc.DrawingTexts.Add(), "add styled text")
    dt.X = float(x)
    dt.Y = float(y)
    tx = _cast(k, dt, "IText")
    clean = sanitize_gost_text(text) if sanitize else text
    for line_str in clean.split("\n"):
        tl = tx.Add()
        ti = tl.Add()
        ti.Str = line_str
        tf = _cast(k, ti, "ITextFont")
        tf.FontName = font_name
        tf.Height = float(height)
        tf.Italic = bool(italic)
        tf.Bold = bool(bold)
        tf.WidthFactor = float(width_factor)
        ti.Update()
    require(dt.Update(), "update styled text")
    return dt, clean


def draw_table(
    k,
    drawing_handle: str,
    *,
    x: float,
    y_top: float,
    col_widths: list[float],
    row_height: float,
    headers: list[str],
    rows: list[list[str]],
    font_height: float = 2.5,
    view_number: int = 0,
) -> dict:
    """Draw a GOST-styled framed table anchored at top-left (x, y_top) in view_number."""
    _finite(x, y_top, row_height, font_height, *col_widths)
    if not col_widths or any(w <= 0 for w in col_widths) or row_height <= 0 or font_height <= 0:
        raise ValueError("col_widths, row_height and font_height must be positive")
    if len(headers) != len(col_widths):
        raise ValueError("headers length must match col_widths length")
    for idx, row in enumerate(rows):
        if len(row) != len(col_widths):
            raise ValueError(f"Row {idx} length ({len(row)}) does not match col_widths ({len(col_widths)})")

    view = _drawing_view(k, drawing_handle, view_number)
    dc = _cast(k, view, "IDrawingContainer")

    def seg(x1: float, y1: float, x2: float, y2: float, style: int) -> None:
        ls = require(dc.LineSegments.Add(), "add table border segment")
        ls.X1, ls.Y1, ls.X2, ls.Y2, ls.Style = x1, y1, x2, y2, style
        require(ls.Update(), "update table border segment")

    total_w = float(sum(col_widths))
    n_rows = len(rows) + 1
    y_bot = float(y_top) - n_rows * float(row_height)

    # Outer border & header separator (thick style=1)
    seg(x, y_bot, x + total_w, y_bot, 1)
    seg(x + total_w, y_bot, x + total_w, y_top, 1)
    seg(x + total_w, y_top, x, y_top, 1)
    seg(x, y_top, x, y_bot, 1)
    seg(x, y_top - row_height, x + total_w, y_top - row_height, 1)
    for r_i in range(2, n_rows):
        yr = y_top - r_i * row_height
        seg(x, yr, x + total_w, yr, 2)
    cx = float(x)
    for w in col_widths[:-1]:
        cx += float(w)
        seg(cx, y_bot, cx, y_top, 1)

    text_count = 0

    def put_row(vals: list[str], y_row_top: float) -> None:
        nonlocal text_count
        rx = float(x)
        ty = y_row_top - row_height + (row_height - font_height) * 0.45
        for val, w in zip(vals, col_widths, strict=True):
            if str(val):
                _add_styled_text(
                    k, view, str(val), rx + 1.5, ty, height=font_height, width_factor=0.88
                )
                text_count += 1
            rx += float(w)

    put_row(headers, float(y_top))
    for idx, r_vals in enumerate(rows, 1):
        put_row(r_vals, float(y_top) - idx * float(row_height))

    return {
        "bbox": [float(x), y_bot, float(x) + total_w, float(y_top)],
        "rows": len(rows),
        "columns": len(col_widths),
        "text_objects": text_count,
        "view_number": int(view_number),
    }


def draw_technical_requirements(
    k,
    drawing_handle: str,
    *,
    items: list[str],
    stamp_form: Literal[1, 2] = 1,
    x_left: float = 228.0,
    max_chars: int = 78,
    font_height: float = 2.6,
    line_step: float = 4.0,
    view_number: int = 0,
) -> dict:
    """Place wrapped numbered GOST 2.316 technical requirements cleanly above the title block."""
    _finite(x_left, font_height, line_step)
    if not items or max_chars < 20 or font_height <= 0 or line_step <= 0:
        raise ValueError("items must be non-empty and typography parameters positive")
    y_base = 64.0 if stamp_form == 1 else 24.0
    wrapped: list[str] = []
    for item in items:
        clean = sanitize_gost_text(item.strip())
        if clean:
            wrapped.extend(textwrap.wrap(clean, width=max_chars))
    if not wrapped:
        raise ValueError("items produced no non-blank lines")

    view = _drawing_view(k, drawing_handle, view_number)
    y_top = y_base + (len(wrapped) - 1) * float(line_step)
    for idx, line_str in enumerate(wrapped):
        _add_styled_text(
            k, view, line_str, x_left, y_top - idx * float(line_step),
            height=font_height, width_factor=0.92, sanitize=False,
        )
    return {
        "lines": len(wrapped),
        "y_bottom": y_base,
        "y_top": y_top + float(font_height),
        "x_left": float(x_left),
        "stamp_form": int(stamp_form),
    }
