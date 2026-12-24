"""Sheet-metal modeling and 1:1 2D DXF import/export helpers for KOMPAS-3D."""

from __future__ import annotations

import math
from pathlib import Path

from .backend import _transform_sketch_point, output_path, require
from .documents import _cast


def parse_dxf_2d(dxf_path: str | Path) -> dict:
    """Parse 2D entities (LINE, CIRCLE, ARC, LWPOLYLINE) from an ASCII DXF file."""
    path = Path(dxf_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"DXF file not found: {path}")

    raw_lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    insunits: int | None = None
    in_header = False
    in_entities = False
    entities: list[dict] = []
    cur: dict | None = None

    i = 0
    n = len(raw_lines)
    while i < n - 1:
        code = raw_lines[i].strip()
        val = raw_lines[i + 1].strip()
        i += 2

        if code == "2" and val == "HEADER":
            in_header = True
            continue
        if in_header and code == "0" and val == "ENDSEC":
            in_header = False
            continue
        if in_header and code == "9" and val == "$INSUNITS" and i < n - 1:
            c2 = raw_lines[i].strip()
            v2 = raw_lines[i + 1].strip()
            if c2 == "70":
                try:
                    insunits = int(v2)
                except ValueError:
                    pass
                i += 2
            continue

        if code == "2" and val == "ENTITIES":
            in_entities = True
            continue
        if in_entities and code == "0" and val == "ENDSEC":
            if cur is not None:
                entities.append(cur)
            break
        if in_entities:
            if code == "0":
                if cur is not None:
                    entities.append(cur)
                cur = {"type": val.upper(), "pairs": []}
            elif cur is not None:
                cur["pairs"].append((code, val))

    lines_out: list[tuple[float, float, float, float]] = []
    circles_out: list[tuple[float, float, float]] = []
    arcs_out: list[tuple[float, float, float, float, float]] = []
    xs: list[float] = []
    ys: list[float] = []

    for e in entities:
        etype = e["type"]
        pairs = e["pairs"]
        if etype == "LINE":
            d = {k: float(v) for k, v in pairs if k in ("10", "20", "11", "21")}
            if len(d) == 4:
                x1, y1, x2, y2 = d["10"], d["20"], d["11"], d["21"]
                if math.hypot(x2 - x1, y2 - y1) > 1e-6:
                    lines_out.append((x1, y1, x2, y2))
                    xs.extend((x1, x2))
                    ys.extend((y1, y2))
        elif etype == "CIRCLE":
            d = {k: float(v) for k, v in pairs if k in ("10", "20", "40")}
            if len(d) == 3 and d["40"] > 1e-6:
                cx, cy, r = d["10"], d["20"], d["40"]
                circles_out.append((cx, cy, r))
                xs.extend((cx - r, cx + r))
                ys.extend((cy - r, cy + r))
        elif etype == "ARC":
            d = {k: float(v) for k, v in pairs if k in ("10", "20", "40", "50", "51")}
            if len(d) == 5 and d["40"] > 1e-6:
                cx, cy, r, a1, a2 = d["10"], d["20"], d["40"], d["50"], d["51"]
                arcs_out.append((cx, cy, r, a1, a2))
                xs.extend((cx - r, cx + r))
                ys.extend((cy - r, cy + r))
        elif etype == "LWPOLYLINE":
            pts: list[tuple[float, float]] = []
            closed = False
            px: float | None = None
            for k, v in pairs:
                if k == "70":
                    closed = bool(int(v) & 1)
                elif k == "10":
                    px = float(v)
                elif k == "20" and px is not None:
                    pts.append((px, float(v)))
                    px = None
            if len(pts) >= 2:
                segs = list(zip(pts, pts[1:]))
                if closed and len(pts) >= 3:
                    segs.append((pts[-1], pts[0]))
                for (x1, y1), (x2, y2) in segs:
                    if math.hypot(x2 - x1, y2 - y1) > 1e-6:
                        lines_out.append((x1, y1, x2, y2))
                        xs.extend((x1, x2))
                        ys.extend((y1, y2))

    if not (lines_out or circles_out or arcs_out):
        raise ValueError(f"No supported 2D entities (LINE/CIRCLE/ARC/LWPOLYLINE) found in {path}")

    bbox = [min(xs), min(ys), max(xs), max(ys)]
    return {
        "path": str(path),
        "insunits": insunits,
        "lines": lines_out,
        "circles": circles_out,
        "arcs": arcs_out,
        "bbox": bbox,
        "width_mm": round(bbox[2] - bbox[0], 3),
        "height_mm": round(bbox[3] - bbox[1], 3),
    }


