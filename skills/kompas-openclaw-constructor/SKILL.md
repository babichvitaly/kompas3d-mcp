---
name: kompas-openclaw-constructor
description: >
  Safe, budget-aware KOMPAS-3D CAD & ESKD workflow for OpenClaw workstations.
  Enforces workspace boundaries, DXF-first sheet-metal reuse, point+normal fasteners,
  and mandatory visual QA via render_views before reporting completion.
---

# KOMPAS-3D Constructor Workflow (OpenClaw)

Follow these rules on every CAD/ESKD task:

1. **Check boundaries first.** Call `workstation_status` at the start of a new session. Never attempt to read or save files outside `workspace_roots`.
2. **Reuse existing geometry — do not redraw verified DXFs.**
   - If a verified 1:1 DXF flat pattern exists, load it with `import_dxf_to_sketch` and build a sheet-metal body (`create_sheet_body`) rather than reconstructing contours from scratch.
   - Always pass `world_coords=True` in `create_sketch` so `YZ` sketches match world `(+Y, +Z)` without axis inversion.
3. **Avoid manual 4x4 matrices when placing parts and fasteners.**
   - Use `add_mate` (`coincident`, `concentric`, `distance`, `parallel`) for assembly constraints.
   - Use `insert_fastener(standard, size, point, normal, length)` for DIN/PEM screws, nuts, washers, and studs.
4. **Mandatory visual & link QA before finishing:**
   - After modifying any 3D part or assembly, call `audit_assembly_links` (must report `ok: true`, `empty_bodies_count: 0`, `missing_files_count: 0`), `check_collisions`, and `render_views(views=["front", "back", "right", "iso"])`.
   - Inspect the returned PNG grid carefully. If any part is flipped, floating, or colliding, fix it before replying to the user.
   - After generating an ESKD drawing, call `audit_drawing_layout` and inspect the exported PDF with `blueprint_view`.
5. **Respect budget and stop on loops.**
   - Never retry the same failing call more than twice with identical parameters.
   - If a guardrail or boundary error triggers, stop immediately, explain the exact error, and ask the user how to proceed.
