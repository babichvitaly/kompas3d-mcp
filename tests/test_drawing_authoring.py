"""Unit tests for ESKD/GOST drawing authoring helpers (Blocks 1-3)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from kompas_mcp import documents
from kompas_mcp import drawing_authoring as da


@pytest.fixture(autouse=True)
def _patch_cast(monkeypatch):
    monkeypatch.setattr(documents, "_cast", lambda _k, obj, _iface: obj)
    monkeypatch.setattr(da, "_cast", lambda _k, obj, _iface: obj)


class _FakeText:
    def __init__(self, initial: str = ""):
        self.Str = initial
        self.lines: list[_FakeTextLine] = []

    def Add(self):
        line = _FakeTextLine()
        self.lines.append(line)
        return line


class _FakeTextItem:
    def __init__(self):
        self.Str = ""
        self.FontName = ""
        self.Height = 0.0
        self.Italic = False
        self.Bold = False
        self.WidthFactor = 1.0
        self.updated = False

    def Update(self):
        self.updated = True
        return True


class _FakeTextLine:
    def __init__(self):
        self.items: list[_FakeTextItem] = []

    def Add(self):
        item = _FakeTextItem()
        self.items.append(item)
        return item


class _FakeCollection:
    def __init__(self, factory):
        self._factory = factory
        self.items = []

    @property
    def Count(self):
        return len(self.items)

    def Item(self, idx: int):
        return self.items[idx]

    def Add(self, *args):
        obj = self._factory(*args)
        self.items.append(obj)
        return obj


class _FakeMarker:
    def __init__(self, parent_list):
        self._parent = parent_list
        self.deleted = False

    def Delete(self):
        self.deleted = True
        self._parent.remove(self)
        return True


class _FakeStamp:
    def __init__(self, present_cells=(1, 2, 7, 8, 9, 110)):
        self._present = set(present_cells)
        self._cells = {cid: _FakeText("") for cid in self._present}
        self.cleared: list[int] = []
        self.updated = False

    def IsCellPresent(self, cid: int) -> bool:
        return cid in self._present

    def Clear(self, cid: int) -> bool:
        self._cells[cid].Str = ""
        self.cleared.append(cid)
        return True

    def Text(self, cid: int):
        return self._cells[cid]

    def Update(self) -> bool:
        self.updated = True
        return True


class _FakeView:
    def __init__(self, number: int = 0, name: str = "Системный вид", x: float = 0.0, y: float = 0.0):
        self.Number = number
        self.Name = name
        self.X = x
        self.Y = y
        self.Scale = 1.0
        self.Angle = 0.0
        self.Visible = True
        self.Current = False
        self.ObjectCount = 24
        self.SourceFileName = ""
        self.UseOcclusion = True
        self.VisibleLinesStyle = 0
        self.HiddenLinesVisible = False
        self.HiddenLinesStyle = 0
        self.BendLinesVisible = True
        self.BreakLinesVisible = True
        self.TangentVisibleEdgesVisible = True
        self.Unfold = True
        self.ProjectionName = ""
        self.ProjectionMatrix = [
            1.0, 0.0, 0.0, 0.0,
            0.0, 1.0, 0.0, 0.0,
            0.0, 0.0, 1.0, 0.0,
            0.0, 0.0, 0.0, 1.0,
        ]
        self.BaseObject = None
        self.Section = False
        self.Local = False
        self.CenterLinesVisible = True
        # Auto-label flags
        self.ShowName = True
        self.ShowScale = True
        self.ShowTurn = True
        self.ShowUnfold = True
        self.ShowAngle = True
        self.ShowPage = True
        self.ShowZone = True
        # Auto-element flags
        self.ProjectThreads = False
        self.ProjectAxis = True
        self.ProjectCentreMarks = True
        self.ProjectPoints = True
        self.ProjectSketches = True
        self.CreateAxis = True
        self.CreateCentresMarkers = True
        self.CreateCircularCentres = True
        self.CreateLinearCentres = True
        # Containers
        self.CutLines = _FakeCollection(self._make_cut_line)
        self.Leaders = _FakeCollection(self._make_leader)
        self.Circles = _FakeCollection(self._make_circle)
        self.LineSegments = _FakeCollection(self._make_segment)
        self.DrawingTexts = _FakeCollection(self._make_drawing_text)
        self.CentreMarkers = _FakeCollection(lambda: None)
        self.AxisLines = _FakeCollection(lambda: None)
        self.CircularsCentries = _FakeCollection(lambda: None)
        self.LinearsCentries = _FakeCollection(lambda: None)
        self.local_crop_circle = None
        self.rebuild_calls = 0

    def _make_cut_line(self):
        return SimpleNamespace(
            Points=[],
            ArrowPos=True,
            AutoSorted=True,
            Text=_FakeText(""),
            AdditionalText="x",
            Update=lambda: True,
        )

    def _make_leader(self, kind):
        obj = SimpleNamespace(
            kind=kind,
            X0=0.0,
            Y0=0.0,
            branches=[],
            ShelfDirection=None,
            ArrowType=None,
            Positions=_FakeText(""),
            Update=lambda: True,
        )
        obj.AddBranchByPoint = lambda idx, x, y: obj.branches.append((idx, x, y))
        return obj

    def _make_circle(self):
        return SimpleNamespace(Xc=0.0, Yc=0.0, Radius=0.0, Style=0, Update=lambda: True)

    def _make_segment(self):
        return SimpleNamespace(X1=0.0, Y1=0.0, X2=0.0, Y2=0.0, Style=0, Update=lambda: True)

    def _make_drawing_text(self):
        dt = _FakeText("")
        dt.X = 0.0
        dt.Y = 0.0
        dt.Update = lambda: True
        return dt

    def Update(self):
        return True

    def Rebuild(self):
        self.rebuild_calls += 1
        # Simulate KOMPAS resetting ShowName=True during Rebuild!
        self.ShowName = True
        self.ShowScale = True
        return True

    def CreateLocalView(self, circle):
        self.local_crop_circle = circle
        # Simulate unclipped centre markers lingering after CreateLocalView
        self.CentreMarkers.items.append(_FakeMarker(self.CentreMarkers.items))
        self.AxisLines.items.append(_FakeMarker(self.AxisLines.items))
        return True


class _FakeKompas:
    def __init__(self, doc):
        self._doc = doc
        self._packed = []
        self.constants = {
            "ksDocumentDrawing": 1,
            "ksDocumentFragment": 2,
            "ksFormatA4": 4,
            "ksFormatA3": 3,
            "ksFormatA2": 2,
            "ksFormatA1": 1,
            "vt_Arbitrary": 2,
            "vt_Section": 4,
            "ksCSNormal": 1,
            "ksCSDashed": 2,
            "ksDrPosLeader": 30,
            "ksLSRight": 1,
            "ksLSLeft": 2,
            "ksPoint": 1,
            "ksArrow": 2,
        }

    def get_handle(self, handle):
        return self._doc

    def pack(self, obj, _scope=None):
        self._packed.append(obj)
        return {"handle": f"handle:{len(self._packed)}"}


def _make_fake_drawing():
    stamp = _FakeStamp()
    sheet = SimpleNamespace(
        LayoutLibraryFileName="",
        LayoutStyleNumber=0,
        Format=SimpleNamespace(Format=0, VerticalOrientation=False),
        Stamp=stamp,
        Update=lambda: True,
    )
    settings = SimpleNamespace(
        SheetAutoNumber=True,
        SheetFirstNumber=1,
        SheetAutoCount=True,
        SheetsCount=1,
    )
    sys_view = _FakeView(number=0, name="Системный вид")
    views_coll = SimpleNamespace(items=[sys_view])

    def _add_view(vtype):
        v = _FakeView(number=len(views_coll.items), name="")
        views_coll.items.append(v)
        return v

    views_coll.Add = _add_view
    views_coll.ViewByNumber = lambda num: next((v for v in views_coll.items if v.Number == num), None)
    doc = SimpleNamespace(
        DocumentType=1,
        ReadOnly=False,
        LayoutSheets=SimpleNamespace(Count=1, Item=lambda i: sheet),
        DocumentSettings=settings,
        ViewsAndLayersManager=SimpleNamespace(Views=views_coll),
        GetObjectsGabarit=lambda v: [True, v.X - 20.0, v.Y - 10.0, v.X + 20.0, v.Y + 10.0],
    )
    return doc, sheet, stamp, settings, views_coll


def test_sanitize_gost_text_replaces_corrupting_glyphs():
    raw = "Разрез А—А – болт М6×20, Ø10"
    assert da.sanitize_gost_text(raw) == "Разрез А-А - болт М6х20, диам. 10"


def test_sheet_dimensions_and_recommended_offsets():
    assert da.sheet_dimensions_mm("A3", horizontal=True) == (420.0, 297.0)
    assert da.sheet_dimensions_mm("A4", horizontal=False) == (210.0, 297.0)
    with pytest.raises(ValueError):
        da.sheet_dimensions_mm("A0", horizontal=True)
    assert da.recommended_dimension_offset_mm("bottom", 1) == 11.0
    assert da.recommended_dimension_offset_mm("bottom", 2) == 20.0
    assert da.recommended_dimension_offset_mm("right", 1) == 12.0
    with pytest.raises(ValueError):
        da.recommended_dimension_offset_mm("bottom", 0)


def test_projection_and_world_to_paper():
    # Simple front view: u = x, v = z (row-major 4x4)
    mat = [
        1.0, 0.0, 0.0, 10.0,
        0.0, 0.0, 1.0, -5.0,
        0.0, -1.0, 0.0, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]
    assert da.project_world_to_local(mat, [100.0, 50.0, 20.0]) == (110.0, 15.0)
    assert da.world_to_paper(200.0, 100.0, 0.5, mat, [100.0, 50.0, 20.0]) == (255.0, 107.5)
    with pytest.raises(ValueError):
        da.world_to_paper(200.0, 100.0, 0.0, mat, [0.0, 0.0, 0.0])


def test_configure_drawing_sheet_locks_manual_numbering_and_updates_stamp():
    doc, sheet, stamp, settings, _ = _make_fake_drawing()
    k = _FakeKompas(doc)
    res = da.configure_drawing_sheet(
        k,
        "doc1",
        fmt="A3",
        horizontal=True,
        layout_style=1,
        sheet_number=1,
        total_sheets=4,
        stamp_cells={"1": "Корпус", "2": "TEST.001 СБ", "999": "missing"},
        clear_cells=[9],
        layout_library=r"C:\Fake\GRAPHIC_2023.LYT",
    )
    assert res["numbering_locked"] is True
    assert settings.SheetAutoNumber is False
    assert settings.SheetFirstNumber == 1
    assert settings.SheetAutoCount is False
    assert settings.SheetsCount == 4
    assert res["readback"] == {"cell_7": "1", "cell_8": "4"}
    assert stamp.Text(1).Str == "Корпус"
    assert stamp.Text(2).Str == "TEST.001 СБ"
    assert 9 in stamp.cleared
    assert 999 in res["skipped_missing_cells"]
    assert sheet.Format.VerticalOrientation is False


def test_configure_drawing_sheet_single_sheet_leaves_cell_7_blank():
    doc, _, _, _, _ = _make_fake_drawing()
    k = _FakeKompas(doc)
    res = da.configure_drawing_sheet(k, "doc1", fmt="A4", horizontal=False, sheet_number=1, total_sheets=1)
    assert res["readback"] == {"cell_7": "", "cell_8": "1"}


def test_create_associative_view_suppresses_labels_and_markers_after_rebuild(tmp_path):
    model = tmp_path / "part.m3d"
    model.write_bytes(b"synthetic")
    doc, _, _, _, views = _make_fake_drawing()
    k = _FakeKompas(doc)
    res = da.create_associative_view(
        k,
        "doc1",
        str(model),
        name="Главный",
        scale=0.5,
        paper_box=[40.0, 80.0, 200.0, 240.0],
    )
    view = views.items[1]
    assert view.UseOcclusion is False
    assert view.CreateAxis is False
    assert view.CreateCentresMarkers is False
    assert view.CreateCircularCentres is False
    assert view.CreateLinearCentres is False
    # Post-Rebuild suppression must clear ShowName/ShowScale again
    assert view.rebuild_calls == 1
    assert view.ShowName is False
    assert view.ShowScale is False
    assert res["x"] == pytest.approx(120.0)
    assert res["y"] == pytest.approx(160.0)


def test_create_section_view_projects_crop_target_and_strips_unclipped_markers(tmp_path):
    model = tmp_path / "asm.a3d"
    model.write_bytes(b"synthetic")
    doc, _, _, _, views = _make_fake_drawing()
    k = _FakeKompas(doc)
    parent = da.create_associative_view(k, "doc1", str(model), name="Спереди", scale=0.2)
    sec = da.create_section_view(
        k,
        "doc1",
        parent["view_number"],
        name="Разрез А-А",
        label="А",
        p1_local=[0.0, -50.0],
        p2_local=[0.0, 50.0],
        paper_box=[240.0, 120.0, 380.0, 260.0],
        scale=1.5,
        crop_radius_local=30.0,
        crop_target_world=[10.0, 20.0, 30.0],
    )
    parent_view = views.items[1]
    sec_view = views.items[2]
    cut_line = parent_view.CutLines.items[0]
    assert cut_line.AutoSorted is False
    assert cut_line.Text.Str == "А"
    assert sec_view.Local is True
    assert sec_view.local_crop_circle.Xc == pytest.approx(10.0)
    assert sec_view.local_crop_circle.Yc == pytest.approx(20.0)
    assert sec["stripped_markers"] == 2
    assert sec_view.CentreMarkers.Count == 0
    assert sec_view.AxisLines.Count == 0
    assert sec_view.ShowName is False


def test_draw_position_leader_guards_left_border():
    doc, _, _, _, views = _make_fake_drawing()
    k = _FakeKompas(doc)
    with pytest.raises(ValueError, match="left GOST border"):
        da.draw_position_leader(
            k, "doc1", point_x=40.0, point_y=150.0, shelf_x=24.0, shelf_y=160.0,
            position_text="5", shelf_direction="left",
        )
    res = da.draw_position_leader(
        k, "doc1", point_x=60.0, point_y=150.0, shelf_x=35.0, shelf_y=160.0,
        position_text="5—6", shelf_direction="left",
    )
    assert res["position_text"] == "5-6"
    assert len(views.items[0].Leaders.items) == 1


def test_draw_table_and_technical_requirements_sanitize_text():
    doc, _, _, _, views = _make_fake_drawing()
    k = _FakeKompas(doc)
    tbl = da.draw_table(
        k, "doc1", x=25.0, y_top=120.0, col_widths=[30.0, 40.0], row_height=6.0,
        headers=["Отверстие", "Размер"], rows=[["Болт М6×20", "Ø10"]],
    )
    assert tbl["rows"] == 1
    assert tbl["text_objects"] == 4
    sys_view = views.items[0]
    rendered_texts = [t.lines[0].items[0].Str for t in sys_view.DrawingTexts.items]
    assert "Болт М6х20" in rendered_texts
    assert "диам. 10" in rendered_texts

    tt = da.draw_technical_requirements(
        k, "doc1", items=["1. Покрытие — порошковое, болты М6×20 затянуть."], stamp_form=1,
    )
    assert tt["y_bottom"] == 64.0
    assert tt["lines"] == 1
    assert sys_view.DrawingTexts.items[-1].lines[0].items[0].Str == "1. Покрытие - порошковое, болты М6х20 затянуть."


def test_is_installed_kompas_lyt_matches_only_system_lyt(tmp_path):
    from kompas_mcp.project_copy import is_installed_kompas_lyt

    good = tmp_path / "ASCON" / "KOMPAS-3D v25" / "Sys" / "GRAPHIC_2023.LYT"
    good.parent.mkdir(parents=True)
    good.write_bytes(b"lyt")
    assert is_installed_kompas_lyt(good) is True

    bad_ext = good.with_suffix(".m3d")
    bad_ext.write_bytes(b"m3d")
    assert is_installed_kompas_lyt(bad_ext) is False

    bad_dir = tmp_path / "Other" / "custom.lyt"
    bad_dir.parent.mkdir(parents=True)
    bad_dir.write_bytes(b"lyt")
    assert is_installed_kompas_lyt(bad_dir) is False
