---
id: orch-orchestration-boundary
applies_when:
  - any orchestration artifact is created, updated, validated, or reviewed
  - an orch-* skill writes or validates content under .work-bundle/orchestration/
  - outline-to-stage grouping, settled-stage navigation, or group closure is resolved
enforcement: must
load: conditional
requires: []
---

# Orchestration Platform Boundary

## Purpose

Keep every current orchestration artifact in its canonical role and keep structural mechanics separate from semantic judgment.

## Must

- Keep outlines, ordinary specifications, lightweight task-plans, full plans, tasks, executor results, implementation reviews, accepted task results, and final workflow reviews in their catalog-owned roles under `.work-bundle/orchestration/`.
- Keep durable knowledge under `.work-bundle/knowledge/` and delegate approved writes to `ks-*` owners.
- Treat each canonical artifact as authority only for its declared role and indexes as disposable projections.
- Resolve grouping and navigation from exact schema-valid canonical relationships and lifecycle location. Report unresolved actual associations; unrelated malformed or substring-matching candidates acquire no authority and do not block ordinary work. No GUI ledger, newest-file heuristic or whole-outline freshness identity controls concrete execution.
- For full execution, use executor results for facts, implementation reviews for independent advisory findings, accepted task results for controller/orchestrator acceptance and dependency continuation, and final workflow reviews for the controller/orchestrator's compact closure decision after considering final-audit advice. A v2 lightweight stage uses direct product advice and its supplied inline outline settlement; it imports none of those full records. Its canonical task-plan retains the actual execution account and compact outcome without competing with inline stage acceptance; runtime projections/caches remain disposable.
- Keep the controller/orchestrator authoritative for scope, delegation, repair routing, continuation, acceptance, re-entry, and any explicitly user-authorized delivery action. A reviewer reports advice to that owner and does not direct workers, expand scope, deliver changes, or issue the controlling decision.
- Have the controller carry accepted task obligations, repository ownership, safety constraints, and validation into task-bound worker packets. Workers execute that scope and return task-local evidence; a worker packet does not confer controller authority or require historical authority reconstruction.
- The controller assesses reviewer findings against the accepted product obligations and records its own qualification, repair, or continuation decision.
- Validate structural mechanics before mutation and keep post-write checks lightweight.

## Must Not

- Do not merge artifact roles, reconstruct authority from history, create compatibility sidecars, let structural helpers decide correctness or acceptance, treat reviewer advice as an automatic acceptance/rejection command, or act on reviewer-proposed scope expansion without controller/orchestrator assessment and any required user decision.

## Validation

- Confirm each artifact is schema-owned, canonically located, correctly bound, and consumed only for its stated role; confirm reviewer advice returns to the controller/orchestrator for an explicit scope, repair, continuation, or acceptance decision.

## On Violation

- Stop the affected write or consumption, route it to the canonical artifact owner, and correct the role, binding, or location before continuing.
