---
name: orch-create-specification
description: 'Create or repair WorkBundle implementation specifications, including optional adaptive outlines and concrete stage specifications, when scope or durable decisions must be settled before planning.'
---

# orch-create-specification

Create or repair an authoritative `specification-v3` under `.work-bundle/orchestration/spec/active/` (and optional outline under `outline/active/`). Preserve every load-bearing obligation and decision needed downstream; reject duplicate prose. Never implement source changes or provision execution workspaces here.

Run `orch.py guide specifications-and-outlines` (or `orch.py guide write-spec` / `write-outline`) for exact CLI flags and schema ASTs. Contracts: `references/assets/orchestration/contract/` (`specification-v1.md`, `semantic-flow-v1.md`, `outline-specification-v1.md`, `outline-specification-v2.md`, `outline-specification-v3.md`, `artifact-presentation-v1.md`).

## Form & Adaptive Outlines

Choose form by settledness (`execution-path-selection`): `dev-create-task-plan` for bounded settled work, `specification-v3` YAML for coordinated work, or an optional outline (`outline-specification-v3` YAML default; `v1`/`v2` Markdown compatibility) when later stages remain uncertain. For multi-module or multi-stage contract seams, recommend or invoke `orch-design-architecture` before writing stage specs.
- **Outlines**: draft via `write-outline` keeping `outline-specification-v3` single-source for cross-stage `FLOW-*`/`MOD-*`/`CTR-*` and allocations (never duplicating outline fields onto `specification-v3`), reserve the initial spec ID in a proposed row, hydrate and write that spec, then select and qualify both before planning. Future rows stay coarse and authorize no tasks; plans never use an outline as `source_spec_id`.
- **Stage path choice**: pick each stage's `execution_path` (`full` vs `lightweight`) from settled coordination needs; lightweight stages feed `dev-create-task-plan`.
- **Active amendments**: repair active spec/plan identities in place. If an earlier completion claim materially changes, reopen only its row (`selected`/closure null), requalify the affected closure, and refresh its final reference.

## Workflow

1. **Bootstrap shell**: scaffold via `orch.py scaffold --family specification-v3 [--outline-id <id> --stage-id <id>]`. For outline-grouped stages, read-only hydration maps `resolved_context.outline_stage` into `business_flow_seeds`, `implementation_flow_seeds`, `inherited_allocations`, and `open_questions` without adding outline fields to `specification-v3`. Preserve `initial_user_purpose` and provisional `requirement_breakdown`; persist via `orch.py write-spec` once draft semantics are meaningful, leaving unresolved choices as classified questions.
2. **Preflight**: record target repositories, expected/actual branch and commit, cleanliness trust, and CodeGraph index/`no-index` state. Repository blockers limit source inspection without blocking knowledge-gateway queries.
3. **Knowledge gateway**: query `ks-what-is-helpful` with polarity- and lifecycle-neutral anchors (`implementation_spec` classifies intent, not discovery). Classify results as authority, candidate, background, or blocked; only accepted authority enters `source_knowledge` (`id: AUTH-NNN`, `path`, `constraint`), while material non-authority/opposing/watchpoint evidence stays in `context`.
4. **Bounded impact & defects**: assess target surfaces, producers, consumers, validation, and dirty work; resolve material relations as included, excluded with evidence, or blocking Open Questions. Record searched boundary and stop reason; escalate to Git history/prior artifacts only for conflicts or legacy causality. Record related active defects (ID, severity, deviation, scope, resolution, review closure).
5. **Surfaced options & interrogation**: surface only evidence-backed options changing authority surfaces (evidence, value, cost/risk, disposition in `context`); only accepted options become obligations while unanswered ones stay deferred. Classify each surfaced option's tendency per `orch-open-questions` and `orch.py guide write-spec`. Ask Design Interrogation questions only for unresolved intent changing requirements, architecture, API, persistence, validation, safety, or purpose; retain resolved questions with `status: resolved`, `resolution`, and optional `decision_id`.
6. **Author two flowcharts first & anchor node-centered semantics**: author `business_flow` first as the top-down general pattern breakdown carrier (intended behavior, observations, classified `gaps`) and `implementation_flow` second as the bottom-up composition carrier (solution actions linked to `business_target_ids`/`gap_ids`, `outputs[]`, and `inputs[].from` seams—not a task schedule). Anchor local obligations, settled decisions, and open questions on the relevant flowchart nodes once; reserve specification root strictly for global cross-cutting items. Set `execution_workspace` policy (`existing`, `preferred`, `required`) without provisioning; declare `repository_ids` when known (`[]` = none).
7. **Optional workspace semantic model**: not a prerequisite. Use `orch.py guide semantic-flows` for `write-semantic-model`, `list-semantic-models`, `read-semantic-model`, and paged `read-spec-flow` (`--scope task-links` / `node-view` / `detail`). Captured CodeGraph evidence can source a spec directly.
8. **Canonical write & repair**: persist/repair active specs in place via `orch.py write-spec` (`orch-artifact-authoring`). Report `index_effect: stale` and unrelated sibling diagnostics separately. Residual specs for forced closure preserve unresolved claims and clean baselines.

## Independent Review, Convergence & Gate

- **Convergence**: run `dev-semantic-convergence` across purpose coverage, authority support, two-flowchart node-centered vs global consistency, open-question dispositions, impact traceability, `knowledge_disposition`, `semantic_model_disposition`, `execution_workspace`, and outline stage coherence. Keep reasoning outside the YAML payload.
- **Independent semantic review**: give a distinct reviewer the candidate, purpose, authority, and workspace evidence for initial qualification; material repairs need distinct advice on complete affected authority closure (never textual delta only). Controller owns `set-spec-status` qualification and repair routing; editorial updates with unchanged semantics may reuse applicable advice with rationale.
- **Completion gate**: planning starts only after controller `verified` qualification, converged semantics, resolved blocking questions, stable IDs, and explicit `knowledge_disposition` + `semantic_model_disposition` (`required` when establishing durable decisions or altering modeled `.work-bundle/semantic/` capabilities/components, `not-needed` otherwise; never write durable knowledge or `amend-semantic-model` proposed intent here).

## Runtime Rules

- `pattern-first-composition`: `rules/pattern-first-composition.md`
- `orch-artifact-authoring`: `rules/orchestration/orch-artifact-authoring.md`
- `orch-knowledge-gateway`: `rules/orchestration/orch-knowledge-gateway.md`
- `orch-open-questions`: `rules/orchestration/orch-open-questions.md`
- `orch-orchestration-boundary`: `rules/orchestration/orch-orchestration-boundary.md`
- `orch-bounded-closure`: `rules/orchestration/orch-bounded-closure.md` (forced-closure residuals)

Central `AGENTS.md` owns indexed rule discovery and loading.

## Self-check

- [ ] Persisted/repaired via `orch.py write-spec` at one canonical identity (outline stages hydrated via `--outline-id`/`--stage-id` without duplicating outline fields).
- [ ] `business_flow` and `implementation_flow` carry node-centered obligations, decisions, and questions while root holds global items; only accepted authority enters `source_knowledge` (`AUTH-NNN`).
- [ ] Distinct reviewer assessed complete initial scope or affected closure; controller owns `verified` qualification.
- [ ] `execution_workspace`, `knowledge_disposition`, `semantic_model_disposition`, and outline stage bindings agree.
