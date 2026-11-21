# Retained Task Plan Contract

`task-plan` is one compact lightweight execution record independent of the full root-plan/phase/task workflow. Catalog 15 selects `task-plan-v3.schema.json` (serialized 2) at `.work-bundle/orchestration/plan/{active|archived}/{id}.task-plan.yaml`, keeping v1/v2 Markdown readable as explicit compatibility variants.

Run `orch.py guide write-task-plan` or `orch.py guide plans-and-tasks` for exact CLI flags, `task-plan-v3` schema AST, and required/script-owned fields.

## Authority, Status & Outcome Semantics

- Omitted `source_spec_id` means genuinely unbound work (never infer a spec ID from filename, title, or chronology); a non-null `source_spec_id` must resolve in the same workspace and remains scope authority. Linked plans inherit their parent spec's `project` label; unbound plans use `metadata.workspace.slug`.
- Status (`draft` | `active` | `completed` | `stopped` | `superseded`) is controller-supplied—neither full-plan qualification nor a script-issued product verdict. `draft`/`active` carry `outcome: null`; terminal states supply one closed `outcome` (`summary`, `validation_outcomes`, `controller_assessment`, `knowledge_disposition`, optional `advice` only when actually obtained). Failed/blocked/not-run observations are truthful evidence; neither a completion block nor passing tests proves acceptance.
- Under an exact non-null `source_spec_id`, embedded steps may carry `source_node_ids` and `source_ids` (standalone steps carry neither). Steps keep stable local IDs and are not task artifacts. Optional `repository_ids`, `related_artifacts`, and `products` follow [Artifact presentation metadata](artifact-presentation-v1.md).

## Lifecycle & Compatibility

- Active repairs use the same ID via `write-task-plan`; `archive-task-plan --id <id>` moves terminal standalone plans with valid outcomes (grouped plans stay with their spec until `finalize-outline`). Standalone `set-spec-status --status archived` preflights and archives terminal linked light plans first.
- Explicit supported Markdown compatibility (`.task-plan.md`) stays accepted through `write-task-plan` without a legacy flag or forced conversion; same family/ID collisions across formats refuse before mutation. See [Semantic flows](semantic-flow-v1.md) for conversion and flow boundaries.
