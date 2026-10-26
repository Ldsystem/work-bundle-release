---
name: wb-credential-use
description: Safely use a named workspace credential for an authorized operation, or register/import credentials through a guarded workspace-local script. Keep values outside agent-visible surfaces.
---

# WorkBundle Credential Use

Resolve `workspace_root` and load `rules/work-bundle/wb-credential-use.md` plus `rules/security-exclusion.md`. The declared store/entry and injection contracts are in `references/wb-credential-use-contract.yaml` under the resolved toolkit root.

Never open, print, grep, summarize or ingest protected-store values with agent tools. Existing credential use and metadata updates go through `scripts/work-bundle/credential.py`; explicitly authorized registration may use the bounded local-script path below. Neither path passes values through agent context, command arguments, output, logs, exceptions, tracked files or persistent environment variables.

## Use an existing credential

Pass credential ID, exact target, requested operation, purpose and current-task authorization only. Run metadata-only discovery with `scripts/wb.py credential-list --workspace-root <workspace-root>` using the supported public launcher. Reject missing authority, target/operation mismatch, unsafe store protection or schema, and incompatible transport/injection before value access.

Select the adapter by credential form: password files and unprotected SSH keys use path references; username/password uses exactly one UTF-8 JSON object on stdin; passphrases use stdin; environment references use a child-scoped environment; supported external references use the existing keychain or agent. Block encrypted SSH-key passphrases, unsupported providers, adapter overrides, command-line transport and incompatible consumers. Suppress raw child stdout/stderr; return only the declared adapter-result fields. Do not alter the parent environment or add show/get/dump/debug commands.

When explicitly requested, change a named entry's maximum operation through `wb.py credential-set-operation --workspace-root <root> --credential-id <id> --target <exact-target> --expected-operation <current-operation> --operation <read-only|read-write> --purpose <purpose> --authorization-source <current-task-authority> --authorized`. This preserves credential bytes and authorizes no later target operation. Manager updates lock the open store inode and reject observed replacement; concurrent noncooperating editors are unsupported. `updated-durability-uncertain` means a visible change, not a no-effect refusal; reinspect metadata before retrying.

## Register or import locally

The workspace owner may create and run a guarded local script under the user's existing registration/import authorization; toolkit-owner approval is not required for workspace-only work. Toolkit source changes remain with their owner. Use `wb-create-script` for script design and the existing workspace utility/index procedure when the script is reusable. Do not add a universal importer or toolkit prerequisite for each source format.

- Settle the exact authorized source, field mapping, destination ID, supported credential form, required non-secret entry metadata, target and maximum permitted use before accessing values. Ask only for an unresolved mapping, replacement or other material decision; do not repeat already-granted authorization. Persist requested target restrictions in the existing `targets` allowlist; refuse an unrepresentable restriction rather than register broader access. The maximum operation governs later credential use, not this authorized store write. Import grants no database connection, test write or other credential use.
- Keep extraction and transformation inside the local process. Inspect source structure using synthetic/redacted examples; the script reads only selected fields without returning them. Prefer references where the destination form and future consumer support them; do not guess formats or require copying an entire profile/store.
- Reuse the existing schema, validation and safe filesystem/locking primitives where applicable. The script owns the bounded write when no suitable manager operation exists. Before publication validate source/destination identity, reject link-like paths, enforce destination permissions (0700 directory/0600 file or explicit platform equivalent), Git exclusion, schema and unique IDs. Preserve unrelated entries and the source; replacement needs explicit intent.
- Serialize against cooperating writers and reject changed store identity or contents before atomic replacement. Do not run alongside unsupported external editors, overwrite concurrent changes, leave plaintext temporary files/backups, or treat uncertain publication as a no-effect failure. This uses existing protection mechanics, not a new receipt or approval workflow.
- Test with synthetic credentials, including collisions, unsafe paths/permissions and failure before write. Check that values never reach stdout/stderr, exceptions, arguments, artifacts or Git. Return only non-secret ID, outcome and stable failure code. Optional credential-index export remains a separate explicit operation.

## Self-check

- Is the chosen path existing use/metadata update or explicitly authorized local registration, with exact scope and no redundant owner approval?
- Are values confined to the bounded local process and approved destination, including failure paths?
- Are structure, protection, collision and concurrency checks complete before the atomic write, preserving unrelated entries?
- Do the observations establish only the requested effect, without implying target access, index export or broader authority?
