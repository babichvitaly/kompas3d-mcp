"""Stdio MCP entrypoint. No CAD application launches until explicitly connected."""

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from uuid import uuid4

from mcp.server.fastmcp import FastMCP, Image
from pydantic import JsonValue

from .guardrails import SessionGuard, WorkstationPolicy, apply_policy_to_mcp
from .models import ExtrusionSpec, RevolutionSpec, SketchSpec
from .runtime_tools import LOADED_CODE_FINGERPRINT
from .worker import ComWorker

worker = ComWorker(runtime_metadata={"loaded_code_fingerprint": LOADED_CODE_FINGERPRINT})
guard = SessionGuard()


@asynccontextmanager
async def lifespan(server):
    try:
        yield
    finally:
        worker.close()


mcp = FastMCP(
    "kompas3d",
    lifespan=lifespan,
    instructions=(
        "Create editable KOMPAS-3D models. Dimensions are mm, angles degrees. "
        "Inspect blueprint images before modeling. Track given dimensions separately from assumptions. "
        "Use document and entity IDs returned by tools; never assume the active UI document. "
        "A failed or cancelled mutation may leave partial geometry: inspect before retrying. "
        "Prefer typed tools; api_invoke is an advanced local COM escape hatch, not a sandbox."
    ),
)


@mcp.tool()
async def connect(visible: bool = True) -> dict:
    """Connect to or launch local KOMPAS-3D; return version and application handle."""
    return await worker.call(lambda k: k.connect(visible))


@mcp.tool()
async def attach_active_model() -> dict:
    """Explicitly adopt the active 3D document and return its name/path and stable session ID.

    Use when the user requests work on an already-open model. Verify returned identity.
    """
    return await worker.call(lambda k: k.attach_active())


@mcp.tool()
def sdk_search(query: str, limit: int = 30) -> dict:
    """Find installed SDK topics by interface/member/enum filename substring, e.g. fillet."""
    from .sdk import search

    return search(query, limit)


@mcp.tool()
def sdk_read(topic: str, offset: int = 0, length: int = 16000) -> dict:
    """Read an exact SDK HTML topic as text, including linked topics for navigation."""
    from .sdk import read

    return read(topic, offset, length)


@mcp.tool()
async def create_part(name: str = "Part") -> dict:
    """Create a new native part without replacing the user's open documents."""
    return await worker.call(lambda k: k.new_document(name))


@mcp.tool()
async def open_model(path: str) -> dict:
    """Open native M3D/A3D or import STEP/IGES/STL/SLDPRT/SLDASM, returning an explicit document ID."""
    checked = guard.policy.check_path(path, label="path")
    guard.before_call("open_model", {"path": str(checked)})
    try:
        res = await worker.call(lambda k: k.open_document(str(checked)))
        guard.record_success()
        return res
    except Exception as exc:
        guard.record_error("open_model", exc)
        raise


@mcp.tool()
async def create_sketch(document_id: str, spec: SketchSpec) -> dict:
    """Draw circles, arcs and polylines on XY/XZ/YZ or offset planes. Geometry is mm.

    Revolutions need one open two-point construction polyline as the rotation axis.
    Sketch coordinates are local to the selected KOMPAS plane, not world XYZ.
    support_entity_id can select a native face or construction plane instead of plane/offset.
    """
    return await worker.call(lambda k: k.sketch(document_id, spec))


@mcp.tool()
async def extrude(document_id: str, spec: ExtrusionSpec) -> dict:
    """Add or cut a finite-depth extrusion from an existing sketch."""
    return await worker.call(lambda k: k.feature(document_id, spec))


@mcp.tool()
async def revolve(document_id: str, spec: RevolutionSpec) -> dict:
    """Add or cut a revolution. Sketch must contain a profile and construction axis."""
    return await worker.call(lambda k: k.feature(document_id, spec))


@mcp.tool()
async def inspect_model(document_id: str) -> dict:
    """Return bounding box (success,x1,y1,z1,x2,y2,z2), entity IDs and COM handles.

    Session entities are only those created by typed tools, not the full feature tree.
    Use the part's EntityCollection through api_invoke for existing model topology.
    """
    return await worker.call(lambda k: k.inspect_document(document_id))


