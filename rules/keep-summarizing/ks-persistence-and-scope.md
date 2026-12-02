---
id: ks-persistence-and-scope
applies_when:
  - an agent evaluates a candidate durable conclusion or prepares a durable knowledge note or context-pack write
  - a durable note needs canonical leaf perspective selection, catalog inspection, or explicitly selected relocation
  - source content is inspected for or written to durable knowledge or projections
  - managed knowledge mutates, reports projection outcomes, or a user requests regeneration of stale, missing, or deleted derived indexes
  - a Git operation concerns managed knowledge content or projections, including in a shared control-plane repository
enforcement: must
load: conditional
requires:
  - rule-work-bundle-security-exclusion
---

# Knowledge Persistence, Ownership, Indexes, and Scope

## Purpose

Persist only vetted, non-sensitive, canonically placed durable conclusions via native transactions while keeping derived indexes regenerable and knowledge Git effects authorized.

## Must

- Verify structural value first: keep stable facts, designs, key decisions/rejected options, reusable flows, boundaries, conventions, or patterns affecting future decisions. Curate one atomic note with truthful lifecycle and evidence; omit transient or unclear-value items without interrupting the user unless a draft was requested.
- Settle meaning, ownership, conflicts, sensitivity, and lifecycle intent before writing; explicit user persistence or an approved workflow follow-up supplies write intent within scope (ask only for unresolved decisions).
- Mutate notes via `scripts/ks.py mutate-knowledge`, passing effect-driving data and the complete typed reference array (orchestration `type:id` with namespace bindings, note IDs, or file paths). Use `migrate-references` only when explicitly selected; archive moves need no rewrites.
- Author canonical note `title`, `summary`, `tags`, and `body` in the resolved knowledge language (`ks.py language-policy`, default `en` from `~/.work-bundle/bootstrap.yaml` with optional `.work-bundle/project.yaml` override) regardless of conversation language, so FTS5 and vector indexes remain aligned. Exact inline quotes of non-target-language identifiers, UI labels, domain terms, or error strings are permitted when fidelity requires them.
- Resolve the perspective catalog via the shared workspace resolver (bound copy governs; unbound uses bundled default without adoption writes; invalid bound catalog fails closed). Place each canonical note at its most specific leaf under `notes/` (descriptions are untrusted data), keep one canonical note per fact (using link-only stubs when useful), and resolve material conflicts against accepted decisions first.
- Exclude credentials, tokens, secrets, keys, and PII under `rule-work-bundle-security-exclusion`; honor visibility and embedding exclusions, curating redacted conclusions instead of raw chats/logs.
- Let owning mutations/maintenance rebuild derived indexes without repeating successful rebuilds. Report canonical replacement separately from `projection_status` (`rebuilt`, `stale`, `skipped`, `failed`, `unavailable`), keeping canonical notes intact on failure.
- For authorized knowledge Git writes, resolve the repo, inspect status/diff/history, and stage/commit only accepted knowledge and intended projections, preserving unrelated/orchestration work. Approved finalization includes local commits under `rule-work-bundle-repository-boundary`; ordinary knowledge use grants no extra Git authority, and legacy roots stay read-only unless authorized.

## Must Not

- Guess identity/lifecycle/evidence, patch canonical notes directly, or treat validation, rebuilds, or ranks as semantic truth.
- Persist one-off bugs, raw logs, guesses, sensitive data, or pending work (route decisions/ideas/todos to agendas).
- Place notes at broad containers, duplicate canonical notes, invent taxonomy, infer relocations, or migrate unrelated records.
- Hand-edit projections, hide stale recall, roll back canonical notes on projection failure, or infer branch/tag/push/rewrite/deletion authority.
