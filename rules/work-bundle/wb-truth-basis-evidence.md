---
id: wb-truth-basis-evidence
applies_when:
  - a user requests investigation, design, implementation, or correction of WorkBundle-guided project or workflow behavior
  - an agent begins source, repository, knowledge, or workflow investigation for WorkBundle-guided work
  - an agent plans, debugs, reviews, repairs, refactors, or implements a WorkBundle-guided change
enforcement: must
load: conditional
requires: []
---

# Truth Basis and Bounded Evidence

## Purpose

Maintain one evidence-led decision basis from the first substantive probe through material change: user purpose and accepted decisions govern; current implementation describes what exists.

## Must

- Load this rule via applicable indexes before the first substantive source, repository, semantic-model, knowledge, or workflow probe or scope/design/repair decision (only minimal metadata/index bootstrap may precede loading).
- Establish or consume one five-field Truth Basis (`purpose`, `as_is_evidence`, `decision_authority`, `expected_delta`, `conflict_status`). Treat the workspace typed semantic graph (`.work-bundle/semantic/`), source code, curated knowledge (`ks.py`), and orchestration records (`orch.py`) as peer evidence surfaces; reconcile the semantic graph when architecture changes.
- Have controllers carry the resolved Truth Basis and task-local constraints in delegated task context. Workers consume that basis at entry, investigate only their delegated question, and return material conflicts to the controller without repeating controller knowledge retrieval or historical reconstruction.
- Treat implementation, tests, documentation, semantic graphs, and workspace state as evidence, not correctness authority; reconcile observations against user purpose and accepted decisions.
- Trace only relations that can change ownership, accepted scope, contractual behavior, architectural boundaries, validation, or safety; escalate to targeted knowledge, orchestration lineage, or Git history only when current evidence is contradictory or insufficient.
- Repair demonstrated defects at their first owning layer within authorized scope, and stop exploration once more evidence cannot change the accepted outcome or validation target.

## Must Not

- Infer requirements from as-is behavior, tests, historical existence, indexes, receipts, or supporting artifacts alone, or weaken accepted purpose to fit them.
- Require a fully populated Truth Basis before gathering its `as_is_evidence`, or use provisional evidence to authorize material mutation.
- Add repeated retrieval, evidence ceremony, or post-write semantic gates to compensate for concise instructions.
- Read or expose credential-store contents, or treat another task's source changes as mutation authority.