@mcp.tool()
async def save_model(document_id: str, path: str, overwrite: bool = False) -> dict:
    """Save editable native M3D/A3D at an absolute path; no overwrite by default."""
    checked = guard.policy.check_path(path, label="path")
    if overwrite and not guard.policy.allow_overwrite:
        raise PermissionError("overwrite=True is disabled by workstation policy")
    guard.before_call("save_model", {"document_id": document_id, "path": str(checked), "overwrite": overwrite})
    try:
        res = await worker.call(lambda k: k.save(document_id, str(checked), overwrite))
        guard.record_success()
        return res
    except Exception as exc:
        guard.record_error("save_model", exc)
        raise


@mcp.tool()
async def export_model(document_id: str, path: str, overwrite: bool = False) -> dict:
    """Export STEP/STL/IGES. Availability depends on installed KOMPAS license/converters."""
    checked = guard.policy.check_path(path, label="path")
    if overwrite and not guard.policy.allow_overwrite:
        raise PermissionError("overwrite=True is disabled by workstation policy")
    guard.before_call("export_model", {"document_id": document_id, "path": str(checked), "overwrite": overwrite})
    try:
        res = await worker.call(lambda k: k.export(document_id, str(checked), overwrite))
        guard.record_success()
        return res
    except Exception as exc:
        guard.record_error("export_model", exc)
        raise


@mcp.tool()
async def model_preview(document_id: str) -> Image:
    """Render the document's current view to a PNG image for visual verification."""
    import tempfile

    path = str(Path(tempfile.gettempdir()) / f"kompas-preview-{uuid4().hex}.png")
    await worker.call(lambda k: k.preview(document_id, path))
    try:
        return Image(data=Path(path).read_bytes(), format="png")
    finally:
        Path(path).unlink(missing_ok=True)


@mcp.tool()
def blueprint_view(
    path: str, page: int = 1, crop: tuple[float, float, float, float] | None = None
) -> Image:
    """Read local PNG/JPEG/TIFF/WebP or a PDF page (1-based) as an image.

    Optional crop is normalized [left,top,right,bottom] in 0..1. Cropping before
    downsampling helps read small dimensions. Maximum returned dimension is 2400px.
    This renders input; interpretation/OCR is the MCP client's responsibility.
    """
    import io

    from PIL import Image as PILImage

    checked = guard.policy.check_path(path, label="path")
    source = Path(checked).resolve()
    if page < 1:
        raise ValueError("page must be >= 1")
    if crop and not (0 <= crop[0] < crop[2] <= 1 and 0 <= crop[1] < crop[3] <= 1):
        raise ValueError("crop must be ordered normalized coordinates in [0,1]")
    if source.suffix.lower() == ".pdf":
        import pymupdf

        with pymupdf.open(source) as pdf:
            if page > len(pdf):
                raise ValueError(f"PDF has {len(pdf)} pages")
            sheet = pdf[page - 1]
            rect = sheet.rect
            if crop:
                rect = pymupdf.Rect(
                    rect.width * crop[0],
                    rect.height * crop[1],
                    rect.width * crop[2],
                    rect.height * crop[3],
                )
            scale = min(4, 2400 / max(rect.width, rect.height))
            pix = sheet.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=rect, alpha=False)
            return Image(data=pix.tobytes("png"), format="png")
    with PILImage.open(source) as original:
        if page > getattr(original, "n_frames", 1):
            raise ValueError("Image page is out of range")
        original.seek(page - 1)
        img = original.convert("RGB")
        if crop:
            img = img.crop(
                (
                    int(crop[0] * img.width),
                    int(crop[1] * img.height),
                    int(crop[2] * img.width),
                    int(crop[3] * img.height),
                )
            )
        if img.width == 0 or img.height == 0:
            raise ValueError("Crop is smaller than a pixel")
        img.thumbnail((2400, 2400))
        buffer = io.BytesIO()
        img.save(buffer, format="PNG")
        return Image(data=buffer.getvalue(), format="png")


