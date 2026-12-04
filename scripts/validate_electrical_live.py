"""Live synthetic GOST 2.701 / 2.702 electrical acceptance run against KOMPAS-3D via MCP stdio.

Creates temporary synthetic schematic (SYN.01.001 Э3, A3) and element list (SYN.01.001 ПЭ3, A4)
through the real MCP stdio server, exercises all 4 runtime-16 electrical tools, exports PDFs,
runs audit_drawing_layout + audit_pdf_pages, and closes only its own documents.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from kompas_mcp import layout_audit


def _doc_paths(listing: dict) -> list[str]:
    return sorted(str(d.get("path", "")) for d in listing.get("documents", ()))


async def run_validation() -> dict:
    env = dict(os.environ)
    src_dir = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = src_dir + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")

    with tempfile.TemporaryDirectory(
        prefix="kompas_elec_accept_", ignore_cleanup_errors=True
    ) as tmp:
        out = Path(tmp).resolve()
        e3_cdw = out / "SYN.01.001_E3.cdw"
        e3_pdf = out / "SYN.01.001_E3.pdf"
        pe3_cdw = out / "SYN.01.001_PE3.cdw"
        pe3_pdf = out / "SYN.01.001_PE3.pdf"

        owned: list[str] = []
        async with (
            stdio_client(
                StdioServerParameters(
                    command=sys.executable, args=["-m", "kompas_mcp.server"], env=env
                )
            ) as (read, write),
            ClientSession(read, write) as session,
        ):
            await session.initialize()

            async def call(tool_name: str, **args) -> dict:
                res = await session.call_tool(tool_name, args)
                if res.isError:
                    txt = "".join(getattr(c, "text", "") for c in res.content)
                    raise RuntimeError(f"Tool {tool_name} failed: {txt}")
                return json.loads("".join(getattr(c, "text", "") for c in res.content))

            health = await call("runtime_health")
            assert health["runtime_revision"] == "16", health
            assert {
                "draw_electrical_symbol",
                "draw_wire_routes",
                "build_electrical_schematic",
                "build_element_list",
            } <= set(health["tool_names"])

            await call("connect", visible=True)
            before_docs = _doc_paths(await call("list_documents"))

            try:
                # 1. Synthetic E3 schematic (A3 horizontal, Form 1)
                d_e3 = await call("create_document", kind="drawing", visible=True)
                h_e3 = d_e3["document"]["handle"]
                owned.append(h_e3)

                res_e3 = await call(
                    "build_electrical_schematic",
                    drawing_handle=h_e3,
                    fmt="A3",
                    horizontal=True,
                    sheet_number=1,
                    total_sheets=1,
                    stamp_cells={
                        "1": "Пульт управления синтетический\nСхема электрическая принципиальная",
                        "2": "SYN.01.001 Э3",
                        "9": "ООО «Тест»",
                        "110": "Иванов",
                        "111": "Петров",
                        "115": "Сидоров",
                    },
                    zones=[
                        {
                            "kind": "zone_separator",
                            "x1": 114, "y1": 170, "x2": 114, "y2": 288,
                            "left_label": "ВЗРЫВОБЕЗОПАСНАЯ ЗОНА",
                            "left_label_x": 25, "left_label_y": 272,
                            "right_label": "ВЗРЫВООПАСНАЯ ЗОНА КЛАССА 1",
                            "right_label_x": 122, "right_label_y": 285,
                        },
                        {
                            "kind": "zone_contour",
                            "x1": 122, "y1": 172, "x2": 410, "y2": 282,
                            "style": 10,
                            "title": "Оболочка шкафа Ex eb IIC Gb U",
                        },
                        {
                            "kind": "zone_contour",
                            "x1": 150, "y1": 182, "x2": 258, "y2": 272,
                            "style": 4,
                            "title": "Коробка соединительная JB1 (1Ex e IIC T6 Gb)",
                            "forbid_arcing": True,
                        },
                    ],
                    blocks=[
                        {
                            "x1": 302, "y1": 182, "x2": 404, "y2": 272,
                            "tag": "A1",
                            "lines": ["Модуль отображения", "1Ex q IIC T4 Gb X", "220 В AC, 50 Гц"],
                        },
                    ],
                    symbols=[
                        {"kind": "terminal", "x": 34, "y": 256, "label": "L", "label_dx": -6, "label_dy": -1},
                        {"kind": "terminal", "x": 34, "y": 246, "label": "N", "label_dx": -6, "label_dy": -1},
                        {"kind": "fuse", "x": 62, "y": 256, "tag": "QF1 (FU1)", "rating": "3 А"},
                        {"kind": "cable_gland", "x": 122, "y_top": 256, "y_bot": 246, "tag": "G1", "spec": "M25"},
                        {"kind": "terminal", "x": 200, "y": 256, "label": ":1"},
                        {"kind": "terminal", "x": 200, "y": 246, "label": ":2"},
                        {"kind": "emergency_stop", "x": 268, "y": 205, "tag": "SB1", "contact_left": "11", "contact_right": "12"},
                    ],
                    wires=[
                        {"points": [[35.15, 256], [57, 256]], "label": "L"},
                        {"points": [[67, 256], [198.85, 256]], "label": "W1"},
                        {"points": [[35.15, 246], [198.85, 246]], "label": "N"},
                        {"points": [[201.15, 256], [302, 256]], "label": "12L"},
                        {"points": [[201.15, 246], [302, 246]], "label": "12N"},
                    ],
                    pe_tree={
                        "x1": 24, "y1": 14, "x2": 220, "y2": 158,
                        "targets": ["Корпус шкафа", "Дверь шкафа", "Коробка JB1", "Модуль A1"],
                    },
                    technical_requirements=[
                        "1. Устройство защиты QF1 (FU1) 3 А устанавливается в щите заказчика во взрывобезопасной зоне.",
                        "2. Размещение искрящих элементов внутри коробки Ex e запрещено.",
                    ],
                    strict_ex_check=True,
                )
                # Exercise standalone draw_electrical_symbol + draw_wire_routes as well
                sym_res = await call(
                    "draw_electrical_symbol",
                    drawing_handle=h_e3,
                    symbol={"kind": "twisted_pair", "x": 276, "y_top": 256, "y_bot": 246},
                )
                wire_res = await call(
                    "draw_wire_routes",
                    drawing_handle=h_e3,
                    wires=[{"points": [[201.15, 205], [268, 205]], "dots": [[220, 205]]}],
                )
                await call("save_document", handle=h_e3, path=str(e3_cdw), overwrite=True)
                exp_e3 = await call(
                    "export_drawing",
                    handle=h_e3,
                    copy_root=str(out),
                    paths=[str(e3_pdf)],
                )
                owned.remove(h_e3)
                h_e3 = exp_e3["document_after_export"]["document"]["handle"]
                owned.append(h_e3)
                audit_e3 = await call(
                    "audit_drawing_layout",
                    drawing_handle=h_e3,
                    fmt="A3",
                    horizontal=True,
                    stamp_form=1,
                    pdf_path=str(e3_pdf),
                )
                pdf_e3 = layout_audit.audit_pdf_pages(str(e3_pdf), expected_formats=["A3"])
                await call("close_document", handle=h_e3, discard_changes=False)
                owned.remove(h_e3)

                # SavedRO verification of E3 empty cell 6 (Масштаб)
                ro_e3 = await call("open_document", path=str(e3_cdw), read_only=True, visible=False)
                h_ro_e3 = ro_e3["document"]["handle"]
                owned.append(h_ro_e3)
                inv_e3 = await call("inspect_drawing", handle=h_ro_e3, include_geometry=False)
                await call("close_document", handle=h_ro_e3, discard_changes=False)
                owned.remove(h_ro_e3)
                e3_ro_scale = inv_e3.get("sheets", [{}])[0].get("stamp", {}).get("6", "")

                # 2. Synthetic PE3 element list (A4 portrait, Form 1)
                d_pe3 = await call("create_document", kind="drawing", visible=True)
                h_pe3 = d_pe3["document"]["handle"]
                owned.append(h_pe3)
                res_pe3 = await call(
                    "build_element_list",
                    drawing_handle=h_pe3,
                    elements=[
                        {"designator": "A1", "name": "Модуль отображения, 1Ex q IIC T4 Gb X", "qty": "1", "note": "Синтет."},
                        {"designator": "G1", "name": "Ввод кабельный M25×1,5, 1Ex e IIC Gb X", "qty": "1", "note": "Синтет."},
                        {"designator": "SB1", "name": "Кнопка аварийного останова, 1Ex db eb", "qty": "1", "note": "Синтет."},
                        {"designator": "QF1 (FU1)", "name": "Автоматический выключатель 220 В AC, 3 А", "qty": "1", "note": "Щит заказчика*"},
                    ],
                    stamp_cells={
                        "1": "Пульт управления синтетический\nПеречень элементов",
                        "2": "SYN.01.001 ПЭ3",
                        "9": "ООО «Тест»",
                        "110": "Иванов",
                        "111": "Петров",
                        "115": "Сидоров",
                    },
                    footnotes=["* QF1 устанавливается заказчиком во взрывобезопасной зоне."],
                )
                await call("save_document", handle=h_pe3, path=str(pe3_cdw), overwrite=True)
                exp_pe3 = await call(
                    "export_drawing",
                    handle=h_pe3,
                    copy_root=str(out),
                    paths=[str(pe3_pdf)],
                )
                owned.remove(h_pe3)
                h_pe3 = exp_pe3["document_after_export"]["document"]["handle"]
                owned.append(h_pe3)
                audit_pe3 = await call(
                    "audit_drawing_layout",
                    drawing_handle=h_pe3,
                    fmt="A4",
                    horizontal=False,
                    stamp_form=1,
                    pdf_path=str(pe3_pdf),
                )
                pdf_pe3 = layout_audit.audit_pdf_pages(str(pe3_pdf), expected_formats=["A4 portrait"])
                await call("close_document", handle=h_pe3, discard_changes=False)
                owned.remove(h_pe3)
            finally:
                if owned:
                    await call("close_documents", keep=[], candidates=owned, dry_run=False)

            after_docs = _doc_paths(await call("list_documents"))
            return {
                "runtime_revision": health["runtime_revision"],
                "tool_count": health["tool_count"],
                "docs_unchanged": before_docs == after_docs,
                "e3_scale_cleared": res_e3["scale_cleared"],
                "e3_ro_scale": e3_ro_scale,
                "e3_ex_warnings": res_e3["ex_safety_warnings"],
                "sym_kind": sym_res["kind"],
                "wire_segments": wire_res["segments"],
                "e3_audit_errors": [
                    f for f in audit_e3["layout_audit"]["findings"] if f["severity"] == "error"
                ],
                "e3_pdf_passed": pdf_e3["passed"],
                "pe3_scale_cleared": res_pe3["scale_cleared"],
                "pe3_audit_errors": [
                    f for f in audit_pe3["layout_audit"]["findings"] if f["severity"] == "error"
                ],
                "pe3_pdf_passed": pdf_pe3["passed"],
            }


def main() -> int:
    report = asyncio.run(run_validation())
    print(json.dumps(report, ensure_ascii=False, indent=2))
    ok = (
        report["docs_unchanged"]
        and report["e3_scale_cleared"]
        and report["e3_ro_scale"] == ""
        and not report["e3_ex_warnings"]
        and not report["e3_audit_errors"]
        and report["e3_pdf_passed"]
        and report["pe3_scale_cleared"]
        and not report["pe3_audit_errors"]
        and report["pe3_pdf_passed"]
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
