---
id: wb-truth-basis-evidence
applies_when:
  - a user requests investigation, design, implementation or correction of WorkBundle-guided project or workflow behavior
  - an agent begins source, repository, knowledge, or workflow investigation for WorkBundle-guided work
  - an agent plans, debugs, reviews, repairs, refactors, or implements a WorkBundle-guided change
enforcement: must
load: conditional
requires: []
---

# Truth Basis and Bounded Evidence

## Purpose

Keep one evidence-led decision basis from the first substantive probe through a material change. User purpose and accepted decisions govern; the current implementation describes what exists.

## Must

- Load this rule through the applicable indexes before the first substantive source, repository, knowledge or workflow probe, or scope/design/repair decision—not only before writing or claiming completion. Minimal bootstrap needed to locate metadata and indexes may precede loading.
- Establish or consume one Truth Basis with purpose, as-is evidence, accepted decision authority, expected delta, and conflict status. A fresh investigator may start with provisional as-is evidence and fill it from bounded observations; resolve material conflicts before mutation.
- Controllers carry the resolved Truth Basis and task-local constraints in existing delegated task context. Workers consume that basis at entry, investigate only their delegated question and return material conflicts to the controller; they do not repeat controller knowledge retrieval or reconstruct historical lineage.
- Treat implementation, tests, documentation, and workspace state as evidence, not correctness authority. Reconcile observations with user purpose and accepted decisions.
- Trace only relations that can change ownership, accepted scope, user-visible or contractual behavior, architectural boundaries, validation, or safety. Escalate to targeted knowledge, orchestration lineage, or Git history only when current evidence is contradictory or insufficient for such a decision.
- Repair a demonstrated defect at its first owning layer within authorized scope. Stop exploration when more evidence cannot change the accepted outcome or validation target; state the stopping reason when continuation or review needs it.

## Must Not

- Do not infer requirements from as-is behavior, tests, historical existence, indexes, receipts or supporting artifacts alone, or weaken accepted purpose merely to fit them.
- Do not require a fully populated Truth Basis before the observations that establish its as-is field, or use provisional evidence to authorize material mutation.
- Do not add repeated retrieval, evidence ceremony, or a post-write semantic gate to compensate for shorter entry instructions.
- Do not read or expose credential-store contents, or use another task's source changes as mutation authority.

## Validation

- Confirm loading preceded the first substantive probe or decision, the five Truth Basis fields are resolved before material change, and delegated work carries and consumes the task-local basis.
- Confirm the current evidence was assessed against accepted authority, material conflicts were routed, and any historical expansion had a decision-changing reason.
- Confirm the owning layer, bounded validation target, and exploration stop are visible in the task record when material.

## On Violation

Stop the affected probe or mutation, load the missing applicable rule or resolve the material authority conflict, then continue from the bounded question.
