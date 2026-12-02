# Development toolkit 0.2.0.dev5 / runtime 15

This release candidate builds on runtime 14 by adding typed ESKD/GOST 2D drawing authoring,
native GOST 2.106 specification (`.spw`) construction/inspection, and automated layout + PDF
page-size auditing. Keep MIT LICENSE and original project authorship; no production models
or SDK binaries belong in the repository.

## Command line

In addition to all runtime-14 commands, `kompas-cad` adds an offline PDF page-size auditor:

```text
kompas-cad audit-pdf /absolute/drawing.pdf
kompas-cad audit-pdf /absolute/package.pdf --expected-format A4 --expected-format A3 --report /absolute/new-report.json
```

`audit-pdf` checks every page against standard GOST 2.301 dimensions (`A4`..`A1`, portrait or
landscape, default tolerance `3.0 mm`). It returns exit code `0` when all pages match and `1`
when any page is inflated (for example, by unclipped `CentreMarkers` or floating KOMPAS
auto-labels) or deviates from `--expected-format`.

## New MCP tools (9 tools, runtime revision 15)

### 1. Sheet, title block & multi-sheet numbering persistence
- `configure_drawing_sheet` — configures GOST format (`A4`..`A1`, portrait/landscape), layout
  library (`GRAPHIC_2023.LYT`), stamp style (`Form 1`, `Form 2a`, blank), explicit stamp cells,
  and locks manual numbering via `IDrawingDocumentSettings` (`SheetAutoNumber=False`,
  `SheetFirstNumber`, `SheetAutoCount=False`, `SheetsCount`) so `Save`/`SaveAs` does not
  wipe `Лист` (cell 7) or reset `Листов` (cell 8) to `1`. Never implicitly saves.

### 2. Arbitrary views & native cropped sections
- `create_associative_view` — creates an arbitrary associative view (`vt_Arbitrary`) with
  exact projection (`UseOcclusion=False`), optional `projection_matrix` or named projection,
  optional centering inside `paper_box`, suppression of auto axes/center-markers via
  `IAssociationViewElements` (`CreateAxis`, `CreateCentresMarkers`, `CreateCircularCentres`,
  `CreateLinearCentres`), and post-`Rebuild()` suppression of floating KOMPAS auto-labels via
  `IViewDesignation`.
- `create_section_view` — creates a native `ICutLine` (`AutoSorted=False`, explicit `Text.Str`)
  and `vt_Section` view, supports exact 3D circular cropping via `crop_target_world` projected
  through the section view's own `ProjectionMatrix`, and strips unclipped `CentreMarkers` /
  `AxisLines` left outside `LocalView` circles so exported PDFs stay strictly standard A4/A3.

### 3. GOST annotations & `GOST type A` glyph hygiene
- `draw_position_leader` — native `ksDrPosLeader` with border-clearance guard for left shelves
  near `X=20 mm`.
- `draw_table` — GOST-styled framed table with automatic `GOST type A` text sanitization.
- `draw_technical_requirements` — wrapped numbered GOST 2.316 technical requirements placed
  cleanly above Form 1 (`y >= 64 mm`) or Form 2a (`y >= 24 mm`) title blocks.
- `draw_text(..., sanitize_gost_font=True)` — optional flag replacing `—`/`–` → `-`, `×` → `х`,
  and `Ø` → `диам. ` (avoiding `□`, `4`, and `Ш` corruption under KOMPAS `GOST type A`).

### 4. Native GOST 2.106 specifications (`.spw`)
- `build_specification` — populates a writable `.spw` document with declarative rows across
  GOST 2.106 sections (`documentation`=5, `complexes`=10, `assemblies`=15, `parts`=20,
  `standard_parts`=25, `other_parts`=30, `materials`=35, `kits`=40), explicitly clears
  column 6 (`Кол.`) for Documentation and Materials so KOMPAS does not default them to `"1"`,
  enables `CalculatePosition`, updates stamp cells, and reads back actual auto-assigned
  positions (`position_by_name`) for synchronized assembly callouts.
- `inspect_specification` — read-only inventory of `.spw` sheets, rows, auto-assigned position
  map, and stamp cells.

### 5. Automated GOST layout & PDF audit
- `audit_drawing_layout` — inspects an open drawing (and optional exported PDF) and reports
  GOST border crossings (`20/5/5/5 mm`), Form 1 / Form 2a title-block and top-left inverted-box
  overlaps, linear dimensions crowding bottom (`< 8.5 mm`; use `>= 11 mm`) or right
  (`< 9.5 mm`; use `>= 12 mm`) view contours, raw Unicode chars that corrupt in `GOST type A`,
  and non-standard PDF page dimensions.

## Acceptance boundaries

- Offline unit tests verify parameter validation, math helpers, COM call contracts, layout
  collision detection, PDF page auditing, and stdio MCP tool schema registration.
- Synthetic live acceptance in KOMPAS-3D v25 (`scripts/validate_eskd_live.py`) verifies an
  end-to-end synthetic plate `.m3d` → A3 `.cdw` (stamp persistence across save + read-only
  reopen, associative view, cropped section `А-А`, leader, table, ТТ, linear dimensions,
  PDF export + `audit_drawing_layout` PASS) and `.spw` BOM round-trip while leaving any
  pre-existing user documents untouched.
- Automated layout auditing catches geometric/frame/stamp/PDF defects early; human visual
  inspection of rendered sheets remains required before releasing certified engineering sets.
