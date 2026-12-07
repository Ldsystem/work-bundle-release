# WorkBundle Orchestration Workflow

WorkBundle separates semantic judgment from schema-owned mechanics. Agents interpret user purpose, accepted authority, product correctness, findings, qualification, and acceptance. Scripts validate schema, identity, bindings, canonical paths, scope safety, lifecycle transitions, stored bytes, and disposable index projections.

Run `orch.py guide` (categories: `specifications-and-outlines`, `plans-and-tasks`, `execution-and-review`, `semantic-flows`, `planning-and-sprints`, `diagnostics-and-state`) or `orch.py guide <command>` for live CLI flags and compiled JSON Schema ASTs.

## Shared Foundation

- Resolve metadata-v4 workspace/repository authority before source work and establish one five-field Truth Basis (`purpose`, `as_is_evidence`, `decision_authority`, `expected_delta`, `conflict_status`). Execution consumes carried authority and never retrieves durable knowledge.
- Canonical artifacts are authority; derived indexes are regenerable projections. Validate structural facts before mutation; afterward run only lightweight integrity checks and report partial effects truthfully.
- Follow `orch-artifact-authoring`: never hand-edit canonical YAML/Markdown under `.work-bundle/orchestration/` (including malformed-active bootstrap repair). Supply semantic payloads to canonical writers (`orch.py guide`). Target-affecting conflicts refuse before mutation; an applied target with invalid unrelated siblings reports `index_effect: stale` and exact `index_diagnostics` so each sibling can be repaired via its own writer before rebuilding indexes.

## Specification & Outlines

- Choose the lightest useful form: lightweight `task-plan-v3` for bounded settled work, ordinary `specification-v3` for settled coordinated work, or optional adaptive grouping (`outline-specification-v3` pure YAML with typed flows/modules/contracts, or legacy Markdown `outline-specification-v1`/`outline-specification-v2`) when later scope is uncertain. See [Outline v1](contract/outline-specification-v1.md), [Outline v2](contract/outline-specification-v2.md), and [Outline v3](contract/outline-specification-v3.md).
- For outlines: draft via `write-outline` (pure YAML defaults to `outline-specification-v3` `.outline.yaml`; Markdown front-matter stays `.outline.md` v1/v2 compatibility), reserve the initial ordinary spec ID in a proposed row, write that concrete spec via `write-spec`, then select and qualify both before planning. Plans bind only concrete `source_spec_id`; future roadmap rows authorize no tasks. In v2/v3, the controller selects each stage's `execution_path` (`full` vs `lightweight`); lightweight stages pass qualified context to `write-task-plan`, receive direct product advice, and settle inline via `settle-lightweight-stage`.
- Initial qualification requires distinct advisory review of the complete candidate; material repairs require complete affected-authority-closure review (not textual delta only). Editorial/mechanical updates with unchanged semantics may reuse still-applicable advice with brief rationale and explicit `set-spec-status` requalification. Controller owns qualification.

## Planning & Task-Plans

- Compile one active `verified` specification into `root-plan` (`plan-v1` / `plan-v2`), `phase` (`phase-v1` / `phase-v3`), and `task` (`task-v3` / `task-v5`) semantic YAML via `write-plan`, `write-phase`, `write-task`, and bounded `amend-task`. Every artifact cites exact `source_ids` and parent bindings (`source_spec_id`, `plan_id`, `phase_id`).
- Repair plans at existing canonical identities after returning the root plan to `draft` (never keep revision copies). Static admission checks structural/graph facts only—never semantic completeness. Distinct reviewers advise on the full tree (initial/global) or complete affected authority closure (bounded repair); controller owns qualification.
- Apply `orch-artifact-authoring` and `verification-evidence-before-claim` for bounded packets, phase boundaries, stable parallel seams, and smallest sufficient runtime.
- Lightweight work uses retained canonical `task-plan-v3` (and explicit compatibility `task-plan-v1`) via `write-task-plan` / `archive-task-plan` without full result/review machinery. Legacy fleet cutover uses `migrate-task-plans` per [Task-plan migration](contract/task-plan-migration-v1.md).

## Execution & Executor Results

- Match admission to actual writes/effects: workspace-artifact tasks omit source-binding flags on `build-task-brief`; source/mixed tasks retain repository, Git, and isolation safeguards (`orch-execute-plan`).
- Controller declares actual execution checkout before dispatch (`required` = distinct checkout/branch; `preferred` = justified reuse; `existing` = deliberate reuse). Stop predecessor executors before serial dispatch into a shared checkout; concurrent source writers isolate or serialize. Active same-owner task amendments reuse the existing binding/baseline via refreshed brief (runtime binding scopes are initial capture snapshots, not competing authority); released-task resumption requires fresh binding renewal.
- Executors consume accepted authority, fix in-scope fixtures in place, escalate product/oracle/scope defects to the controller, and persist one factual `executor-result-v2` via `write-executor-result` (no verdicts, repair advice, or knowledge-write authorization).

