"""Assembly mates and point+normal standard fastener insertion for KOMPAS-3D."""

from __future__ import annotations

import math
import tempfile
from pathlib import Path
from typing import Literal

from .backend import require
from .documents import _cast, _document
from .models import Circle, ExtrusionSpec, Polyline, SketchSpec

MateKind = Literal["coincident", "concentric", "distance", "parallel", "perpendicular"]

MATE_CONSTANT_NAMES: dict[str, str] = {
    "coincident": "mc_Coincidence",
    "concentric": "mc_Concentric",
    "distance": "mc_Distance",
    "parallel": "mc_Parallel",
    "perpendicular": "mc_Perpendicular",
}

# Nominal metric fastener dimensions (mm): size -> (d, hex_s, nut_h, washer_od, washer_t, pan_d, pan_h, flange_d)
METRIC_TABLE: dict[str, tuple[float, float, float, float, float, float, float, float]] = {
    "M3": (3.0, 5.5, 2.4, 7.0, 0.5, 5.6, 2.4, 8.0),
    "M4": (4.0, 7.0, 3.2, 9.0, 0.8, 7.6, 3.1, 10.0),
    "M5": (5.0, 8.0, 4.0, 10.0, 1.0, 9.5, 3.7, 11.8),
    "M6": (6.0, 10.0, 5.0, 12.0, 1.6, 12.0, 4.6, 14.2),
    "M8": (8.0, 13.0, 6.5, 16.0, 1.6, 16.0, 6.0, 17.9),
    "M10": (10.0, 17.0, 8.0, 20.0, 2.0, 20.0, 7.5, 21.8),
}

SUPPORTED_STANDARDS = {
    "DIN 934",
    "DIN 125",
    "DIN 7985",
    "DIN 965",
    "DIN 315",
    "DIN 316",
    "DIN 6923",
    "PEM FHS",
    "PEM S",
}


def matrix_from_point_normal(
    point: tuple[float, float, float],
    normal: tuple[float, float, float] = (0.0, 0.0, 1.0),
) -> list[float]:
    """Build a rigid 4x4 row-major placement matrix (det=+1) aligning local +Z to `normal` at `point`."""
    nx, ny, nz = (float(normal[0]), float(normal[1]), float(normal[2]))
    norm_len = math.sqrt(nx * nx + ny * ny + nz * nz)
    if norm_len < 1e-9:
        raise ValueError("normal vector must be non-zero")
    ez = (nx / norm_len, ny / norm_len, nz / norm_len)

    # Pick a stable reference vector not parallel to ez
    ref = (1.0, 0.0, 0.0) if abs(ez[0]) < 0.9 else (0.0, 1.0, 0.0)
    # ex = normalize(ref x ez)
    ex_raw = (
        ref[1] * ez[2] - ref[2] * ez[1],
        ref[2] * ez[0] - ref[0] * ez[2],
        ref[0] * ez[1] - ref[1] * ez[0],
    )
    ex_len = math.sqrt(sum(v * v for v in ex_raw))
    ex = tuple(v / ex_len for v in ex_raw)
    # ey = ez x ex (guarantees right-handed det = +1)
    ey = (
        ez[1] * ex[2] - ez[2] * ex[1],
        ez[2] * ex[0] - ez[0] * ex[2],
        ez[0] * ex[1] - ez[1] * ex[0],
    )
    tx, ty, tz = (float(point[0]), float(point[1]), float(point[2]))
    return [
        ex[0],
        ex[1],
        ex[2],
        0.0,
        ey[0],
        ey[1],
        ey[2],
        0.0,
        ez[0],
        ez[1],
        ez[2],
        0.0,
        tx,
        ty,
        tz,
        1.0,
    ]


def _hex_points(s_flat: float) -> list[tuple[float, float]]:
    r = (s_flat / 2.0) / math.cos(math.pi / 6.0)
    return [
        (r * math.cos(math.radians(60 * i + 30)), r * math.sin(math.radians(60 * i + 30)))
        for i in range(6)
    ]


def _wing_points(scale: float = 1.0) -> list[tuple[float, float]]:
    base = [
        (-5.0, 0.0),
        (5.0, 0.0),
        (7.5, 2.0),
        (11.5, 6.0),
        (13.0, 9.5),
        (12.5, 12.2),
        (10.5, 13.0),
        (7.5, 12.0),
        (4.2, 7.5),
        (3.5, 5.0),
        (-3.5, 5.0),
        (-4.2, 7.5),
        (-7.5, 12.0),
        (-10.5, 13.0),
        (-12.5, 12.2),
        (-13.0, 9.5),
        (-11.5, 6.0),
        (-7.5, 2.0),
    ]
    return [(x * scale, y * scale) for x, y in base]


