"""STA workflow: fresh read-only diagnostics, explicit guarded apply, owned recovery."""

import copy
from uuid import uuid4

from . import workflow_census as census
from .drawings import _messages_no
from .specification_cached_text import author_cached_text_owned, plan_cached_text_refresh
from .specification_refresh import verify_property_refresh
from .workflow_archive import (
    _write_marker,
    data_inventory,
    digest,
    file_sha,
    load_stage,
    verify_saved_references,
)
from .workflow_session import WorkflowSession, need


def _stable(state):
    result = copy.deepcopy(state)
    result["context"].pop("reference")
    return result


def _counts(request, state):
    if request.expected_rows is not None:
        need(
            len(state["rows"]) == request.expected_rows,
            f"Expected full row count {request.expected_rows}; observed {len(state['rows'])}",
        )
    if request.expected_nodes is not None:
        need(
            len(state["top_tree"]) == request.expected_nodes,
            f"Expected full occurrence count {request.expected_nodes}; "
            f"observed {len(state['top_tree'])}",
        )


def _observe(session, marker, request):
    owned = session.open(session.root / marker["entrypoint"], read_only=True)
    captured = census.capture(session, owned, request.limits, marker)
    session.last_capture = captured
    _counts(request, captured["state"])
    groups = census.group_summary(session, owned, captured)
    external = census.external_audit(session, owned, captured)
    measurement = session.call(session.k.measure, owned["document_id"])
    session.close(owned)
    return {
        "capture": captured,
        "summary": groups,
        "external": external,
        "measurement": measurement,
    }


def _candidates(state, request):
    rows = state["rows"]
    selected = list(rows)
    need(set(selected) <= set(rows), "Selected UUID is not present in the fresh census")
    candidates, blocked, current = [], [], []
    for u in selected:
        row, props = rows[u], state["properties"].get(u)
        if props is None or any(
            props[c]["return"] is not True or type(props[c]["value"]) is not str for c in ["4", "5"]
        ):
            blocked.append({"row_uuid": u, "reason": "no_singleton_plain_property_source"})
            continue
        changes = [
            c for c in request.property_ids if row["columns"][str(c)] != props[str(c)]["value"]
        ]
        if not changes:
            current.append(u)
            continue
        if (
            row["state"] != 0
            or row["sync"] is not True
            or row["edit_source"] is not False
            or any(props[c]["from_source"] is not True for c in ["4", "5"])
        ):
            blocked.append({"row_uuid": u, "reason": "local_override_or_unproven_row_policy"})
            continue
        if state["context"]["style"] != 1 or row["geometry"][0].get("kind") == "non-occurrence":
            blocked.append({"row_uuid": u, "reason": "unsupported_style_or_geometry_kind"})
            continue
        if any(
            len(row["formats"][str(c)]["lines"]) != 1
            or len(row["formats"][str(c)]["lines"][0]["items"]) != 1
            or row["formats"][str(c)]["lines"][0]["items"][0]["item_type"] != 0
            for c in changes
        ):
            blocked.append(
                {"row_uuid": u, "reason": "rich_or_empty_text_needs_separate_typed_route"}
            )
            continue
        candidates.append(u)
    return candidates, blocked, current