@mcp.tool()
async def api_constants(query: str) -> dict:
    """Find installed SDK enum names/values by case-insensitive substring."""
    return await worker.call(
        lambda k: {n: v for n, v in k.constants.items() if query.lower() in n.lower()}
    )


@mcp.tool()
async def api_describe(handle: str) -> dict:
    """Read generated SDK method signatures and readable/writable properties."""
    return await worker.call(lambda k: k.describe(handle))


@mcp.tool()
async def api_invoke(
    handle: str,
    member: str,
    action: Literal["call", "get", "set"] = "call",
    arguments: list[JsonValue] | None = None,
    value: JsonValue = None,
) -> JsonValue:
    """Advanced unrestricted local COM access, including mutations and file operations.

    Inspect the interface first. Pass COM arguments as {"handle":"..."}.
    Returned COM objects become session handles. This bypasses typed save/ownership
    protections. Use only documented SDK members within the user's requested work.
    False/zero results are returned verbatim and may indicate API failure.
    """
    return await worker.call(lambda k: k.api_call(handle, member, action, arguments or [], value))


@mcp.prompt()
def model_from_blueprint(source: str) -> str:
    """Dimension-led reconstruction of a blueprint into an editable native part."""
    return (
        f"Reconstruct {source} in KOMPAS-3D. Use blueprint_view and detail crops. "
        "Record explicit dimensions, units, projections, datums, holes and uncertainties. "
        "Resolve critical ambiguity before geometry. Build named sketches and features, "
        "check bounds and rendered views against all projections, then save native M3D. "
        "Report assumptions and verification limits."
    )


@mcp.prompt()
def model_from_description(description: str) -> str:
    """Plan and build a dimensioned part from natural language."""
    return (
        f"Create in KOMPAS-3D: {description}\nSeparate required dimensions from "
        "design choices. Choose datum planes and a short editable feature sequence. "
        "Use revolutions for turned shapes and extrusions for prismatic parts. "
        "Verify geometry and save native M3D; report any assumed dimensions."
    )


from .advanced_tools import register
from .drawing_tools import register as register_drawings
from .electrical_tools import register as register_electrical
from .eskd_tools import register as register_eskd
from .geometry_tools import register as register_geometry
from .runtime_tools import register as register_runtime
from .workstation_tools import register as register_workstation

register(mcp, worker)
register_drawings(mcp, worker)
register_electrical(mcp, worker)
register_eskd(mcp, worker)
register_geometry(mcp, worker)
register_runtime(mcp, worker)
register_workstation(mcp, worker, guard)


def main(argv: list[str] | None = None):
    import argparse

    parser = argparse.ArgumentParser(prog="kompas3d-mcp", description="KOMPAS-3D MCP server")
    parser.add_argument("--policy", help="Path to workstation-policy.json")
    parser.add_argument("--profile", choices=("cad", "eskd", "electrical", "full"))
    parser.add_argument("--workspace-root", action="append", dest="workspace_roots")
    parser.add_argument("--max-calls", type=int, dest="max_calls_per_session")
    parser.add_argument("--max-preview-px", type=int)
    parser.add_argument("--disable-escape-hatch", action="store_true")
    parser.add_argument("--no-overwrite", action="store_true")
    args = parser.parse_args(argv)

    policy = WorkstationPolicy.load(args.policy)
    updates = {}
    if args.profile:
        updates["profile"] = args.profile
    if args.workspace_roots:
        updates["workspace_roots"] = args.workspace_roots
    if args.max_calls_per_session is not None:
        updates["max_calls_per_session"] = args.max_calls_per_session
    if args.max_preview_px is not None:
        updates["max_preview_px"] = args.max_preview_px
    if args.disable_escape_hatch:
        updates["disable_escape_hatch"] = True
    if args.no_overwrite:
        updates["allow_overwrite"] = False
    if updates:
        policy = policy.model_copy(update=updates)

    guard.reset(policy)
    apply_policy_to_mcp(mcp, policy)
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
