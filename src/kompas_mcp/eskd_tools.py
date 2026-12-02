"""Typed ESKD/GOST drawing authoring, specification (.spw), and layout-audit MCP tools."""

from __future__ import annotations

from typing import Any, Literal

from . import drawing_authoring, layout_audit, specifications


def register(mcp, worker):
    @mcp.tool()
    async def configure_drawing_sheet(
        drawing_handle: str,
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
        multi-file sheet numbers persist across Save/SaveAs. Never implicitly saves.
        """
        return await worker.call(
            lambda k: drawing_authoring.configure_drawing_sheet(
                k,
                drawing_handle,
                fmt=fmt,
                horizontal=horizontal,
                layout_style=layout_style,
                sheet_number=sheet_number,
                total_sheets=total_sheets,
                stamp_cells=stamp_cells,
                clear_cells=clear_cells,
                layout_library=layout_library,
                sheet_index=sheet_index,
            ),
            name="configure_drawing_sheet",
        )

    @mcp.tool()
    async def create_associative_view(
        drawing_handle: str,
        source_path: str,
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
        """Create an arbitrary associative view with exact projection (UseOcclusion=False).

        Suppresses floating KOMPAS auto-labels (IViewDesignation) after Rebuild and auto
        axes/center-markers (IAssociationViewElements.CreateAxis/CreateCentresMarkers).
        Optionally centers the projected view inside paper_box [xmin, ymin, xmax, ymax].
        """
        return await worker.call(
            lambda k: drawing_authoring.create_associative_view(
                k,
                drawing_handle,
                source_path,
                name=name,
                scale=scale,
                x=x,
                y=y,
                angle=angle,
                projection_matrix=projection_matrix,
                projection_name=projection_name,
                paper_box=paper_box,
                hidden_lines=hidden_lines,
                tangent_edges=tangent_edges,
                threads=threads,
                unfold=unfold,
                visible=visible,
                draft_projection=draft_projection,
                suppress_auto_label=suppress_auto_label,
                suppress_auto_markers=suppress_auto_markers,
            ),
            name="create_associative_view",
        )

    @mcp.tool()
    async def create_section_view(
        drawing_handle: str,
        parent_view_number: int,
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
        """Create a native associative section view (ICutLine + vt_Section) with optional crop.

        Supports exact 3D circular crop targeting via crop_target_world and removes
        unclipped CentreMarkers/AxisLines outside the LocalView circle so PDF pages
        remain strictly standard GOST A4/A3 size.
        """
        return await worker.call(
            lambda k: drawing_authoring.create_section_view(
                k,
                drawing_handle,
                parent_view_number,
                name=name,
                label=label,
                p1_local=p1_local,
                p2_local=p2_local,
                paper_box=paper_box,
                scale=scale,
                arrow_pos=arrow_pos,
                section_only=section_only,
                crop_radius_local=crop_radius_local,
                crop_target_world=crop_target_world,
                crop_center_local=crop_center_local,
                strip_unclipped_markers=strip_unclipped_markers,
                suppress_auto_label=suppress_auto_label,
            ),
            name="create_section_view",
        )

    @mcp.tool()
    async def draw_position_leader(
        drawing_handle: str,
        point_x: float,
        point_y: float,
        shelf_x: float,
        shelf_y: float,
        position_text: str,
        shelf_direction: Literal["right", "left"] = "right",
        arrow_type: Literal["dot", "arrow"] = "dot",
        view_number: int = 0,
    ) -> dict:
        """Draw a native GOST position leader (ksDrPosLeader) with border-clearance guard."""
        return await worker.call(
            lambda k: drawing_authoring.draw_position_leader(
                k,
                drawing_handle,
                point_x=point_x,
                point_y=point_y,
                shelf_x=shelf_x,
                shelf_y=shelf_y,
                position_text=position_text,
                shelf_direction=shelf_direction,
                arrow_type=arrow_type,
                view_number=view_number,
            ),
            name="draw_position_leader",
        )

    @mcp.tool()
    async def draw_table(
        drawing_handle: str,
        x: float,
        y_top: float,
        col_widths: list[float],
        row_height: float,
        headers: list[str],
        rows: list[list[str]],
        font_height: float = 2.5,
        view_number: int = 0,
    ) -> dict:
        """Draw a GOST-styled framed table with GOST type A glyph sanitization."""
        return await worker.call(
            lambda k: drawing_authoring.draw_table(
                k,
                drawing_handle,
                x=x,
                y_top=y_top,
                col_widths=col_widths,
                row_height=row_height,
                headers=headers,
                rows=rows,
                font_height=font_height,
                view_number=view_number,
            ),
            name="draw_table",
        )

    @mcp.tool()
    async def draw_technical_requirements(
        drawing_handle: str,
        items: list[str],
        stamp_form: Literal[1, 2] = 1,
        x_left: float = 228.0,
        max_chars: int = 78,
        font_height: float = 2.6,
        line_step: float = 4.0,
        view_number: int = 0,
    ) -> dict:
        """Place wrapped numbered GOST 2.316 technical requirements above the title block."""
        return await worker.call(
            lambda k: drawing_authoring.draw_technical_requirements(
                k,
                drawing_handle,
                items=items,
                stamp_form=stamp_form,
                x_left=x_left,
                max_chars=max_chars,
                font_height=font_height,
                line_step=line_step,
                view_number=view_number,
            ),
            name="draw_technical_requirements",
        )

    @mcp.tool()
    async def build_specification(
        spec_handle: str,
        rows: list[dict[str, Any]],
        stamp_cells: dict[str, str] | None = None,
        calculate_position: bool = True,
        clear_existing: bool = False,
    ) -> dict:
        """Populate a native GOST 2.106 specification (.spw) and return auto-numbered positions.

        Accepts rows with section ('documentation'|'assemblies'|'parts'|'standard_parts'|
        'other_parts'|'materials' or KOMPAS ID 5..40), name, optional format/designation/qty/note.
        Clears column 6 automatically for Documentation and Materials. Never implicitly saves.
        """
        return await worker.call(
            lambda k: specifications.build_specification(
                k,
                spec_handle,
                rows,
                stamp_cells=stamp_cells,
                calculate_position=calculate_position,
                clear_existing=clear_existing,
            ),
            name="build_specification",
        )

    @mcp.tool()
    async def inspect_specification(spec_handle: str) -> dict:
        """Read-only inventory of an open .spw document: sheets, rows, position map, stamp."""
        return await worker.call(
            lambda k: specifications.inspect_specification(k, spec_handle),
            name="inspect_specification",
        )

    @mcp.tool()
    async def audit_drawing_layout(
        drawing_handle: str,
        fmt: Literal["A4", "A3", "A2", "A1"] = "A3",
        horizontal: bool = True,
        stamp_form: Literal[0, 1, 2] = 1,
        has_inverted_box: bool = True,
        pdf_path: str | None = None,
        max_objects: int = 50000,
    ) -> dict:
        """Audit an open drawing (and optional exported PDF) for GOST layout collisions.

        Flags border crossings, stamp/inverted-box overlaps, dimensions crowding bottom
        or right contours, GOST type A corrupting characters, and non-standard PDF page sizes.
        """
        return await worker.call(
            lambda k: layout_audit.audit_drawing_layout(
                k,
                drawing_handle,
                fmt=fmt,
                horizontal=horizontal,
                stamp_form=stamp_form,
                has_inverted_box=has_inverted_box,
                pdf_path=pdf_path,
                max_objects=max_objects,
            ),
            name="audit_drawing_layout",
        )
