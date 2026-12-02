---
name: orch-create-implementation-plan
description: 'Create executable WorkBundle plans, phases, and tasks from a verified specification when implementation needs dependency, scope, validation, methodology, or delegation structure.'
---

# orch-create-implementation-plan

Compile one canonical active `verified` specification into executable WorkBundle `root-plan`, `phase`, and `task` semantic YAML artifacts. Do not use for lightweight coding plans (`dev-create-task-plan`) or post-execution review/finalization.

Run `orch.py guide plans-and-tasks` or `orch.py guide write-plan` / `write-phase` / `write-task` / `amend-task` for exact CLI flags and `plan-v2`/`phase-v3`/`task-v5` schema ASTs.

## Entry Gate & Canonical Ownership

- Plan only from one active `verified` specification with converged semantics, stable IDs, resolved conflicts, explicit `knowledge_disposition`, and coherent current repository evidence; repair missing spec authority first.
- Compile only verified authoritative scope—never allocate `EXC-*` or rejected/deferred/non-material proposals as `source_ids`, task scope, or executor briefs.
- For an outline-selected full stage, plan from its ordinary qualified spec only (outline row is provenance, never `source_spec_id`). A v2 lightweight stage uses `dev-create-task-plan`.
- Materialize via `orch.py write-plan`, `write-phase`, `write-task`, or bounded `amend-task` (never hand-edit canonical files or create Markdown copies). Store owns structural fields, paths, and parent bindings (`plan_id`, `phase_id`, `source_spec_id`). Use one explicit default phase when no dependency, contract-stabilization, convergence, or capability boundary justifies a split.
- For flow specs: use `orch.py scaffold --family task-v5`, allocate `source_node_ids` beside `source_ids`, never write task backlinks into the spec, and read reverse maps via `orch.py read-spec-flow --scope task-links` / `resolve-link`. Declare optional `repository_ids` per `references/assets/orchestration/contract/artifact-presentation-v1.md` when known.

## Planning Workflow

1. **Bounded packet decomposition**: derive boundaries from actual source neighborhoods, dependencies, validation/review loops, and repair frontiers—not task counts alone. Keep inseparable work together; use parallel packets only across a stable common contract or task-produced contract boundary, placing joint validation where participating components meet. Include full lifecycle cost (setup, build, diagnosis, cleanup, review); omit optional burdens that add no capable observation. When a consequential assumption exists, make the earliest task cheaply falsify it before broad edits.
2. **Complete task authority**: give every task exact `source_ids`, five-field `truth_basis` (`purpose`, `as_is_evidence`, `decision_authority` using `AUTH-NNN` or `none-relevant`, `expected_delta`, `conflict_status`), scope, interfaces, dependencies, steps, methodology, allocated rules/skills, `executor_profile` (`mechanical` | `standard` | `judgment`, `context_mode: compiled-brief`, no provider names), and `acceptance_review` (default `required: false`).
3. **Validation allocation & platform selection**: map every accepted validation-bearing obligation to a stable `evidence_capability` invariant (`source_ids`, `boundary`, `oracle`, `capability_reason`, `freshness`, `task_id`, `evidence_ids`, `closure_result: pending`) and the lightest capable task-local oracle. Use `no_validation_bearing_obligation + reason` only when none exist. Identify essential checks, optional diagnostics, and stopping conditions under `verification-evidence-before-claim`; require compact `executor-result-v2`. When a repository declares `source_repositories[].remote_execution` (`mode: required | preferred`, named environments), choose deliberately per task whether validation/TDD runs locally only, on one remote environment, or across multiple platforms rather than forcing every task onto every platform. Encode selected remote environments in `task-v5` `interfaces.external_targets` as `remote.<repository_id>.<env>` with matching `kind: "process"` validation descriptors (and allocate `ssh-remote-development`/`ssh-remote-dev` when executing remotely). Static admission checks portable declarations against `project.yaml` without reading local `bindings.yaml`; `build-task-brief` enforces local bindings at execution time for explicit `remote.<repository_id>.<env>` targets and for tasks with at least one `kind: "process"` validation targeting a `mode: required` repository (never blocking `kind: "inspection"`-only tasks or local-only tasks on `mode: preferred` repositories).
4. **Execution-workspace context**: carry the worktree/navigation procedure from `orch-execute-plan` (permanent member vs execution checkout, spec isolation policy, provenance, cleanup, baseline graph context). Concurrent mutating siblings on the same path must isolate or serialize; overlapping writes require strict dependency order and accepted predecessor results.
5. **Methodology mapping**:
   - semantic artifact → `dev-semantic-convergence`
   - unexpected behavior → `dev-systematic-debugging`
   - behavior with useful regression → `dev-test-driven-development`
   - behavior-preserving refactor → `loop-coding` with green characterization baseline
   - setup/config/docs → `direct` with focused deterministic checks
   - optional task review (`acceptance_review.required: true`) → `dev-code-review`
6. **Convergence & static admission**: converge via `dev-semantic-convergence` (source-ID coverage, non-authoritative exclusion, boundaries/write scopes, validation/oracle ownership, methodology/rule allocation, parallel safety, executor context completeness). Run canonical static task admission via the task compiler before initial review, or for the repaired task + mechanically affected closure after bounded repair. Static admission supplies structural facts only, never semantic completeness.
7. **Independent semantic review & repair**:
   - Initial/global plan qualification: give a distinct reviewer the verified spec, complete canonical plan tree, and bounded source evidence for advisory `accept`/`repair`/`blocked`.
   - Bounded repair: return root plan to `draft`, use `amend-task` (or family writer), preserve unaffected qualification, and give the reviewer the complete affected semantic authority closure (never textual delta only). Controller owns qualification, impact classification, repair routing, and continuation. Plan/spec revisions do not consume post-execution review rounds.
   - Keep planning qualification (`draft`, `verified`, `superseded`) separate from execution state, handoff receipts, and archival/finalization. If execution proves a task under-decomposed, reslice only the affected unaccepted region while preserving accepted regions.

## Runtime Rules

- `orch-artifact-authoring`: `rules/orchestration/orch-artifact-authoring.md`
- `orch-handoff-required`: `rules/orchestration/orch-handoff-required.md`
- `orch-open-questions`: `rules/orchestration/orch-open-questions.md`
- `orch-orchestration-boundary`: `rules/orchestration/orch-orchestration-boundary.md`
- `orch-bounded-closure`: `rules/orchestration/orch-bounded-closure.md` (repairing an existing post-execution flow)

Central `AGENTS.md` owns indexed rule discovery and loading. Never read durable knowledge directly during downstream execution.

## Self-check

- [ ] Created/repaired via `write-plan`/`write-phase`/`write-task`/`amend-task` with exact parent and `source_spec_id` bindings; no direct canonical edits or revision copies.
- [ ] Every accepted obligation has explicit phase/task ownership and lightest-capable `evidence_capability` oracle; non-authoritative proposals excluded.
- [ ] Each authoritative production path has one production owner; early probes precede costly work when falsifying key assumptions.
- [ ] Static admission passed; distinct reviewer assessed full tree or complete affected closure; controller owns qualification.
