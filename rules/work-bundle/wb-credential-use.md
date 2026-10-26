---
id: wb-credential-use
applies_when:
  - a user requests workspace credential registration or import, or an agent designs its local script
  - a user explicitly requests an operation that requires a named workspace credential ID
  - a script/index.yaml entry declares one or more credential IDs for a requested utility
  - an orchestration plan or task declares a credential ID, target, and requested operation
enforcement: must
load: conditional
requires:
  - rule-work-bundle-security-exclusion
---

# Credential Use

## Purpose

Keep credential use and authorized local registration bounded and non-visible; availability and registration grant no target-operation authority.

## Must

- Resolve `workspace_root` and the requested credential ID without exposing or ingesting credential-store values into agent context.
- Permit the workspace owner to create and run a guarded local registration/import script under existing explicit user authority; source formats and extraction belong to that local owner, without requiring toolkit changes or redundant toolkit-owner approval. Settle exact source/field mapping, destination ID/form and required non-secret entry metadata, target, maximum use and any replacement intent before value access.
- Registration scripts keep values process-local, reuse current schema/validation/protection mechanics, validate source/destination identity and link safety, protect and exclude the destination from Git, preserve unrelated entries, and serialize/revalidate before atomic publication. Validate with synthetic data; return only non-secret ID, outcome and stable failure code. Persist requested target restrictions in the existing `targets` allowlist; refuse if they cannot be represented without broadening access. Registration authorizes neither target access nor automatic index export.
- For existing credential use, invoke the bounded helper through `wb-credential-use` with credential ID, target, requested operation, purpose, and current-task authorization source only; local registration does not replace use adapters or operation-update commands.
- Compare requested operation against the entry maximum and independent task/operation-policy authority before secret access.
- Require an exact target and purpose for high severity; require explicit exact-operation authority for critical or read-write use.
- Use only the least-exposure injection mechanisms allowed by `references/wb-credential-use-contract.yaml` and the bounded consumer.
- Select the declared form-specific adapter before value access and block encrypted SSH-key passphrases, unsupported external providers, and adapter mismatches.
- Return only redacted credential-ID audit evidence and stable redacted failure codes.
- Give delegated agents only credential ID, target, operation, and local workflow instructions; each delegate resolves the credential locally.

## Must Not

- Do not open, print, grep, summarize, copy, delegate or ingest `credentials/credentials.yaml` through agent-visible tools. Only the bounded helper or an authorized guarded local registration script may access values within its declared local effect.
- Do not place credential values in agent-visible, tracked, indexed, durable, process-argument, shell-trace, clipboard, or persistent-environment surfaces.
- Do not use a read-only credential for a write operation or treat read-write capability as mutation authority.
- Do not fall back to a visible prompt or command-line secret argument when safe injection is unavailable.
- Do not return raw child stdout/stderr or use generic exact-string redaction as containment for transformed output.

## Validation

- Confirm registration mapping/replacement and safe-write constraints, or existing-use target/operation/transport constraints, before secret access. Preserve already-granted task authority.
- Confirm public output contains no value-bearing field and only redacted credential-ID evidence.
- Use synthetic canaries and verify zero visible or tracked occurrences.
- Confirm delegated execution did not transmit credential material between agents.

## On Violation

Stop before secret access or consumer invocation, emit only a stable redacted failure code, and require a safe local workflow or explicit task-authority repair.
