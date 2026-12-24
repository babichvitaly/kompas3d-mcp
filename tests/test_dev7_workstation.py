"""Unit tests for dev7 workstation guardrails, visual QA grid, DXF/sheet-metal, and fasteners."""

from __future__ import annotations

import io
import json
import math
from pathlib import Path

import pytest
from PIL import Image as PILImage

from kompas_mcp.assembly_helpers import matrix_from_point_normal, normalize_fastener_spec
from kompas_mcp.backend import _transform_sketch_point, is_empty_bounds
from kompas_mcp.guardrails import (
    GuardrailTripError,
    SessionGuard,
    WorkspaceBoundaryError,
    WorkstationPolicy,
    apply_policy_to_mcp,
)
from kompas_mcp.sheet_metal import ensure_dxf_mm_units, parse_dxf_2d
from kompas_mcp.visual_qa import compose_view_grid


def test_is_empty_bounds():
    assert is_empty_bounds([1.0, 1e300, 1e300, 1e300, -1e300, -1e300, -1e300]) is True
    assert is_empty_bounds([0.0, 0, 0, 0, 10, 10, 10]) is True
    assert is_empty_bounds([1.0, 10, 0, 0, 0, 10, 10]) is True
    assert is_empty_bounds([1.0, -50.0, -40.0, 0.0, 50.0, 40.0, 12.0]) is False


def test_world_coords_yz_inversion():
    assert _transform_sketch_point("YZ", (10.0, 20.0), world_coords=True) == (-10.0, 20.0)
    assert _transform_sketch_point("YZ", (10.0, 20.0), world_coords=False) == (10.0, 20.0)
    assert _transform_sketch_point("XY", (10.0, 20.0), world_coords=True) == (10.0, 20.0)
    assert _transform_sketch_point("XZ", (10.0, 20.0), world_coords=True) == (10.0, 20.0)


def test_compose_view_grid():
    buf = io.BytesIO()
    PILImage.new("RGB", (320, 240), (120, 140, 160)).save(buf, format="PNG")
    png = buf.getvalue()
    grid = compose_view_grid(
        [("front", png), ("back", png), ("right", png), ("iso", png)], max_px=800
    )
    im = PILImage.open(io.BytesIO(grid))
    assert im.format == "PNG"
    assert im.width == 800
    assert im.height > 400


def test_parse_dxf_2d_and_ensure_mm_units(tmp_path: Path):
    dxf = tmp_path / "sample.dxf"
    dxf.write_text(
        "\n".join(
            [
                "0",
                "SECTION",
                "2",
                "HEADER",
                "9",
                "$INSUNITS",
                "70",
                "1",
                "0",
                "ENDSEC",
                "0",
                "SECTION",
                "2",
                "ENTITIES",
                "0",
                "LINE",
                "10",
                "0",
                "20",
                "0",
                "11",
                "100",
                "21",
                "0",
                "0",
                "LINE",
                "10",
                "100",
                "20",
                "0",
                "11",
                "100",
                "21",
                "50",
                "0",
                "CIRCLE",
                "10",
                "50",
                "20",
                "25",
                "40",
                "5",
                "0",
                "ENDSEC",
                "0",
                "EOF",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    parsed = parse_dxf_2d(dxf)
    assert parsed["insunits"] == 1
    assert parsed["width_mm"] == 100.0
    assert parsed["height_mm"] == 50.0
    assert len(parsed["lines"]) == 2
    assert len(parsed["circles"]) == 1

    res = ensure_dxf_mm_units(dxf)
    assert res["insunits"] == 4
    assert res["measurement"] == 1
    parsed2 = parse_dxf_2d(dxf)
    assert parsed2["insunits"] == 4


def test_matrix_from_point_normal_is_rigid_det_plus_1():
    normals = [
        (0, 0, 1),
        (0, 0, -1),
        (1, 0, 0),
        (-1, 0, 0),
        (0, 1, 0),
        (0, -1, 0),
        (1, 2, 3),
    ]
    for n in normals:
        m = matrix_from_point_normal((10.0, -20.0, 30.0), n)
        assert len(m) == 16
        assert m[12:16] == [10.0, -20.0, 30.0, 1.0]
        # 3x3 determinant must be +1.0
        a, b, c = m[0:3]
        d, e, f = m[4:7]
        g, h, i = m[8:11]
        det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
        assert math.isclose(det, 1.0, abs_tol=1e-9)
        # 3rd row must equal normalized normal
        nl = math.sqrt(sum(v * v for v in n))
        assert math.isclose(g, n[0] / nl, abs_tol=1e-9)
        assert math.isclose(h, n[1] / nl, abs_tol=1e-9)
        assert math.isclose(i, n[2] / nl, abs_tol=1e-9)


def test_normalize_fastener_spec():
    assert normalize_fastener_spec("din 934", "m4") == ("DIN 934", "M4", None)
    assert normalize_fastener_spec("DIN 7985", "3", 8) == ("DIN 7985", "M3", 8.0)
    with pytest.raises(ValueError):
        normalize_fastener_spec("DIN 7985", "M4")  # missing length
    with pytest.raises(ValueError):
        normalize_fastener_spec("UNKNOWN 123", "M4")


def test_workstation_policy_boundaries_and_loops(tmp_path: Path):
    ws = tmp_path / "projects"
    ws.mkdir()
    outside = tmp_path / "secret.m3d"
    outside.write_text("x", encoding="utf-8")

    policy_file = tmp_path / "policy.json"
    policy_file.write_text(
        json.dumps(
            {
                "profile": "cad",
                "workspace_roots": [str(ws)],
                "disable_escape_hatch": True,
                "allow_overwrite": False,
                "max_calls_per_session": 5,
                "max_consecutive_same_errors": 2,
                "max_consecutive_identical_calls": 2,
                "max_preview_px": 1024,
            }
        ),
        encoding="utf-8",
    )
    policy = WorkstationPolicy.load(policy_file)
    assert policy.tool_allowed("render_views") is True
    assert policy.tool_allowed("api_invoke") is False
    assert policy.tool_allowed("build_specification") is False  # cad profile excludes eskd

    # Inside workspace OK, outside blocked
    inside = ws / "part.m3d"
    assert policy.check_path(inside) == inside.resolve()
    with pytest.raises(WorkspaceBoundaryError):
        policy.check_path(outside)
    with pytest.raises(WorkspaceBoundaryError):
        policy.check_path(ws / ".." / "secret.m3d")

    # Loop guard & call budget
    g = SessionGuard(policy)
    g.before_call("render_views", {"id": "1"})
    g.before_call("render_views", {"id": "1"})
    with pytest.raises(GuardrailTripError):
        g.before_call("render_views", {"id": "1"})  # 3rd identical call trips

    # Error loop guard
    g2 = SessionGuard(policy)
    g2.record_error("extrude", RuntimeError("bad depth"))
    with pytest.raises(GuardrailTripError):
        g2.record_error("extrude", RuntimeError("bad depth"))


def test_apply_policy_to_mcp():
    class DummyTM:
        def __init__(self):
            self._tools = {
                "connect": object(),
                "render_views": object(),
                "api_invoke": object(),
                "api_batch": object(),
                "build_specification": object(),
            }

    class DummyMCP:
        def __init__(self):
            self._tool_manager = DummyTM()

    m = DummyMCP()
    policy = WorkstationPolicy(profile="cad", disable_escape_hatch=True)
    removed = apply_policy_to_mcp(m, policy)
    assert set(removed) == {"api_batch", "api_invoke", "build_specification"}
    assert set(m._tool_manager._tools.keys()) == {"connect", "render_views"}
