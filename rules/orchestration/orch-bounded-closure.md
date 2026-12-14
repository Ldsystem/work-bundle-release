---
id: orch-bounded-closure
applies_when:
  - a workspace has an active blocker or scoped exemption recorded in orchestration metadata before a write-*, dispatch, or reconciliation command runs
  - an orchestration command refuses work due to a workspace blocker, or a user asks to add, apply, or retire a scoped implementation exemption
enforcement: mandatory
load: conditional
requires: []
---

# Workspace Admission and Blockers

## Purpose

Apply declared workspace admission without deriving blocker authority from supporting evidence.

## Must

- Resolve current workspace blocker/exemption metadata before ordinary mutation, dispatch or reconciliation.
- Enforce an active block only with valid current workspace-contained specification evidence and no matching active exemption. Match an exemption to both the exact blocker and authorized flow.
- Preserve unrelated entries when retiring a scoped exemption; report the actual controlling metadata on refusal.

## Must Not

- Infer admission from review history/counts, defect labels or administrative closure state.
- Accept malformed, escaping or symlinked blocker evidence, or broaden an exemption to another blocker or flow.

## Validation

Check current metadata/evidence and exact exemption matching for the selected operation.

## On Violation

Stop only the affected operation and correct the owning metadata or unsupported exemption before retrying.
