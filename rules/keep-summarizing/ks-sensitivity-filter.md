---
id: ks-sensitivity-filter
applies_when:
  - source content is inspected for or written to durable knowledge
enforcement: must
load: conditional
requires: []
---

# Curated Knowledge Sensitivity

## Purpose

Retain reusable conclusions without exposing sensitive material or persisting transient raw output.

## Must

- Exclude credential values, tokens, secrets, private keys and personal data from knowledge content and projections. Apply rule-work-bundle-security-exclusion to credential-bearing operations.
- Curate the durable conclusion instead of raw chats/transcripts, command or implementation logs and one-off debugging details.
- Use a redacted structural explanation when it preserves useful meaning safely; respect required visibility, sensitivity and embedding exclusions.

## Must Not

- Read a protected credential store through agent-visible tools or copy excluded material into notes, packs or indexes.
- Treat raw output as durable knowledge or embed restricted content because a general index operation is authorized.

## Validation

Check the proposed content and exposure against the actual privacy and curation boundaries.

## On Violation

Omit or redact unsafe material before the write. Ask only when a necessary decision cannot be resolved safely; continue authorized non-persistence work.
