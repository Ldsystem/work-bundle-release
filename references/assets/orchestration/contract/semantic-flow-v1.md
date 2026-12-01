# Semantic Flows v1

Defines agent-authored semantic modeling and native structural mechanics under `artifact-family-catalog-v15.yaml` (`semantic-model-v2` / historical `v1`, `specification-v3`, `task-plan-v3`, `task-v5`). Released schemas and historical records remain byte-preserved.

Run `orch.py guide semantic-flows` (or `orch.py guide <command>` for `write-semantic-model`, `amend-semantic-model`, `migrate-semantic-model`, `index-semantic-model`, `list-semantic-models`, `read-semantic-model`, `read-spec-flow`, `convert-flow-artifacts`) for exact CLI flags, defaults, numeric bounds, diagnostic codes, and compiled schema ASTs.

## Families & Variant Rules

- `semantic-flow-v1.schema.json` owns reusable node, relation, context, I/O, observation, and gap definitions; `semantic-projection-v2.schema.json` owns bounded read responses.
- Catalog 15 declares historical Markdown readers in `read_variants`. Readers scan all supported variants before selecting a record; the same family/identity/namespace at two format or lifecycle locations is ambiguous and refuses (never silently prefers YAML or active). No implicit conversion occurs on read.

## Identities & Graph Semantics

- **Workspace semantic models** (`.work-bundle/semantic/models/{id}.semantic.yaml`) are optional, workspace-anchored slices of current authored architecture with ordinary Git history (no status/review/acceptance state machine). Model and entity IDs remain stable across renames/moves; never recycle an ID. Default zoom is `repository` → `capability` (business branch) → `component`; shared components keep one entity ID with typed relations. Repository involvement describes scope, never source write permission. `basis.repository_revisions` optionally records `{<repository_id>: <commit_sha>}` beside legacy `basis.revision`. At accepted closure or lightweight settlement, reconcile affected modeled nodes/relations via `orch.py amend-semantic-model` rather than applying proposed spec flows before acceptance; new `specification-v3` and `final-workflow-review-v2` writes require `semantic_model_disposition` (`not-needed` | `required` | `amended` | `blocked`, preserving historical readability of older records).
- **Flow occurrences**: flow node IDs identify occurrences independently of optional `entity_ref: {model_id, node_id}` (e.g., first and retry validation nodes share one entity with distinct occurrence IDs) and are unique across both spec views. Directed relations (`source_id` → `target_id`) preserve branches/loops (flow cycles are valid); optional `parent_id` containment must be acyclic.
- **Native validators** enforce cross-object ID uniqueness, reference/output resolution, and containment acyclicity before persistence and after reads (diagnostics are mechanics, never semantic verdicts).

## Business Flow, Implementation Flow & Authority

- **`business_flow`**: expected behavior over a bounded `source_basis` (authored `model_id` or captured CodeGraph query + evidence). CodeGraph structure is evidence interpreted into business meaning—no workspace model or live provider is required. Preserve exact historical baselines (report partial/unavailable rather than substituting latest source). `semantic_state: proposed` overlays new meaning on the selected target; business contracts state expected behavior, not proof of implementation. `observations` carry statement, targets, and basis; `gaps` are optional agent assessments (`behavior-correction` | `redundancy-reduction` | `node-or-branch-addition`). Unknown behavior is not proof of a defect; omit artificial gaps.
- **`implementation_flow`**: proposed solution approach linking many-to-many to `business_target_ids` and/or `gap_ids`. Shapes need not match `business_flow`; relations describe design dependencies/behavior, not task schedules.
- **Single-source obligations**: define normative constraints once in `obligations` (root or node); accepted knowledge authority lives in `source_knowledge` (`{id: AUTH-NNN, path, constraint}`) without duplicating into `obligations`. Reordering never renumbers `AUTH-NNN`. Node descriptions, relations, and I/O reference `obligation_ids` rather than inventing unallocated constraints. Applicable global obligations accompany bounded node/subtree reads; live models cannot expand an accepted specification.
- **Context & I/O**: optional `context` carries evidence, classified knowledge (attachments never grant authority), decisions/alternatives, and material open questions (retain resolved questions in `context.questions` with `status: resolved`, `resolution`, and optional `decision_id`; resolved questions are non-blocking even when historical `blocking: true` is kept). Inputs' optional `from: {node_id, output_id}` resolves to one output in the same spec and describes expected contracts—not availability or acceptance. Actual products stay in task results or lightweight plan outcomes.

## Task & Lightweight Links

- `task-v5` adds required `source_node_ids` alongside `source_ids` without broadening obligation allocation. Presentation/layout, repository labels, and trace links never change semantic authority identity; normative changes keep existing freshness rules.
- `task-plan-v3` keeps ordered embedded steps with stable local IDs; under an exact non-null `source_spec_id`, steps may cite `source_node_ids` and `source_ids` (standalone work carries neither).
- Task backlinks remain task/step-owned; spec roots leave tasks unloaded. Selected-node `task-links` pages distinguish direct vs descendant and loaded-zero vs unloaded; `resolve-link` rechecks canonical admission. Counts never prove fulfillment.

## Partitioned Model Storage & Bounded Projections

- New workspace model writes store a schema-2 manifest at the model path plus immutable content-addressed partitions at `.work-bundle/semantic/parts/{model-id}/{sha256}.yaml` (max 128 records / 262,144 UTF-8 bytes per partition; oversized indivisible records refuse before mutation). Writers validate full closure, stage parts, atomically replace the manifest under the shared file lock, and clean only unreachable previous-generation parts.
- `amend-semantic-model` mutates selected nodes/relations against `--expected-digest`, preserving unaffected partition bytes. `migrate-semantic-model` explicitly upgrades one v1 model (`--dry-run` then `--apply --expected-digest`).
- Ignored runtime cache `.work-bundle/runtime/semantic/graph.sqlite3` accelerates warm reads via file metadata checks and is rebuildable on demand; index failures never undo canonical publication.
- Bounded CLI projections (`read-semantic-model`, `read-spec-flow`) enforce generation-bound cursors (no silent rebases), same-level edge roll-up on workspace semantic-model `roots` and `children` scopes (preserving exact fine-grained edges on `neighbors`, `detail`, and `subtree`), cross-boundary `boundary: true` summaries, explicit coverage states (`complete` | `partial` | `unloaded` | `unavailable`), and typed operational refusals (exit 0 with `diagnostic` object on stdout; consumers must inspect `diagnostic` rather than exit status alone; malformed CLI args still exit nonzero on stderr).
- `convert-flow-artifacts` applies only explicit agent-authored mappings and exact source bases (`--dry-run` | `--apply`), preserving pinned/archived legacy records.