def normalize_fastener_spec(
    standard: str,
    size: str,
    length: float | None = None,
) -> tuple[str, str, float | None]:
    """Validate and normalize fastener standard, metric size, and optional length."""
    std = " ".join(standard.strip().upper().split())
    sz = size.strip().upper()
    if not sz.startswith("M"):
        sz = "M" + sz
    if std not in SUPPORTED_STANDARDS:
        raise ValueError(
            f"Unsupported fastener standard '{standard}'. Supported: {sorted(SUPPORTED_STANDARDS)}"
        )
    if sz not in METRIC_TABLE:
        raise ValueError(f"Unsupported metric size '{size}'. Supported: {sorted(METRIC_TABLE)}")
    needs_length = std in {"DIN 7985", "DIN 965", "DIN 316", "PEM FHS"}
    if needs_length:
        if length is None or length <= 0:
            raise ValueError(f"{std} requires a positive length in mm")
        return std, sz, float(length)
    return std, sz, None


def detect_kompas_standard_parts_lib() -> str | None:
    """Detect installed KOMPAS-3D Standard Parts (Стандартные изделия / POLYNOM) library folder."""
    candidates = [
        Path(r"C:\Program Files\ASCON\StandardParts"),
        Path(r"C:\Program Files\ASCON\POLYNOM"),
        Path(r"C:\Program Files\ASCON\KOMPAS-3D v25\Libs\StandardParts"),
        Path(r"C:\Program Files\ASCON\KOMPAS-3D v24\Libs\StandardParts"),
    ]
    for p in candidates:
        if p.exists():
            return str(p)
    return None


