"""Call-scoped attach-only STA ownership for SDK project workflows.

Protect every pre-existing document. Never adopt by filename or start CAD.
"""

import ctypes
import hashlib
import os
from pathlib import Path


def need(value, message):
    if not value:
        raise RuntimeError(message)


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def key(path):
    return os.path.normcase(os.path.realpath(path)) if path else ""


def file_tree(roots):
    result = {}
    for root in roots:
        folder = Path(root)
        need(folder.is_dir(), "Protected tree absent")
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                result[key(path)] = sha(path)
    return result


def require_disjoint_root(root, protected_roots):
    destination = Path(root).resolve()
    for folder in protected_roots:
        protected = Path(folder).resolve()
        need(
            not destination.is_relative_to(protected) and not protected.is_relative_to(destination),
            "Synthetic root must be disjoint from protected/installed trees",
        )


def process_identity(app):
    from ctypes import wintypes

    import win32process

    hwnd = int(app.MainWindowHandle)
    need(hwnd > 0, "No observed native window")
    pid = int(win32process.GetWindowThreadProcessId(hwnd)[1])
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
    kernel.GetProcessTimes.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(4096, False, pid)
    need(handle, "Cannot query observed CAD process")
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        need(
            kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)),
            "Process creation time unavailable",
        )
        created = (int(times[0].dwHighDateTime) << 32) | int(times[0].dwLowDateTime)
    finally:
        kernel.CloseHandle(handle)
    need(created > 0, "Invalid process creation time")
    return {"pid": pid, "hwnd": hwnd, "process_creation_time_100ns": created}


def inventory(app):
    count = int(app.Documents.Count)
    docs = [app.Documents.Item(i) for i in range(count)]
    need(
        all(d is not None for d in docs) and app.Documents.Count == count,
        "Unstable native document inventory",
    )
    rows = [
        {
            "reference": str(d.Reference),
            "path": str(d.PathName),
            "kind": int(d.DocumentType),
            "changed": bool(d.Changed),
            "read_only": bool(d.ReadOnly),
            "visible": bool(d.Visible),
        }
        for d in docs
    ]
    need(len({r["reference"] for r in rows}) == count, "Duplicate native document references")
    return docs, rows


