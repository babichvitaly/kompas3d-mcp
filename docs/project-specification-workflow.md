# Project copy and existing model-SP text workflow

`project_specification_workflow` is a registered MCP tool with an offline,
write-free default. It combines the exact-byte copy planner, a bounded native
census and the guarded API5 cached-text helper. It does not install itself into
an existing server process: restart the server with the reviewed code separately.

## Explicit stages

| Action/input | Effect |
| --- | --- |
| `diagnose` + pinned archive | Verify manifest and declared roots' serialized dependency closure; no COM, directory creation or CAD writes |
| `stage` + archive + new destination | Create exact-byte copies and a private lineage marker; no CAD calls |
| `diagnose` + stage root + coordinated access | Attach to an existing v25 session; inspect the model and references read-only; eligible results require two owner reopenings |
| `apply` + stage + diagnosis digest + UUID list | Fresh diagnostics, explicit existing-row text edits, one model Save, two result reopenings |
| `inspect_pending` / `discard_pending` + live recovery token | Inspect or explicitly discard only this backend's retained owned RAM; never adopt documents by filename |

Native operations require a persistent MCP/SDK STA backend. The CLI supports only
archive diagnostics/staging because a one-shot process cannot preserve live
recovery ownership. Archive operations never initialize the COM worker.

A minimal archive request is:

```json
{
  "archive": "C:\\Input\\assembly.zip",
  "archive_sha256": "<64 lowercase hexadecimal characters>",
  "entrypoint": "models/owner.a3d",
  "additional_roots": ["specifications/source.spw"]
}
```

The archive contains `MANIFEST_SHA256.json`, either a plain path-to-SHA256 map
or `{ "files": { ... }, "file_count": 123 }`. Duplicate keys, Windows name
collisions, unsafe paths, symlinks, mismatched pins and exceeded bounds reject
preflight. Additional roots must be declared explicitly: a model's serialized
`Sources` table need not contain every specification-document binding.

For copying, add `"action": "stage"` and an absolute, nonexistent `destination`
whose parent already exists. Neither original CAD bytes nor serialized paths are
patched. An unresolved historical relative reference requires an explicit
`reference_overrides` entry containing exact `parent`, literal `stored`, canonical
`target`, and both endpoint SHA256 values. There is no basename search or
same-hash identity substitution. Required aliases remain part of the copy.

For native diagnostics, submit `stage_root`, `exclusive_access_confirmed: true`,
and the immutable `protected_roots`. Optional `expected_rows` and `expected_nodes`
are strict acceptance checks, not traversal limits. `limits` separately bounds
archive sizes, files, expanded edges, all rows and occurrence depth/count.

A successful native diagnosis returns actual counts, complete private evidence,
blocked rows, exact eligible UUIDs, proposed cell changes and `diagnosis_digest`.
`already_current` counts text that matches the captured owner properties; it
is not an independent freshness certificate for every source file. Independent
source-value proofs are collected for stale candidates only. Rows whose owner
properties are themselves stale can therefore match those properties; this tool
does not perform a general source-cache refresh. A blocked reference result has
no applicable digest. Review that result, then
explicitly request `action: "apply"` with its digest and the chosen `target_uuids`.
A fresh changed diagnosis prevents opening the writable copy. Property IDs are
limited to distinct members of `[4, 5]` (designation/name).

## Write and preservation contract

This route authors cached plain text on existing independent model-SP rows.
It requires exact singleton occurrence membership, current inherited owner
properties **and** display Name/Marking caches, independently read saved source
values, and `FromSource=True`. A stale owner property/cache, local override,
unsupported style or rich/empty text blocks that row. Supported text has one
line and one documented `ksTItString` item; captured fonts/structure stay exact.

UUID → UniqueNumber → API5 pointer → numeric roundtrip identifies each existing
row. Column getter addresses are checked before `Edit → SetColumnText → End`.
False/BOOL/long/void contracts are distinguished; SaveAs returning `None` is
verified through file identity, Changed state and result reopenings.

Every acceptance compares all captured rows/columns, UUIDs, fresh Geometry
membership and persistent object IDs, occurrence/source identities, local/world
matrices, flags, properties/FromSource, raw positions, Draw/IsFirst representatives,
quantities, native per-UUID aggregation and model measurements. Only declared
text cells may differ. Native recursive file lists and descriptor SOURCE binding
must stay inside the stage, apart from the exact SHA-pinned installed layout
resource under the installation's `Sys` directory. All saved serialized reference
edges are checked again. Save may change only the entrypoint model; SOURCE,
printed SPW and source dependencies stay byte-identical. Marker updates are
reported separately from CAD data-file writes.

