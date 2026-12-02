"""Native GOST 2.106 specification (.spw) authoring and inspection on the KOMPAS STA.

Never implicitly saves or closes a specification document. Automatically clears
quantity (column 6) for Documentation (section 5) and Materials (section 35)
unless explicitly supplied, and reads back KOMPAS auto-numbered GOST positions
so assembly drawings stay 100% synchronized with the BOM.
"""

from __future__ import annotations

from typing import Any

from .backend import require
from .documents import _document
from .instrumentation import timed_phase

# Standard GOST 2.106 section IDs in KOMPAS GRAPHIC_2023.LYT style 1.
GOST_SECTIONS: dict[str, int] = {
    "documentation": 5,
    "complexes": 10,
    "assemblies": 15,
    "parts": 20,
    "standard_parts": 25,
    "other_parts": 30,
    "materials": 35,
    "kits": 40,
}

SECTION_NAME_BY_ID: dict[int, str] = {v: k for k, v in GOST_SECTIONS.items()}
NO_QTY_SECTIONS: frozenset[int] = frozenset({5, 35})

# KOMPAS ISpecificationColumns column type indices.
COL_FORMAT = 1
COL_ZONE = 2
COL_POS = 3
COL_DESIGNATION = 4
COL_NAME = 5
COL_QTY = 6
COL_NOTE = 7


def resolve_section_id(section: int | str) -> int:
    """Resolve a GOST 2.106 section name or numeric KOMPAS section ID."""
    if isinstance(section, int) and not isinstance(section, bool):
        if section not in SECTION_NAME_BY_ID:
            raise ValueError(
                f"Unknown GOST section ID: {section}. Valid IDs: {sorted(SECTION_NAME_BY_ID)}"
            )
        return section
    if isinstance(section, str):
        key = section.strip().lower().replace("-", "_").replace(" ", "_")
        if key in GOST_SECTIONS:
            return GOST_SECTIONS[key]
        if key.isdigit() and int(key) in SECTION_NAME_BY_ID:
            return int(key)
    raise ValueError(
        f"Unknown GOST section: {section!r}. Valid names: {sorted(GOST_SECTIONS)}"
    )


