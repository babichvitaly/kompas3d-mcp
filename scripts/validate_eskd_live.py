"""Live synthetic ESKD/GOST acceptance run against KOMPAS-3D via MCP stdio.

Creates strictly synthetic temporary fixtures (plate .m3d, A3 .cdw, PDF, GOST .spw),
verifies every runtime-15 tool end-to-end including SavedRO persistence and layout/PDF
audit, and closes only its own documents while leaving any user documents untouched.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from uuid import uuid4

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def _doc_paths(listing: dict) -> list[str]:
    return sorted(str(d.get("path", "")) for d in listing.get("documents", ()))


async def run_validation(output_dir: Path) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    output = output_dir.resolve()
    env = dict(os.environ)
    src_dir = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = src_dir + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")

    owned_handles: list[str] = []

    async with (
        stdio_client(
            StdioServerParameters(command=sys.executable, args=["-m", "kompas_mcp.server"], env=env)
        ) as (read, write),
        ClientSession(read, write) as session,
    ):
        await session.initialize()

        async def call(tool_name: str, **args) -> dict:
            result = await session.call_tool(tool_name, args)
            if result.isError:
                raise RuntimeError(f"{tool_name} failed: {result.content}")
            return json.loads(result.content[0].text)

        health = await call("runtime_health")
        if health.get("runtime_revision") != "15":
            raise RuntimeError(f"Expected runtime_revision '15', got {health.get('runtime_revision')!r}")

        await call("connect")
        before_docs = await call("list_documents", details=False)
        before_paths = _doc_paths(before_docs)

        part_path = output / "synthetic_plate.m3d"
        cdw_path = output / "synthetic_plate_01.cdw"
        pdf_path = output / "synthetic_plate_01.pdf"
        spw_path = output / "synthetic_plate.spw"

        report: dict = {
            "output_dir": str(output),
            "runtime_revision": health["runtime_revision"],
            "tool_count": health["tool_count"],
            "before_open_count": len(before_paths),
        }

        try:
            # 1. Synthetic 120x80x10 mm plate with center D20 hole
            part = await call("create_part", name="Synthetic ESKD Plate")
            part_id = part["document_id"]
            s1 = await call(
                "create_sketch",
                document_id=part_id,
                spec={"curves": [{"kind": "polyline", "points": [[0, 0], [120, 0], [120, 80], [0, 80]]}]},
            )
            await call("extrude", document_id=part_id, spec={"sketch_id": s1["sketch_id"], "depth": 10})
            s2 = await call(
                "create_sketch",
                document_id=part_id,
                spec={"curves": [{"kind": "circle", "center": [60, 40], "radius": 10}]},
            )
            await call(
                "extrude",
                document_id=part_id,
                spec={"sketch_id": s2["sketch_id"], "depth": 10, "operation": "cut"},
            )
            part_info = await call("inspect_model", document_id=part_id)
            part_handle = part_info["document"]["handle"]
            await call("save_model", document_id=part_id, path=str(part_path))
            await call("api_invoke", handle=part_handle, member="close")
            report["part"] = {
                "path": str(part_path),
                "volume_mm3": part_info["measurements"]["volume_mm3"],
                "body_count": part_info["measurements"]["body_count"],
            }

            # 2. Synthetic A3 ESKD drawing using all Blocks 1-3 + Block 5 tools
            cdw = await call("create_document", kind="drawing", visible=True)
            cdw_handle = cdw["document"]["handle"]
            owned_handles.append(cdw_handle)

            sheet_res = await call(
                "configure_drawing_sheet",
                drawing_handle=cdw_handle,
                fmt="A3",
                horizontal=True,
                layout_style=1,
                sheet_number=1,
                total_sheets=2,
                stamp_cells={
                    "1": "Пластина синтетическая",
                    "2": "SYNTH.001 СБ",
                    "9": "Тест ЕСКД",
                    "110": "Инженер",
                },
            )
            front_mat = [
                1.0, 0.0, 0.0, 0.0,
                0.0, 1.0, 0.0, 0.0,
                0.0, 0.0, 1.0, 0.0,
                0.0, 0.0, 0.0, 1.0,
            ]
            v_front = await call(
                "create_associative_view",
                drawing_handle=cdw_handle,
                source_path=str(part_path),
                name="Спереди",
                scale=1.0,
                projection_matrix=front_mat,
                paper_box=[40.0, 130.0, 200.0, 255.0],
            )
            v_sec = await call(
                "create_section_view",
                drawing_handle=cdw_handle,
                parent_view_number=v_front["view_number"],
                name="Разрез А-А",
                label="А",
                p1_local=[-10.0, 40.0],
                p2_local=[130.0, 40.0],
                paper_box=[245.0, 145.0, 390.0, 255.0],
                scale=1.5,
                crop_radius_local=32.0,
                crop_target_world=[60.0, 40.0, 5.0],
            )
            await call(
                "draw_linear_dimension",
                drawing_handle=cdw_handle,
                x1=0.0,
                y1=0.0,
                x2=120.0,
                y2=0.0,
                text_x=60.0,
                text_y=-14.0,
                orientation="horizontal",
                view_number=v_front["view_number"],
            )
            await call(
                "draw_linear_dimension",
                drawing_handle=cdw_handle,
                x1=120.0,
                y1=0.0,
                x2=120.0,
                y2=80.0,
                text_x=135.0,
                text_y=40.0,
                orientation="vertical",
                view_number=v_front["view_number"],
            )
            fb = v_front["paper_bbox"]
            leader_res = await call(
                "draw_position_leader",
                drawing_handle=cdw_handle,
                point_x=fb[0] + 25.0,
                point_y=fb[3] - 15.0,
                shelf_x=fb[0] + 10.0,
                shelf_y=fb[3] + 10.0,
                position_text="1",
                shelf_direction="right",
                view_number=0,
            )
            table_res = await call(
                "draw_table",
                drawing_handle=cdw_handle,
                x=30.0,
                y_top=105.0,
                col_widths=[45.0, 50.0],
                row_height=7.0,
                headers=["Элемент", "Размер"],
                rows=[["Пластина 120×80", "Отв. Ø20"]],
                view_number=0,
            )
            tt_res = await call(
                "draw_technical_requirements",
                drawing_handle=cdw_handle,
                items=["1. Покрытие — без покрытия, острые кромки притупить."],
                stamp_form=1,
                x_left=228.0,
                view_number=0,
            )

            await call("save_document", handle=cdw_handle, path=str(cdw_path), overwrite=True)
            exp_res = await call(
                "export_drawing",
                handle=cdw_handle,
                copy_root=str(output),
                paths=[str(pdf_path)],
            )
            owned_handles.remove(cdw_handle)
            cdw_handle = exp_res["document_after_export"]["document"]["handle"]
            owned_handles.append(cdw_handle)

            audit_res = await call(
                "audit_drawing_layout",
                drawing_handle=cdw_handle,
                fmt="A3",
                horizontal=True,
                stamp_form=1,
                pdf_path=str(pdf_path),
            )
            await call("close_document", handle=cdw_handle, discard_changes=False)
            owned_handles.remove(cdw_handle)

            # SavedRO persistence check on .cdw
            cdw_ro = await call("open_document", path=str(cdw_path), read_only=True, visible=False)
            cdw_ro_handle = cdw_ro["document"]["handle"]
            owned_handles.append(cdw_ro_handle)
            ro_inv = await call("inspect_drawing", handle=cdw_ro_handle, include_geometry=False)
            await call("close_document", handle=cdw_ro_handle, discard_changes=False)
            owned_handles.remove(cdw_ro_handle)

            ro_stamp = ro_inv.get("sheets", [{}])[0].get("stamp", {})
            if ro_stamp.get("7") != "1" or ro_stamp.get("8") != "2":
                raise RuntimeError(f"Sheet numbering did not persist across Save/RO reopen: {ro_stamp}")
            if not audit_res["passed"]:
                raise RuntimeError(f"audit_drawing_layout failed: {audit_res}")

            report["drawing"] = {
                "cdw_path": str(cdw_path),
                "pdf_path": str(pdf_path),
                "sheet_numbering_locked": sheet_res["numbering_locked"],
                "ro_stamp_cells_7_8": [ro_stamp.get("7"), ro_stamp.get("8")],
                "front_objects": v_front["object_count"],
                "section_objects": v_sec["object_count"],
                "section_stripped_markers": v_sec["stripped_markers"],
                "leader": leader_res["position_text"],
                "table_texts": table_res["text_objects"],
                "tt_lines": tt_res["lines"],
                "audit_passed": audit_res["passed"],
                "audit_errors": audit_res["layout_audit"]["error_count"],
                "audit_warnings": audit_res["layout_audit"]["warning_count"],
                "pdf_pages": audit_res["pdf_audit"]["pages"],
            }

            # 3. Synthetic GOST 2.106 specification (.spw)
            spw = await call("create_document", kind="specification", visible=True)
            spw_handle = spw["document"]["handle"]
            owned_handles.append(spw_handle)
            spec_res = await call(
                "build_specification",
                spec_handle=spw_handle,
                rows=[
                    {
                        "section": "documentation",
                        "format": "А3",
                        "designation": "SYNTH.001 СБ",
                        "name": "Сборочный чертёж",
                    },
                    {
                        "section": "parts",
                        "format": "А4",
                        "designation": "SYNTH.001.001",
                        "name": "Пластина синтетическая",
                        "qty": 1,
                    },
                    {
                        "section": "standard_parts",
                        "name": "Болт М6х20 ГОСТ 7798-70",
                        "qty": 4,
                    },
                    {
                        "section": "materials",
                        "name": "Лист 10 ГОСТ 19903-2015",
                        "note": "по массе",
                    },
                ],
                stamp_cells={"1": "Пластина синтетическая", "2": "SYNTH.001", "9": "Тест ЕСКД"},
            )
            await call("save_document", handle=spw_handle, path=str(spw_path), overwrite=True)
            await call("close_document", handle=spw_handle, discard_changes=False)
            owned_handles.remove(spw_handle)

            spw_ro = await call("open_document", path=str(spw_path), read_only=True, visible=False)
            spw_ro_handle = spw_ro["document"]["handle"]
            owned_handles.append(spw_ro_handle)
            spec_ro = await call("inspect_specification", spec_handle=spw_ro_handle)
            await call("close_document", handle=spw_ro_handle, discard_changes=False)
            owned_handles.remove(spw_ro_handle)

            doc_rows = [r for r in spec_ro["rows"] if r["section"] == 5]
            mat_rows = [r for r in spec_ro["rows"] if r["section"] == 35]
            if any(r["qty"] != "" for r in doc_rows + mat_rows):
                raise RuntimeError(f"Expected blank qty on doc/materials rows: {spec_ro['rows']}")
            if not spec_ro["position_by_name"].get("Пластина синтетическая"):
                raise RuntimeError(f"Expected auto-numbered part position: {spec_ro['position_by_name']}")

            report["specification"] = {
                "spw_path": str(spw_path),
                "sheets": spec_ro["sheets"],
                "row_count": spec_ro["row_count"],
                "position_by_name": spec_ro["position_by_name"],
                "build_added_rows": spec_res["added_rows"],
            }
        finally:
            for handle in owned_handles:
                try:
                    await call("close_document", handle=handle, discard_changes=True)
                except RuntimeError:
                    pass

        after_docs = await call("list_documents", details=False)
        after_paths = _doc_paths(after_docs)
        report["after_open_count"] = len(after_paths)
        report["foreign_docs_preserved"] = after_paths == before_paths
        if not report["foreign_docs_preserved"]:
            raise RuntimeError(f"Open documents changed: before={before_paths} after={after_paths}")

    (output / "eskd_live_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return report


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        default=str(Path("artifacts") / f"eskd-live-{uuid4().hex[:8]}"),
        help="Directory for synthetic live test artifacts",
    )
    args = parser.parse_args()
    report = asyncio.run(run_validation(Path(args.output_dir)))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
