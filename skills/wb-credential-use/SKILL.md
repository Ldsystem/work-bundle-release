---
name: wb-credential-use
description: Safely use a named workspace credential for an authorized operation, or register/import credentials through a guarded workspace-local script. Keep values outside agent-visible surfaces.
---

# WorkBundle Credential Use

Resolve `workspace_root` and follow `rules/security-exclusion.md`. Store, entry, and injection contracts live in `$work_bundle_root/references/wb-credential-use-contract.yaml`. Run `wb.py guide credentials-and-defects` (or `wb.py guide credential-list` / `credential-set-operation`) for exact CLI flags.

Never open, print, grep, summarize, or ingest protected-store values with agent tools. Neither existing credential use nor local registration may pass secret values through agent context, CLI arguments, stdout/stderr, logs, exceptions, tracked files, or persistent environment variables.

## Use an Existing Credential

- Pass only credential ID, exact target, requested operation, purpose, and current-task authorization. Discover metadata via `wb.py credential-list --workspace-root <workspace-root>`. Reject missing authority, target/operation mismatch, unsafe store permissions/schema, and incompatible transport before value access.
- Use `scripts/work-bundle/credential.py` adapters by form: path reference (password files, unprotected SSH keys), single UTF-8 JSON object on stdin (`username_password`), stdin (`passphrase`), child-scoped environment (`env`), or existing keychain/agent (supported external refs). Block encrypted SSH-key passphrases, unsupported providers, adapter overrides, CLI-arg transport, and incompatible consumers. Suppress raw child stdout/stderr; return only declared adapter-result fields. Never add show/get/dump/debug commands.
- When explicitly requested, update a named entry's maximum operation via `wb.py credential-set-operation` (see `wb.py guide credential-set-operation`). This preserves secret bytes, locks the store inode, rejects observed replacement, and authorizes no later target operation. `updated-durability-uncertain` is a visible change—reinspect metadata before retrying.

## Register or Import Locally

The workspace owner may write and run a guarded workspace-local script under existing user registration/import authorization (toolkit-owner approval is not needed for workspace-only work; use `wb-create-script` for design).

- Settle exact source, field mapping, destination ID, supported credential form, non-secret metadata, `targets` allowlist, and maximum operation before accessing values (refuse unrepresentable restrictions; import grants no target access).
- Inspect source structure using synthetic/redacted examples; keep extraction/transformation inside the local process, preferring references over copying whole stores.
- Before atomic write: validate source/destination identity, reject link-like paths, enforce `0700` dir / `0600` file permissions (or platform equivalent), verify Git exclusion, schema validity, unique IDs, and serialize against cooperating writers (never leave plaintext temps/backups or overwrite concurrent edits).
- Test with synthetic credentials (collisions, unsafe paths/permissions, pre-write failure) verifying zero secret leakage. Return only non-secret ID, outcome, and stable failure code.

## Runtime Rules

- `rule-work-bundle-security-exclusion`: `rules/security-exclusion.md`

## Self-check

- [ ] Secret values stayed strictly inside the bounded local process/approved destination, including failure paths.
- [ ] Pre-write structure, permission, Git-exclusion, collision, and concurrency checks completed before atomic replacement.
- [ ] Returned only non-secret metadata/outcomes without implying target access or broader authority.
