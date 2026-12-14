---
id: orch-handoff-required
applies_when:
  - a full orchestration task execution completes or is blocked
  - an executor result is created after orchestration or execution work
enforcement: mandatory
load: conditional
requires: []
---

# Factual Executor Results

## Purpose

Provide full-task continuation evidence without making a result a product verdict.

## Must

- After full task execution, use the current canonical executor-result writer for factual scope, changed paths, capable observations, blockers, task fit, repository/CodeGraph and delegation facts, and task-local knowledge disposition.
- Follow orch-artifact-authoring for necessary pre-write checks and in-place active repair. Transitioned records remain historical; post-write checks establish only effects and projection integrity.
- Keep independent review and controller acceptance separate. An invalid result blocks only continuation requiring it; exact available authority, frozen product and capable observations can still support direct review.
- Keep direct/lightweight work with its existing completion form. A lightweight stage uses its retained task-plan and supplied outline settlement, not a full executor-result family.

## Must Not

- Infer result identity/lifecycle from names or add acceptance, repair verdicts or durable-write authorization to factual results.
- Require a full executor result merely because a direct/lightweight task or phase ended.

## Validation

Check the applicable execution form, factual content and required canonical binding without inventing another completion record.

## On Violation

Correct the affected result or completion routing; stop only the unsupported write or dependent continuation.
