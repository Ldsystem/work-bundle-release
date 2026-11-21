---
id: rule-work-bundle-security-exclusion
applies_when:
  - workspace credential registration or import is requested, or a local script accesses protected credential material
  - a user, task, plan, handoff, or script/index.yaml entry declares a credential ID, target, or requested operation
  - initialization, doctor, migration, discovery, indexing, or validation touches credential-store structure or redacted evidence
  - an operation could expose credential material through agent-visible or tracked surfaces
enforcement: must
load: conditional
requires: []
---

# Credential Security Exclusion and Custody

## Purpose

Keep credential values out of agent-visible, tracked, indexed, delegated, and durable surfaces while bounding local use and registration.

## Must

- Keep `$workspace_root/credentials/credentials.yaml` as the sole file in `credentials/` (POSIX `0700`/`0600` or explicit equivalent), Git-ignored and excluded from knowledge, orchestration, registries, metadata, indexes, CodeGraph, archives, caches, and backups.
- Permit optional ignored `.work-bundle/credential-index.yaml` containing only schema version, workspace ID, UTC time, and unique `{id, severity, operation, credential_kind}` entries exported only on explicit invocation after locator, link-safety, permission, and closed-schema checks via atomic replacement. GUI/MCP consumers read only this index without triggering export; ordinary use, init, doctor, and registration neither depend on nor regenerate it.
- Invoke `wb-credential-use` for credential use with only credential ID, redacted target, requested operation, purpose, and current-task authorization source. Verify requested operation against entry maximum and task authority before secret access: require exact target and purpose for `high` severity, and explicit exact-operation authority for `critical` or `read-write`.
- Use only least-exposure injection allowed by `references/wb-credential-use-contract.yaml` and the consumer; select the declared form-specific adapter before value access and fail closed on encrypted SSH passphrases, unsupported providers, adapter mismatches, or failed checks. Suppress raw child output and emit only closed redacted audit evidence and stable failure codes.
- Allow workspace owners to run a guarded local registration/import script under explicit user authority without toolkit approval: settle source mapping, destination ID/form/metadata, target, max operation, and replacement intent first; keep values process-local, enforce schema/protection/link/collision checks, preserve unrelated entries and `targets` allowlists (refuse unrepresentable restrictions), and publish atomically. Registration grants neither target access nor index export.
- Pass delegated agents only credential ID, target, operation, and local workflow instructions; test only with synthetic canaries requiring zero visible or tracked occurrences.

## Must Not

- Open, print, grep, summarize, copy, delegate, or ingest `credentials/credentials.yaml` via agent-visible tools.
- Expose credentials in chat, prompts, subagent messages, tool I/O, CLI args, shell traces, persistent env vars, process listings, logs, exceptions, clipboard, handoffs, specs, plans, indexes, or fixtures.
- Put descriptions, raw targets, scopes, values, usernames, paths, env names, or provider refs in `.work-bundle/credential-index.yaml`, or fall back to visible prompts/CLI secrets.
- Treat `operation: read-write` as mutation authority, use read-only credentials for writes, or rely on exact-string redaction for transformed output.