def normalize_spec_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate and normalize declarative GOST 2.106 specification rows offline."""
    if not rows:
        raise ValueError("Specification rows cannot be empty")
    normalized: list[dict[str, Any]] = []
    for idx, raw in enumerate(rows):
        if not isinstance(raw, dict):
            raise TypeError(f"Row {idx} must be a dict")
        if "section" not in raw:
            raise ValueError(f"Row {idx} is missing required key 'section'")
        sec_id = resolve_section_id(raw["section"])
        name = str(raw.get("name", "")).strip()
        if not name:
            raise ValueError(f"Row {idx} has blank 'name'")
        raw_qty = raw.get("qty", "")
        qty = "" if raw_qty is None or (sec_id in NO_QTY_SECTIONS and raw_qty == "") else str(raw_qty).strip()
        normalized.append(
            {
                "section": sec_id,
                "section_name": SECTION_NAME_BY_ID[sec_id],
                "format": str(raw.get("format", "")).strip(),
                "zone": str(raw.get("zone", "")).strip(),
                "position": str(raw.get("position", "")).strip(),
                "designation": str(raw.get("designation", "")).strip(),
                "name": name,
                "qty": qty,
                "note": str(raw.get("note", "")).strip(),
            }
        )
    return normalized


def _spec_document(k, handle: str, *, writable: bool):
    doc = _document(k, handle)
    if doc.DocumentType != k.constants["ksDocumentSpecification"]:
        raise ValueError("Expected a KOMPAS specification document (.spw)")
    if writable and doc.ReadOnly:
        raise ValueError("A writable specification document is required")
    return doc


def _read_col(cols, col_type: int) -> str:
    col = cols.Column(col_type, 1, 0)
    if col is None:
        return ""
    val = col.Text.Str
    return str(val).strip() if val is not None else ""


def _read_spec_rows(spec_desc) -> list[dict[str, Any]]:
    objs = spec_desc.BaseObjects
    rows: list[dict[str, Any]] = []
    for i in range(int(objs.Count)):
        bo = objs.Item(i)
        cols = bo.Columns
        sec_id = int(bo.Section)
        rows.append(
            {
                "section": sec_id,
                "section_name": SECTION_NAME_BY_ID.get(sec_id, str(sec_id)),
                "format": _read_col(cols, COL_FORMAT),
                "zone": _read_col(cols, COL_ZONE),
                "position": _read_col(cols, COL_POS),
                "designation": _read_col(cols, COL_DESIGNATION),
                "name": _read_col(cols, COL_NAME),
                "qty": _read_col(cols, COL_QTY),
                "note": _read_col(cols, COL_NOTE),
            }
        )
    return rows


def _position_lookup(rows: list[dict[str, Any]]) -> dict[str, str]:
    lookup: dict[str, str] = {}
    for row in rows:
        pos = row["position"]
        if not pos:
            continue
        key = row["name"]
        if key not in lookup:
            lookup[key] = pos
    return lookup


@timed_phase("native.spec.inspect")
def inspect_specification(k, handle: str) -> dict[str, Any]:
    """Read-only inventory of an open .spw document: sheets, rows, position map, and stamp."""
    doc = _spec_document(k, handle, writable=False)
    spec_desc = require(doc.SpecificationDescriptions.Item(0), "get specification description")
    rows = _read_spec_rows(spec_desc)
    sheets = int(doc.LayoutSheets.Count)
    stamp_cells: dict[str, str] = {}
    if sheets > 0:
        stamp = doc.LayoutSheets.Item(0).Stamp
        cell = 0
        seen = 0
        while seen < 200:
            cell = int(stamp.GetNextColumnId(cell))
            if cell <= 0:
                break
            stamp_cells[str(cell)] = str(stamp.Text(cell).Str)
            seen += 1
        if not stamp_cells and hasattr(stamp, "IsCellPresent"):
            for cid in (*range(1, 27), *range(31, 36), *range(110, 116), *range(130, 136)):
                if stamp.IsCellPresent(cid):
                    val = str(stamp.Text(cid).Str)
                    if val:
                        stamp_cells[str(cid)] = val
    return {
        "path": str(doc.PathName),
        "read_only": bool(doc.ReadOnly),
        "changed": bool(doc.Changed),
        "sheets": sheets,
        "row_count": len(rows),
        "rows": rows,
        "position_by_name": _position_lookup(rows),
        "stamp": stamp_cells,
    }


@timed_phase("native.spec.build")
def build_specification(
    k,
    handle: str,
    rows: list[dict[str, Any]],
    *,
    stamp_cells: dict[str, str] | None = None,
    calculate_position: bool = True,
    clear_existing: bool = False,
) -> dict[str, Any]:
    """Populate a writable .spw specification with GOST 2.106 rows and stamp metadata.

    Returns the read-back rows with KOMPAS's actual auto-assigned GOST position numbers
    and a `position_by_name` lookup dictionary for downstream assembly drawing callouts.
    Never implicitly saves or closes the document.
    """
    normalized = normalize_spec_rows(rows)
    doc = _spec_document(k, handle, writable=True)

    # Apply stamp cells on sheet 0 if supplied.
    applied_stamp: dict[str, str] = {}
    if stamp_cells:
        stamp = doc.LayoutSheets.Item(0).Stamp
        for raw_id, text in stamp_cells.items():
            cid = int(raw_id)
            if cid <= 0:
                raise ValueError(f"Stamp cell ID must be positive: {raw_id!r}")
            if stamp.IsCellPresent(cid):
                stamp.Text(cid).Str = str(text)
                applied_stamp[str(cid)] = str(text)
        require(stamp.Update(), "update specification stamp")

    spec_desc = require(doc.SpecificationDescriptions.Item(0), "get specification description")
    tuning = spec_desc.SpecificationTuning
    tuning.CalculatePosition = bool(calculate_position)
    require(tuning.Update(), "update specification tuning")

    objs = spec_desc.BaseObjects
    if clear_existing:
        for idx in range(int(objs.Count) - 1, -1, -1):
            objs.Item(idx).Delete()

    for row in normalized:
        bo = require(objs.Add(row["section"], 0), f"add specification row {row['name']}")
        cols = bo.Columns
        for col_type, key in (
            (COL_FORMAT, "format"),
            (COL_ZONE, "zone"),
            (COL_DESIGNATION, "designation"),
            (COL_NAME, "name"),
            (COL_NOTE, "note"),
        ):
            val = row[key]
            if val:
                col = cols.Column(col_type, 1, 0)
                if col is not None:
                    col.Text.Str = val
        if not calculate_position and row["position"]:
            pcol = cols.Column(COL_POS, 1, 0)
            if pcol is not None:
                pcol.Text.Str = row["position"]
        # Always write column 6 explicitly so Documentation/Materials stay blank instead of "1".
        qcol = cols.Column(COL_QTY, 1, 0)
        if qcol is not None:
            qcol.Text.Str = row["qty"]
        require(bo.Update(), f"update specification row {row['name']}")

    if hasattr(spec_desc, "Update"):
        spec_desc.Update()

    actual_rows = _read_spec_rows(spec_desc)
    return {
        "sheets": int(doc.LayoutSheets.Count),
        "calculate_position": bool(calculate_position),
        "added_rows": len(normalized),
        "row_count": len(actual_rows),
        "rows": actual_rows,
        "position_by_name": _position_lookup(actual_rows),
        "applied_stamp": applied_stamp,
    }
