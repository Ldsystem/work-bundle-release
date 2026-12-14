---
id: orch-orchestration-boundary
applies_when:
  - any orchestration artifact is created, updated, validated, or reviewed
  - an orch-* skill writes or validates content under .work-bundle/orchestration/
  - outline-to-stage grouping, settled-stage navigation, or group closure is resolved
enforcement: mandatory
load: conditional
requires: []
---

# Orchestration Authority and Roles

## Purpose

Keep scope and acceptance with the controller, independent advice with reviewers and deterministic mechanics with scripts.

## Must

- Use each canonical artifact only for its declared role under orchestration/. Knowledge belongs to its knowledge owner; indexes and disposable runtime/history are projections, not verdict authority.
- The controller owns scope, delegation, wave dispatch, repair routing, continuation, qualification/acceptance, re-entry and authorized delivery. Reviewers advise that owner; findings are assessed against user purpose and current obligations.
- Keep scheduling and static admission strictly zero-authority: `orch.py validate-plan` reports structural, DAG, contract-token, and portable-prefix facts without judging semantic completeness or qualification; `orch.py ready-wave` reports dependency-ready disjoint tasks as advisory scheduling input without dispatching, mutating state, or issuing acceptance.
- Carry accepted task obligations, ownership, safety constraints and validation into bounded worker packets. Treat `files.read` as non-blocking context and `files.forbidden` as strictly write-only negative fencing blocking this worker's writes to forbidden paths (combining concurrent non-ancestor sibling `target_files`, `spec.scope.forbidden`, outline `MOD-*.excludes`, and `task.forbidden_files`—never blocking reads or replacing controller ownership). Workers execute carried scope and return facts without acquiring controller authority or reconstructing historical authority.
- In full execution, distinguish factual executor results, advisory implementation reviews, controller accepted results and compact final workflow decisions. Lightweight stages use direct product advice and supplied inline settlement with their retained plan; add no shadow full records.
- Resolve associations through exact canonical relationships and lifecycle locations. Unrelated malformed/search-matching candidates do not acquire authority or block ordinary work.
- Follow orch-artifact-authoring for mechanics and orch-review-completion for review/closure. Apply necessary constraints before mutation; keep post-write observations lightweight.

## Must Not

- Let reviewers direct workers, expand scope or issue the controlling acceptance/delivery decision.
- Let scripts, `validate-plan`, `ready-wave`, schemas, indexes, receipts or evidence volume decide meaning, qualification, dispatch authority, or correctness.
- Reconstruct authority from historical coincidence, merge artifact roles or add compatibility/GUI ledgers as authority.

## Validation

Check actual role ownership, exact scope/relationships and controller assessment of advice.

## On Violation

Stop the affected unauthorized effect or authority inference and correct its owning boundary; preserve unrelated accepted work.
