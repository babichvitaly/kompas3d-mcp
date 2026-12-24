"""Registration of dev7 visual QA, sheet-metal, assembly mate/fastener, and workstation guard tools."""

from __future__ import annotations

from typing import Literal

from mcp.server.fastmcp import Image

from . import assembly_helpers, sheet_metal, visual_qa
from .guardrails import SessionGuard


def register(mcp, worker, guard: SessionGuard):
    @mcp.tool()
    def workstation_status() -> dict:
        """Report active workstation policy, allowed workspace roots, profile, and remaining call budget."""
        return {
            **guard.status(),
            "standard_parts_lib_detected": assembly_helpers.detect_kompas_standard_parts_lib()
            is not None,
        }

    @mcp.tool()
    async def render_views(
        document_id: str,
        views: list[Literal["front", "back", "top", "bottom", "left", "right", "iso"]]
        | None = None,
        max_px: int | None = None,
    ) -> Image:
        """Render multiple standard 3D projections into a single labeled PNG grid for visual QA.

        Call this after modeling or assembly changes to inspect orientation, fasteners, and clearance
        before reporting completion to the user.
        """
        chosen = views or ["front", "back", "right", "iso"]
        px = min(max_px or guard.policy.max_preview_px, guard.policy.max_preview_px)
        guard.before_call(
            "render_views", {"document_id": document_id, "views": chosen, "max_px": px}
        )
        try:
            data = await worker.call(
                lambda k: visual_qa.render_views(k, document_id, chosen, max_px=px)
            )
            guard.record_success()
            return Image(data=data, format="png")
        except Exception as exc:
            guard.record_error("render_views", exc)
            raise

    @mcp.tool()
    async def audit_assembly_links(document_id: str) -> dict:
        """Audit an assembly for missing source files, empty solid bodies (1e+300), and hidden components."""
        guard.before_call("audit_assembly_links", {"document_id": document_id})
        try:
            res = await worker.call(lambda k: visual_qa.audit_assembly_links(k, document_id))
            guard.record_success()
            return res
        except Exception as exc:
            guard.record_error("audit_assembly_links", exc)
            raise

    @mcp.tool()
    async def import_dxf_to_sketch(
        document_id: str,
        dxf_path: str,
        plane: Literal["XY", "XZ", "YZ"] = "XY",
        offset: float = 0.0,
        name: str = "DXF_Sketch",
        center_to_origin: bool = False,
        world_coords: bool = True,
    ) -> dict:
        """Import a 1:1 2D DXF flat pattern directly into a native KOMPAS-3D sketch."""
        checked = guard.policy.check_path(dxf_path, label="dxf_path")
        guard.before_call(
            "import_dxf_to_sketch",
            {
                "document_id": document_id,
                "dxf_path": str(checked),
                "plane": plane,
                "offset": offset,
            },
        )
        try:
            res = await worker.call(
                lambda k: sheet_metal.import_dxf_to_sketch(
                    k,
                    document_id,
                    str(checked),
                    plane=plane,
                    offset=offset,
                    name=name,
                    center_to_origin=center_to_origin,
                    world_coords=world_coords,
                )
            )
            guard.record_success()
            return res
        except Exception as exc:
            guard.record_error("import_dxf_to_sketch", exc)
            raise

    @mcp.tool()
    async def create_sheet_body(
        document_id: str,
        sketch_id: str,
        thickness: float,
        bend_radius: float | None = None,
        k_factor: float = 0.44,
        reverse: bool = False,
        name: str = "SheetMetalBody",
    ) -> dict:
        """Create a native KOMPAS-3D sheet-metal body from a closed sketch."""
        guard.before_call(
            "create_sheet_body",
            {"document_id": document_id, "sketch_id": sketch_id, "thickness": thickness},
        )
        try:
            res = await worker.call(
                lambda k: sheet_metal.create_sheet_body(
                    k,
                    document_id,
                    sketch_id,
                    thickness=thickness,
                    bend_radius=bend_radius,
                    k_factor=k_factor,
                    reverse=reverse,
                    name=name,
                )
            )
            guard.record_success()
            return res
        except Exception as exc:
            guard.record_error("create_sheet_body", exc)
            raise

    @mcp.tool()
    async def unfold_to_dxf(
        document_id: str,
        out_path: str,
        overwrite: bool = False,
    ) -> dict:
        """Unfold a sheet-metal part and export a 1:1 DXF with guaranteed $INSUNITS=4 (mm)."""
        checked = guard.policy.check_path(out_path, label="out_path")
        if overwrite and not guard.policy.allow_overwrite:
            raise PermissionError("overwrite=True is disabled by workstation policy")
        guard.before_call("unfold_to_dxf", {"document_id": document_id, "out_path": str(checked)})
        try:
            res = await worker.call(
                lambda k: sheet_metal.unfold_to_dxf(
                    k, document_id, str(checked), overwrite=overwrite
                )
            )
            guard.record_success()
            return res
        except Exception as exc:
            guard.record_error("unfold_to_dxf", exc)
            raise

    @mcp.tool()
    async def add_mate(
        assembly_handle: str,
        kind: Literal["coincident", "concentric", "distance", "parallel", "perpendicular"],
        entity_a_handle: str,
        entity_b_handle: str,
        distance: float = 0.0,
        flip: bool = False,
    ) -> dict:
        """Add a 3D assembly mate constraint (coincident, concentric, distance, parallel, perpendicular)."""
        guard.before_call(
            "add_mate",
            {"assembly_handle": assembly_handle, "kind": kind, "distance": distance, "flip": flip},
        )
        try:
            res = await worker.call(
                lambda k: assembly_helpers.add_mate(
                    k,
                    assembly_handle,
                    kind,
                    entity_a_handle,
                    entity_b_handle,
                    distance=distance,
                    flip=flip,
                )
            )
            guard.record_success()
            return res
        except Exception as exc:
            guard.record_error("add_mate", exc)
            raise

    @mcp.tool()
    async def insert_fastener(
        assembly_handle: str,
        standard: Literal[
            "DIN 934",
            "DIN 125",
            "DIN 7985",
            "DIN 965",
            "DIN 315",
            "DIN 316",
            "DIN 6923",
            "PEM FHS",
            "PEM S",
        ],
        size: Literal["M3", "M4", "M5", "M6", "M8", "M10"],
        point: tuple[float, float, float],
        normal: tuple[float, float, float] = (0.0, 0.0, 1.0),
        length: float | None = None,
        catalog_dir: str | None = None,
    ) -> dict:
        """Insert a standard DIN/PEM fastener into an assembly by (point, normal) — no manual 4x4 matrices."""
        checked_cat = (
            guard.policy.check_path(catalog_dir, label="catalog_dir") if catalog_dir else None
        )
        guard.before_call(
            "insert_fastener",
            {
                "standard": standard,
                "size": size,
                "length": length,
                "point": point,
                "normal": normal,
            },
        )
        try:
            res = await worker.call(
                lambda k: assembly_helpers.insert_fastener(
                    k,
                    assembly_handle,
                    standard,
                    size,
                    length=length,
                    point=point,
                    normal=normal,
                    catalog_dir=str(checked_cat) if checked_cat else None,
                )
            )
            guard.record_success()
            return res
        except Exception as exc:
            guard.record_error("insert_fastener", exc)
            raise
