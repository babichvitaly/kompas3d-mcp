"""Unit tests for native GOST 2.106 specification (.spw) helpers (Block 4)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from kompas_mcp import documents
from kompas_mcp import specifications as sp


@pytest.fixture(autouse=True)
def _patch_cast(monkeypatch):
    monkeypatch.setattr(documents, "_cast", lambda _k, obj, _iface: obj)


class _FakeColText:
    def __init__(self, value: str = ""):
        self.Str = value


class _FakeBaseObject:
    def __init__(self, section: int, parent_list: list):
        self.Section = section
        self._parent = parent_list
        # KOMPAS defaults column 6 (Qty) to "1" until explicitly overwritten!
        self._cols = {
            c: SimpleNamespace(Text=_FakeColText("1" if c == sp.COL_QTY else ""))
            for c in range(1, 8)
        }
        self.Columns = SimpleNamespace(Column=lambda ctype, num, block: self._cols.get(ctype))
        self.updated = False

    def Update(self):
        self.updated = True
        return True

    def Delete(self):
        self._parent.remove(self)
        return True


class _FakeBaseObjects:
    def __init__(self):
        self.items: list[_FakeBaseObject] = []

    @property
    def Count(self):
        return len(self.items)

    def Item(self, idx: int):
        return self.items[idx]

    def Add(self, section: int, _style: int):
        bo = _FakeBaseObject(section, self.items)
        self.items.append(bo)
        return bo


class _FakeSpecDesc:
    def __init__(self):
        self.BaseObjects = _FakeBaseObjects()
        self.SpecificationTuning = SimpleNamespace(CalculatePosition=False, Update=lambda: True)

    def Update(self):
        if self.SpecificationTuning.CalculatePosition:
            pos = 1
            for bo in self.BaseObjects.items:
                if bo.Section == 5:
                    bo._cols[sp.COL_POS].Text.Str = ""
                else:
                    bo._cols[sp.COL_POS].Text.Str = str(pos)
                    pos += 1
        return True


class _FakeSpecStamp:
    def __init__(self):
        self._cells = {1: _FakeColText(""), 2: _FakeColText(""), 9: _FakeColText("")}

    def IsCellPresent(self, cid: int) -> bool:
        return cid in self._cells

    def Text(self, cid: int):
        return self._cells[cid]

    def GetNextColumnId(self, cur: int) -> int:
        keys = sorted(self._cells)
        for k in keys:
            if k > cur:
                return k
        return 0

    def Update(self):
        return True


def _make_fake_spec_kompas(*, read_only: bool = False):
    stamp = _FakeSpecStamp()
    spec_desc = _FakeSpecDesc()
    doc = SimpleNamespace(
        DocumentType=4,
        ReadOnly=read_only,
        Changed=True,
        PathName=r"C:\Temp\test.spw",
        LayoutSheets=SimpleNamespace(Count=1, Item=lambda i: SimpleNamespace(Stamp=stamp)),
        SpecificationDescriptions=SimpleNamespace(Item=lambda i: spec_desc),
    )
    k = SimpleNamespace(
        constants={"ksDocumentSpecification": 4},
        get_handle=lambda handle: doc,
    )
    return k, doc, spec_desc, stamp


def test_resolve_section_id_and_normalize_rows():
    assert sp.resolve_section_id("documentation") == 5
    assert sp.resolve_section_id("standard-parts") == 25
    assert sp.resolve_section_id(35) == 35
    with pytest.raises(ValueError):
        sp.resolve_section_id("unknown")
    with pytest.raises(ValueError):
        sp.resolve_section_id(99)

    rows = sp.normalize_spec_rows([
        {"section": "documentation", "format": "А3", "designation": "TEST.001 СБ", "name": "Сборочный чертёж"},
        {"section": "parts", "designation": "TEST.001.001", "name": "Плита", "qty": 2},
        {"section": "materials", "name": "Герметик", "note": "по массе"},
    ])
    assert rows[0]["qty"] == ""
    assert rows[1]["qty"] == "2"
    assert rows[2]["qty"] == ""


def test_build_and_inspect_specification_auto_numbers_and_blanks_doc_materials_qty():
    k, _, _, stamp = _make_fake_spec_kompas()
    res = sp.build_specification(
        k,
        "spec1",
        rows=[
            {"section": "documentation", "format": "А3", "designation": "TEST.001 СБ", "name": "Сборочный чертёж"},
            {"section": "parts", "format": "А4", "designation": "TEST.001.001", "name": "Плита", "qty": 1},
            {"section": "standard_parts", "name": "Болт М6х20", "qty": 4},
            {"section": "materials", "name": "Провод ПВ-3"},
        ],
        stamp_cells={"1": "Узел тестовый", "2": "TEST.001"},
    )
    assert res["row_count"] == 4
    assert res["position_by_name"] == {"Плита": "1", "Болт М6х20": "2", "Провод ПВ-3": "3"}
    # Documentation & Materials must have empty qty (overriding KOMPAS's default "1")
    assert res["rows"][0]["qty"] == ""
    assert res["rows"][0]["position"] == ""
    assert res["rows"][1]["qty"] == "1"
    assert res["rows"][2]["qty"] == "4"
    assert res["rows"][3]["qty"] == ""
    assert stamp.Text(2).Str == "TEST.001"

    insp = sp.inspect_specification(k, "spec1")
    assert insp["row_count"] == 4
    assert insp["stamp"]["2"] == "TEST.001"
    assert insp["position_by_name"]["Болт М6х20"] == "2"


def test_build_specification_rejects_read_only():
    k, _, _, _ = _make_fake_spec_kompas(read_only=True)
    with pytest.raises(ValueError, match="writable"):
        sp.build_specification(k, "spec1", rows=[{"section": "parts", "name": "Плита", "qty": 1}])


def test_inspect_specification_falls_back_when_get_next_column_id_returns_negative():
    k, _, _, stamp = _make_fake_spec_kompas(read_only=True)
    stamp.Text(1).Str = "Узел RO"
    stamp.Text(2).Str = "TEST.RO"
    stamp.GetNextColumnId = lambda _cur: -1
    insp = sp.inspect_specification(k, "spec1")
    assert insp["stamp"] == {"1": "Узел RO", "2": "TEST.RO"}
