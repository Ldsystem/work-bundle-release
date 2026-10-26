---
id: rule-work-bundle-security-exclusion
applies_when:
  - workspace credential registration/import is requested or a local script will read or write protected credential material
  - a task, script index entry, plan, or handoff identifies a credential requirement
  - initialization, doctor, migration, discovery, indexing, or validation touches credential-store structure or redacted credential-use evidence
  - an operation could expose credential material through agent-visible or tracked surfaces
enforcement: must
load: conditional
requires: []
---

# Credential Security Exclusion

## Purpose

Prevent credential material from entering agent-visible, tracked, indexed, delegated, or durable WorkBundle surfaces.

## Must

- Permit `$workspace_root/credentials/credentials.yaml` in both single- and multi-repository modes as a protected local-only store and the only permitted file in `credentials/`.
- Enforce directory mode `0700` and file mode `0600` where POSIX permissions apply; otherwise require an explicit equivalent protection or blocking diagnostic.
- Keep `credentials/` ignored by Git and excluded from knowledge, orchestration content, registries, metadata content, indexes, CodeGraph, archives, caches, and backups.
- Permit an optional ignored `.work-bundle/credential-index.yaml` containing only schema version, canonical workspace identity, UTC generation time and unique `{id, severity, operation, credential_kind}` entries. Its existing credential metadata owner exports it only through explicit invocation after fixed-locator, link-like, permission and closed-schema checks, using atomic replacement. This local projection is never credential-use or workflow authority.
- GUI/MCP consumers read only the generated optional index, never the protected store, and never trigger export during read, startup, refresh or diagnosis. Normal credential use, initialization, doctor, registration and orchestration do not depend on or regenerate the index; missing means unavailable and explicit empty means zero entries.
- Pass only credential ID, redacted target, requested operation and authorization context to `wb-credential-use`. Its bounded helper owns existing use/injection; an explicitly authorized workspace-owned registration script may read selected source values and publish the protected store locally. The agent settles exact source/mapping, destination ID/form/target and required metadata, maximum use and replacement intent; the script enforces schema, protection, collision and concurrent-change checks before atomic publication, preserving unrelated entries and requested target restrictions in the existing `targets` allowlist; unrepresentable restrictions refuse rather than broaden access. No toolkit-owner approval is required for workspace-only work, and no target access or index export follows implicitly.
- Prefer credential references and least-exposure consumer mechanisms; fail closed before value access when authorization, schema, target, severity, operation, permissions, transport, or injection checks fail.
- Suppress raw child output and expose only the closed adapter-result contract; exact-string replacement is not sufficient containment for transformed or encoded output.
- Use synthetic canaries only for tests and require zero occurrence across visible outputs and Git/index artifacts.

## Must Not

- Do not open, print, grep, summarize, ingest or copy credential-store content through agent-visible tools. Authorized bounded local helpers/scripts may access it internally only for their declared effect; registration is not permission to disclose or delegate values.
- Do not place credentials in chat, prompts, subagent messages, tool arguments/results, command lines, process listings, terminal output, logs, exceptions, screenshots, clipboard, handoffs, specs, plans, indexes, or fixtures.
- Do not include descriptions, raw targets, scopes, values, usernames, paths, environment names or secret-provider references in the optional metadata projection; credential IDs must remain non-secret identities.
- Do not pass secrets as command-line arguments, enable shell tracing, interpolate them into command text, persist them in environment variables, or relay them as data over a network.
- Do not infer mutation authority from `operation: read-write`; task scope and operation policy remain required.
- Do not present one generic environment variable as support for multipart credentials or consumers that require another adapter.

## Validation

- In both workspace modes, verify credential store shape and permissions without returning value-bearing fields.
- Verify Git ignore behavior and exclusion from all generic discovery and index surfaces.
- Verify `read-only` rejects write use and critical or read-write use requires exact current-task authority.
- Verify public credential-use evidence remains credential-ID-only and redacted; the optional metadata index exposes only its expressly permitted closed fields, and synthetic canary leakage count is zero across both surfaces.
- With synthetic stores only, verify optional index schema closure, unique IDs, local ignore behavior, atomic refusal and unchanged ordinary metadata-list behavior; no implementation or validation reads a live protected store.

## On Violation

Stop before credential-value access or consumer invocation, return only a stable redacted failure code, and repair the structural or authorization gate without exposing credential material.