def ensure_dxf_mm_units(dxf_path: str | Path) -> dict:
    """Guarantee $INSUNITS=4 (mm) and $MEASUREMENT=1 (metric) in a DXF file."""
    path = Path(dxf_path).expanduser().resolve()
    raw = path.read_text(encoding="utf-8", errors="ignore")
    eol = "\r\n" if "\r\n" in raw else "\n"
    lines = raw.splitlines()

    def _set_header_var(var_name: str, group_code: str, new_val: str) -> bool:
        for idx in range(len(lines) - 3):
            if lines[idx].strip() == "9" and lines[idx + 1].strip() == var_name:
                if lines[idx + 2].strip() == group_code:
                    lines[idx + 3] = new_val
                    return True
        return False

    has_ins = _set_header_var("$INSUNITS", "70", "4")
    has_meas = _set_header_var("$MEASUREMENT", "70", "1")

    if not (has_ins and has_meas):
        for idx in range(len(lines) - 1):
            if lines[idx].strip() == "2" and lines[idx + 1].strip() == "HEADER":
                insert_at = idx + 2
                extra: list[str] = []
                if not has_ins:
                    extra.extend(["  9", "$INSUNITS", " 70", "4"])
                if not has_meas:
                    extra.extend(["  9", "$MEASUREMENT", " 70", "1"])
                lines[insert_at:insert_at] = extra
                break

    path.write_text(eol.join(lines) + eol, encoding="utf-8")
    return {"path": str(path), "insunits": 4, "measurement": 1}


def import_dxf_to_sketch(
    k,
    document_id: str,
    dxf_path: str,
    *,
    plane: str = "XY",
    offset: float = 0.0,
    name: str = "DXF_Sketch",
    center_to_origin: bool = False,
    world_coords: bool = True,
) -> dict:
    """Import 1:1 2D DXF geometry directly into a native KOMPAS-3D sketch."""
    if plane not in {"XY", "XZ", "YZ"}:
        raise ValueError("plane must be one of XY, XZ, YZ")
    parsed = parse_dxf_2d(dxf_path)
    dx = -0.5 * (parsed["bbox"][0] + parsed["bbox"][2]) if center_to_origin else 0.0
    dy = -0.5 * (parsed["bbox"][1] + parsed["bbox"][3]) if center_to_origin else 0.0

    k.invalidate_topology()
    part = k.document(document_id).GetPart(-1)
    plane_ent = part.GetDefaultEntity(
        k.constants[{"XY": "o3d_planeXOY", "XZ": "o3d_planeXOZ", "YZ": "o3d_planeYOZ"}[plane]]
    )
    if offset:
        plane_offset = part.NewEntity(k.constants["o3d_planeOffset"])
        defn = plane_offset.GetDefinition()
        require(defn.SetPlane(plane_ent), "set offset reference plane")
        defn.offset = abs(offset)
        defn.direction = (offset < 0) if (world_coords and plane == "YZ") else (offset > 0)
        require(plane_offset.Create(), "create offset plane")
        plane_ent = plane_offset

    entity = part.NewEntity(k.constants["o3d_sketch"])
    entity.name = name
    definition = entity.GetDefinition()
    require(definition.SetPlane(plane_ent), "set DXF sketch plane")
    require(entity.Create(), "create DXF sketch")
    drawing = require(definition.BeginEdit(), "begin DXF sketch edit")
    try:
        for x1, y1, x2, y2 in parsed["lines"]:
            p1 = _transform_sketch_point(plane, (x1 + dx, y1 + dy), world_coords)
            p2 = _transform_sketch_point(plane, (x2 + dx, y2 + dy), world_coords)
            require(drawing.ksLineSeg(*p1, *p2, 1), "draw DXF line")
        for cx, cy, r in parsed["circles"]:
            pc = _transform_sketch_point(plane, (cx + dx, cy + dy), world_coords)
            require(drawing.ksCircle(pc[0], pc[1], r, 1), "draw DXF circle")
        for cx, cy, r, a1, a2 in parsed["arcs"]:
            pc = _transform_sketch_point(plane, (cx + dx, cy + dy), world_coords)
            sa, ea, direction = a1, a2, 1
            if world_coords and plane == "YZ":
                sa = (180.0 - a1) % 360.0
                ea = (180.0 - a2) % 360.0
                direction = -1
            require(drawing.ksArcByAngle(pc[0], pc[1], r, sa, ea, direction, 1), "draw DXF arc")
    finally:
        require(definition.EndEdit(), "end DXF sketch edit")

    return {
        "sketch_id": k.remember(document_id, entity),
        "name": name,
        "source_dxf": parsed["path"],
        "width_mm": parsed["width_mm"],
        "height_mm": parsed["height_mm"],
        "counts": {
            "lines": len(parsed["lines"]),
            "circles": len(parsed["circles"]),
            "arcs": len(parsed["arcs"]),
        },
        "centered": center_to_origin,
    }


