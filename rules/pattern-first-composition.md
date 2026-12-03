---
id: pattern-first-composition
applies_when:
  - an agent drafts or refines an outline roadmap, specification, implementation plan, or task decomposition
  - an agent designs capabilities, shapes module boundaries or shared contracts, or refactors structure in orchestrated, lightweight, or standalone work
  - a user requests architecture design, system decomposition, or contract reconciliation before editing source files
enforcement: must
load: conditional
requires: []
---

# Pattern-First Composition

## Purpose

Identify the governing architectural pattern, logical flows, and module contracts before editing code so multi-part work stays coherent and single-responsibility.

## Must

- Identify the applicable domain and architectural pattern from user intent and verified as-is evidence before coding or adding local workarounds.
- Treat existing code, specifications, notes, and diagrams as factual evidence rather than authority; propose refactors when warranted with explicit blast radius, migration cost, and tradeoffs.
- Outline logical business and data paths first (primary, alternative, failure, concurrency), then define single-responsibility module boundaries (`owns`, `excludes`) and explicit cross-module or cross-stage contracts.
- Keep shared contracts minimal, typed, and caller-shaped; separate shared contracts from module-internal helpers.
- Reconcile invalidated contracts explicitly: update owned contracts and affected consumers directly, or halt and escalate sibling-owned boundaries with concrete evidence and tradeoffs.
- Scale design depth to risk and complexity; skip heavy ceremony on bounded local edits.

## Must Not

- Treat broken abstractions or outdated documents as immutable when evidence proves structural defects.
- Split work by arbitrary file counts or premature shared helpers before logical flows and module fences are clear.
- Silently work around a broken contract or mutate sibling-owned modules without coordination.
- Substitute structural syntax validity for domain, state, and failure correctness.
