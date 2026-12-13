# Retained Task Plan Contract

`task-plan` is one compact lightweight execution record independent of the full root-plan/phase/task workflow. Catalog v17 (`active-catalog.json` / `artifact-family-catalog-v17.yaml`) selects `task-plan-v4.schema.json` (`schema_version: 3`) at `.work-bundle/orchestration/plan/{active|archived}/{id}.task-plan.yaml`, keeping `task-plan-v3` YAML and `task-plan-v2` Markdown readable under `read_variants`.

Run `orch.py guide write-task-plan` or `orch.py guide plans-and-tasks` for exact CLI flags, `task-plan-v4` schema AST, and required/script-owned fields (`--content-file -` reads stdin).

## Authority, Status & Outcome Semantics

- Omitted `source_spec_id` means genuinely unbound work or a lightweight outline stage bound directly via `outline-specification-v4` `stage.task_plan_id` (never infer a spec ID from filename, title, or chronology); a non-null `source_spec_id` must resolve in the same workspace and remains scope authority. Linked plans inherit their parent spec's `project` label; unbound plans use `metadata.workspace.slug`.
- Status (`draft` | `active` | `completed` | `stopped` | `superseded`) is controller-supplied—neither full-plan qualification nor a script-issued product verdict. `draft`/`active` carry `outcome: null`; terminal states supply one closed `outcome` (`summary`, `validation_outcomes`, `controller_assessment`, `knowledge_disposition`, optional `advice` only when actually obtained). Failed/blocked/not-run observations are truthful evidence; neither a completion block nor passing tests proves acceptance.
- Under an exact non-null `source_spec_id`, embedded steps may carry `source_node_ids` and `source_ids` (standalone steps carry neither). Steps keep stable local IDs and are not task artifacts. Optional `repository_ids`, `related_artifacts`, and `products` follow [Artifact presentation metadata](artifact-presentation-v1.md).

## Lifecycle & Compatibility

- Active repairs use the same ID via `write-task-plan` (promoting active pre-v17 `.task-plan.yaml` records cleanly to `task-plan-v4`); `archive-task-plan --id <id>` moves terminal standalone plans with valid outcomes (grouped plans stay retained until `finalize-outline`). Standalone `set-spec-status --status archived` preflights and archives terminal linked light plans first.
- Markdown write inputs (`.task-plan.md`) are retired (`artifact.markdown-retired`). Existing `.task-plan.md` records remain readable via `read_variants`; explicit conversion of active Markdown uses `orch.py convert-flow-artifacts` and same family/ID collisions across formats refuse before mutation. See [Semantic flows](semantic-flow-v1.md) for conversion and flow boundaries.
