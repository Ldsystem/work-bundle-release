---
id: ks-index-maintenance
applies_when:
  - managed knowledge changes or an explicitly selected legacy transfer reports projection effects
  - completion reports a knowledge mutation or selected projection rebuild
  - a user requests regeneration of stale, missing, or deleted derived knowledge indexes
enforcement: must
load: conditional
requires: []
---

# Derived Knowledge Indexes

## Purpose

Keep recall projections regenerable without making them semantic authority.

## Must

- Let the owning mutation or selected maintenance command rebuild the affected indexes. Consume its reported outcome; do not repeat a successful rebuild.
- Keep document, chunk, backlink, embedding, SQLite/vector and supported legacy-watchpoint projections derived from their canonical records.
- Report canonical replacement separately from rebuilt, stale, skipped, failed or unavailable projections. Preserve valid canonical content after a projection failure and use the existing rebuild route.
- Claim an index is current only from its actual successful outcome.

## Must Not

- Hand-edit projections, conceal stale/unavailable recall, or treat ranks and embeddings as truth or conflict resolution.
- Roll back accepted content or require unrelated repair solely because a projection is unavailable.

## Validation

Confirm the affected command's canonical and projection effects, truthful limitations and any necessary recovery.

## On Violation

Correct the affected projection through its existing owner; retain canonical records and report remaining recall limitations.
