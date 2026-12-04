"""Typed GOST 2.701 / 2.702 / 2.755 electrical schematic (E3) and element list (PE3) MCP tools."""

from __future__ import annotations

from typing import Any, Literal

from . import electrical


def register(mcp, worker):
    @mcp.tool()
    async def draw_electrical_symbol(
        drawing_handle: str,
        symbol: dict[str, Any],
        view_number: int = 0,
    ) -> dict:
        """Draw one GOST 2.721 / 2.755 electrical symbol onto an open writable drawing (.cdw).

        Supported symbol['kind']: terminal, junction_dot, fuse, breaker, contact_no,
        contact_nc, pushbutton_no, pushbutton_nc, emergency_stop, selector_2pos,
        twisted_pair, pe_earth, cable_gland, block, zone_contour, zone_separator.
        """
        return await worker.call(
            lambda k: electrical.draw_electrical_symbol(
                k,
                drawing_handle,
                symbol,
                view_number=view_number,
            ),
            name="draw_electrical_symbol",
        )

    @mcp.tool()
    async def draw_wire_routes(
        drawing_handle: str,
        wires: list[dict[str, Any]],
        view_number: int = 0,
    ) -> dict:
        """Draw orthogonal or polyline electrical wire routes with optional labels and junction dots."""
        return await worker.call(
            lambda k: electrical.draw_wire_routes(
                k,
                drawing_handle,
                wires,
                view_number=view_number,
            ),
            name="draw_wire_routes",
        )

    @mcp.tool()
    async def build_electrical_schematic(
        drawing_handle: str,
        fmt: Literal["A4", "A3", "A2", "A1"] = "A3",
        horizontal: bool = True,
        sheet_number: int = 1,
        total_sheets: int = 1,
        stamp_cells: dict[str, str] | None = None,
        layout_library: str | None = None,
        zones: list[dict[str, Any]] | None = None,
        blocks: list[dict[str, Any]] | None = None,
        symbols: list[dict[str, Any]] | None = None,
        wires: list[dict[str, Any]] | None = None,
        pe_tree: dict[str, Any] | None = None,
        technical_requirements: list[str] | None = None,
        tt_x_left: float = 228.0,
        tt_max_chars: int = 82,
        strict_ex_check: bool = False,
        view_number: int = 0,
    ) -> dict:
        """Build a declarative GOST 2.701 / 2.702 electrical schematic sheet (E3) on an open .cdw.

        Clears cell 6 (Масштаб) on sheet 1 per GOST 2.701, validates that arcing elements
        (fuse/breaker) are not placed inside zones with forbid_arcing=True, and never
        implicitly saves or closes the document.
        """
        return await worker.call(
            lambda k: electrical.build_electrical_schematic(
                k,
                drawing_handle,
                fmt=fmt,
                horizontal=horizontal,
                sheet_number=sheet_number,
                total_sheets=total_sheets,
                stamp_cells=stamp_cells,
                layout_library=layout_library,
                zones=zones or [],
                blocks=blocks or [],
                symbols=symbols or [],
                wires=wires or [],
                pe_tree=pe_tree,
                technical_requirements=technical_requirements or [],
                tt_x_left=tt_x_left,
                tt_max_chars=tt_max_chars,
                strict_ex_check=strict_ex_check,
                view_number=view_number,
            ),
            name="build_electrical_schematic",
        )

    @mcp.tool()
    async def build_element_list(
        drawing_handle: str,
        elements: list[dict[str, Any]],
        fmt: Literal["A4", "A3"] = "A4",
        horizontal: bool = False,
        sheet_number: int = 1,
        total_sheets: int = 1,
        stamp_cells: dict[str, str] | None = None,
        layout_library: str | None = None,
        y_top: float = electrical.GOST_PE3_SAFE_Y_TOP_MM,
        row_height: float = 9.5,
        font_height: float = 2.3,
        footnotes: list[str] | None = None,
        view_number: int = 0,
    ) -> dict:
        """Build a GOST 2.701 Form 1 Element List (ПЭ3) with standard 185 mm column widths.

        Anchors the table cleanly below the top-left inverted designation block (y_top=274 mm)
        and clears cell 6 (Масштаб) per GOST 2.701. Never implicitly saves.
        """
        return await worker.call(
            lambda k: electrical.build_element_list(
                k,
                drawing_handle,
                elements,
                fmt=fmt,
                horizontal=horizontal,
                sheet_number=sheet_number,
                total_sheets=total_sheets,
                stamp_cells=stamp_cells,
                layout_library=layout_library,
                y_top=y_top,
                row_height=row_height,
                font_height=font_height,
                footnotes=footnotes or [],
                view_number=view_number,
            ),
            name="build_element_list",
        )
