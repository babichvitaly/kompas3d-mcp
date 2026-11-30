import asyncio
import hashlib
import io
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from mcp.server.fastmcp import FastMCP

from kompas_mcp import workflow_native
from kompas_mcp.project_specification import ProjectSpecificationRequest, execute
from kompas_mcp.workflow_archive import META, data_inventory, load_stage
from kompas_mcp.workflow_tools import register


def native(refs=()):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        z.writestr(
            "Sources",
            (
                '<?xml version="1.0"?><sources>'
                + "".join("<source><path>" + r + "</path></source>" for r in refs)
                + "</sources>"
            ).encode("utf-16"),
        )
    return data.getvalue()


def archive(tmp_path, *, legacy=False, bad_pin=False):
    files = {
        "models/owner.a3d": native(["../legacy/part.a3d" if legacy else "../parts/part.a3d"]),
        "parts/part.a3d": native(["leaf.m3d"]),
        "parts/leaf.m3d": native(),
        "unused/other.m3d": native(),
    }
    pins = {n: hashlib.sha256(b).hexdigest() for n, b in files.items()}
    path = tmp_path / "input.zip"
    with zipfile.ZipFile(path, "w") as z:
        for n, b in files.items():
            z.writestr(n, b)
        z.writestr(
            "MANIFEST_SHA256.json",
            json.dumps(
                {
                    "file_count": 4,
                    "files": {**pins, **({"parts/leaf.m3d": "0" * 64} if bad_pin else {})},
                }
            ),
        )
    request = {
        "archive": str(path),
        "archive_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "entrypoint": "models/owner.a3d",
        "destination": str(tmp_path / "copy"),
    }
    return request, files, pins


def test_default_archive_diagnostics_prove_no_fs_writes_and_no_native_access(tmp_path):
    request, _, _ = archive(tmp_path)
    before = sorted(str(p) for p in tmp_path.rglob("*"))
    result = execute(request)
    assert result["phase"] == "archive_diagnosed_without_writes"
    assert result["filesystem_writes"] == result["CAD_calls"] == 0
    assert result["reachable_files"] == 3 and result["manifest_file_count"] == 4
    assert sorted(str(p) for p in tmp_path.rglob("*")) == before


def test_registered_mcp_default_never_schedules_sta(tmp_path):
    request, _, _ = archive(tmp_path)

    class Worker:
        async def call(self, *args, **kwargs):
            pytest.fail("offline default must not initialize or schedule COM")

    mcp = FastMCP("workflow-test")
    register(mcp, Worker())

    async def call():
        schemas = await mcp.list_tools()
        schema = schemas[0].inputSchema["$defs"]["ProjectSpecificationRequest"]
        assert schema["properties"]["action"]["default"] == "diagnose"
        result = await mcp.call_tool("project_specification_workflow", {"request": request})
        return result

    result = asyncio.run(call())
    assert not Path(request["destination"]).exists()
    assert "archive_diagnosed_without_writes" in str(result)


def test_explicit_stage_retains_byte_aliases_and_verified_lineage(tmp_path):
    request, files, pins = archive(tmp_path, legacy=True)
    request["reference_overrides"] = [
        {
            "parent": "models/owner.a3d",
            "stored": "../legacy/part.a3d",
            "target": "parts/part.a3d",
            "parent_sha256": pins["models/owner.a3d"],
            "target_sha256": pins["parts/part.a3d"],
        }
    ]
    result = execute({**request, "action": "stage"})
    root, marker = load_stage(result["stage_root"])
    assert result["CAD_calls"] == 0 and marker["phase"] == "staged_not_native_verified"
    assert (root / "payload/legacy/part.a3d").read_bytes() == files["parts/part.a3d"]
    assert (root / "payload/legacy/leaf.m3d").read_bytes() == files["parts/leaf.m3d"]
    assert "payload/unused/other.m3d" not in marker["current_files"]
    assert len(data_inventory(root)) == 5
    with pytest.raises(ValueError, match="already exists"):
        execute({**request, "action": "stage"})
    assert (root / META / "stage.json").is_file()


@pytest.mark.parametrize(
    "mode", ["manifest", "archive", "missing_override", "wrong_override", "bounds"]
)
def test_bad_source_or_plan_never_creates_destination(tmp_path, mode):
    request, _, pins = archive(
        tmp_path, legacy=mode in {"missing_override", "wrong_override"}, bad_pin=mode == "manifest"
    )
    if mode == "archive":
        request["archive_sha256"] = "0" * 64
    elif mode == "wrong_override":
        request["reference_overrides"] = [
            {
                "parent": "models/owner.a3d",
                "stored": "../legacy/part.a3d",
                "target": "parts/part.a3d",
                "parent_sha256": pins["models/owner.a3d"],
                "target_sha256": "0" * 64,
            }
        ]
    elif mode == "bounds":
        request["limits"] = {"files": 1}
    with pytest.raises((ValueError, KeyError)):
        execute({**request, "action": "stage"})
    assert not Path(request["destination"]).exists()


