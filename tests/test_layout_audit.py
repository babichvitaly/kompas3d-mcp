"""Unit tests for GOST layout & PDF page-size auditor (Block 5)."""

from __future__ import annotations

import pymupdf

from kompas_mcp.layout_audit import PT_PER_MM, audit_inventory_layout, audit_pdf_pages


def _make_pdf(path, page_sizes_mm: list[tuple[float, float]]) -> None:
    doc = pymupdf.open()
    for w_mm, h_mm in page_sizes_mm:
        doc.new_page(width=w_mm * PT_PER_MM, height=h_mm * PT_PER_MM)
    doc.save(str(path))
    doc.close()


def test_audit_pdf_pages_passes_exact_gost_sizes(tmp_path):
    pdf = tmp_path / "clean.pdf"
    _make_pdf(pdf, [(210.0, 297.0), (420.0, 297.0)])
    res = audit_pdf_pages(pdf, expected_formats=["A4", "A3"])
    assert res["passed"] is True
    assert res["page_count"] == 2
    assert res["pages"][0]["matched_format"] == "A4 portrait"
    assert res["pages"][1]["matched_format"] == "A3 landscape"


def test_audit_pdf_pages_flags_inflated_unclipped_page(tmp_path):
    pdf = tmp_path / "inflated.pdf"
    # Simulates the KOMPAS unclipped CentreMarkers bug (A3 width x 1273 mm height!)
    _make_pdf(pdf, [(420.0, 1273.0)])
    res = audit_pdf_pages(pdf, expected_formats=["A3"])
    assert res["passed"] is False
    codes = [f["code"] for f in res["findings"]]
    assert "pdf_nonstandard_page_size" in codes


def test_audit_pdf_pages_flags_unexpected_format_and_count(tmp_path):
    pdf = tmp_path / "mismatch.pdf"
    _make_pdf(pdf, [(420.0, 297.0), (420.0, 297.0)])
    res = audit_pdf_pages(pdf, expected_formats=["A4"])
    assert res["passed"] is False
    assert all(f["code"] == "pdf_unexpected_page_format" for f in res["findings"])
    assert len(res["findings"]) == 2


def test_audit_inventory_layout_clean_a3_sheet_passes():
    inv = {
        "views": [
            {
                "Number": 0,
                "Name": "Системный вид",
                "X": 0.0,
                "Y": 0.0,
                "Scale": 1.0,
                "texts": [{"X": 230.0, "Y": 75.0, "Height": 2.6, "text": "1. Покрытие - порошковое."}],
                "dimensions": [],
            },
            {
                "Number": 1,
                "Name": "Спереди",
                "X": 140.0,
                "Y": 180.0,
                "Scale": 1.0,
                "geometry": {
                    "lines": [
                        {"X1": -40.0, "Y1": -30.0, "X2": 40.0, "Y2": -30.0},
                        {"X1": 40.0, "Y1": -30.0, "X2": 40.0, "Y2": 30.0},
                    ],
                },
                "texts": [],
                "dimensions": [
                    {"X3": 0.0, "Y3": -44.0, "text": {"NominalValue": 80.0}},  # 14 mm below contour
                    {"X3": 54.0, "Y3": 0.0, "text": {"NominalValue": 60.0}},   # 14 mm right of contour
                ],
            },
        ]
    }
    res = audit_inventory_layout(inv, fmt="A3", horizontal=True, stamp_form=1)
    assert res["passed"] is True
    assert res["error_count"] == 0
    assert res["warning_count"] == 0


def test_audit_inventory_layout_catches_collisions_crowding_and_gost_glyphs():
    inv = {
        "views": [
            {
                "Number": 0,
                "Name": "Системный вид",
                "X": 0.0,
                "Y": 0.0,
                "Scale": 1.0,
                "texts": [
                    {"X": 250.0, "Y": 30.0, "Height": 3.5, "text": "В штампе — М6×20"},  # inside Form 1 stamp + bad chars
                    {"X": 25.0, "Y": 284.0, "Height": 3.5, "text": "В перевернутой"},    # inside inverted box
                ],
                "dimensions": [],
            },
            {
                "Number": 1,
                "Name": "Спереди",
                "X": 100.0,
                "Y": 180.0,
                "Scale": 1.0,
                "geometry": {
                    "lines": [
                        {"X1": -90.0, "Y1": -30.0, "X2": 40.0, "Y2": 30.0},  # X=10 crosses left border X=20
                    ],
                },
                "texts": [],
                "dimensions": [
                    {"X3": 0.0, "Y3": -35.0, "text": {"NominalValue": 130.0}},  # only 5 mm below contour
                    {"X3": 45.0, "Y3": 0.0, "text": {"NominalValue": 60.0}},    # only 5 mm right of contour
                ],
            },
        ]
    }
    res = audit_inventory_layout(inv, fmt="A3", horizontal=True, stamp_form=1)
    assert res["passed"] is False
    codes = {f["code"] for f in res["findings"]}
    assert "view_outside_gost_frame" in codes
    assert "text_overlaps_stamp" in codes
    assert "text_overlaps_inverted_designation" in codes
    assert "gost_font_corrupting_chars" in codes
    assert "dimension_crowds_bottom_contour" in codes
    assert "dimension_crowds_right_contour" in codes
