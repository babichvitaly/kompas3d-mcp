"""Pinned archive preflight/staging for the project/specification workflow.

Default preflight never creates a directory. References are parsed read-only;
explicit overrides pin literal parent/path/target identities, never basenames.
"""

import hashlib
import html
import io
import json
import posixpath
import re
import stat
import zipfile
from collections import deque
from pathlib import Path
from uuid import uuid4

from .project_package import (
    _no_symlinks,
    _read_source,
    _relative_destination,
    _source_path,
    _target_path,
)
from .reference_copy_plan import plan_reference_copies

META = ".kompas-project-specification"
NATIVE = {".a3d", ".m3d", ".cdw", ".spw", ".frw", ".kdw"}


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON object key")
        result[key] = value
    return result


def digest(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def file_sha(path):
    return _read_source(Path(path))[0]


def data_inventory(root):
    _no_symlinks(root)
    result = {}
    for p in sorted(Path(root).rglob("*")):
        _no_symlinks(p)
        if p.is_file() and p.relative_to(root).parts[0] != META:
            result[p.relative_to(root).as_posix()] = file_sha(p)
    return result


def verify_saved_references(root, marker, limits):
    """Recheck every staged serialized edge after native Save, without rewriting it."""
    root = Path(root)
    names = {p.casefold(): p for p in marker["current_files"]}
    edges = 0
    for parent in names.values():
        if Path(parent).suffix.lower() not in NATIVE:
            continue
        with zipfile.ZipFile(root / parent) as native:
            if "Sources" not in native.namelist():
                continue
            if native.getinfo("Sources").file_size > limits.source_text_bytes:
                raise ValueError("Serialized reference-table size bound exceeded")
            text = native.read("Sources").decode("utf-16")
        for literal in re.findall(r"<path>(.*?)</path>", text, re.DOTALL):
            stored = html.unescape(literal).replace("\\", "/")
            relative = posixpath.normpath(posixpath.join(posixpath.dirname(parent), stored))
            _relative_destination(relative)
            if relative.casefold() not in names:
                raise ValueError("Saved serialized reference is outside the stage lineage")
            edges += 1
            if edges > limits.expanded_edges:
                raise ValueError("Expanded stored-reference bound exceeded")
    return {"stored_edges": edges, "outside_lineage": 0}


def preflight_archive(request):
    source = _source_path(request.archive)
    actual_sha, _, _ = _read_source(source)
    if actual_sha != request.archive_sha256:
        raise ValueError("Archive SHA256 mismatch")
    if request.destination:
        _target_path(request.destination)
    with zipfile.ZipFile(source) as z:
        infos = {i.filename: i for i in z.infolist() if not i.is_dir()}
        if len(infos) != sum(not i.is_dir() for i in z.infolist()):
            raise ValueError("Duplicate archive members")
        if len(infos) > request.limits.files + 100:
            raise ValueError("Archive file bound exceeded")
        for name, info in infos.items():
            _relative_destination(name)
            if stat.S_ISLNK(info.external_attr >> 16) or info.file_size > request.limits.file_bytes:
                raise ValueError("Archive links/oversized members are not supported")
        if sum(i.file_size for i in infos.values()) > request.limits.total_bytes:
            raise ValueError("Archive expanded-size bound exceeded")
        raw_manifest = json.loads(
            z.read(request.manifest_member).decode("utf-8-sig"), object_pairs_hook=_unique_object
        )
        if type(raw_manifest) is not dict:
            raise ValueError("Manifest must be a path/hash map or an explicit files object")
        files = raw_manifest.get("files", raw_manifest)
        if (
            type(files) is not dict
            or not files
            or len(files) > request.limits.files
            or ("files" in raw_manifest and raw_manifest.get("file_count", len(files)) != len(files))
        ):
            raise ValueError("Complete bounded manifest required")
        for name, pin in files.items():
            _relative_destination(name)
            if (
                name not in infos
                or not isinstance(pin, str)
                or not re.fullmatch("[a-f0-9]{64}", pin)
            ):
                raise ValueError("Invalid manifest file/hash")
            with z.open(name) as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != pin:
                    raise ValueError("Manifest file SHA256 mismatch")
        if len({p.casefold() for p in files}) != len(files):
            raise ValueError("Archive names collide on Windows")
        names = {n.casefold(): n for n in files}
        overrides = {}
        for e in request.reference_overrides:
            key = e.parent, e.stored
            if (
                key in overrides
                or files.get(e.parent) != e.parent_sha256
                or files.get(e.target) != e.target_sha256
            ):
                raise ValueError("Ambiguous override or mismatched endpoint pins")
            overrides[key] = e
        roots = list(dict.fromkeys([request.entrypoint, *request.additional_roots]))
        if (
            not roots
            or any(n not in files for n in roots)
            or Path(roots[0]).suffix.lower() != ".a3d"
        ):
            raise ValueError("Exact assembly entrypoint and declared archive roots required")
        queue, visited, edges, used_overrides = deque(roots), set(), [], set()
        while queue:
            parent = queue.popleft()
            if parent in visited:
                continue
            visited.add(parent)
            if Path(parent).suffix.lower() not in NATIVE:
                continue
            with zipfile.ZipFile(io.BytesIO(z.read(parent))) as native:
                if "Sources" not in native.namelist():
                    continue
                if native.getinfo("Sources").file_size > request.limits.source_text_bytes:
                    raise ValueError("Serialized reference-table size bound exceeded")
                text = native.read("Sources").decode("utf-16")
                for literal in re.findall(r"<path>(.*?)</path>", text, re.DOTALL):
                    stored = html.unescape(literal)
                    relative = posixpath.normpath(
                        posixpath.join(posixpath.dirname(parent), stored.replace("\\", "/"))
                    )
                    target = names.get(relative.casefold())
                    override = overrides.get((parent, stored))
                    if override:
                        if target is not None and target != override.target:
                            raise ValueError(
                                "Override conflicts with an existing exact literal target"
                            )
                        target = override.target
                        used_overrides.add((parent, stored))
                    if target is None:
                        raise ValueError(
                            "Unresolved stored reference; provide an exact endpoint-pinned override"
                        )
                    edges.append(
                        {
                            "parent": parent,
                            "stored": stored,
                            "target": target,
                            "parent_sha256": files[parent],
                            "target_sha256": files[target],
                        }
                    )
                    if len(edges) > request.limits.edges:
                        raise ValueError("Stored-reference bound exceeded")
                    queue.append(target)
        if used_overrides != set(overrides):
            raise ValueError("Unconsumed overrides do not establish active root-scope references")
    if file_sha(source) != actual_sha:
        raise ValueError("Archive changed during preflight")
    selected = {n: files[n] for n in sorted(visited)}
    plan = plan_reference_copies(
        selected,
        edges,
        prefix=request.prefix,
        max_files=request.limits.placements,
        max_edges=request.limits.expanded_edges,
    )
    if any(p.casefold().split("/")[0] == META for p in plan["placements"]):
        raise ValueError("Reference placement collides with workflow metadata")
    return {
        "phase": "archive_diagnosed_without_writes",
        "archive": str(source),
        "archive_sha256": actual_sha,
        "entrypoint": request.prefix + "/" + request.entrypoint,
        "roots": roots,
        "manifest_file_count": len(files),
        "reachable_files": len(selected),
        "stored_edges": len(edges),
        "plan": plan,
        "plan_digest": digest(plan),
        "filesystem_writes": 0,
        "CAD_calls": 0,
        "native_acceptance": "pending",
    }


def _write_marker(root, marker):
    temporary = root / META / (uuid4().hex + ".tmp")
    with temporary.open("x", encoding="utf-8") as stream:
        json.dump(marker, stream, ensure_ascii=False, indent=2, allow_nan=False)
    temporary.replace(root / META / "stage.json")


def stage_archive(request):
    before = preflight_archive(request)
    target = _target_path(request.destination)
    target.mkdir()
    (target / META).mkdir()
    marker = {
        "schema": "project-specification/1",
        "owner_id": uuid4().hex,
        "phase": "staging",
        "archive": before["archive"],
        "archive_sha256": before["archive_sha256"],
        "plan": before["plan"],
        "entrypoint": before["entrypoint"],
        "roots": before["roots"],
        "current_files": {},
    }
    _write_marker(target, marker)
    try:
        with zipfile.ZipFile(before["archive"]) as z:
            for relative, pin in before["plan"]["placements"].items():
                output = target / relative
                _no_symlinks(output)
                output.parent.mkdir(parents=True, exist_ok=True)
                with z.open(pin["origin"]) as source, output.open("xb") as dest:
                    total = hashlib.sha256()
                    for block in iter(lambda: source.read(1024 * 1024), b""):
                        total.update(block)
                        dest.write(block)
                if total.hexdigest() != pin["sha256"] or file_sha(output) != pin["sha256"]:
                    raise ValueError("Copied source revision/hash drift")
        actual = data_inventory(target)
        expected = {p: v["sha256"] for p, v in before["plan"]["placements"].items()}
        if actual != expected or file_sha(before["archive"]) != before["archive_sha256"]:
            raise ValueError("Whole stage/source seal changed")
        marker.update(phase="staged_not_native_verified", current_files=actual)
        _write_marker(target, marker)
        return {
            "phase": marker["phase"],
            "stage_root": str(target),
            "owner_id": marker["owner_id"],
            "files": len(actual),
            "filesystem_writes": len(actual),
            "metadata_updated": True,
            "CAD_calls": 0,
            "native_acceptance": "pending",
        }
    except BaseException as exc:
        marker.update(
            phase="failed_staging", error=f"{type(exc).__name__}: {exc}", retry_allowed=False
        )
        _write_marker(target, marker)
        raise


def load_stage(root):
    root = Path(root)
    if not root.is_absolute() or not root.is_dir():
        raise ValueError("Explicit absolute SDK stage required")
    _no_symlinks(root)
    marker = json.loads(
        (root / META / "stage.json").read_text(encoding="utf-8"), object_pairs_hook=_unique_object
    )
    if marker.get("schema") != "project-specification/1" or marker.get("phase") not in {
        "staged_not_native_verified",
        "applied_saved_two_RO",
    }:
        raise ValueError("Incomplete/failed stage; reconcile rather than retry")
    actual = data_inventory(root)
    if actual != marker["current_files"] or file_sha(marker["archive"]) != marker["archive_sha256"]:
        raise ValueError("Stage or immutable input seal differs")
    if set(actual) != set(marker["plan"]["placements"]):
        raise ValueError("Stage inventory differs from explicit copy lineage")
    _relative_destination(marker["entrypoint"])
    if marker["entrypoint"] not in actual:
        raise ValueError("Entrypoint is outside the explicit stage lineage")
    for relative in actual:
        _relative_destination(relative)
    return root.resolve(), marker
