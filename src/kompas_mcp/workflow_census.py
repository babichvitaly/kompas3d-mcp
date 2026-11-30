"""Bounded full model-SP and occurrence census; all native reads stay on the caller STA."""

import copy
import math
from pathlib import Path

from . import project_copy
from .audit import IDENTITY, matrix, multiply
from .workflow_session import key, need, sha


def uid(value):
    return str(value).strip("{}").lower()


def description(session, owned):
    ds = session.doc(owned).SpecificationDescriptions
    need(ds.Count == 1, "Expected exact one model-SP description")
    return ds.Item(0)


def property_read(keeper, prop):
    raw = list(keeper.GetPropertyValue(prop, None, False, False))
    need(
        len(raw) == 3 and type(raw[0]) is bool and type(raw[2]) is bool,
        "Unexpected native property return",
    )
    value = raw[1]
    need(
        value is None or type(value) in {str, int, float, bool},
        "Unsupported variant property value",
    )
    return {"return": raw[0], "value": value, "from_source": raw[2]}


def text_format(session, text):
    """Observe bounded structure/fonts without duplicating mutable literal text.

    ksTextItemEnum.ksTItString is documented as0; field/hypertext type0x2000
    and multi-item formatting are deliberately outside the write route.
    """
    need(0 <= text.Count <= 20, "Text-line inspection bound")
    lines = []
    for i in range(text.Count):
        line = text.TextLine(i)
        need(0 <= line.Count <= 100, "Text-item inspection bound")
        items = []
        for j in range(line.Count):
            item = line.TextItem(j)
            font = session.cast(item, "ITextFont")
            items.append(
                {
                    "item_type": int(item.ItemType),
                    "new_line": bool(item.NewLine),
                    "size_factor": float(item.SizeFactor),
                    "font": {
                        p: getattr(font, p)
                        for p in [
                            "FontName",
                            "Height",
                            "WidthFactor",
                            "Bold",
                            "Italic",
                            "Underline",
                            "Color",
                            "TextLineStep",
                        ]
                    },
                }
            )
        lines.append(
            {
                "align": int(line.Align),
                "block": int(line.BlockIndex),
                "section_block": int(line.SectionBlockIndex),
                "items": items,
            }
        )
    return {"style": int(text.Style), "lines": lines}