def _diagnose(session, marker, request):
    before = _observe(session, marker, request)
    state = before["capture"]["state"]
    if before["external"]["failures"]:
        return (
            {
                "phase": "diagnosed_blocked_references",
                "filesystem_writes": 0,
                "Save_calls": 0,
                "rows": len(state["rows"]),
                "occurrences": len(state["top_tree"]),
                "isolation_verified": False,
                "owner_RO_cycles": 1,
                "eligible_uuids": [],
                "changes": [],
                "blocked_references": before["external"]["failures"],
                "diagnosis_digest": None,
                "evidence": {"baseline": before, "source_proofs": {}},
            },
            before,
            {},
        )
    candidates, blocked, current = _candidates(state, request)
    proofs = {}
    for source in sorted({state["rows"][u]["geometry"][0]["source"] for u in candidates}):
        owned = session.open(source, read_only=True)
        values = census.source_values(session, owned)
        session.close(owned)
        proofs[source] = {"sha256": file_sha(source), "values": values}
    after = _observe(session, marker, request)
    verify_property_refresh(state, after["capture"]["state"])
    need(
        before["capture"]["bindings"] == after["capture"]["bindings"]
        and before["summary"] == after["summary"]
        and before["external"] == after["external"]
        and before["measurement"] == after["measurement"],
        "Independent read-only evidence drifted",
    )
    eligible, changes = [], []
    for u in candidates:
        source = state["rows"][u]["geometry"][0]["source"]
        proof = {source: proofs[source]}
        try:
            plan_cached_text_refresh(state, [u], proof, request.property_ids, before["summary"])
        except ValueError as error:
            blocked.append({"row_uuid": u, "reason": str(error)})
            continue
        eligible.append(u)
        changes.extend(
            {
                "row_uuid": u,
                "column": c,
                "before": state["rows"][u]["columns"][str(c)],
                "after": proofs[source]["values"][str(c)],
            }
            for c in request.property_ids
            if state["rows"][u]["columns"][str(c)] != proofs[source]["values"][str(c)]
        )
    facts = {
        "stage_owner": marker["owner_id"],
        "files": marker["current_files"],
        "state": _stable(state),
        "summary": before["summary"],
        "proofs": proofs,
        "property_ids": request.property_ids,
        "changes": changes,
        "blocked": blocked,
    }
    summary = {
        "phase": "diagnosed_read_only",
        "filesystem_writes": 0,
        "Save_calls": 0,
        "rows": len(state["rows"]),
        "occurrences": len(state["top_tree"]),
        "groups": sum(r["draw"] for r in state["rows"].values()),
        "isolation_verified": True,
        "owner_RO_cycles": 2,
        "eligible_uuids": eligible,
        "already_current": len(current),
        "blocked_rows": blocked,
        "changes": changes,
        "diagnosis_digest": digest(facts),
        "native_write_acceptance": "not_attempted",
        "evidence": {"baseline": before, "second_RO": after, "source_proofs": proofs},
    }
    return summary, before, proofs


class WorkflowTextAdapter(census.NativeSpecificationAdapter):
    def __init__(self, session, owner, request, marker, proofs):
        super().__init__(session, owner)
        self.request, self.marker, self.proofs, self.last = request, marker, proofs, None

    def capture_state(self):
        self.last = census.capture(self.session, self.owner, self.request.limits, self.marker)
        need(not self.last["closure_failures"], "Source escaped the SDK stage")
        return self.last["state"]

    def source_evidence(self):
        self.session.guard()
        return {
            p: {"sha256": file_sha(p), "values": dict(v["values"])} for p, v in self.proofs.items()
        }

    def group_summary(self):
        need(self.last is not None, "No full current census")
        return census.group_summary(self.session, self.owner, self.last)


def _apply(session, root, marker, request, diagnosis, baseline, proofs, result):
    need(
        diagnosis["diagnosis_digest"] == request.diagnosis_digest,
        "Diagnosis changed; review fresh diagnostics before applying",
    )
    need(
        set(request.target_uuids) <= set(diagnosis["eligible_uuids"]),
        "Selected rows are blocked/current",
    )
    owned = session.open(root / marker["entrypoint"])
    session.doc(owned).Active = True
    selected_sources = {
        baseline["capture"]["state"]["rows"][u]["geometry"][0]["source"]
        for u in request.target_uuids
    }
    adapter = WorkflowTextAdapter(
        session, owned, request, marker, {p: proofs[p] for p in selected_sources}
    )
    current = adapter.capture_state()
    verify_property_refresh(baseline["capture"]["state"], current)
    plan = plan_cached_text_refresh(
        current,
        request.target_uuids,
        adapter.source_evidence(),
        request.property_ids,
        baseline["summary"],
    )
    result["text_execution"] = author_cached_text_owned(plan, adapter, dry_run=False)
    need(
        result["text_execution"]["status"] == "verified_unsaved",
        "Guarded text authoring rejected RAM",
    )
    verify_property_refresh(plan["batch"]["expected_after"], adapter.capture_state())
    need(adapter.group_summary() == baseline["summary"], "Native groups changed before Save")
    need(
        not census.external_audit(session, owned, adapter.last)["failures"],
        "Pre-save closure failed",
    )
    need(
        data_inventory(root) == marker["current_files"],
        "Native write occurred before explicit Save",
    )
    result["Save_calls"] = 1
    result["filesystem_writes"] = "attempted_model_save"
    result["saved"] = session.save(owned, root / marker["entrypoint"])
    files = data_inventory(root)
    changed = [p for p, h in marker["current_files"].items() if files.get(p) != h]
    need(
        files.keys() == marker["current_files"].keys() and changed == [marker["entrypoint"]],
        "Save changed unexpected dependencies/inventory",
    )
    session.close(owned)
    result["saved_reference_audit"] = verify_saved_references(root, marker, request.limits)
    result["expected_after"] = plan["batch"]["expected_after"]
    result["result_openings"] = []
    for cycle in range(2):
        actual = _observe(session, marker, request)
        result["result_openings"].append(actual)
        verify_property_refresh(plan["batch"]["expected_after"], actual["capture"]["state"])
        need(
            actual["capture"]["bindings"] == baseline["capture"]["bindings"]
            and actual["summary"] == baseline["summary"]
            and actual["measurement"] == baseline["measurement"]
            and not actual["external"]["failures"],
            "Saved geometry/grouping/reference drift",
        )
        need(data_inventory(root) == files, "Result read-only opening changed disk")
        result["result_RO_cycles"] = cycle + 1
    marker.update(phase="applied_saved_two_RO", current_files=files)
    _write_marker(root, marker)
    result.update(
        phase="applied_saved_two_RO",
        filesystem_writes=len(changed),
        metadata_updated=True,
        native_write_acceptance="model_SP_text_saved_two_RO",
        changed_files=changed,
        changed_cells=len([c for p in plan["batch"]["plans"] for c in p["cells"]]),
        engineering_release=False,
        source_print_SPW_updated=False,
    )


