---
id: ks-context-pack-policy
applies_when:
  - context packs are requested
  - context-pack maintenance or migration is performed
enforcement: must
load: conditional
requires: []
---

# Context Packs

## Purpose

Keep explicitly requested context packs as temporary scaffolding traceable to canonical notes.

## Must

- Load, build, refresh, migrate or decompose packs only for an explicit context-pack request.
- Use current canonical notes for authority. Prefer an existing atomic note when a pack repeats it.
- Refresh or decompose a still-useful pack after the existing 30-day maintenance interval, or earlier when its source context changes. This concerns that selected pack, not note acceptance or unrelated work.

## Must Not

- Use packs as normal knowledge authority or copy their prose into ordinary retrieval output.
- Let a pack's age, duplication or existence invalidate canonical notes.

## Validation

Confirm explicit scope, current source traceability and the selected pack's maintenance disposition.

## On Violation

Stop only the unsupported pack use; return to canonical notes or perform the authorized refresh/decomposition.
