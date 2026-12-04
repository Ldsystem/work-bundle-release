---
name: orch-design-architecture
description: Opt-in flow-first architecture and contract design across WorkBundle outline-specification-v3, specification-v3, plans, phases, and tasks. Use only when explicitly requested by the user for multi-stage or multi-module architecture design.
---

# Flow-First Architecture Design

Guide complex multi-stage or multi-module architecture through WorkBundle's native contracts (`outline-specification-v3`, `specification-v3`, plans, phases, and tasks) using a four-step sequence: evidence first, logical flows second, single-responsibility module boundaries and contracts third, and pre-code walkthrough plus downward propagation fourth.

This skill is strictly opt-in: enter an orchestration flow only when explicitly requested by the user, then carry its provenance downward in `allocated_skills` when downstream stages need contract continuity. Run `orch.py guide specifications-and-outlines` or `orch.py guide <command>` for exact CLI flags and compiled JSON Schema ASTs; see `references/assets/orchestration/contract/outline-specification-v3.md`, `references/assets/orchestration/contract/semantic-flow-v1.md`, and `references/outline-and-contract-guide.md`.

## Core Rules

Enforce these indexed rules without duplicating their policy:
- `pattern-first-composition` (`rules/pattern-first-composition.md`)
- `bottom-up-composition-and-closure` (`rules/bottom-up-composition-and-closure.md`)
- `orch-artifact-authoring` (`rules/orchestration/orch-artifact-authoring.md`)

## Four-Step Sequence

1. **As-Is Evidence Audit**: Inspect target repositories, existing contracts, and accepted workspace decisions as factual evidence rather than authority. Record a whole-scope inventory of requested outcomes and note any justified structural refactors with explicit blast radius, migration cost, and tradeoffs. Classify each surfaced option's tendency in specification open questions per `orch-open-questions` (`rules/orchestration/orch-open-questions.md`) and `orch.py guide write-spec`.
2. **Logical Business-Flow Outlining First**: Map ordered primary, alternative, failure, and concurrency paths before splitting code or tasks.
   - Multi-stage roadmaps: author pure-YAML `outline-specification-v3` (`.outline.yaml`) via `orch.py write-outline`, capturing `outcomes` (`OUT-*`), `boundaries` (`CON-*`), and ordered `business_flow_outline` (`FLOW-*` linked to `stage_ids`).
   - Concrete stages: project the active stage's paths into `specification-v3` `business_flow` nodes, relations, and expected outputs.
3. **Single-Responsibility Module Boundaries & Contracts Second**: Partition ownership once logical flows settle.
   - In `outline-specification-v3`, declare concise `modules` (`MOD-*` with `responsibility`, `owns`, `excludes`, optional `repository_id`) and cross-stage `contracts` (`CTR-*` with `owner_stage_id`, consumers, `statement`, `source_ids`), linking stage `produces_contract_ids` and `consumes_contract_ids`. Keep outlines coarse grouping records—never cross-stage task DAGs.
   - In `specification-v3`, map module ownership and contracts into `implementation_flow` (`outputs[].id`, `inputs[].from`) and single-source `obligations` (`REQ-*`, `CON-*`, `API-*`, `VAL-*`).
4. **Pre-Code Path Walkthrough, Propagation & Reconciliation**:
   - Walk every declared path semantically across module and stage contracts before planning or editing to catch missing failure paths, ownership contradictions, or contract gaps early. Treat walkthroughs as design qualification, never as runtime proof.
   - Propagate `allocated_rules`, opt-in `orch-design-architecture` in `allocated_skills`, and canonical contract tokens (`node_id:output_id`, `CTR-*`, `API-*`, `IFACE-*`, `CON-*`) from outline stages into specs, phases, and task `interfaces.consumes` / `interfaces.produces` so compiled briefs inherit phase allocations, surface external upstream contracts, and match peers deterministically.
   - During execution, respect frozen contracts; if runtime evidence exposes a real contract defect, stop local workarounds and escalate for bounded reconciliation. When a settled stage materially changes a cross-stage `CTR-*` seam, reconcile the parent outline via `orch.py write-outline`.

## Self-Check

- [ ] Logical flows were outlined before module boundaries, and outlines remain coarse (no cross-stage task DAG).
- [ ] Every cross-stage/module contract has one explicit owner, clear consumers, and a pre-code path walkthrough.
- [ ] Rules, opt-in skill provenance, and canonical contract tokens propagated cleanly into phases and tasks, with any settled cross-stage seam change reconciled in the parent outline.