def _recover(k, request):
    pending = getattr(k, "_project_specification_pending", {})
    need(request.recovery_token in pending, "Unknown/nontransferable retained-run token")
    session, result = pending[request.recovery_token]
    session.acquire()
    try:
        session.guard()
        if request.action == "discard_pending":
            need(
                not result.get("text_execution", {}).get("edit_may_be_open"),
                "Native edit may be open; manual reconciliation is required",
            )
            for entry in list(session.owned.values()):
                session.close(entry["result"])
            protection = session.finish()
            del pending[request.recovery_token]
            return {
                "phase": "owned_RAM_discarded",
                "prior_result_stays_failed": True,
                "protection": protection,
                "saved_copy_rollback_performed": False,
            }
        return {
            "phase": "reconciliation_required",
            "owned": [
                {"reference": ref, "path": entry["path"], "read_only": entry["read_only"]}
                for ref, entry in session.owned.items()
            ],
            "Save_calls": result["Save_calls"],
            "edit_may_be_open": result.get("text_execution", {}).get("edit_may_be_open", False),
        }
    finally:
        session.release()


def execute_native(k, request):
    if request.action in {"inspect_pending", "discard_pending"}:
        return _recover(k, request)
    need(
        not getattr(k, "_project_specification_pending", {}),
        "Reconcile the retained workflow first",
    )
    root, marker = load_stage(request.stage_root)
    result, session = {"phase": "starting", "Save_calls": 0, "result_RO_cycles": 0}, None
    try:
        session = WorkflowSession(
            k,
            root,
            exclusive_access_confirmed=request.exclusive_access_confirmed,
            protected_roots=request.protected_roots,
        )
        result["application"] = session.identity
        with _messages_no(k):
            diagnosis, baseline, proofs = _diagnose(session, marker, request)
            need(
                data_inventory(root) == marker["current_files"], "Diagnostics changed staged files"
            )
            result.update(diagnosis)
            if request.action == "apply":
                need(
                    diagnosis["isolation_verified"],
                    "Cannot apply with unresolved external references",
                )
                _apply(session, root, marker, request, diagnosis, baseline, proofs, result)
        result["protection"] = session.finish()
    except Exception as error:  # noqa: BLE001 - preserve owned RAM, never retry/auto-End/save
        result.update(phase="failed", error=f"{type(error).__name__}: {error}", retry_allowed=False)
        if session is not None:
            if hasattr(session, "last_capture"):
                result["failed_capture"] = session.last_capture
            try:
                result["protection"] = session.verify_files()
            except Exception as guard_error:  # noqa: BLE001 - cannot safely recover unknown state
                result["protection_error"] = f"{type(guard_error).__name__}: {guard_error}"
            if session.owned or result.get("protection_error"):
                token = uuid4().hex
                pending = getattr(k, "_project_specification_pending", {})
                pending[token] = session, result
                k._project_specification_pending = pending
                result["recovery_token"] = token
    finally:
        if session is not None:
            result["owned_remaining"] = [
                {"reference": ref, "path": entry["path"]} for ref, entry in session.owned.items()
            ]
            session.release()
    return result