class WorkflowSession:
    def __init__(self, k, root, *, exclusive_access_confirmed, protected_roots=()):
        from . import documents

        need(
            exclusive_access_confirmed is True,
            "Coordinate exclusive CAD access before native inspection",
        )
        self.k, self.documents, self.root = k, documents, Path(root).resolve()
        self.owned, self.baseline, self.mutex, self.original_connect = {}, {}, None, None
        self.acquire()
        try:
            self._attach()
            self.app = self.k.app.ksGetApplication7()
            self.identity = process_identity(self.app)
            self.original_connect = k.connect
            k.connect = lambda *a, **kw: {"connected": True, "attached_existing_only": True}
            docs, rows = inventory(self.app)
            self.baseline = {r["reference"]: r for r in rows}
            self.active = next((d for d in docs if d.Active), None)
            self.original_roots = list(protected_roots)
            require_disjoint_root(self.root, self.original_roots)
            need(
                all(
                    not r["path"] or not Path(r["path"]).resolve().is_relative_to(self.root)
                    for r in rows
                ),
                "SDK stage already open; no reuse/adoption permitted",
            )
            self.protected_files = file_tree(self.original_roots)
            self.open_files = {
                r["path"]: sha(r["path"]) for r in rows if r["path"] and Path(r["path"]).is_file()
            }
            import kompas_mcp

            self.install_roots = [str(Path(kompas_mcp.__file__).parent), str(k.sdk / "lib")]
            require_disjoint_root(self.root, self.install_roots)
            self.installed_files = self._runtime_files()
            need(list(k.app.ksGetSystemVersion())[1] == 25, "This workflow requires verified v25")
            self.guard()
        except BaseException:
            self.release()
            raise

    def acquire(self):
        import win32api
        import win32event

        handle = win32event.CreateMutex(None, True, "Local\\CodexKompasSdkNativeWorker")
        if win32api.GetLastError() == 183:
            win32api.CloseHandle(handle)
            raise RuntimeError("Another SDK worker owns the exclusive native mutex")
        self.mutex = handle
        if hasattr(self, "app") and self.original_connect is None:
            # Recovery re-enters the same live session. Standard document tools
            # must still avoid their normal Dispatch/autolaunch/visibility path.
            self.original_connect = self.k.connect
            self.k.connect = lambda *a, **kw: {"connected": True, "attached_existing_only": True}

    def _attach(self):
        import pythoncom
        from win32com import client

        sdk_root = os.getenv("KOMPAS_SDK_PATH")
        candidates = (
            [Path(sdk_root)]
            if sdk_root
            else sorted(Path("C:/Program Files/ASCON").glob("KOMPAS*/SDK"), reverse=True)
        )
        sdk = next((p for p in candidates if (p / "lib/kAPI5.tlb").is_file()), None)
        need(sdk is not None, "Installed SDK not found")
        modules = {}
        for name in ("kAPI5", "kAPI7", "ksConstants", "ksConstants3D"):
            tlb = pythoncom.LoadTypeLib(str(sdk / "lib" / (name + ".tlb")))
            guid, lcid, _, major, minor, *_ = tlb.GetLibAttr()
            modules[name] = client.gencache.EnsureModule(guid, lcid, major, minor)
        raw = client.GetActiveObject("KOMPAS.Application.5")
        wrapper = modules["kAPI5"].KompasObject
        attached = wrapper(raw._oleobj_.QueryInterface(wrapper.CLSID, pythoncom.IID_IDispatch))
        if self.k.app is not None:
            need(
                process_identity(self.k.app.ksGetApplication7())
                == process_identity(attached.ksGetApplication7()),
                "Backend process changed; reconnect and perform fresh diagnostics",
            )
        self.k.app, self.k.api, self.k.sdk, self.k.modules = (
            attached,
            modules["kAPI5"],
            sdk,
            modules,
        )
        for name in ("ksConstants", "ksConstants3D"):
            self.k.constants.update(
                {n: v for n, v in vars(modules[name].constants).items() if not n.startswith("_")}
            )

    def guard(self):
        need(process_identity(self.app) == self.identity, "CAD process identity changed")
        _, rows = inventory(self.app)
        actual = {r["reference"]: r for r in rows}
        need(
            {r: actual.get(r) for r in self.baseline} == self.baseline,
            "Pre-existing document state changed",
        )
        need(set(actual) == set(self.baseline) | set(self.owned), "Unexpected native document set")
        for ref, e in self.owned.items():
            need(
                key(actual[ref]["path"]) == key(e["path"])
                and actual[ref]["kind"] == e["kind"]
                and actual[ref]["read_only"] == e["read_only"],
                "Owned document identity drift",
            )
        return rows

    def inside(self, path):
        from .project_package import _no_symlinks

        p = Path(path).resolve()
        _no_symlinks(Path(path))
        need(p != self.root and p.is_relative_to(self.root), "Path outside explicit SDK stage")
        return p

    def open(self, path, read_only=False):
        path = self.inside(path)
        need(
            not any(key(r["path"]) == key(path) for r in self.guard()),
            "Already-open path forbidden",
        )
        result = self.documents.open_document(
            self.k, str(path), read_only=read_only, visible=False, reuse_existing=False
        )
        doc = self.k.get_handle(result["document"]["handle"])
        ref = str(doc.Reference)
        need(
            ref not in self.baseline and ref not in self.owned and not result.get("reused"),
            "Open returned pre-existing document; ownership not granted",
        )
        need(
            key(doc.PathName) == key(path) and bool(doc.ReadOnly) == read_only,
            "Open returned an unexpected path/mode; manual reconciliation required",
        )
        self.owned[ref] = {
            "path": str(doc.PathName),
            "kind": int(doc.DocumentType),
            "read_only": bool(doc.ReadOnly),
            "result": result,
        }
        self.guard()
        return result

    def doc(self, result):
        d = self.k.get_handle(result["document"]["handle"])
        need(str(d.Reference) in self.owned, "No call-scoped ownership")
        return d

    def close(self, result):
        self.guard()
        ref = str(self.doc(result).Reference)
        self.documents.close_document(self.k, result["document"]["handle"], discard_changes=True)
        del self.owned[ref]
        self.guard()

    def save(self, result, path):
        self.guard()
        d, target = self.doc(result), self.inside(path)
        need(not d.ReadOnly and key(d.PathName) == key(target), "Save only existing owned copy")
        returned = d.SaveAs(str(target))
        need(returned is None and not d.Changed and target.is_file(), "Unconfirmed void SaveAs")
        self.guard()
        return {"path": str(target), "sha256": sha(target), "SaveAs_return": returned}

    def cast(self, obj, interface):
        return self.documents._cast(self.k, obj, interface)

    def call(self, action, *args, **kwargs):
        self.guard()
        result = action(*args, **kwargs)
        self.guard()
        return result

    def _runtime_files(self):
        return {
            p: h
            for p, h in file_tree(self.install_roots).items()
            if "__pycache__" not in Path(p).parts and not p.endswith(".pyc")
        }

    def verify_files(self):
        need(
            file_tree(self.original_roots) == self.protected_files,
            "Protected original files changed",
        )
        need(all(sha(p) == h for p, h in self.open_files.items()), "Pre-existing open file changed")
        need(self._runtime_files() == self.installed_files, "Runtime code/type library changed")
        self.guard()
        return {
            "protected_unchanged": True,
            "preexisting_files_unchanged": True,
            "runtime_unchanged": True,
            "owned_remaining": len(self.owned),
        }

    def finish(self):
        need(not self.owned, "Owned RAM remains; explicit reconciliation required")
        if self.active is not None:
            self.active.Active = True
        return self.verify_files()

    def release(self):
        if self.original_connect is not None:
            self.k.connect = self.original_connect
            self.original_connect = None
        if self.mutex is not None:
            import win32api
            import win32event

            win32event.ReleaseMutex(self.mutex)
            win32api.CloseHandle(self.mutex)
            self.mutex = None
