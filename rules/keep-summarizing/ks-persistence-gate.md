---
id: ks-persistence-gate
applies_when:
  - an agent prepares a durable knowledge note or context-pack write
enforcement: must
load: conditional
requires: []
---

# Declared Knowledge Persistence

## Purpose

Settle meaning and authorized intent before the native record transaction applies mechanical effects.

## Must

- Resolve structural value, ownership, authority/conflicts, sensitivity and lifecycle intent through their applicable knowledge rules. Explicit persistence or an approved workflow follow-up supplies write intent within scope; ask only for a genuinely unresolved decision.
- Use scripts/ks.py mutate-knowledge for a fully declared current note change. The command owns request/schema, identity/path/perspective, state/transition, digest, collision, reference and staged-serialization checks before atomic replacement.
- Keep requests to effect-driving data; semantic reasoning and acceptance remain agent-owned.
- Use current typed evidence: orchestration catalog type:id with required namespace bindings, canonical note IDs for note evidence, and paths only for genuine source/file evidence. Supply the complete resulting reference array. New/changed targets require validation; unchanged unavailable/historical references do not force unrelated repair.
- Use native migrate-references only for explicitly selected historical conversion; unresolved targets leave that note unchanged. Archive movement never requires rewriting typed references.
- Keep context packs with their specialized owner. For selected perspective relocation, supply complete mappings/reference edits to the existing owner; never infer a mapping or migrate unrelated records.
- Report actual canonical and projection outcomes under ks-index-maintenance. Repair known malformed request data without another permission question; unresolved authority stops only its dependent effect.

## Must Not

- Guess missing identity, lifecycle, target or evidence; bypass a necessary pre-write refusal by directly patching canonical records.
- Treat a valid request or index rebuild as a semantic verdict, or create knowledge watchpoints as pending-work storage.

## Validation

Confirm settled intent, exact declared effects, necessary pre-write checks and truthful partial outcomes.

## On Violation

Correct the affected request or missing decision within existing authority before retrying; preserve unrelated valid records.
