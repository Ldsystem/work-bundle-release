---
id: orch-knowledge-gateway
applies_when:
  - an agent drafts or repairs a specification, implementation plan, or orchestration document in a workspace with managed knowledge under .work-bundle/knowledge/
  - an agent runs an implementation or final workflow review and queries managed project knowledge outside a compiled worker packet
  - an agent authors a factual executor result outside task execution completion and queries managed project knowledge
enforcement: mandatory
load: conditional
requires: []
---

# Knowledge in Orchestration

## Purpose

Supply qualified knowledge once at the responsible planning/review boundary and carry it into execution.

## Must

- Use ks-what-is-helpful when the active specification, planning, document or non-execution handoff/review procedure needs durable knowledge. Consume adequate qualified carried context; repeat retrieval only for a material gap or changed authority.
- Apply `ks-retrieval-and-authority` for bounded neutral discovery, minimal relevant body loading and agent-owned classification. Retrieval policy expresses caller intent, not a lifecycle/status filter. Use only qualified authority as controlling requirements.
- Surface material contrary or unsettled evidence as rationale, conflict or Open Questions; omit irrelevant results. Decide blocking impact through orch-open-questions, never from a candidate label alone.
- Carry accepted authority and task-local constraints in the artifact/worker packet. Execution, execution-completion reporting and a selected lightweight stage consuming qualified context do not repeat the gateway; material new conflicts return to the controller.
- Permit accessible bounded knowledge discovery when repository admission prevents source inspection. Do not treat it as restored repository trust or infer note staleness from a source-baseline mismatch.

## Must Not

- Bypass the gateway by broadly browsing knowledge files, suppress material opposing evidence, or exhaust the corpus to prove discovery.
- Turn candidate/background/watch context into accepted requirements without resolution.
- Defer required execution context to a future knowledge lookup or impose retrieval at every lifecycle step.

## Validation

Check the actual knowledge need, carried context, bounded classified result and scope of any unresolved impact.

## On Violation

Repair the affected retrieval or interpretation and dependent claims; retain unrelated qualified context.