def capture(session, owned, limits, marker, event=None):
    plan = marker["plan"]
    session.guard()
    doc = session.doc(owned)
    desc = description(session, owned)
    need(desc.BaseObjects.Count <= limits.rows, "Row count differs")
    top = session.cast(doc, "IKompasDocument3D").TopPart
    doc3 = session.cast(doc, "IKompasDocument3D1")
    main = doc3.MainTopPart
    need(
        str(top.Reference) == str(main.Reference) and doc3.EditObject is None,
        "Distinct top/main or active component edit context",
    )
    ctx = context(session, owned)
    doc1 = session.cast(doc, "IKompasDocument1")
    manager = session.cast(session.app, "IPropertyMng")
    props = {str(n): manager.GetProperty(doc, float(n)) for n in [4, 5]}
    need(
        all(p is not None and float(p.Id) == int(n) for n, p in props.items()),
        "Wrong property definitions",
    )
    placements = {x.casefold(): y for x, y in plan["placements"].items()}
    nodes = []
    byref = {}
    runtime = []
    closure_failures = []

    def source_info(raw, owner):
        if not raw:
            return "", None
        path = (Path(raw) if Path(raw).is_absolute() else Path(owner).parent / raw).resolve()
        if path.is_relative_to(session.root):
            rel = str(path.relative_to(session.root)).replace("\\", "/")
            item = placements.get(rel.casefold())
            need(item is not None and path.is_file(), "Unknown/absent staged native source")
            return str(path), item["origin"]
        closure_failures.append({"kind": "occurrence", "resolved": str(path), "native": raw})
        return str(path), None

    pending = [(top, [], list(IDENTITY), doc.PathName)]
    while pending:
        raw, path, parent, owner = pending.pop()
        need(len(nodes) < limits.nodes and len(path) <= limits.depth, "Full tree traversal bound")
        part = session.cast(raw, "IPart7")
        ref = str(part.Reference)
        model = session.cast(part, "IModelObject")
        api = session.cast(part, "IKompasAPIObject")
        keeper = session.cast(part, "IPropertyKeeper")
        need(
            part.Valid and str(model.Reference) == str(api.Reference) == ref,
            "Typed part reference invalid",
        )
        object_id = str(doc1.GetObjectId(api, None))
        found = doc1.FindObjectById(object_id, None) if object_id else None
        need(
            found is not None and str(session.cast(found, "IModelObject").Reference) == ref,
            "Persistent occurrence ID roundtrip failed",
        )
        source, origin = source_info(str(part.FileName or ""), owner)
        local = matrix(part.Placement.GetMatrix3D()) if path else list(IDENTITY)
        world = multiply(local, parent)
        node = {
            "path": path,
            "valid": True,
            "metadata_key": str(keeper.UniqueMetaObjectKey),
            "object_id": object_id,
            "source": source,
            "origin": origin,
            "name": str(part.Name),
            "marking": str(part.Marking),
            "matrix": local,
            "local_to_root": world,
            "fixed": bool(part.Fixed),
            "hidden": bool(part.Hidden),
            "properties": {n: property_read(keeper, p) for n, p in props.items()},
        }
        need(ref not in byref, "Duplicate native occurrence Reference")
        byref[ref] = node
        nodes.append(node)
        runtime.append(
            {
                "path": path,
                "reference": ref,
                "native_source": str(part.FileName or ""),
                "resolved_source": source,
                "origin": origin,
            }
        )
        count = int(part.Parts.Count)
        need(0 <= count <= limits.nodes, "Child-count bound")
        for i in reversed(range(count)):
            pending.append((part.Parts.Part(i), path + [i], world, source or owner))
        if event and len(nodes) % 100 == 0:
            session.guard()
            event("full_tree_progress", nodes=len(nodes))
    need(
        str(doc3.MainTopPart.Reference) == str(top.Reference) and doc3.EditObject is None,
        "Root/edit context drift during full scan",
    )
    rows = {}
    bindings = {}
    properties = {}
    numbers = {}
    for i in range(desc.BaseObjects.Count):
        row = desc.BaseObjects.Item(i)
        u = uid(row.UniqueMetaObjectKey)
        need(u not in rows, "Duplicate UUID")
        columns, formats = {}, {}
        need(row.Columns.Count <= 30, "Column bound")
        for j in range(row.Columns.Count):
            c = row.Columns.Item(j)
            n = str(int(c.ColumnType))
            need(n not in columns, "Duplicate column type")
            columns[n] = str(c.Text.Str)
            if n in {"4", "5"}:
                formats[n] = text_format(session, c.Text)
        geoms = []
        paths = []
        for g in values(row.Geometry):
            gr = str(session.cast(g, "IModelObject").Reference)
            if gr in byref:
                node = byref[gr]
                paths.append(node["path"])
                geoms.append(
                    {
                        k: copy.deepcopy(v)
                        for k, v in node.items()
                        if k not in {"path", "local_to_root"}
                    }
                )
            else:
                api = session.cast(g, "IKompasAPIObject")
                oid = str(doc1.GetObjectId(api, None))
                found = doc1.FindObjectById(oid, None) if oid else None
                need(
                    found is not None and str(session.cast(found, "IModelObject").Reference) == gr,
                    "Non-occurrence Geometry identity unproved",
                )
                geoms.append(
                    {"kind": "non-occurrence", "object_id": oid, "native_class": type(g).__name__}
                )
        rows[u] = {
            "section": int(row.Section),
            "state": int(row.State),
            "draw": bool(row.Draw),
            "is_first": bool(row.IsFirstObject),
            "sync": bool(row.SyncronizeWithProperties),
            "edit_source": bool(row.EditSourceObject),
            "first_on_sheet": bool(row.FirstOnSheet),
            "draw_position": bool(row.DrawPosition),
            "increment_position": int(row.IncrementPosition),
            "columns": columns,
            "geometry": geoms,
            "formats": formats,
        }
        bindings[u] = paths
        numbers[u] = float(row.UniqueNumber)
        if len(geoms) == 1 and len(paths) == 1:
            properties[u] = copy.deepcopy(geoms[0]["properties"])
    state = {
        "context": ctx,
        "rows": rows,
        "top_tree": nodes,
        "main_tree": copy.deepcopy(nodes),
        "delegate": bool(desc.DelegateMode),
        "edit_object_reference": None,
        "properties": properties,
    }
    session.guard()
    return {
        "state": state,
        "bindings": bindings,
        "runtime": runtime,
        "numbers": numbers,
        "closure_failures": closure_failures,
    }


def group_summary(session, owned, captured):
    session.guard()
    state = captured["state"]
    adapter = NativeSpecificationAdapter(session, owned)
    result = {}
    for u, row in state["rows"].items():
        number = captured["numbers"][u]
        need(math.isfinite(number) and number > 0, "Invalid UniqueNumber")
        ptr = adapter.pointer_for_number(number)
        need(
            type(ptr) is int and ptr > 0 and adapter.number_for_pointer(ptr) == number,
            "Group UUID/numeric roundtrip failed",
        )
        count = adapter.sp.ksGetSpcObjectSummaryCount(ptr, 1, 0)
        need(type(count) in {int, float} and math.isfinite(count), "Group summary not finite")
        result[u] = {
            "draw": row["draw"],
            "is_first": row["is_first"],
            "position": row["columns"]["3"],
            "raw_quantity": row["columns"]["6"],
            "summary": count,
            "geometry_count": len(row["geometry"]),
        }
    session.guard()
    return result