The tool never sets Geometry, recreates rows, replaces components, resets source
properties, renumbers positions, rebuilds all documents, or synchronizes SOURCE /
printed SPW. Those are different operations. A green text result is not an
engineering release or general properties resynchronization.

## Failures and retained state

Native failure reports retain owned RAM when present. Do not repeat an apply,
terminate the backend, or infer rollback from a failed result. Use the returned
live `recovery_token` on the same backend to inspect it. Discard is refused if an
API5 edit may still be open; manual reconciliation is then necessary. Explicit
owned-RAM discard does not roll back a file already saved before a later failure.
Changed disk seals block another normal run until independently reconciled.

Every operation freshly observes the application process and all pre-existing
documents, takes the shared native mutex, and refuses reuse/adoption. Foreign
Changed/ReadOnly/Visible/path/type state and disk bytes are protected. Original
active document is restored. No CAD autolaunch, process termination or foreign
Save/Close/Rebuild is part of the workflow. Exclusive resource coordination is
still the caller's responsibility.

Returned evidence contains private paths, UUIDs and snapshots. Keep it outside
public source control. The stage marker is a local provenance record, not a
cryptographic trust boundary against an editor who can modify both data and marker.

## Native acceptance on 2026-11-30

The reviewed source was frozen outside the installed package. Calls went through
this registered FastMCP tool and its single STA worker, rather than an independent
replacement implementation. The worktree Python files matched that frozen source.

A new synthetic assembly had two nested products, two different identical-row
pairs and three control rows: **7 raw rows, 5 print groups, 17 occurrences**.
Changing designation4 of one pair's source and name5 of the other, then refreshing
only their immediate owners, naturally left four upper-owner text cells stale.
Two saved baseline openings proved current source values, owner properties and
display caches with inherited flags before any upper-owner writing.

| Check | Observed result |
| --- | --- |
| Default archive diagnosis | 13 files / 17 serialized edges, no writes, COM worker uninitialized |
| Native diagnosis | Two RO openings; exactly four eligible UUIDs/four expected cells, no blocked rows |
| Wrong diagnosis digest | Failed before writable opening, Save0; no retained documents |
| Explicit apply | Four API5 Edit/Set/End operations, one owned model SaveAs returning void |
| Two result reopenings | All captured non-target state exact, including fonts, hidden peers, singleton links, positions, inherited flags and native grouping |
| Model measurement | 3129 mm³, unchanged on both result reopenings |
| Data-file writes | Only copied entrypoint A3D changed; the other 12 native files remained byte-identical |
| Result diagnosis | Two further RO openings; all seven texts match captured owner properties, no proposed changes |
| Independent audit | Expected four-cell delta rebuilt without importing the SDK oracle; all result ZIP CRC / 13 file SHA256 values checked |

Native Save normalized the copied model's serialized reference table: the whole
copy went from **17 to 15 stored edges**, all remaining edges inside the lineage.
This serialization change is retained as an observed side effect, not hidden as
byte-identical model internals or implemented by patching CAD bytes.

The second, independent private assembly had **1151 manifest files**, with
**746 reachable files / 892 literal serialized edges** from three declared roots.
The offline plan matched a separately supplied full-path/SHA crosswalk exactly.
Native RO diagnosis nevertheless found an external specification-document link.
It observed **104 model-SP rows / 1067 occurrences**, differing from the historical
150/1111 controls. The strict historical-count attempt failed and its own RO RAM
was explicitly discarded; a separate bounded RO diagnostic then reported the
reference blocker. A subsequent offline check confirmed the corresponding
specification candidate exists in the full archive, outside the 746-file lexical
closure. This does not establish its live owner resolution in the relocated session.
**This real transfer was not accepted.** No model was saved,
all 746 staged data hashes and the original archive hash stayed unchanged, and no
claim was made about the reason for the count difference or natural stale text
on that assembly. Serialized lexical closure alone is insufficient.

Fresh independent initial/final inventories both contained zero documents in the
same observed application process. Original protected trees stayed unchanged,
only owned documents were closed and exclusive CAD access was returned. Private
raw receipts, native files, UUIDs and paths remain outside this public repository.
Cold application restart, another Windows machine, arbitrary rich text and
SOURCE/printed-SPW synchronization remain outside this acceptance.