def create_sheet_body(
    k,
    document_id: str,
    sketch_id: str,
    *,
    thickness: float,
    bend_radius: float | None = None,
    k_factor: float = 0.44,
    reverse: bool = False,
    name: str = "SheetMetalBody",
) -> dict:
    """Create a native KOMPAS-3D sheet-metal body from a closed sketch via API7 ISheetMetalContainer."""
    if thickness <= 0:
        raise ValueError("thickness must be > 0")
    if not (0.0 < k_factor < 1.0):
        raise ValueError("k_factor must be in (0, 1)")
    radius = float(bend_radius if bend_radius is not None else thickness)

    k.invalidate_topology()
    doc5 = k.document(document_id)
    doc7 = _cast(
        k, k.app.TransferInterface(doc5, k.constants["ksAPI7Dual"], 0), "IKompasDocument3D"
    )
    top = doc7.TopPart
    sm_container = _cast(k, top, "ISheetMetalContainer")
    sm_body = sm_container.SheetMetalBodies.Add()
    sketch5 = k.entity(document_id, sketch_id)
    sketch7 = k.app.TransferInterface(sketch5, k.constants["ksAPI7Dual"], 0)
    sm_body.Name = name
    sm_body.Sketch = sketch7
    sm_body.Thickness = float(thickness)
    sm_body.Radius = radius
    sm_body.BendCoefficient = float(k_factor)
    sm_body.Direction = bool(not reverse)
    require(sm_body.Update(), "create sheet metal body")

    return {
        "feature_id": k.remember(document_id, sm_body),
        "name": name,
        "thickness_mm": float(thickness),
        "bend_radius_mm": radius,
        "k_factor": float(k_factor),
        "measurements": k.measure(document_id),
    }


def unfold_to_dxf(
    k,
    document_id: str,
    out_path: str,
    *,
    overwrite: bool = False,
) -> dict:
    """Unfold the active sheet-metal body and export a 1:1 DXF with guaranteed $INSUNITS=4."""
    target = output_path(out_path, {".dxf"}, overwrite)
    doc5 = k.document(document_id)
    doc7 = _cast(
        k, k.app.TransferInterface(doc5, k.constants["ksAPI7Dual"], 0), "IKompasDocument3D"
    )
    top = doc7.TopPart
    sm_container = _cast(k, top, "ISheetMetalContainer")
    bodies = sm_container.SheetMetalBodies
    if int(bodies.Count) == 0:
        raise ValueError(
            "No sheet-metal body found in document; create one with create_sheet_body first"
        )

    body = bodies.SheetMetalBody(0)
    was_unbent = bool(getattr(body, "Straighten", False))
    try:
        if not was_unbent:
            body.Straighten = True
            require(body.Update(), "unfold sheet-metal body")
        # Export flat pattern via temporary 2D drawing view -> DXF
        app7 = k.app.ksGetApplication7()
        draw_doc = app7.Documents.Add(k.constants["ksDocumentDrawing"], False)
        try:
            d2 = _cast(k, draw_doc, "IKompasDocument2D")
            views = d2.ViewsAndLayersManager.Views
            assoc = _cast(k, views.Add(k.constants["vt_Arbitrary"]), "IAssociationView")
            assoc.SourceFileName = str(doc7.PathName)
            assoc.Unfold = True
            assoc.Scale = 1.0
            assoc.X = 0.0
            assoc.Y = 0.0
            require(assoc.Update(), "create 1:1 unfold associative view")
            require(draw_doc.SaveAs(str(target)), "export flat pattern to DXF")
        finally:
            draw_doc.Close(k.constants["kdDoNotSaveChanges"])
    finally:
        if not was_unbent:
            try:
                body.Straighten = False
                body.Update()
            except Exception:
                pass

    units = ensure_dxf_mm_units(target)
    return {**k.file_result(target), **units}
