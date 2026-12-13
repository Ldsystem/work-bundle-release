# Outline Specification v2 (Read-Only Historical Variant)

Extended [Outline specification v1](outline-specification-v1.md) with per-stage `execution_path` (`null` | `lightweight` | `full`). Under Catalog v17 (`artifact-family-catalog-v17.yaml`), Markdown outline writes and `--schema-version` selection are retired; new outlines emit pure YAML `outline-specification-v4` (see [Outline specification v3/v4](outline-specification-v3.md)), while existing `.outline.md` records stay readable under `read_variants`.

Run `orch.py guide write-outline`, `orch.py guide settle-lightweight-stage`, or `orch.py guide specifications-and-outlines` for exact CLI flags and the current `outline-specification-v4` schema AST.

## Path Selection & Mixed Stage Settlement

- **Per-stage execution path**: Controllers select each stage's `execution_path` (`full` | `lightweight`) from settled scope and coordination needs; roadmaps carry no future execution authority or cross-stage DAG. Proposed rows may leave `execution_path: null` and reserve absent child spec or task-plan IDs; selected/accepted rows require an explicit path and resolving stage target.
- **Full stages**: keep ordinary full planning, review, settlement (`{plan_id, final_review: {id, sha256}}`), and finalization unchanged.
- **Lightweight stages**: execute via one retained canonical `task-plan-v4` (linked directly via `outline-specification-v4` `stage.task_plan_id` or through an optional ordinary specification), without full result/review records or a Git-clean gate. Settle via `orch.py settle-lightweight-stage` supplying `{outcome: accepted|stopped, reason, closure}` (accepted requires safe `delivery`; stopped requires `reason` and may use `delivery: null`). Writes only the target row and lifecycle date, preserving unrelated rows and outline qualification; exact unchanged retries report unchanged without product replay.
- **Amendments & escalation**: reopen materially changed completion claims as `selected`/closure `null` and repair in place while preserving unaffected acceptance. Lightweight stages may escalate to `full` after scope settles (retaining observations without fabricating task acceptance); an active full execution owner blocks switching to `lightweight`.
- **`finalize-outline`**: archives ordinary specs, full descendants, canonical task-plans bound via `stage.task_plan_id` or `source_spec_id`, and inline light facts without replaying old evidence or adding a group review, then prunes released execution staging.
