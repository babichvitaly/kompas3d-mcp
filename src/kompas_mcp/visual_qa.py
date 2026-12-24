"""Visual multi-view QA rendering and assembly link/solid-body auditing."""

from __future__ import annotations

import io
import math
import tempfile
from collections.abc import Iterable
from pathlib import Path
from uuid import uuid4

from PIL import Image as PILImage
from PIL import ImageDraw

from .backend import is_empty_bounds
from .documents import _cast

# Standard KOMPAS-3D projection names and API5 fallback indices
VIEW_PRESETS: dict[str, tuple[tuple[str, ...], int]] = {
    "front": (("#Спереди", "Спереди", "Front"), 0),
    "back": (("#Сзади", "Сзади", "Back"), 1),
    "top": (("#Сверху", "Сверху", "Top"), 2),
    "bottom": (("#Снизу", "Снизу", "Bottom"), 3),
    "left": (("#Слева", "Слева", "Left"), 4),
    "right": (("#Справа", "Справа", "Right"), 5),
    "iso": (("#Изометрия XYZ", "Изометрия XYZ", "#Изометрия", "Isometry XYZ"), 6),
}


def compose_view_grid(
    labeled_images: list[tuple[str, bytes]],
    *,
    max_px: int = 1280,
) -> bytes:
    """Compose labeled PNG views into a compact 2xN or 3xN contact sheet for Vision LLMs."""
    if not labeled_images:
        raise ValueError("No views rendered")
    imgs: list[tuple[str, PILImage.Image]] = []
    for label, data in labeled_images:
        im = PILImage.open(io.BytesIO(data)).convert("RGB")
        imgs.append((label, im))

    count = len(imgs)
    cols = 1 if count == 1 else (2 if count <= 4 else 3)
    rows = math.ceil(count / cols)
    cell_w = max(256, max_px // cols)
    cell_h = max(200, int(cell_w * 0.72))
    header_h = 26

    canvas = PILImage.new("RGB", (cols * cell_w, rows * (cell_h + header_h)), (245, 247, 250))
    draw = ImageDraw.Draw(canvas)

    for idx, (label, im) in enumerate(imgs):
        r, c = divmod(idx, cols)
        x0 = c * cell_w
        y0 = r * (cell_h + header_h)
        # Header bar
        draw.rectangle([x0, y0, x0 + cell_w - 1, y0 + header_h - 1], fill=(38, 44, 54))
        draw.text((x0 + 8, y0 + 6), label.upper(), fill=(240, 244, 248))
        # Fit image into cell keeping aspect ratio
        fitted = im.copy()
        fitted.thumbnail((cell_w - 4, cell_h - 4))
        ox = x0 + (cell_w - fitted.width) // 2
        oy = y0 + header_h + (cell_h - fitted.height) // 2
        canvas.paste(fitted, (ox, oy))
        draw.rectangle(
            [x0, y0, x0 + cell_w - 1, y0 + header_h + cell_h - 1],
            outline=(180, 188, 198),
            width=1,
        )

    out = io.BytesIO()
    canvas.save(out, format="PNG", optimize=True)
    return out.getvalue()


def _select_projection(doc5, view_name: str) -> bool:
    """Switch active 3D document to a named standard projection via ViewProjectionCollection."""
    aliases, fallback_idx = VIEW_PRESETS[view_name]
    try:
        vpc = doc5.GetViewProjectionCollection()
        if vpc is None:
            return False
        count = int(vpc.GetCount())
        for i in range(count):
            vp = vpc.GetByIndex(i)
            name = str(getattr(vp, "name", "") or "")
            if any(a.lower() == name.lower() or a.lower() in name.lower() for a in aliases):
                vp.SetCurrent()
                return True
        if 0 <= fallback_idx < count:
            vpc.GetByIndex(fallback_idx).SetCurrent()
            return True
    except Exception:
        return False
    return False


def render_views(
    k,
    document_id: str,
    views: Iterable[str] = ("front", "back", "right", "iso"),
    *,
    max_px: int = 1280,
) -> bytes:
    """Render multiple standard projections of a 3D document into a single labeled PNG grid."""
    requested = [v.strip().lower() for v in views]
    if not requested:
        raise ValueError("views must be non-empty")
    unknown = [v for v in requested if v not in VIEW_PRESETS]
    if unknown:
        raise ValueError(f"Unknown view presets: {unknown}. Choose from {sorted(VIEW_PRESETS)}")

    doc5 = k.document(document_id)
    rendered: list[tuple[str, bytes]] = []
    stage_dir = Path(tempfile.gettempdir()) / f"kompas-views-{uuid4().hex}"
    stage_dir.mkdir(parents=True, exist_ok=True)
    try:
        for view_name in requested:
            _select_projection(doc5, view_name)
            try:
                doc5.RebuildDocument()
            except Exception:
                pass
            png_path = stage_dir / f"{view_name}.png"
            k.preview(document_id, str(png_path))
            rendered.append((view_name, png_path.read_bytes()))
        return compose_view_grid(rendered, max_px=max(512, min(int(max_px), 2400)))
    finally:
        for p in stage_dir.glob("*"):
            p.unlink(missing_ok=True)
        stage_dir.rmdir()


def audit_assembly_links(k, document_id: str) -> dict:
    """Inspect every component in a 3D assembly for missing links, empty bodies (1e300), or hidden parts."""
    doc5 = k.document(document_id)
    doc7 = _cast(
        k,
        k.app.TransferInterface(doc5, k.constants["ksAPI7Dual"], 0),
        "IKompasDocument3D",
    )
    top = doc7.TopPart
    parts = top.Parts
    total = int(parts.Count)

    empty_bodies: list[dict] = []
    missing_files: list[dict] = []
    hidden_parts: list[dict] = []
    excluded_parts: list[dict] = []
    unique_files: set[str] = set()

    for i in range(total):
        part = parts.Part(i)
        fname = str(getattr(part, "FileName", "") or "")
        pname = str(getattr(part, "Name", "") or "")
        hidden = bool(getattr(part, "Hidden", False))
        excluded = bool(getattr(part, "Excluded", False))
        entry = {"index": i, "name": pname, "file": fname}

        if fname:
            unique_files.add(fname)
            if not Path(fname).exists():
                missing_files.append(entry)
        else:
            missing_files.append({**entry, "reason": "empty FileName"})

        if hidden:
            hidden_parts.append(entry)
        if excluded:
            excluded_parts.append(entry)

        try:
            gb = list(part.GetGabarit(False, False))
            if is_empty_bounds(gb):
                empty_bodies.append({**entry, "bounds_raw": gb})
        except Exception as exc:
            empty_bodies.append({**entry, "error": str(exc)})

    top_bounds = list(top.GetGabarit(False, False))
    top_empty = is_empty_bounds(top_bounds)
    size_mm = (
        None
        if top_empty
        else [
            round(float(top_bounds[4] - top_bounds[1]), 2),
            round(float(top_bounds[5] - top_bounds[2]), 2),
            round(float(top_bounds[6] - top_bounds[3]), 2),
        ]
    )

    ok = (not empty_bodies) and (not missing_files) and (not top_empty)
    return {
        "ok": ok,
        "document": str(getattr(doc7, "PathName", "") or ""),
        "total_components": total,
        "unique_source_files": len(unique_files),
        "assembly_size_mm": size_mm,
        "empty_bodies_count": len(empty_bodies),
        "missing_files_count": len(missing_files),
        "hidden_count": len(hidden_parts),
        "excluded_count": len(excluded_parts),
        "empty_bodies": empty_bodies[:25],
        "missing_files": missing_files[:25],
        "hidden": hidden_parts[:25],
        "excluded": excluded_parts[:25],
    }
