"""Unit tests for GOST 2.701 / 2.702 / 2.755 electrical schematic (E3) and element list (PE3)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from kompas_mcp import documents
from kompas_mcp import drawing_authoring as da
from kompas_mcp import electrical as el


@pytest.fixture(autouse=True)
def _patch_cast(monkeypatch):
    monkeypatch.setattr(documents, "_cast", lambda _k, obj, _iface: obj)
    monkeypatch.setattr(da, "_cast", lambda _k, obj, _iface: obj)
    monkeypatch.setattr(el, "_cast", lambda _k, obj, _iface: obj)


class _FakeTextItem:
    def __init__(self):
        self.Str = ""
        self.FontName = ""
        self.Height = 0.0
        self.Italic = False
        self.Bold = False
        self.WidthFactor = 1.0

    def Update(self):
        return True


class _FakeTextLine:
    def __init__(self):
        self.items: list[_FakeTextItem] = []

    def Add(self):
        it = _FakeTextItem()
        self.items.append(it)
        return it


class _FakeDrawingText:
    def __init__(self):
        self.X = 0.0
        self.Y = 0.0
        self.lines: list[_FakeTextLine] = []

    def Add(self):
        ln = _FakeTextLine()
        self.lines.append(ln)
        return ln

    def Update(self):
        return True

    @property
    def full_text(self) -> str:
        return "\n".join("".join(i.Str for i in ln.items) for ln in self.lines)


class _FakeGeomObj:
    def Update(self):
        return True


class _FakeCollection:
    def __init__(self, factory):
        self._factory = factory
        self.items: list = []

    @property
    def Count(self):
        return len(self.items)

    def Item(self, idx: int):
        return self.items[idx]

    def Add(self, *args):
        obj = self._factory(*args)
        self.items.append(obj)
        return obj


class _FakeStamp:
    def __init__(self):
        self._present = {1, 2, 5, 6, 7, 8, 9, 110, 111, 115}
        self._cells = {cid: SimpleNamespace(Str="1:1" if cid == 6 else "") for cid in self._present}
        self.cleared: list[int] = []

    def IsCellPresent(self, cid: int) -> bool:
        return cid in self._present

    def Clear(self, cid: int) -> bool:
        self._cells[cid].Str = ""
        self.cleared.append(cid)
        return True

    def Text(self, cid: int):
        return self._cells[cid]

    def Update(self) -> bool:
        return True


class _FakeView:
    def __init__(self, number: int = 0):
        self.Number = number
        self.Name = "Системный вид"
        self.X = 0.0
        self.Y = 0.0
        self.Scale = 1.0
        self.LineSegments = _FakeCollection(_FakeGeomObj)
        self.Circles = _FakeCollection(_FakeGeomObj)
        self.Arcs = _FakeCollection(_FakeGeomObj)
        self.DrawingTexts = _FakeCollection(_FakeDrawingText)


class _FakeViews:
    def __init__(self, view: _FakeView):
        self._v = view

    def ViewByNumber(self, number: int):
        assert number == self._v.Number
        return self._v


def _make_backend():
    view = _FakeView(0)
    stamp = _FakeStamp()
    sheet = SimpleNamespace(
        LayoutLibraryFileName="",
        LayoutStyleNumber=1,
        Format=SimpleNamespace(Format=0, VerticalOrientation=False),
        Stamp=stamp,
        Update=lambda: True,
    )
    doc = SimpleNamespace(
        ReadOnly=False,
        DocumentType=1,
        LayoutSheets=SimpleNamespace(Item=lambda idx: sheet),
        DocumentSettings=SimpleNamespace(
            SheetAutoNumber=True,
            SheetFirstNumber=1,
            SheetAutoCount=True,
            SheetsCount=1,
        ),
        ViewsAndLayersManager=SimpleNamespace(Views=_FakeViews(view)),
    )
    k = SimpleNamespace(
        constants={
            "ksDocumentDrawing": 1,
            "ksDocumentFragment": 2,
            "ksFormatA4": 4,
            "ksFormatA3": 3,
            "ksFormatA2": 2,
            "ksFormatA1": 1,
        },
        handles={"drw": doc},
        get_handle=lambda h: doc if h == "drw" else (_ for _ in ()).throw(KeyError(h)),
    )
    return k, view, stamp, sheet


def test_ex_arcing_check_detects_fuse_inside_restricted_zone():
    zones = [
        {"id": "jb1", "title": "Ex e Box", "x1": 150, "y1": 180, "x2": 260, "y2": 270, "forbid_arcing": True},
    ]
    symbols = [
        {"kind": "fuse", "tag": "FU1", "x": 170, "y": 240, "rating": "3 A"},
        {"kind": "fuse", "tag": "FU2", "x": 60, "y": 240, "rating": "3 A"},
        {"kind": "terminal", "x": 200, "y": 240, "label": ":1"},
    ]
    warnings = el.check_ex_arcing_placement(zones, symbols)
    assert len(warnings) == 1
    assert warnings[0]["code"] == "ex_arcing_in_restricted_zone"
    assert warnings[0]["tag"] == "FU1"
    assert warnings[0]["zone"] == "Ex e Box"


def test_all_supported_symbols_render_cleanly():
    k, view, _stamp, _sheet = _make_backend()
    samples = [
        {"kind": "terminal", "x": 40, "y": 200, "label": "L"},
        {"kind": "junction_dot", "x": 60, "y": 200},
        {"kind": "fuse", "x": 80, "y": 200, "tag": "FU1", "rating": "3 A"},
        {"kind": "breaker", "x": 100, "y": 200, "tag": "QF1", "rating": "6 A"},
        {"kind": "contact_no", "x": 120, "y": 200, "contact_left": "13", "contact_right": "14"},
        {"kind": "contact_nc", "x": 140, "y": 200, "contact_left": "11", "contact_right": "12"},
        {"kind": "pushbutton_no", "x": 160, "y": 200, "tag": "SB1", "description": "Start"},
        {"kind": "pushbutton_nc", "x": 180, "y": 200, "tag": "SB2", "description": "Stop"},
        {"kind": "emergency_stop", "x": 200, "y": 200, "tag": "SB3", "contact_left": "21", "contact_right": "22"},
        {"kind": "selector_2pos", "x": 220, "y": 200, "y_second": 180, "tag": "SA1"},
        {"kind": "twisted_pair", "x": 240, "y_top": 210, "y_bot": 200},
        {"kind": "pe_earth", "x": 260, "y": 200, "circled": True, "label": "PE"},
        {"kind": "cable_gland", "x": 280, "y_top": 210, "y_bot": 190, "tag": "G1", "spec": "M25"},
        {"kind": "block", "x1": 300, "y1": 180, "x2": 360, "y2": 220, "tag": "A1", "lines": ["Display"]},
        {"kind": "zone_contour", "x1": 140, "y1": 160, "x2": 290, "y2": 250, "title": "Box", "subtitle": "IP66"},
        {"kind": "zone_separator", "x1": 114, "y1": 160, "x2": 114, "y2": 280, "left_label": "Safe", "right_label": "Zone 1"},
    ]
    assert {s["kind"] for s in samples} == el.SUPPORTED_SYMBOLS
    for sym in samples:
        res = el.draw_electrical_symbol(k, "drw", sym)
        assert res["kind"] == sym["kind"]
        assert len(res["bbox"]) == 4
    assert view.LineSegments.Count > 40
    assert view.Circles.Count >= 5
    assert view.Arcs.Count == 1  # emergency_stop mushroom cap


def test_draw_electrical_symbol_rejects_unknown_kind():
    k, *_ = _make_backend()
    with pytest.raises(ValueError, match="Unsupported electrical symbol"):
        el.draw_electrical_symbol(k, "drw", {"kind": "flux_capacitor", "x": 10, "y": 10})


def test_draw_wire_routes_segments_dots_and_labels():
    k, view, *_ = _make_backend()
    res = el.draw_wire_routes(
        k,
        "drw",
        [
            {"points": [[30, 250], [100, 250], [100, 220]], "label": "12L", "dots": [[100, 250]]},
            {"points": [[30, 240], [100, 240]], "style": 2},
        ],
    )
    assert res["wires"] == 2
    assert res["segments"] == 3
    assert res["dots"] == 1
    assert res["labels"] == 1
    assert res["bbox"] == [30.0, 220.0, 100.0, 250.0]
    assert view.LineSegments.Count == 3
    assert view.Circles.Count == 3  # 1 dot = 3 concentric circles


def test_draw_wire_routes_validates_inputs():
    k, *_ = _make_backend()
    with pytest.raises(ValueError, match="non-empty"):
        el.draw_wire_routes(k, "drw", [])
    with pytest.raises(ValueError, match="at least 2"):
        el.draw_wire_routes(k, "drw", [{"points": [[10, 10]]}])


def test_build_electrical_schematic_clears_scale_and_enforces_ex_check():
    k, view, stamp, _sheet = _make_backend()
    zones = [
        {"kind": "zone_separator", "x1": 114, "y1": 170, "x2": 114, "y2": 288, "left_label": "SAFE", "right_label": "EX"},
        {"kind": "zone_contour", "x1": 150, "y1": 180, "x2": 260, "y2": 270, "title": "JB1", "forbid_arcing": True},
    ]
    # Strict mode rejects arcing fuse inside Ex box
    with pytest.raises(ValueError, match="forbid_arcing"):
        el.build_electrical_schematic(
            k,
            "drw",
            zones=zones,
            symbols=[{"kind": "fuse", "tag": "FU1", "x": 170, "y": 240}],
            strict_ex_check=True,
        )

    # Valid placement: fuse in safe zone (x=62 < 114)
    res = el.build_electrical_schematic(
        k,
        "drw",
        fmt="A3",
        horizontal=True,
        sheet_number=1,
        total_sheets=2,
        stamp_cells={"1": "Synthetic Panel\nSchematic", "2": "SYN.01.001 Э3"},
        zones=zones,
        blocks=[{"x1": 300, "y1": 185, "x2": 400, "y2": 270, "tag": "A1", "lines": ["Unit A1"]}],
        symbols=[{"kind": "fuse", "tag": "QF1", "rating": "3 A", "x": 62, "y": 255}],
        wires=[{"points": [[35, 255], [57, 255]], "label": "L"}],
        pe_tree={"x1": 24, "y1": 14, "x2": 220, "y2": 155, "targets": ["Enclosure", "Door", "Box 1"]},
        technical_requirements=["1. External protection QF1 installed in safe zone."],
        strict_ex_check=True,
    )
    assert res["scale_cleared"] is True
    assert 6 in stamp.cleared
    assert stamp.Text(6).Str == ""
    assert res["ex_safety_warnings"] == []
    assert res["zones_drawn"] == 2
    assert res["blocks_drawn"] == 1
    assert res["symbols_drawn"] == 1
    assert res["pe_tree_bbox"] == [24.0, 14.0, 220.0, 155.0]
    assert res["technical_requirements"]["lines"] >= 1
    assert view.DrawingTexts.Count > 10


def test_build_element_list_gost_pe3_layout_and_empty_scale():
    k, view, stamp, _sheet = _make_backend()
    res = el.build_element_list(
        k,
        "drw",
        elements=[
            {"designator": "A1", "name": "Controller unit — 24 V × 2", "qty": "1", "note": "Synthetic"},
            {"designator": "QF1", "name": "Circuit breaker 3 A", "qty": "1", "note": "Safe zone*"},
        ],
        stamp_cells={"1": "Synthetic Panel\nElement list", "2": "SYN.01.001 ПЭ3"},
        footnotes=["* QF1 is installed in the external safe-zone cabinet."],
    )
    assert res["scale_cleared"] is True
    assert 6 in stamp.cleared
    assert stamp.Text(6).Str == ""
    assert res["elements_count"] == 2
    assert res["table"]["bbox"][0] == 20.0
    assert res["table"]["bbox"][2] == 205.0  # 20 + 185 mm GOST 2.701 width
    assert res["table"]["bbox"][3] == el.GOST_PE3_SAFE_Y_TOP_MM  # 274 mm < 278 mm inverted box
    texts = [t.full_text for t in view.DrawingTexts.items]
    # Verify GOST type A glyph sanitization on em-dash and multiplication sign
    assert any("Controller unit - 24 V х 2" in t for t in texts)
