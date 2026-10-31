---
id: ks-knowledge-boundary
applies_when:
  - managed durable project knowledge is retrieved, persisted, or selected for migration or read-only intake
enforcement: must
load: conditional
requires: []
---

# Knowledge Boundary

## Purpose

Separate managed durable knowledge from orchestration and explicitly selected legacy inputs.

## Must

- Resolve managed knowledge under the containing workspace's .work-bundle/knowledge. Canonical storage does not make every note a qualified fact; apply ks-note-state-authority when retrieving.
- Use notes/ for current durable-note authoring. Context packs retain their explicit specialized procedure.
- Keep existing open-questions/ records within ks-open-question-policy's read/selected-transfer boundary. New requested decisions, ideas and todos belong to optional orchestration agendas.
- Read an external legacy root only when selected for read-only intake or migration; that selection grants no ordinary write authority.
- Route specifications, plans, results, reviews and reader-facing orchestration documents to their orchestration owner.

## Must Not

- Store orchestration artifacts as knowledge or use orchestration/ as a knowledge root.
- Create knowledge watchpoints or infer persistence permission from a path or historical record.

## Validation

Match the selected root, artifact role and authorized operation to its current owner.

## On Violation

Stop the affected operation and correct its root or owner without changing unrelated records.
