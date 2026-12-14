---
id: wb-defect-handling
applies_when:
  - a conflict, violation, error, failed validation, contradictory workflow behavior, user interruption, or user correction occurs during WorkBundle-guided work
  - visible evidence suggests a WorkBundle skill, rule, script, specification, plan, handoff, contract, or toolkit surface caused or contributed to a problem
  - a user or workflow invokes a defect-* command or asks to record, classify, or archive a WorkBundle defect evidence file
enforcement: mandatory
load: conditional
requires: []
---

# Defect Evaluation and First-Observed Evidence

## Purpose

Classify problems early from visible evidence, route repairs to the first owning layer, and persist narrow first-observed WorkBundle defect evidence only when appropriate.

## Must

- Evaluate WorkBundle responsibility immediately on any conflict, violation, error, failed validation, contradictory workflow behavior, user interruption, or user correction during WorkBundle-guided work.
- Use visible evidence first and stop tracing once WorkBundle relatedness is clear from a skill, rule, script, specification, plan, handoff, contract, or toolkit surface; use the active workflow chain only as a bounded aid when unclear.
- Classify the finding as `work-bundle-scoped`, `project-scoped`, `mixed`, or `undetermined`.
- Before responding to a failed evaluator, review, validation, or lifecycle gate, inspect the failing assertion and current authority to determine causal class and route repair to the first owning layer (implementation, plan, specification/authority, harness, knowledge, repository, or workspace); preserve accepted authority on observation-only or infrastructure failures.
- When working on the WorkBundle toolkit itself and an active specification already names the exact observed WorkBundle-scoped or mixed surface as in-scope work, route it as `same-scope specification-owned` (carry it in the active specification, Open Questions, or review evidence instead of creating a defect file).
- For other `work-bundle-scoped` and `mixed` findings, record minimal first-observed evidence citing only artifacts, UI, terminal, or runtime surfaces visible at observation time (deviation, condition, visible evidence, causal class, first owning layer, status, action, severity).
- Store unresolved evidence in `$work_bundle_config_root/defect/active/` and closed evidence in `defect/archived/` as `evidence-<yyyyMMdd>-<short-description>.yaml` via `defect-ensure-store`, `defect-create-evidence`, `defect-build-index`, `defect-write-index`, and `defect-archive-evidence`. Run `defect-migrate-store` explicitly if a legacy store remains; other defect commands fail closed before initializing the destination.
- Report `project-scoped` findings as project blockers without writing to the defect store; block for resolution when `undetermined` affects authority, scope, validation, or continuation.

## Must Not

- Continue root-cause tracing, repo browsing, historical reconstruction, or contract exploration solely to enrich defect evidence once WorkBundle relatedness is visible.
- Write `project-scoped`, `same-scope specification-owned`, raw chat, private reasoning, or executor-result advice into the defect store, or place defect files under project roots or `.work-bundle/knowledge/`.
- Reslice plans, reset reviews, rerun validation, or mutate historical evidence before causal class identifies that layer as first owner.
- Wait for user prompting to evaluate a defect signal, let non-migration commands initialize beside a legacy store, or continue silently when unsafe or unauthoritative.