## Direct Implementation Review & Acceptance

- Freeze exact commit (`--candidate-commit`) or worktree (`--base-commit`) candidates via `build-implementation-review-candidate` (persisted `target.base_commit` stores candidate commit in commit mode and baseline in worktree mode).
- Distinct reviewers issue advisory `accept` | `repair` | `blocked` findings in `implementation-review-v3` against complete task authority closure (task scope) or complete plan tree (integrated scope). Supporting-state defects are not product findings unless they make the product ambiguous, unsafe, inaccessible, or unreviewable.
- Controller assesses advice and records acceptance in one `accepted-task-result-v3` (repaired in place; optional writer-owned `started_at`/`accepted_at` never gate acceptance). Stale active reviews or obsolete active accepted results are superseded via `transition-implementation-review` or `transition-accepted-task-result` (`active -> superseded`; direct archival is refused).

## Final Workflow Review, Archive & Local Finalization

- One distinct final auditor advises on coverage, accepted decisions, current tests, material defects, knowledge follow-up, repository facts, and archive readiness; controller records closure in `final-workflow-review-v2` ([Final workflow review v2](contract/final-workflow-review-v2.md)).
- User-authorized finalization follows one dependency order across all paths: scoped local commits → native working integration into declared nonprotected `default_branch` → canonical archive/settlement and binding release → eligible owned worktree/branch cleanup and owned temporary resource settlement (`rule-work-bundle-lifecycle-authority`). Local finalization authorizes no remote push/PR or release merge.
- `finalize-reviewed-plan` archives the source spec (unless another active plan consumes it), full plan tree, and all plan-bound results/reviews (including unaccepted/superseded). Superseded standalone plans archive via `set-plan-status --status archived`. Direct standalone spec archival (`set-spec-status --status archived`) requires `verified` or `superseded` and archives terminal light plans first; archived specs may be marked `superseded` in place for terminal metadata only. Never delete canonical orchestration records as cleanup.
- Grouped full stages settle via `finalize-reviewed-plan` (`settled-retained`, keeping grouped records active); active milestones remain amendable in place. At overall outline closure, `finalize-outline` archives exact grouped descendants without replaying old HEAD/tests.

## Knowledge Disposition & Optional Planning

- Meaningful validated moves record `none`, `update`, `supersede`, or `reclassify`; approved persistence delegates to `ks-*` owners (orchestration never writes durable knowledge directly).
- Optional agendas (`agenda-v1`) and sprints (`sprint-v1`) capture explicitly requested tracking without blocking ready work (`orch-manage-planning`). Shared sprint availability (`sprint-policy`, `wb.py set-sprint-enabled`) and disposable authored history (`append-sprint-entry`, `list-sprint-entries`, `clear-sprint-history`) never replace canonical progress or acceptance. Legacy watchpoint transfer uses `migrate-watchpoints`.

## Supported Families, Presentation & Semantic Flows

- `orch.py scaffold --family <family>` emits editable semantic input for `agenda-v1`, `sprint-v1`, `outline-specification-v1`, `outline-specification-v2`, `outline-specification-v3`, `specification-v1`, `specification-v3`, `plan-v1`, `plan-v2`, `task-plan-v1`, `task-plan-v3`, `phase-v1`, `phase-v3`, `task-v3`, `task-v5`, `executor-result-v2`, `implementation-review-v3`, `accepted-task-result-v3`, and `final-workflow-review-v2`. Result/review ID shapes are `result-[a-z0-9][a-z0-9-]*`, `review-[a-z0-9][a-z0-9-]*`, `accepted-[a-z0-9][a-z0-9-]*`, and `final-[a-z0-9][a-z0-9-]*`; run `orch.py guide <command>` for exact writer flags and schema ASTs.
- `related` and `state` derive graphs from canonical relationships (never JSONL indexes). Optional presentation metadata (`repository_ids`, `related_artifacts`, `products`) follows [Artifact presentation metadata](contract/artifact-presentation-v1.md).
- Catalog 16 supports semantic YAML (`outline-specification-v3`, `specification-v3`, `task-plan-v3`, `task-v5`, `semantic-model-v2` / historical `v1`) alongside explicit supported Markdown variants via `read_variants`. See [Semantic flows](contract/semantic-flow-v1.md) for business vs implementation flow modeling, `AUTH-NNN` authority, partitioned model storage, and bounded CLI projections (`orch.py guide semantic-flows`). Explicit conversion (`convert-flow-artifacts`) requires agent-authored mappings and never rewrites pinned/archived history.
