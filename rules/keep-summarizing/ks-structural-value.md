---
id: ks-structural-value
applies_when:
  - candidate durable point is evaluated
enforcement: must
load: conditional
requires: []
---

# Durable Knowledge Value

## Purpose

Persist conclusions that improve future decisions, not a record of every work session.

## Must

- Have the agent determine whether a point records a stable fact/design, important decision or rejected option, reusable process/data flow, architectural boundary, convention or pattern that affects future work.
- Curate one atomic conclusion with the appropriate evidence and lifecycle. A proposal or uncertainty must not be presented as accepted fact.
- Use the existing completion disposition to explain a qualifying update or none when material; no separate per-note proof inventory is required.
- Omit transient or unclear-value material unless the user has requested a relevant draft. Unclear value alone does not require interrupting the user.

## Must Not

- Persist one-off bugs/errors, raw logs/transcripts, unsupported guesses or exploratory thoughts without a durable conclusion.
- Use knowledge as pending-work storage; requested decisions/ideas/todos belong to the agenda owner.
- Duplicate the sensitivity policy or make note volume a completion criterion.

## Validation

Assess the point's future decision value, atomicity, evidence and truthful status.

## On Violation

Leave out the non-durable point and continue; ask only for a missing decision required by the authorized task.
