---
name: orch-design-architecture
description: Opt-in flow-first architecture and contract design across WorkBundle outline-specification-v4, specification-v4, plans, phases, and tasks. Use when explicitly requested or recommended for multi-stage or multi-module architecture seams.
---

# Flow-First Architecture Design

Extend WorkBundle's universal top-down/bottom-up philosophy (`specification-v4` `business_flow` + `implementation_flow`) upward to multi-stage or multi-module architecture using `outline-specification-v4`, `specification-v4`, plans, phases, and tasks in four steps: evidence first, logical flows second, single-responsibility module boundaries and contracts third, and pre-code walkthrough plus single-source downward projection fourth.

This skill is opt-in/recommended for multi-stage or multi-module seams; once selected, carry it in outline root/stage `allocated_skills` for downstream contract continuity. Run `orch.py guide specifications-and-outlines` or `orch.py guide <command>` for exact CLI flags and schema ASTs; see `references/assets/orchestration/contract/outline-specification-v3.md`, `references/assets/orchestration/contract/semantic-flow-v1.md`, and `references/outline-and-contract-guide.md`.

## Core Rules

Enforce these indexed rules without duplicating their policy:
- `pattern-first-composition` (`rules/pattern-first-composition.md`)
- `bottom-up-composition-and-closure` (`rules/bottom-up-composition-and-closure.md`)
- `orch-artifact-authoring` (`rules/orchestration/orch-artifact-authoring.md`)

## Four-Step Sequence

1. **As-Is Evidence Audit**: Inspect target repositories, `.work-bundle/semantic/` models (bootstrapping a baseline via `write-semantic-model` when missing), existing contracts, and accepted decisions as factual evidence, not authority. Inventory requested outcomes and justify structural refactors with blast radius, migration cost, and tradeoffs. Classify each surfaced option's tendency per `orch-open-questions` (`rules/orchestration/orch-open-questions.md`) and `orch.py guide write-spec`.
2. **Logical Business-Flow Outlining First**: Map ordered primary, alternative, failure, and concurrency paths before splitting modules or tasks.
   - Multi-stage roadmaps: author pure-YAML `outline-specification-v4` (`.outline.yaml`) via `orch.py write-outline` with `outcomes` (`OUT-*`), `boundaries` (`CON-*`), and ordered `business_flow_outline` (`FLOW-*` linked to `stage_ids`).
   - Concrete stages: for full stages, hydrate editable seeds read-only via `orch.py scaffold --family specification-v4 --outline-id <id> --stage-id <id>` (`business_flow_seeds`, `implementation_flow_seeds`, `inherited_allocations`, `open_questions`), then author `specification-v4` `business_flow` (top-down breakdown) with node-centered obligations, decisions, and questions (root strictly global). For lightweight stages, bind directly via `stage.task_plan_id` using `orch.py scaffold --family task-plan-v4 --outline-id <id> --stage-id <id>` without forcing a separate full specification.
3. **Single-Responsibility Module Boundaries & Contracts Second**: Partition ownership once logical flows settle.
   - In `outline-specification-v4`, declare concise `modules` (`MOD-*` with `responsibility`, `owns`, `excludes`, optional `repository_id`) and cross-stage `contracts` (`CTR-*` with `owner_stage_id`, consumers, `statement`, `source_ids`), linking stage `produces_contract_ids` and `consumes_contract_ids`. Keep outlines coarse—never cross-stage task DAGs.
   - In `specification-v4`, author `implementation_flow` (`business_target_ids`, `gap_ids`, `outputs[].id`, `inputs[].from`) as the bottom-up composition carrier with node-centered local obligations (`REQ-*`, `CON-*`, `API-*`, `VAL-*`).
4. **Pre-Code Path Walkthrough, Single-Source Projection & Reconciliation**:
   - Walk every declared path semantically across module and stage contracts before planning or editing to expose missing failure paths or ownership gaps early. Walkthroughs qualify design—never runtime proof.
   - Keep `outline-specification-v4` single-source for cross-stage `FLOW-*`, `MOD-*`, `CTR-*`, and root/stage `allocated_rules`/`allocated_skills`; never duplicate outline fields onto `specification-v4`. Rely on `scaffold --outline-id/--stage-id` for carrier-mapped stage seeds and automatic downward projection in `build-task-brief` (inheriting outline root → stage → phase → task rules and non-shadowing skills while surfacing stage `CTR-*` statements and `MOD-*` fences), pairing task `interfaces.produces`/`consumes` with canonical tokens (`node_id:output_id`, `CTR-*`, `API-*`, `IFACE-*`, `CON-*`).
   - Respect frozen contracts during execution; escalate real runtime contract defects for bounded reconciliation, and update settled cross-stage `CTR-*` seam changes in the parent `.outline.yaml` via `orch.py write-outline`.

## Self-Check

- [ ] Logical flows preceded module fences; outlines remain coarse and single-source (no outline fields duplicated onto `specification-v4`, no cross-stage task DAG).
- [ ] Every cross-stage/module contract has one owner, explicit consumers, and a pre-code path walkthrough.
- [ ] Stage specs or lightweight task-plans hydrated via `--outline-id`/`--stage-id`, tasks cite canonical contract tokens, and settled cross-stage seam changes reconciled in the parent outline.