def test_modified_staged_bytes_and_extra_files_are_rejected(tmp_path):
    request, _, _ = archive(tmp_path)
    result = execute({**request, "action": "stage"})
    root = Path(result["stage_root"])
    target = root / "payload/parts/leaf.m3d"
    original = target.read_bytes()
    target.write_bytes(b"changed")
    with pytest.raises(ValueError, match="seal"):
        load_stage(root)
    target.write_bytes(original)
    (root / "foreign.a3d").write_bytes(b"foreign")
    with pytest.raises(ValueError, match="seal"):
        load_stage(root)


@pytest.mark.parametrize(
    "payload",
    [
        {"stage_root": "/stage"},
        {"stage_root": "/stage", "action": "apply", "exclusive_access_confirmed": True},
        {"archive": "/a.zip", "archive_sha256": "0" * 64, "entrypoint": "a.a3d", "action": "stage"},
        {"stage_root": "/stage", "exclusive_access_confirmed": True, "property_ids": [4, 4]},
    ],
)
def test_native_or_mutating_requests_require_explicit_scope(payload):
    with pytest.raises(ValueError):
        ProjectSpecificationRequest.model_validate(payload)


def test_native_failure_retains_only_its_session_for_explicit_recovery(monkeypatch):
    calls = []

    class Session:
        def __init__(self, k, root, **kwargs):
            self.owned = {
                "own": {"path": "/copy/model.a3d", "read_only": False, "result": "own_handle"}
            }
            self.identity = {"synthetic": True}

        def verify_files(self):
            return {"protected_unchanged": True}

        def release(self):
            calls.append("release")

        def acquire(self):
            calls.append("acquire")

        def guard(self):
            calls.append("guard")

        def close(self, handle):
            assert handle == "own_handle"
            calls.append("discard_own")
            self.owned.clear()

        def finish(self):
            return {"owned_remaining": 0}

    monkeypatch.setattr(workflow_native, "WorkflowSession", Session)
    monkeypatch.setattr(workflow_native, "load_stage", lambda _: (Path("/copy"), {}))
    from contextlib import nullcontext

    monkeypatch.setattr(workflow_native, "_messages_no", lambda _: nullcontext())
    monkeypatch.setattr(
        workflow_native, "_diagnose", lambda *_: (_ for _ in ()).throw(ValueError("fail"))
    )
    k = SimpleNamespace()
    request = ProjectSpecificationRequest(stage_root="/copy", exclusive_access_confirmed=True)
    result = workflow_native.execute_native(k, request)
    assert result["phase"] == "failed" and result["Save_calls"] == 0
    assert calls == ["release"] and result["recovery_token"]
    with pytest.raises(RuntimeError, match="Reconcile"):
        workflow_native.execute_native(k, request)
    recovered = workflow_native.execute_native(
        k,
        ProjectSpecificationRequest(
            action="discard_pending",
            recovery_token=result["recovery_token"],
            exclusive_access_confirmed=True,
        ),
    )
    assert recovered["prior_result_stays_failed"] and calls.count("discard_own") == 1
    assert not k._project_specification_pending


def test_unknown_recovery_token_cannot_adopt_documents():
    with pytest.raises(RuntimeError, match="Unknown"):
        workflow_native.execute_native(
            SimpleNamespace(),
            ProjectSpecificationRequest(
                action="discard_pending", recovery_token="guessed", exclusive_access_confirmed=True
            ),
        )