def _build_native_fastener_m3d(
    k,
    standard: str,
    size: str,
    length: float | None,
    cache_dir: Path,
) -> Path:
    """Build (or reuse cached) 100%-solid native KOMPAS .m3d for a standard fastener (axis +Z, seat Z=0)."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    len_tag = (
        f"x{int(length) if length and float(length).is_integer() else length}" if length else ""
    )
    safe_std = standard.replace(" ", "_")
    out_file = cache_dir / f"Fastener_{safe_std}_{size}{len_tag}.m3d"
    if out_file.is_file() and out_file.stat().st_size > 0:
        return out_file

    d, hex_s, nut_h, w_od, w_t, pan_d, pan_h, fl_d = METRIC_TABLE[size]
    created = k.new_document(f"{standard} {size}{len_tag}")
    doc_id = created["document_id"]
    try:

        def _add_extrude(
            plane: str,
            offset: float,
            depth: float,
            curves: list,
            op: str = "add",
            rev: bool = False,
        ):
            sk = k.sketch(doc_id, SketchSpec(plane=plane, offset=offset, curves=curves))
            k.feature(
                doc_id,
                ExtrusionSpec(sketch_id=sk["sketch_id"], operation=op, depth=depth, reverse=rev),
            )

        if standard == "DIN 934":
            _add_extrude("XY", 0.0, nut_h, [Polyline(points=_hex_points(hex_s))])
            _add_extrude("XY", 0.0, nut_h, [Circle(center=(0, 0), radius=d * 0.42)], op="cut")
        elif standard == "DIN 125":
            _add_extrude("XY", 0.0, w_t, [Circle(center=(0, 0), radius=w_od / 2.0)])
            _add_extrude("XY", 0.0, w_t, [Circle(center=(0, 0), radius=d * 0.53)], op="cut")
        elif standard == "DIN 6923":
            fl_t = max(1.0, nut_h * 0.3)
            _add_extrude("XY", 0.0, fl_t, [Circle(center=(0, 0), radius=fl_d / 2.0)])
            _add_extrude("XY", fl_t, nut_h - fl_t + 0.6, [Polyline(points=_hex_points(hex_s))])
            _add_extrude("XY", 0.0, nut_h + 0.6, [Circle(center=(0, 0), radius=d * 0.42)], op="cut")
        elif standard == "PEM S":
            _add_extrude("XY", -1.4, 1.4, [Circle(center=(0, 0), radius=d * 0.635)])
            _add_extrude("XY", 0.0, nut_h * 0.75, [Circle(center=(0, 0), radius=d * 0.95)])
            _add_extrude(
                "XY", -1.4, nut_h + 1.4, [Circle(center=(0, 0), radius=d * 0.42)], op="cut"
            )
        elif standard == "DIN 7985":
            assert length is not None
            _add_extrude("XY", -length, length, [Circle(center=(0, 0), radius=d / 2.0)])
            _add_extrude("XY", 0.0, pan_h * 0.7, [Circle(center=(0, 0), radius=pan_d / 2.0)])
            _add_extrude(
                "XY", pan_h * 0.7, pan_h * 0.3, [Circle(center=(0, 0), radius=pan_d * 0.41)]
            )
            slot_l = pan_d * 0.3
            slot_w = max(0.4, d * 0.12)
            _add_extrude(
                "XY",
                pan_h * 0.6,
                pan_h * 0.5,
                [
                    Polyline(
                        points=[
                            (-slot_l, -slot_w),
                            (slot_l, -slot_w),
                            (slot_l, slot_w),
                            (-slot_l, slot_w),
                        ]
                    ),
                    Polyline(
                        points=[
                            (-slot_w, -slot_l),
                            (slot_w, -slot_l),
                            (slot_w, slot_l),
                            (-slot_w, slot_l),
                        ]
                    ),
                ],
                op="cut",
            )
        elif standard == "DIN 965":
            assert length is not None
            _add_extrude("XY", -length, length, [Circle(center=(0, 0), radius=d / 2.0)])
            _add_extrude(
                "XY", -pan_h * 0.6, pan_h * 0.6, [Circle(center=(0, 0), radius=pan_d / 2.0)]
            )
        elif standard == "PEM FHS":
            assert length is not None
            _add_extrude("XY", -1.2, 1.2, [Circle(center=(0, 0), radius=d * 0.72)])
            _add_extrude("XY", 0.0, length, [Circle(center=(0, 0), radius=d / 2.0)])
        elif standard == "DIN 315":
            sc = d / 5.0
            _add_extrude("XY", 0.0, 6.0 * sc, [Circle(center=(0, 0), radius=5.0 * sc)])
            _add_extrude("XZ", -1.4 * sc, 2.8 * sc, [Polyline(points=_wing_points(sc))])
            _add_extrude("XY", 0.0, 10.0 * sc, [Circle(center=(0, 0), radius=d * 0.42)], op="cut")
        elif standard == "DIN 316":
            assert length is not None
            sc = d / 5.0
            _add_extrude("XY", -length, length, [Circle(center=(0, 0), radius=d / 2.0)])
            _add_extrude("XY", 0.0, 6.0 * sc, [Circle(center=(0, 0), radius=5.0 * sc)])
            _add_extrude("XZ", -1.4 * sc, 2.8 * sc, [Polyline(points=_wing_points(sc))])

        k.save(doc_id, str(out_file), overwrite=True)
    finally:
        try:
            k.document(doc_id).Close()
        except Exception:
            pass
    return out_file


def add_mate(
    k,
    assembly_handle: str,
    kind: MateKind,
    entity_a_handle: str,
    entity_b_handle: str,
    *,
    distance: float = 0.0,
    flip: bool = False,
) -> dict:
    """Create a 3D assembly mate constraint (coincident, concentric, distance, parallel, perpendicular)."""
    if kind not in MATE_CONSTANT_NAMES:
        raise ValueError(
            f"Unsupported mate kind '{kind}'. Use one of {sorted(MATE_CONSTANT_NAMES)}"
        )
    doc = _document(k, assembly_handle)
    top = _cast(k, doc, "IKompasDocument3D").TopPart
    ent_a = k.get_handle(entity_a_handle)
    ent_b = k.get_handle(entity_b_handle)

    mates = top.MateConstraints
    mate = mates.Add()
    mate.ConstraintType = k.constants[MATE_CONSTANT_NAMES[kind]]
    mate.BaseObject1 = ent_a
    mate.BaseObject2 = ent_b
    if kind == "distance":
        mate.Value = float(distance)
    if flip:
        try:
            mate.Direction = k.constants.get("ksMateOpposite", 1)
        except Exception:
            pass
    require(mate.Create(), f"create {kind} mate")
    top.Update()
    return {
        "mate_kind": kind,
        "distance": float(distance) if kind == "distance" else None,
        "flipped": bool(flip),
        "mate": k.pack(mate, scope=str(doc.Reference)),
    }


def insert_fastener(
    k,
    assembly_handle: str,
    standard: str,
    size: str,
    *,
    length: float | None = None,
    point: tuple[float, float, float] = (0.0, 0.0, 0.0),
    normal: tuple[float, float, float] = (0.0, 0.0, 1.0),
    catalog_dir: str | None = None,
) -> dict:
    """Insert a standard DIN/PEM fastener into an assembly at `point` aligned to `normal`."""
    std, sz, norm_len = normalize_fastener_spec(standard, size, length)
    doc = _document(k, assembly_handle)
    top = _cast(k, doc, "IKompasDocument3D").TopPart

    asm_path = Path(str(getattr(doc, "PathName", "") or ""))
    if catalog_dir:
        cache_dir = Path(catalog_dir).expanduser().resolve()
    elif asm_path.parent.exists():
        cache_dir = asm_path.parent / "_fasteners"
    else:
        cache_dir = Path(tempfile.gettempdir()) / "kompas_mcp_fasteners"

    std_lib = detect_kompas_standard_parts_lib()
    fastener_file = _build_native_fastener_m3d(k, std, sz, norm_len, cache_dir)
    mat = matrix_from_point_normal(point, normal)

    part = top.Parts.AddFromFile(str(fastener_file), True, False)
    require(part is not None, f"insert fastener {std} {sz}")
    placement = part.Placement
    require(placement.InitByMatrix3D(mat), "set fastener placement matrix")
    part.UpdatePlacement(True)
    top.Update()

    return {
        "standard": std,
        "size": sz,
        "length_mm": norm_len,
        "point_mm": list(point),
        "normal": list(normal),
        "source_file": str(fastener_file),
        "standard_parts_lib_detected": std_lib is not None,
        "component": k.pack(part, scope=str(doc.Reference)),
    }
