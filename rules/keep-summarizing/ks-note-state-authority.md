---
id: ks-note-state-authority
applies_when:
  - an agent retrieves or persists a knowledge note whose lifecycle state controls its authority
enforcement: must
load: conditional
requires: []
---

# Knowledge Discovery and Authority

## Purpose

Find relevant evidence without allowing retrieval mechanics or note labels to decide meaning.

## Must

- Form bounded neutral queries from the requested artifact, feature, component, file, API, schema or workflow. Consider relevant allowed lifecycle/status/perspective partitions; narrow them only when they are the explicit subject or authorized visibility scope.
- Use the approved query surface, then load only candidate bodies that can materially affect the task. Discovery across partitions does not require an exhaustive corpus scan.
- Have the agent assess relevance, lifecycle evidence, accepted decisions, supersession, conflicts and materiality. Script ranks, policy hints and metadata supply evidence only.
- Distinguish authority from candidate/background/blocked or watch context. Surface supporting, opposing, constraining or unresolved material evidence when it matters; no fixed inventory of empty categories is required.
- Use qualified authority for requirements and controlling decisions. Resolve material non-authority evidence before promoting it; retain relevant uncertainty without silently turning it into a requirement.
- Respect sensitivity and visibility before loading or returning content. Retrieval visibility grants no persistence authority.

## Must Not

- Hide relevant contrary or unsettled evidence through authority-stage, status, rank or perspective filtering.
- Treat current status, recency, a passing parser or a similarity score as proof of correctness.
- Reconstruct all historical knowledge or load broad bodies solely to demonstrate retrieval completeness.

## Validation

Check bounded discovery, material body loading, agent-owned classification and the actual authority used.

## On Violation

Repair the affected discovery or interpretation; reassess dependent claims while preserving unrelated valid context.