def test_plain_manifest_map_is_verified_without_repackaging_input(tmp_path):
    request, files, pins = archive(tmp_path)
    path = Path(request['archive'])
    with zipfile.ZipFile(path, 'w') as z:
        for name, data in files.items():
            z.writestr(name, data)
        z.writestr('MANIFEST_SHA256.json', json.dumps(pins))
    request['archive_sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    assert execute(request)['reachable_files'] == 3


def test_duplicate_manifest_keys_rejected_before_stage(tmp_path):
    request, files, pins = archive(tmp_path)
    path = Path(request['archive'])
    with zipfile.ZipFile(path, 'w') as z:
        for name, data in files.items():
            z.writestr(name, data)
        name = next(iter(pins))
        z.writestr('MANIFEST_SHA256.json', '{'+json.dumps(name)+':"'+pins[name]+'",'
                   +json.dumps(name)+':"'+pins[name]+'"}')
    request['archive_sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match='Duplicate JSON'):
        execute({**request, 'action': 'stage'})
    assert not Path(request['destination']).exists()


def test_saved_reference_audit_rejects_a_new_external_edge(tmp_path):
    from kompas_mcp.project_specification import WorkflowLimits
    from kompas_mcp.workflow_archive import verify_saved_references
    request, _, _ = archive(tmp_path)
    result = execute({**request, 'action': 'stage'})
    root, marker = load_stage(result['stage_root'])
    assert verify_saved_references(root, marker, WorkflowLimits())['stored_edges'] == 2
    (root/'payload/models/owner.a3d').write_bytes(native(['../../outside.m3d']))
    with pytest.raises(ValueError, match='outside'):
        verify_saved_references(root, marker, WorkflowLimits())


def test_cli_native_mode_does_not_create_a_short_lived_sta(tmp_path, capsys):
    from kompas_mcp.cli import main
    source = tmp_path/'request.json'
    source.write_text(json.dumps({'stage_root': str(tmp_path), 'exclusive_access_confirmed': True}))
    assert main(['project-specification', '--request', str(source)]) == 1
    assert 'persistent MCP/SDK STA' in capsys.readouterr().out


@pytest.mark.parametrize('mode', ['rich', 'empty', 'override', 'wrong_style'])
def test_diagnosis_blocks_unproven_text_routes(mode):
    state = {'context': {'style': 1}, 'rows': {'target': {
        'state': 0, 'sync': True, 'edit_source': False,
        'geometry': [{'source': '/synthetic/source.a3d'}],
        'columns': {'4': 'old', '5': 'name'},
        'formats': {'4': {'lines': [{'items': [{'item_type': 0}]}]}}}},
        'properties': {'target': {str(c): {'return': True, 'value': v, 'from_source': True}
                                for c, v in [(4, 'new'), (5, 'name')]}}}
    if mode == 'rich':
        state['rows']['target']['formats']['4']['lines'][0]['items'][0]['item_type'] = 8192
    elif mode == 'empty':
        state['rows']['target']['formats']['4']['lines'] = []
    elif mode == 'override':
        state['properties']['target']['4']['from_source'] = False
    else:
        state['context']['style'] = 2
    request = ProjectSpecificationRequest(stage_root='/copy', exclusive_access_confirmed=True)
    candidates, blocked, current = workflow_native._candidates(state, request)
    assert candidates == [] and current == [] and blocked[0]['row_uuid'] == 'target'


def test_digest_drift_stops_before_opening_writable_copy():
    request = ProjectSpecificationRequest(action='apply', stage_root='/copy',
              exclusive_access_confirmed=True, diagnosis_digest='a'*64, target_uuids=['target'])
    class Session:
        def open(self, *args, **kwargs):
            pytest.fail('must reject before RW open')
    with pytest.raises(RuntimeError, match='Diagnosis changed'):
        workflow_native._apply(Session(), Path('/copy'), {}, request,
                               {'diagnosis_digest': 'b'*64}, {}, {}, {})


@pytest.mark.parametrize('drift', ['foreign_changed', 'foreign_closed', 'unknown_doc', 'own_mode'])
def test_session_guard_rejects_foreign_or_owned_identity_drift(monkeypatch, drift):
    from copy import deepcopy

    from kompas_mcp import workflow_session as ws
    session = ws.WorkflowSession.__new__(ws.WorkflowSession)
    session.identity = {'pid': 1}
    session.app = object()
    foreign = {'reference': 'foreign', 'path': '/foreign/model.a3d', 'kind': 5,
               'changed': True, 'read_only': False, 'visible': True}
    own = {'reference': 'own', 'path': '/copy/model.a3d', 'kind': 5,
           'changed': False, 'read_only': True, 'visible': False}
    session.baseline = {'foreign': deepcopy(foreign)}
    session.owned = {'own': {'path': own['path'], 'kind': 5, 'read_only': True}}
    rows = [deepcopy(foreign), deepcopy(own)]
    if drift == 'foreign_changed': rows[0]['changed'] = False
    elif drift == 'foreign_closed': rows.pop(0)
    elif drift == 'unknown_doc': rows.append({**own, 'reference': 'unknown'})
    else: rows[1]['read_only'] = False
    monkeypatch.setattr(ws, 'process_identity', lambda _: session.identity)
    monkeypatch.setattr(ws, 'inventory', lambda _: ([], rows))
    with pytest.raises(RuntimeError): session.guard()
    assert session.baseline['foreign'] == foreign


def test_open_native_edit_blocks_discard_and_never_auto_end():
    calls = []
    class Session:
        def __init__(self): self.owned = {'own': {'path': '/copy/model.a3d'}}
        def acquire(self): calls.append('acquire')
        def guard(self): calls.append('guard')
        def release(self): calls.append('release')
        def close(self, *_): pytest.fail('do not discard an unresolved open edit')
    original = {'Save_calls': 0, 'text_execution': {'edit_may_be_open': True}}
    k = SimpleNamespace(_project_specification_pending={'retained': (Session(), original)})
    request = ProjectSpecificationRequest(action='discard_pending', recovery_token='retained',
                                         exclusive_access_confirmed=True)
    with pytest.raises(RuntimeError, match='Native edit may be open'):
        workflow_native.execute_native(k, request)
    assert calls == ['acquire', 'guard', 'release']
    assert 'retained' in k._project_specification_pending


def test_registered_native_requests_are_dispatched_through_worker():
    class Worker:
        async def call(self, fn, **kwargs):
            assert kwargs['name'] == 'project_specification_workflow'
            assert kwargs['metadata']['action'] == 'diagnose'
            return {'phase': 'queued_on_existing_STA'}
    mcp = FastMCP('native-workflow-test')
    register(mcp, Worker())
    result = asyncio.run(mcp.call_tool('project_specification_workflow', {'request': {
        'stage_root': '/copy', 'exclusive_access_confirmed': True}}))
    assert 'queued_on_existing_STA' in str(result)


@pytest.mark.parametrize('mode', ['success', 'saved_FromSource', 'saved_group', 'extra_disk_write'])
def test_apply_saves_only_model_and_requires_two_exact_reopenings(monkeypatch, mode):
    from copy import deepcopy

    from test_specification_source import TextBatchAdapter, text_plan

    plan = text_plan()
    before, after = plan['batch']['before'], plan['batch']['expected_after']
    request = ProjectSpecificationRequest(action='apply', stage_root='/copy',
        exclusive_access_confirmed=True, diagnosis_digest='a'*64,
        target_uuids=plan['batch']['stale_rows'], property_ids=[5])
    calls = []
    initial_files = {'owner.a3d': 'old', 'source.a3d': 'source'}
    marker = {'entrypoint': 'owner.a3d', 'current_files': dict(initial_files)}
    captured = {'state': deepcopy(before), 'bindings': {'first': [[0]], 'hidden': [[1]]}}
    baseline = {'capture': captured, 'summary': plan['group_summary'], 'measurement': {'volume': 10}}

    class Session:
        def __init__(self): self.files = dict(initial_files)
        def open(self, path):
            calls.append('RW_open')
            return 'owned'
        def doc(self, owner): return SimpleNamespace(Active=False)
        def save(self, owner, path):
            calls.append('Save')
            self.files['owner.a3d'] = 'saved'
            if mode == 'extra_disk_write': self.files['source.a3d'] = 'unexpected'
            return {'SaveAs_return': None}
        def close(self, owner): calls.append('close_owned')

    class Adapter(TextBatchAdapter):
        def __init__(self, *args): super().__init__(plan)
        def capture_state(self):
            self.last = {**captured, 'state': deepcopy(self.state), 'closure_failures': []}
            return deepcopy(self.state)
        def source_evidence(self): return deepcopy(self.sources)
        def group_summary(self): return deepcopy(self.groups)

    session = Session()
    def observe(*args):
        calls.append('result_RO')
        record = {**deepcopy(baseline), 'external': {'failures': []}}
        record['capture']['state'] = deepcopy(after)
        if mode == 'saved_FromSource':
            record['capture']['state']['properties']['hidden']['5']['from_source'] = False
        elif mode == 'saved_group':
            record['summary']['hidden']['position'] = '999'
        return record
    monkeypatch.setattr(workflow_native, 'WorkflowTextAdapter', Adapter)
    monkeypatch.setattr(workflow_native, '_observe', observe)
    monkeypatch.setattr(workflow_native, 'data_inventory', lambda _: dict(session.files))
    monkeypatch.setattr(workflow_native.census, 'external_audit', lambda *_: {'failures': []})
    monkeypatch.setattr(workflow_native, 'verify_saved_references', lambda *_: {'outside_lineage': 0})
    monkeypatch.setattr(workflow_native, '_write_marker', lambda *_: calls.append('marker'))
    result = {'Save_calls': 0, 'filesystem_writes': 0}
    diagnosis = {'diagnosis_digest': 'a'*64, 'eligible_uuids': plan['batch']['stale_rows']}
    if mode == 'success':
        workflow_native._apply(session, Path('/copy'), marker, request, diagnosis, baseline,
                               plan['source_evidence'], result)
        assert result['phase'] == 'applied_saved_two_RO' and result['filesystem_writes'] == 1
        assert result['result_RO_cycles'] == 2 and result['changed_files'] == ['owner.a3d']
        assert calls.count('result_RO') == 2 and calls[-1] == 'marker'
    else:
        with pytest.raises((ValueError, RuntimeError)):
            workflow_native._apply(session, Path('/copy'), marker, request, diagnosis, baseline,
                                   plan['source_evidence'], result)
        assert 'marker' not in calls and result.get('phase') != 'applied_saved_two_RO'
    assert result['Save_calls'] == 1 and calls.count('Save') == 1
