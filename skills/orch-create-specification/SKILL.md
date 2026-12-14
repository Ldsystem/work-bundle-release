---
name: orch-create-specification
description: 'Create or repair WorkBundle implementation specifications, including optional adaptive outlines and concrete stage specifications, when scope or durable decisions must be settled before planning.'
---

# orch-create-specification

Create or repair an authoritative `specification-v4` under `.work-bundle/orchestration/spec/active/` (and optional `outline-specification-v4` under `outline/active/`). Preserve every load-bearing obligation and decision needed downstream; reject duplicate prose. Never implement source changes or provision execution workspaces here.

Run `orch.py guide specifications-and-outlines` (or `orch.py guide write-spec` / `write-outline` / `write-semantic-model`) for exact CLI flags and schema ASTs (`--content-file -` reads stdin). Contracts: `references/assets/orchestration/contract/` (`specification-v1.md`, `semantic-flow-v1.md`, `outline-specification-v1.md`, `outline-specification-v2.md`, `outline-specification-v3.md`, `artifact-presentation-v1.md`).

## Form & Adaptive Outlines

Choose form by settledness (`execution-path-selection`): `dev-create-task-plan` (`task-plan-v4`) for bounded settled work, `specification-v4` YAML for coordinated work, or pure-YAML `outline-specification-v4` when later stages stay uncertain (legacy Markdown stays read-only via `read_variants`). For multi-module or multi-stage contract seams, invoke `orch-design-architecture` before writing stage specs.
- **Outlines**: draft via `write-outline` keeping `outline-specification-v4` single-source for cross-stage `FLOW-*`/`MOD-*`/`CTR-*` and allocations (never duplicate outline fields onto `specification-v4`), reserve the initial stage target (`specification_id` or lightweight `task_plan_id`), hydrate and write it, then select and qualify before execution. Future rows stay coarse and nonexecutable; full plans never use an outline as `source_spec_id`.
- **Stage path choice**: pick each stage's `execution_path` (`full` vs `lightweight`) from coordination needs; lightweight stages bind directly via `stage.task_plan_id` (`dev-create-task-plan`) without a separate full spec, or link an optional spec.
- **Active amendments**: repair active spec/plan identities in place. If an earlier completion claim materially changes, reopen only its row (`selected`/closure null), requalify affected closure, and refresh its final reference.

## Workflow

1. **Bootstrap shell**: scaffold via `orch.py scaffold --family specification-v4 [--outline-id <id> --stage-id <id>]`. Outline hydration maps `resolved_context.outline_stage` into `business_flow_seeds`, `implementation_flow_seeds`, `inherited_allocations`, and `open_questions` without adding outline fields to `specification-v4`. Preserve `initial_user_purpose` and provisional `requirement_breakdown`; persist via `orch.py write-spec` once meaningful, keeping unresolved choices as classified questions.
2. **Preflight**: record target repos, expected/actual branch and commit, cleanliness trust, CodeGraph freshness (`fresh` | `stale` | `unknown` | `not-indexed`), and non-blocking `repository-preflight` `semantic_models` (`missing` | `current` | `drifted`) and `knowledge_indexes`. Repo blockers limit source inspection without blocking knowledge queries.
3. **Knowledge gateway**: query `ks-what-is-helpful` with polarity- and lifecycle-neutral anchors (`implementation_spec` classifies intent, not discovery). Classify results as authority, candidate, background, or blocked; only accepted authority enters `source_knowledge` (`id: AUTH-NNN`, `path`, `constraint`), while material non-authority/opposing/watchpoint evidence stays in `context`.
4. **Bounded impact & defects**: assess target surfaces, producers, consumers, validation, and dirty work; resolve material relations as included, excluded with evidence, or blocking Open Questions. Record searched boundary and stop reason; escalate to Git/artifact history only for conflicts or legacy causality. Record related active defects (ID, severity, deviation, scope, resolution, review closure).
5. **Surfaced options & interrogation**: surface only evidence-backed options changing authority surfaces (evidence, value, cost/risk, disposition in `context`); accepted options become obligations while unanswered ones stay deferred. Classify each option's tendency per `orch-open-questions` and `orch.py guide write-spec`. Ask Design Interrogation questions only for unresolved intent changing requirements, architecture, API, persistence, validation, safety, or purpose; retain resolved questions (`status: resolved`, `resolution`, optional `decision_id`).
6. **Author two flowcharts first & anchor node-centered semantics**: author `business_flow` first (top-down breakdown: intended behavior, observations, classified `gaps`) and `implementation_flow` second (bottom-up composition: actions linked to `business_target_ids`/`gap_ids`, `outputs[]`, `inputs[].from` seams—not a task schedule). Anchor local obligations, settled decisions, and questions on flowchart nodes once; reserve root strictly for global items. Set `execution_workspace` (`existing`, `preferred`, `required`) without provisioning; declare `repository_ids` (`[]` = none).
7. **Workspace semantic model bootstrap & inspection**: inspect `semantic_models` via `orch.py list-semantic-models` / `read-semantic-model`. When `.work-bundle/semantic/` is `missing`, bootstrap a baseline current-architecture model via `orch.py scaffold --family semantic-model-v2` and `orch.py write-semantic-model` (recording `basis.repository_revisions` for observed HEADs; never persist `semantic_state: proposed` into workspace models). Use `orch.py guide specifications-and-outlines` for semantic-model and `read-spec-flow` (`--scope task-links`/`node-view`/`detail`) commands.
8. **Canonical write & repair**: persist/repair active specs in place via `orch.py write-spec` (`orch-artifact-authoring`). Report `index_effect: stale` and unrelated sibling diagnostics separately. Residual specs preserve unresolved claims and clean baselines.

