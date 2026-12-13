---
name: orch-create-implementation-plan
description: 'Create executable WorkBundle plans, phases, and tasks from a verified specification when implementation needs dependency, scope, validation, methodology, or delegation structure.'
---

# orch-create-implementation-plan

Compile one active `verified` `specification-v4` into executable `root-plan` (`plan-v2`), `phase` (`phase-v4`), and `task` (`task-v6`) semantic YAML artifacts. Do not use for lightweight plans (`dev-create-task-plan`) or post-execution review/finalization.

Run `orch.py guide plans-and-tasks` (or `write-plan` / `write-phase` / `write-task` / `amend-task` / `validate-plan`) for exact CLI flags and schema ASTs (`--content-file -` reads stdin).

## Entry Gate & Canonical Ownership

- Plan only from one active `verified` specification with converged semantics, stable IDs, resolved conflicts, explicit `knowledge_disposition` and `semantic_model_disposition`, and coherent repository evidence; never allocate `EXC-*` or deferred/rejected proposals.
- For an outline-selected full stage, plan from its concrete qualified spec only (outline row is provenance, never `source_spec_id`; lightweight stages use `dev-create-task-plan` and may bind directly via `stage.task_plan_id`).
- Materialize via `write-plan`, `write-phase`, `write-task`, or bounded `amend-task` (`orch-artifact-authoring`). Draft `plan-v2`/`phase-v4` permit empty child indexes while authoring; use one default phase unless a dependency, contract-stabilization, convergence, or capability boundary justifies a split. `phase-v4` uses typed barrier objects (`id`, optional `participants`, `condition`, `release_when`, `convergence_owner`, `notes`).
- Slice tasks directly from `specification-v4` `implementation_flow`: scaffold via `orch.py scaffold --family task-v6 --plan-id <p> --phase-id <ph> --task-id <t> --source-node-id <node>` (beside `--source-id`). `write-task` derives omitted `source_ids`, `source_obligations`, `interfaces`, and `repository_ids` from `source_node_ids` while preserving explicit overrides and rejecting partial `source_obligations`; `task-v6` makes `depends_on` optional (default `[]`) and lets the writer materialize `handoff_contract`, `task_type`, and `acceptance_review` defaults. Never write task backlinks into specs; read reverse maps via `orch.py read-spec-flow --scope task-links` / `resolve-link`.

## Planning Workflow

1. **Flowchart-sliced packets & parallel waves**: slice tasks from `implementation_flow` nodes (`source_node_ids`) and their determinate cross-task `inputs[].from` contract edges, respecting source neighborhoods, validation/review loops, and repair frontiers (never task-count targets). Schedule disjoint-write tasks in parallel waves across stable or task-produced contracts with joint validation at convergence seams; keep inseparable work together and falsify key assumptions early.
2. **Complete task authority & portable path fences**: give every task five-field `truth_basis` (`decision_authority` using `AUTH-NNN` or `none-relevant`), exact portable `project.yaml`-prefixed `task-v6` paths (`source_files`, `target_files`, and optional write-only `forbidden_files`, which `build-task-brief` unions with concurrent non-ancestor sibling `target_files`, `spec.scope.forbidden`, and outline `MOD-*.excludes` into compiled `files.forbidden`), `target_symbols`, interfaces citing canonical contract tokens (`node_id:output_id`, `CTR-*`, `API-*`, `IFACE-*`, `CON-*`), optional `depends_on`, steps, methodology, allocated rules/skills, `executor_profile` (`mechanical` | `standard` | `judgment`, `context_mode: compiled-brief`, no provider names), and optional `acceptance_review` (omitted defaults to `required: true` in compiled briefs when materialized).
3. **Validation allocation & platform selection**: map every accepted validation-bearing obligation to an `evidence_capability` invariant (`source_ids`, `boundary`, `oracle`, `capability_reason`, `freshness`, `task_id`, `evidence_ids`, `closure_result: pending`) and the lightest capable oracle (use `no_validation_bearing_obligation + reason` only when none exist); require compact `executor-result-v2` under `verification-evidence-before-claim`. When a repository declares `remote_execution` (`mode: required | preferred`), deliberately choose local, single-remote, or multi-platform validation per task; encode selected targets in `interfaces.external_targets` as `remote.<repository_id>.<env>` with matching `kind: "process"` validations and allocate `ssh-remote-development`/`ssh-remote-dev`. Static admission validates portable `project.yaml` declarations without reading local `bindings.yaml` or CodeGraph; `build-task-brief` enforces local bindings at execution time for explicit `remote.<repository_id>.<env>` targets and `kind: "process"` tasks on `mode: required` repos (never blocking `kind: "inspection"`-only or local-only `mode: preferred` tasks).
4. **Execution-workspace context**: carry `orch-execute-plan`'s isolation/CodeGraph rules (permanent member vs execution checkout, spec policy, cleanup). Concurrent mutating siblings on the same path must isolate or serialize after accepted predecessor results; `source_files` (compiled `files.read`) overlap never blocks dispatch.
5. **Methodology mapping**:
   - semantic artifact → `dev-semantic-convergence`
   - unexpected behavior → `dev-systematic-debugging`
   - behavior with useful regression → `dev-test-driven-development`
   - behavior-preserving refactor → `loop-coding` with green characterization baseline
   - setup/config/docs → `direct` with deterministic checks
   - task review (`acceptance_review.required: true`) → `dev-code-review`
6. **Convergence & pre-review static admission**: converge via `dev-semantic-convergence` (coverage, boundaries, validation ownership, parallel safety, brief completeness). Run `orch.py validate-plan` before initial review (and on repaired + mechanically affected closure after bounded repair) to verify DAG/determinate `inputs[].from` edges, canonical contract tokens, write-scope separation, and portable prefixes. `validate-plan` reports zero-authority structural facts only—never semantic completeness.
7. **Independent semantic review & repair**: give a distinct reviewer the verified spec, complete plan tree, and bounded evidence for initial qualification (`accept`/`repair`/`blocked`). For bounded repairs, return root plan to `draft`, repair in place via `amend-task` preserving unaffected qualification, and review complete affected authority closure (never textual delta only). Controller owns qualification and repair routing; reslice only affected unaccepted regions if execution proves under-decomposition.

## Runtime Rules

- `pattern-first-composition`: `rules/pattern-first-composition.md`
- `bottom-up-composition-and-closure`: `rules/bottom-up-composition-and-closure.md`
- `orch-artifact-authoring`: `rules/orchestration/orch-artifact-authoring.md`
- `orch-handoff-required`: `rules/orchestration/orch-handoff-required.md`
- `orch-open-questions`: `rules/orchestration/orch-open-questions.md`
- `orch-orchestration-boundary`: `rules/orchestration/orch-orchestration-boundary.md`
- `orch-bounded-closure`: `rules/orchestration/orch-bounded-closure.md` (post-execution repair)

Central `AGENTS.md` owns indexed rule discovery; never read durable knowledge directly during execution.

## Self-check

- [ ] Tasks sliced from `implementation_flow` (`source_node_ids`, `inputs[].from`) via canonical writers (`phase-v4`, `task-v6`) with portable `project.yaml`-prefixed paths and write-only `forbidden_files`.
- [ ] Every accepted obligation has explicit ownership and lightest-capable `evidence_capability` oracle; non-authoritative proposals excluded.
- [ ] `orch.py validate-plan` passed; distinct reviewer assessed full tree or affected closure; controller owns qualification.