def external_audit(session, owned, captured):
    doc = session.doc(owned)
    links = project_copy.external_links(session.k, doc, recursive=True)
    need(len(links) <= 5000, "External-reference bound")
    failures = list(captured["closure_failures"])
    accepted = []
    system = []
    layout = Path(captured["state"]["context"]["layout"]).resolve()
    for link in links:
        path = Path(link["path"]).resolve()
        if path.is_relative_to(session.root) and path.is_file():
            accepted.append({**link, "sha256": sha(path)})
        elif (
            key(path) == key(layout)
            and path.is_file()
            and path.is_relative_to((session.k.sdk.parent / "Sys").resolve())
            and path.suffix.lower() == ".lyt"
        ):
            system.append({**link, "sha256": sha(path)})
        else:
            failures.append({"kind": "external_file_list", **link})
    source = captured["state"]["context"]["source"]
    resolved_source = ""
    if source:
        path = (
            Path(source) if Path(source).is_absolute() else Path(doc.PathName).parent / source
        ).resolve()
        resolved_source = str(path)
        if not path.is_relative_to(session.root) or not path.is_file():
            failures.append(
                {
                    "kind": "specification_description_source",
                    "native": source,
                    "resolved": str(path),
                }
            )
    return {
        "links": accepted,
        "immutable_system_resources": system,
        "failures": failures,
        "descriptor_source_resolved": resolved_source,
    }


def values(value):
    return [] if value is None else list(value) if isinstance(value, (tuple, list)) else [value]


def context(session, owned):
    doc, desc = session.doc(owned), description(session, owned)
    return {
        "owner": str(doc.PathName),
        "reference": str(doc.Reference),
        "kind": int(doc.DocumentType),
        "description_index": 0,
        "layout": str(desc.LayoutName),
        "style": int(desc.StyleID),
        "source": str(desc.SpecificationDocumentName),
    }


class NativeSpecificationAdapter:
    def __init__(self, session, owned):
        self.session, self.owner = session, owned
        k, doc = session.k, session.doc(owned)
        self.sp = k.api.ksSpecification(
            k.api.ksDocument3D(k.app.ksGetDocumentByReference(doc.Reference)).GetSpecification()
        )
        self.param = k.api.ksSpcDescrParam(k.app.GetParamStruct(k.constants["ko_SpcDescrParam"]))
        need(self.param.Init() is True, "Description parameter initialization failed")

    def guard_owned_context(self, wanted):
        self.session.guard()
        need(
            not self.session.doc(self.owner).ReadOnly
            and context(self.session, self.owner) == wanted,
            "Writable owner/description context changed",
        )
        returned = list(self.sp.ksGetSpcDescription(0, self.param))
        need(
            len(returned) == 2
            and type(returned[0]) is int
            and returned[0] == 1
            and returned[1] is True,
            "Description getter must return long1/stateTrue",
        )
        need(
            str(self.param.layoutName) == wanted["layout"]
            and int(self.param.styleId) == wanted["style"]
            and str(self.param.spcName) == wanted["source"],
            "Description parameters mismatch",
        )

    def row_number(self, uuid):
        rows = description(self.session, self.owner).BaseObjects
        found = [
            r for i in range(rows.Count) if uid((r := rows.Item(i)).UniqueMetaObjectKey) == uuid
        ]
        need(len(found) == 1, "Existing UUID is not unique")
        return float(found[0].UniqueNumber)

    def pointer_for_number(self, number):
        return self.sp.ksGetSpcObject(number)

    def number_for_pointer(self, pointer):
        return self.sp.ksGetSpcObjectNumber(pointer)

    def get_column_text(self, *args):
        return self.sp.ksGetSpcObjectColumnText(*args)

    def edit(self, pointer):
        return self.sp.ksSpcObjectEdit(pointer)

    def set_column_text(self, *args):
        return self.sp.ksSetSpcObjectColumnText(*args)

    def end(self):
        return self.sp.ksSpcObjectEnd()


def source_values(session, owned):
    doc = session.doc(owned)
    root = session.cast(doc, "IKompasDocument3D").TopPart
    keeper, manager = (
        session.cast(root, "IPropertyKeeper"),
        session.cast(session.app, "IPropertyMng"),
    )
    result = {}
    for pid in [4, 5]:
        prop = manager.GetProperty(doc, float(pid))
        need(prop is not None and float(prop.Id) == pid, "Wrong source property")
        value = property_read(keeper, prop)
        need(
            value["return"] is True and type(value["value"]) is str,
            "Source property not plain native text",
        )
        result[str(pid)] = value["value"]
    return result