## Independent Review, Convergence & Gate

- **Convergence**: run `dev-semantic-convergence` across purpose coverage, authority support, two-flowchart node-centered vs global consistency, open-question dispositions, impact traceability, `knowledge_disposition`, `semantic_model_disposition`, `execution_workspace`, and outline coherence. Keep reasoning outside YAML.
- **Independent semantic review**: give a distinct reviewer candidate, purpose, authority, and workspace evidence for initial qualification; material repairs need distinct advice on complete affected closure (not delta only). Controller owns `set-spec-status` qualification and repair routing; editorial updates with unchanged semantics may reuse applicable advice with rationale.
- **Completion gate**: planning starts only after controller `verified` qualification, converged semantics, resolved blocking questions, stable IDs, `knowledge_disposition`, and required `semantic_model_disposition` (`required` when altering durable decisions or modeled capabilities/components, `not-needed` otherwise; never write durable knowledge or `amend-semantic-model` proposed intent here).

## Runtime Rules

- `pattern-first-composition`: `rules/pattern-first-composition.md`
- `orch-artifact-authoring`: `rules/orchestration/orch-artifact-authoring.md`
- `orch-knowledge-gateway`: `rules/orchestration/orch-knowledge-gateway.md`
- `orch-open-questions`: `rules/orchestration/orch-open-questions.md`
- `orch-orchestration-boundary`: `rules/orchestration/orch-orchestration-boundary.md`
- `orch-bounded-closure`: `rules/orchestration/orch-bounded-closure.md` (forced-closure residuals)

Central `AGENTS.md` owns indexed rule discovery and loading.

## Self-check

- [ ] Persisted/repaired via `orch.py write-spec` (`specification-v4`) at one canonical identity (outline stages hydrated via `--outline-id`/`--stage-id` without duplicating outline fields).
- [ ] `business_flow` and `implementation_flow` carry node-centered obligations, decisions, and questions while root holds global items; only accepted authority enters `source_knowledge` (`AUTH-NNN`).
- [ ] Missing `.work-bundle/semantic/` baseline bootstrapped via `write-semantic-model` and `semantic_model_disposition` recorded; distinct reviewer assessed complete scope or affected closure; controller owns `verified` qualification.
- [ ] `execution_workspace`, `knowledge_disposition`, `semantic_model_disposition`, and outline stage bindings agree.
