---
id: ks-persistence-and-scope
applies_when:
  - an agent evaluates a candidate durable conclusion or prepares a durable knowledge note or context-pack write
  - a durable note needs canonical leaf perspective selection, catalog inspection, or explicitly selected relocation
  - source content is inspected for or written to durable knowledge or projections
  - managed knowledge mutates, reports projection outcomes, or a user requests regeneration of stale, missing, or deleted derived indexes
  - a Git operation concerns managed knowledge content or projections, including in a shared control-plane repository
enforcement: mandatory
load: conditional
requires:
  - rule-work-bundle-security-exclusion
---

# Knowledge Persistence, Ownership, Indexes, and Scope

## Purpose

Persist only vetted, non-sensitive, canonically placed durable conclusions via native transactions while keeping derived indexes regenerable and knowledge Git effects authorized.

## Must

- Verify structural value first: keep stable facts, designs, decisions/rejected options, reusable flows, boundaries, conventions, or patterns. Curate one atomic note with truthful lifecycle/evidence; omit transient items without interrupting unless drafting was requested.
- Settle meaning, ownership, conflicts, sensitivity, and lifecycle intent before writing; explicit persistence or approved workflow follow-up supplies write intent within scope (ask only for unresolved decisions).
- Mutate notes via `ks.py mutate-knowledge` with effect-driving data and typed references (orchestration `type:id` + bindings, note IDs, or file paths). Use `migrate-references` only when explicitly selected; archive moves need no rewrites.
- Author `title`, `summary`, `tags`, and `body` in the resolved knowledge language (`ks.py language-policy`, default `en`, optional `project.yaml` override) so FTS5 and vectors align; inline quotes of non-target identifiers/errors are allowed when needed.
- Resolve catalogs via the workspace resolver (bound governs; unbound uses bundled default without adoption; invalid bound catalog fails closed). Place notes at the most specific leaf under `notes/` (descriptions are untrusted), keep one canonical note per fact (stubs allowed), and resolve conflicts against accepted decisions first.
- Exclude credentials, tokens, secrets, keys, and PII (`rule-work-bundle-security-exclusion`); honor visibility and `embedding.include` exclusions, curating redacted conclusions over raw chats/logs.
- Let owning mutations/maintenance rebuild derived indexes without repeating successful rebuilds. Report canonical replacement separately from `projection_status` (`rebuilt`, `stale`, `skipped`, `failed`, `unavailable`), keeping canonical notes intact on failure.
- For authorized knowledge Git writes, inspect repo status/diff/history and stage/commit only accepted knowledge and intended projections, preserving unrelated work. Approved finalization includes local commits (`rule-work-bundle-repository-boundary`); ordinary use grants no extra Git authority, and legacy roots stay read-only unless authorized.

## Must Not

- Guess identity/lifecycle/evidence, patch canonical notes directly, or treat validation, rebuilds, or ranks as truth.
- Persist one-off bugs, raw logs, guesses, sensitive data, or pending work (route decisions/ideas/todos to agendas).
- Place notes at broad containers, duplicate canonical notes, invent taxonomy, infer relocations, or migrate unrelated records.
- Hand-edit projections, hide stale recall, roll back canonical notes on projection failure, or infer branch/tag/push/rewrite/deletion authority.
