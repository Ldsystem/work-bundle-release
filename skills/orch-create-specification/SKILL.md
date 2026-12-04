---
name: orch-create-specification
description: 'Create or repair WorkBundle implementation specifications, including optional adaptive outlines and concrete stage specifications, when scope or durable decisions must be settled before planning.'
---

# orch-create-specification

Create or repair an authoritative specification under `.work-bundle/orchestration/spec/active/` (and optional outline under `outline/active/`). Preserve every load-bearing obligation and decision needed downstream; reject non-additive duplicate prose. Never implement source changes or provision execution workspaces here.

Run `orch.py guide specifications-and-outlines` (or `write-spec` / `write-outline`) for exact CLI flags and `specification-v3` schema AST. Semantic contracts: `references/assets/orchestration/contract/` (`specification-v1.md`, `semantic-flow-v1.md`, `outline-specification-v1.md`, `outline-specification-v2.md`, `artifact-presentation-v1.md`).

## Form & Adaptive Outlines

Choose form by settledness and coordination need: lightweight planning (`dev-create-task-plan`) for bounded settled work, `specification-v3` YAML for coordinated work, or an optional outline (`outline-specification-v1` full-only, `outline-specification-v2` mixed stages) for uncertain later scope.
- **Outlines**: draft via `write-outline`, reserve the initial spec ID in a proposed row, write that spec via `write-spec`, then select and qualify both before planning. Future rows stay coarse and authorize no tasks; plans never use an outline as `source_spec_id`.
- **v2 stages**: choose the current stage's `execution_path` (`full` vs `lightweight`) from settled scope/coordination needs; keep future choices provisional. Lightweight stages pass their qualified spec into `dev-create-task-plan`.
- **Active amendments**: repair existing spec/plan identities in place (or via current integration tasks). If an earlier completion claim materially changes, reopen only its row (`selected`/closure null), requalify the complete affected closure, and refresh its final reference.

## Workflow

1. **Bootstrap shell**: scaffold via `orch.py scaffold --family specification-v3` preserving `initial_user_purpose` and provisional `requirement_breakdown`; persist via `orch.py write-spec` once draft semantics are meaningful without inventing nodes or decisions, leaving unresolved choices as classified questions.
2. **Preflight**: record target repositories, expected/actual branch and commit, cleanliness trust, and CodeGraph index/`no-index` state. Repository blockers limit source inspection without blocking accessible knowledge-gateway queries.
3. **Knowledge gateway**: query `ks-what-is-helpful` with polarity- and lifecycle-neutral anchors (`implementation_spec` classifies intent, not discovery). Classify results as authority, candidate, background, or blocked. Only accepted authority enters `source_knowledge` (`id: AUTH-NNN`, `path`, reconciled `constraint`); keep material non-authority/opposing/watchpoint evidence in `context`.
4. **Bounded impact & defects**: assess the requested surface, producers/dependencies, consumers, validation, and dirty work; resolve material relations as included, excluded with evidence, or blocking Open Questions. Record searched boundary and stop reason; escalate to Git history or prior artifacts only when evidence conflicts or legacy causality matters. Include related active defects by ID, severity, deviation, scope, resolution, and review closure.
5. **Surfaced options & interrogation**: surface only evidence-backed options that materially change authority surfaces (evidence, value, cost/risk, disposition in `context`); only accepted options become obligations while unanswered ones stay deferred. Classify each surfaced option's tendency per `orch-open-questions` and `orch.py guide write-spec`. Ask Design Interrogation questions only for unresolved intent changing requirements, architecture, workflow, API, persistence, validation, safety, or user purpose; retain resolved questions in `context.questions` with `status: resolved`, `resolution`, and optional `decision_id`.
6. **Author flows & obligations**: normalize stable obligations once at the relevant root/node. Author `business_flow` (expected behavior, observations, agent-classified gaps) and `implementation_flow` (solution approach linked to business targets/gaps, not a task schedule). Set `execution_workspace` policy (`existing` small/manual, `preferred` autonomous multi-task, `required` risky/large features or migrations) without provisioning it. Declare `repository_ids` when known (`[]` = explicitly none; absent = undeclared).
7. **Optional workspace semantic model**: not a prerequisite. Use `orch.py guide semantic-flows` for `write-semantic-model`, `list-semantic-models`, `read-semantic-model`, and paged `read-spec-flow` (`--scope task-links` / `node-view`). Captured CodeGraph evidence can source a spec directly.
8. **Canonical write & repair**: write via `orch.py write-spec` (never hand-edit `.work-bundle/orchestration/`). Repair active specs in place (returning to `draft`) without creating revision copies or consuming post-execution review rounds. On `index_effect: stale`, report unrelated sibling diagnostics and repair siblings through their own writers before rebuilding indexes. Residual specs for forced closure preserve unresolved claims and clean baselines.

## Independent Review, Convergence & Gate

- **Convergence**: run `dev-semantic-convergence` across user-purpose coverage, authority/evidence support, obligation/open-question consistency, material impact traceability, surfaced-option dispositions, `knowledge_disposition`, `semantic_model_disposition`, `execution_workspace` policy, and outline stage coherence when grouped. Keep concise reasoning in authoring context, outside the closed YAML payload.
- **Independent semantic review**: for initial qualification, give a distinct reviewer the candidate, user purpose, accepted authority, and workspace evidence for advisory assessment; the controller owns qualification (`set-spec-status`), repair routing, and continuation. Material repairs need distinct advice on the complete affected authority closure (not textual delta only); editorial updates with unchanged semantics may reuse still-applicable advice with brief rationale without rewriting old reviews or rebinding stale freshness identities.
- **Completion gate**: planning starts only after controller qualification to `verified`, converged semantics, resolved blocking questions, stable IDs, and explicit `knowledge_disposition` + `semantic_model_disposition` (`required` when establishing durable decisions or changing a modeled capability/component in `.work-bundle/semantic/`, `not-needed` otherwise; spec authors never write durable knowledge or `amend-semantic-model` proposed intent directly).

## Runtime Rules

- `orch-artifact-authoring`: `rules/orchestration/orch-artifact-authoring.md`
- `orch-knowledge-gateway`: `rules/orchestration/orch-knowledge-gateway.md`
- `orch-open-questions`: `rules/orchestration/orch-open-questions.md`
- `orch-orchestration-boundary`: `rules/orchestration/orch-orchestration-boundary.md`
- `orch-bounded-closure`: `rules/orchestration/orch-bounded-closure.md` (residual specs for forced closure)

Central `AGENTS.md` owns indexed rule discovery and loading.

## Self-check

- [ ] Persisted/repaired via `orch.py write-spec` at one canonical identity (no direct file edits or revision copies); stale sibling projections reported separately.
- [ ] Only accepted authority enters `source_knowledge` (`AUTH-NNN`); material relations and surfaced options are traceable to obligations.
- [ ] Distinct reviewer assessed complete initial scope or complete affected authority closure; controller owns `verified` qualification.
- [ ] `execution_workspace` policy, `knowledge_disposition`, and optional outline stage bindings agree.
