---
id: pattern-first-composition
applies_when:
  - an agent drafts or refines an outline roadmap, specification, implementation plan, or task decomposition
  - an agent designs capabilities, shapes module boundaries or shared contracts, or refactors structure in orchestrated, lightweight, or standalone work
  - a user requests top-down decomposition, architecture design, or contract reconciliation before editing source files
enforcement: mandatory
load: conditional
requires: []
---

# Pattern-First Composition

## Purpose

Decompose intent top-down from governing patterns and logical flows into single-responsibility boundaries and contracts, proportionate to direct, lightweight, or full work.

## Must

- Identify the governing pattern and logical paths (primary, alternative, failure, concurrency) from user intent and verified evidence before coding or splitting modules.
- Treat existing code, specs, and notes as evidence, not authority; justify structural refactors with blast radius, migration cost, and tradeoffs.
- In full orchestration (`specification-v4`), anchor top-down breakdown on `business_flow` (intended behavior, observations, gaps) and bottom-up composition on `implementation_flow` (actions, `outputs`, `inputs[].from`), placing local obligations, settled decisions, and open questions on flowchart nodes while keeping spec root strictly for global cross-cutting items.
- Keep this universal philosophy distinct from multi-stage architecture (`orch-design-architecture` extending the carrier to `outline-specification-v4` `FLOW-*`/`MOD-*`/`CTR-*`).
- Partition single-responsibility boundaries (`owns`, `excludes`) and minimal typed contracts once flows settle; reconcile owned contracts directly or escalate sibling seams with tradeoffs.
- Scale depth proportionately (`execution-path-selection`): keep direct edits and lightweight plans concise; reserve full flowcharts, compiled briefs, and wave mechanics strictly for full orchestration.

## Must Not

- Impose full specs, compiled briefs, or wave mechanics on direct or lightweight work.
- Split by file count or premature helpers before flows and module fences are clear.
- Duplicate node-local obligations, decisions, or questions at spec root, or equate syntax validity with correctness.
- Silently work around broken contracts or mutate sibling-owned modules uncoordinated.
