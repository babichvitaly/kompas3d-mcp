"""Offline and live GOST/ESKD drawing layout & PDF page-size auditor.

Catches common CAD-automation layout defects BEFORE visual human review:
- PDF page inflation caused by unclipped CentreMarkers or floating auto-labels
- View geometry, texts, or dimensions crossing the GOST 2.104 frame (20/5/5/5 mm)
- Collisions with Form 1 / Form 2a title block or top-left inverted designation box
- Linear dimension text anchors crowding or colliding with view contour lines
- Raw Unicode glyphs (—, –, ×, Ø) that corrupt under KOMPAS GOST type A font
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from .drawing_authoring import GOST_TEXT_REPLACEMENTS, SHEET_FORMATS, sheet_dimensions_mm

PT_PER_MM = 72.0 / 25.4
FORBIDDEN_GOST_CHARS: dict[str, str] = dict(GOST_TEXT_REPLACEMENTS)

# Standard GOST paper sizes in mm (both portrait and landscape), plus tolerance in mm.
STANDARD_PAGE_MM: list[tuple[str, float, float]] = [
    ("A4 portrait", 210.0, 297.0),
    ("A4 landscape", 297.0, 210.0),
    ("A3 landscape", 420.0, 297.0),
    ("A3 portrait", 297.0, 420.0),
    ("A2 landscape", 594.0, 420.0),
    ("A2 portrait", 420.0, 594.0),
    ("A1 landscape", 841.0, 594.0),
    ("A1 portrait", 594.0, 841.0),
]


def _match_gost_page(width_mm: float, height_mm: float, tolerance_mm: float = 3.0) -> str | None:
    for label, w, h in STANDARD_PAGE_MM:
        if abs(width_mm - w) <= tolerance_mm and abs(height_mm - h) <= tolerance_mm:
            return label
    return None


def audit_pdf_pages(
    pdf_path: str | Path,
    *,
    expected_formats: list[str] | None = None,
    tolerance_mm: float = 3.0,
) -> dict[str, Any]:
    """Inspect every page of a PDF via PyMuPDF and verify exact GOST paper sizes."""
    import pymupdf

    path = Path(pdf_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"PDF not found: {path}")
    pages: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []
    with pymupdf.open(path) as pdf:
        for idx, page in enumerate(pdf, start=1):
            rect = page.rect
            w_mm = round(rect.width / PT_PER_MM, 2)
            h_mm = round(rect.height / PT_PER_MM, 2)
            matched = _match_gost_page(w_mm, h_mm, tolerance_mm)
            entry = {
                "page": idx,
                "width_pt": round(rect.width, 2),
                "height_pt": round(rect.height, 2),
                "width_mm": w_mm,
                "height_mm": h_mm,
                "matched_format": matched,
            }
            pages.append(entry)
            if matched is None:
                findings.append(
                    {
                        "severity": "error",
                        "code": "pdf_nonstandard_page_size",
                        "page": idx,
                        "message": (
                            f"Page {idx} size {w_mm}x{h_mm} mm ({rect.width:.1f}x{rect.height:.1f} pt) "
                            "does not match any GOST A4..A1 format (check unclipped markers/labels)"
                        ),
                    }
                )
            elif expected_formats:
                exp = (
                    expected_formats[0].strip().upper()
                    if len(expected_formats) == 1
                    else (expected_formats[idx - 1].strip().upper() if idx <= len(expected_formats) else "")
                )
                if exp and not matched.upper().startswith(exp):
                    findings.append(
                        {
                            "severity": "error",
                            "code": "pdf_unexpected_page_format",
                            "page": idx,
                            "message": f"Page {idx} matched {matched!r}, expected {exp!r}",
                        }
                    )
        if expected_formats and len(expected_formats) > 1 and len(pages) != len(expected_formats):
            findings.append(
                {
                    "severity": "error",
                    "code": "pdf_page_count_mismatch",
                    "page": len(pages),
                    "message": f"PDF has {len(pages)} pages, expected {len(expected_formats)}",
                }
            )
    return {
        "path": str(path),
        "page_count": len(pages),
        "pages": pages,
        "findings": findings,
        "passed": not any(f["severity"] == "error" for f in findings),
    }


def _rect_intersects(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def _view_geometry_paper_bbox(view: dict[str, Any]) -> tuple[float, float, float, float] | None:
    geom = view.get("geometry")
    if not geom:
        return None
    vx = float(view.get("X", 0.0))
    vy = float(view.get("Y", 0.0))
    scale = float(view.get("Scale", 1.0))
    xs: list[float] = []
    ys: list[float] = []
    for seg in geom.get("lines", ()):
        xs.extend((vx + scale * float(seg["X1"]), vx + scale * float(seg["X2"])))
        ys.extend((vy + scale * float(seg["Y1"]), vy + scale * float(seg["Y2"])))
    for circ in geom.get("circles", ()):
        cx = vx + scale * float(circ["Xc"])
        cy = vy + scale * float(circ["Yc"])
        r = abs(scale * float(circ["Radius"]))
        xs.extend((cx - r, cx + r))
        ys.extend((cy - r, cy + r))
    for arc in geom.get("arcs", ()):
        xs.extend((vx + scale * float(arc["X1"]), vx + scale * float(arc["X2"])))
        ys.extend((vy + scale * float(arc["Y1"]), vy + scale * float(arc["Y2"])))
    if not xs or not ys:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


def audit_inventory_layout(
    inventory: dict[str, Any],
    *,
    fmt: Literal["A4", "A3", "A2", "A1"] = "A3",
    horizontal: bool = True,
    stamp_form: Literal[0, 1, 2] = 1,
    has_inverted_box: bool = True,
    tolerance_mm: float = 1.0,
) -> dict[str, Any]:
    """Audit a drawing inventory dict (from inspect_drawing) for GOST layout collisions."""
    if fmt.upper() not in SHEET_FORMATS:
        raise ValueError(f"Unsupported format: {fmt!r}")
    w_mm, h_mm = sheet_dimensions_mm(fmt, horizontal)
    frame = (20.0, 5.0, w_mm - 5.0, h_mm - 5.0)
    stamp_zone: tuple[float, float, float, float] | None = None
    if stamp_form == 1:
        stamp_zone = (w_mm - 190.0, 5.0, w_mm - 5.0, 60.0)
    elif stamp_form == 2:
        stamp_zone = (w_mm - 190.0, 5.0, w_mm - 5.0, 20.0)
    inv_box: tuple[float, float, float, float] | None = (
        (20.0, h_mm - 19.0, 90.0, h_mm - 5.0) if has_inverted_box and stamp_form in (1, 2) else None
    )

    findings: list[dict[str, Any]] = []

    for view in inventory.get("views", ()):
        vnum = int(view.get("Number", 0))
        vname = str(view.get("Name", f"view-{vnum}"))
        vx = float(view.get("X", 0.0))
        vy = float(view.get("Y", 0.0))
        scale = float(view.get("Scale", 1.0))

        # 1. Check associative / non-system view geometry against frame & exclusion zones.
        geom_bbox = _view_geometry_paper_bbox(view)
        if vnum != 0 and geom_bbox is not None:
            if (
                geom_bbox[0] < frame[0] - tolerance_mm
                or geom_bbox[1] < frame[1] - tolerance_mm
                or geom_bbox[2] > frame[2] + tolerance_mm
                or geom_bbox[3] > frame[3] + tolerance_mm
            ):
                findings.append(
                    {
                        "severity": "error",
                        "code": "view_outside_gost_frame",
                        "view_number": vnum,
                        "view_name": vname,
                        "bbox_mm": [round(v, 2) for v in geom_bbox],
                        "frame_mm": list(frame),
                        "message": f"View {vnum} ({vname}) geometry crosses GOST border {frame}",
                    }
                )
            if stamp_zone is not None and _rect_intersects(geom_bbox, stamp_zone):
                findings.append(
                    {
                        "severity": "error",
                        "code": "view_overlaps_stamp",
                        "view_number": vnum,
                        "view_name": vname,
                        "bbox_mm": [round(v, 2) for v in geom_bbox],
                        "message": f"View {vnum} ({vname}) overlaps title block zone {stamp_zone}",
                    }
                )
            if inv_box is not None and _rect_intersects(geom_bbox, inv_box):
                findings.append(
                    {
                        "severity": "warning",
                        "code": "view_overlaps_inverted_designation",
                        "view_number": vnum,
                        "view_name": vname,
                        "bbox_mm": [round(v, 2) for v in geom_bbox],
                        "message": f"View {vnum} ({vname}) enters top-left inverted designation box {inv_box}",
                    }
                )

        # 2. Check DrawingTexts: frame bounds, stamp/inverted zone, and forbidden GOST type A glyphs.
        for t_idx, txt in enumerate(view.get("texts", ())):
            tx = vx + scale * float(txt.get("X", 0.0))
            ty = vy + scale * float(txt.get("Y", 0.0))
            th = max(2.0, float(txt.get("Height", 3.5)))
            content = str(txt.get("text", ""))
            # Estimate conservative text bbox
            tw = max(4.0, len(content.splitlines()[0] if content else "") * th * 0.5)
            tbox = (tx, ty, tx + tw, ty + th)
            if (
                tx < frame[0] - tolerance_mm
                or ty < frame[1] - tolerance_mm
                or tx > frame[2] + tolerance_mm
                or ty + th > frame[3] + tolerance_mm
            ):
                findings.append(
                    {
                        "severity": "error",
                        "code": "text_outside_gost_frame",
                        "view_number": vnum,
                        "text_index": t_idx,
                        "text_preview": content[:40],
                        "paper_xy": [round(tx, 2), round(ty, 2)],
                        "message": f"Text {content[:24]!r} at ({tx:.1f}, {ty:.1f}) crosses GOST frame",
                    }
                )
            if stamp_zone is not None and _rect_intersects(tbox, stamp_zone):
                findings.append(
                    {
                        "severity": "error",
                        "code": "text_overlaps_stamp",
                        "view_number": vnum,
                        "text_index": t_idx,
                        "text_preview": content[:40],
                        "paper_xy": [round(tx, 2), round(ty, 2)],
                        "message": f"Text {content[:24]!r} overlaps title block zone",
                    }
                )
            if inv_box is not None and _rect_intersects(tbox, inv_box):
                findings.append(
                    {
                        "severity": "warning",
                        "code": "text_overlaps_inverted_designation",
                        "view_number": vnum,
                        "text_index": t_idx,
                        "text_preview": content[:40],
                        "paper_xy": [round(tx, 2), round(ty, 2)],
                        "message": f"Text {content[:24]!r} overlaps inverted designation box",
                    }
                )
            bad_chars = sorted({ch for ch in content if ch in FORBIDDEN_GOST_CHARS})
            if bad_chars:
                findings.append(
                    {
                        "severity": "warning",
                        "code": "gost_font_corrupting_chars",
                        "view_number": vnum,
                        "text_index": t_idx,
                        "chars": bad_chars,
                        "text_preview": content[:40],
                        "message": (
                            f"Text {content[:24]!r} contains glyphs {bad_chars} that corrupt "
                            "in KOMPAS GOST type A font (use sanitize_gost_text)"
                        ),
                    }
                )

        # 3. Check LinearDimensions: frame bounds + clearance from view contour!
        for d_idx, dim in enumerate(view.get("dimensions", ())):
            dx3 = vx + scale * float(dim.get("X3", 0.0))
            dy3 = vy + scale * float(dim.get("Y3", 0.0))
            nom = dim.get("text", {}).get("NominalValue")
            if (
                dx3 < frame[0] - tolerance_mm
                or dy3 < frame[1] - tolerance_mm
                or dx3 > frame[2] + tolerance_mm
                or dy3 > frame[3] + tolerance_mm
            ):
                findings.append(
                    {
                        "severity": "error",
                        "code": "dimension_outside_gost_frame",
                        "view_number": vnum,
                        "dim_index": d_idx,
                        "nominal": nom,
                        "paper_xy": [round(dx3, 2), round(dy3, 2)],
                        "message": f"Dimension {nom} at ({dx3:.1f}, {dy3:.1f}) crosses GOST frame",
                    }
                )
            if geom_bbox is not None:
                # Detect horizontal dim text sitting too close below bottom contour (< 8.5 mm)
                # or vertical dim text sitting too close right of right contour (< 9.5 mm).
                inside_x = geom_bbox[0] - 2.0 <= dx3 <= geom_bbox[2] + 2.0
                inside_y = geom_bbox[1] - 2.0 <= dy3 <= geom_bbox[3] + 2.0
                if inside_x and dy3 < geom_bbox[1] and (geom_bbox[1] - dy3) < 8.5:
                    findings.append(
                        {
                            "severity": "warning",
                            "code": "dimension_crowds_bottom_contour",
                            "view_number": vnum,
                            "dim_index": d_idx,
                            "nominal": nom,
                            "clearance_mm": round(geom_bbox[1] - dy3, 2),
                            "message": (
                                f"Bottom dimension {nom} is only {geom_bbox[1] - dy3:.1f} mm "
                                "below contour (digits sit above dim line; use >= 11 mm)"
                            ),
                        }
                    )
                if inside_y and dx3 > geom_bbox[2] and (dx3 - geom_bbox[2]) < 9.5:
                    findings.append(
                        {
                            "severity": "warning",
                            "code": "dimension_crowds_right_contour",
                            "view_number": vnum,
                            "dim_index": d_idx,
                            "nominal": nom,
                            "clearance_mm": round(dx3 - geom_bbox[2], 2),
                            "message": (
                                f"Right vertical dimension {nom} is only {dx3 - geom_bbox[2]:.1f} mm "
                                "right of contour (digits sit left of dim line; use >= 12 mm)"
                            ),
                        }
                    )

    errors = [f for f in findings if f["severity"] == "error"]
    warnings = [f for f in findings if f["severity"] == "warning"]
    return {
        "format": fmt.upper(),
        "horizontal": bool(horizontal),
        "paper_mm": [w_mm, h_mm],
        "frame_mm": list(frame),
        "stamp_zone_mm": list(stamp_zone) if stamp_zone else None,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "findings": findings,
        "passed": len(errors) == 0,
    }


def audit_drawing_layout(
    k,
    drawing_handle: str,
    *,
    fmt: Literal["A4", "A3", "A2", "A1"] = "A3",
    horizontal: bool = True,
    stamp_form: Literal[0, 1, 2] = 1,
    has_inverted_box: bool = True,
    pdf_path: str | None = None,
    max_objects: int = 50000,
) -> dict[str, Any]:
    """Run live GOST layout audit on an open drawing plus optional PDF page-size audit."""
    from . import drawings

    inv = drawings.inspect_drawing(k, drawing_handle, include_geometry=True, max_objects=max_objects)
    layout = audit_inventory_layout(
        inv, fmt=fmt, horizontal=horizontal, stamp_form=stamp_form, has_inverted_box=has_inverted_box
    )
    pdf_res = audit_pdf_pages(pdf_path, expected_formats=[fmt]) if pdf_path else None
    passed = layout["passed"] and (pdf_res["passed"] if pdf_res is not None else True)
    return {
        "passed": passed,
        "drawing_path": inv.get("path", ""),
        "layout_audit": layout,
        "pdf_audit": pdf_res,
    }
