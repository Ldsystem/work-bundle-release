# Optional credential metadata index v1

The fixed workspace locator is `.work-bundle/credential-index.yaml`, outside the protected `credentials/` directory. The structural contract is `credential-index-v1.schema.json`. This regenerable local projection is optional; it is never credential, target, authorization, or lifecycle authority. No required project-metadata field is added.

Explicit producer invocation:

```sh
python3 scripts/wb.py credential-list --workspace-root <workspace-root> --export-index
```

The existing credential metadata owner validates the protected store and emits only `id`, `severity`, `operation` and `credential_kind`. `operation` describes maximum permitted use; exporting grants no permission to use a credential. IDs are declared non-secret identities. Descriptions, values, usernames, targets, scopes, paths, environment names, providers and secret references are excluded. The ordinary command without `--export-index` retains its existing output and exit behavior and creates no index.

The closed document contains:

```yaml
schema_version: 1
workspace_id: wb-example
generated_at: '2026-10-10T00:00:00Z'
entries:
  - id: example
    severity: low
    operation: read-only
    credential_kind: passphrase
```

`workspace_id` is copied from canonical metadata v4 `workspace.id`. `generated_at` is the producer's UTC RFC3339 clock. Severity, operation and credential kind use the existing store enums. Entry IDs must be unique; the producer and consumers enforce uniqueness in addition to JSON Schema validation. Unknown properties and unknown enum values are invalid.

The producer accepts no destination override. It checks the canonical workspace and fixed destination, refuses link-like components (including junction/reparse paths), hard-linked/non-file destinations, a group/other writable control directory, a POSIX existing index mode other than `0600`, and an already tracked index. It validates the whole output before replacement. The owning control-plane ignore-policy helper preserves existing user text and adds final exclusions for the index and atomic temporary names; the existing atomic transaction replaces both policy and index, restoring prior bytes on ordinary write failure. New index files use POSIX mode `0600`. Refusals return exit `1` and only `{status: blocked, failure_code: ...}`. Ordinary destination/schema/write refusal leaves the existing index unchanged; `WB_CREDENTIAL_INDEX_RECOVERY_REQUIRED` means rollback itself failed and requires local recovery. No store content appears in diagnostics.

GUI/MCP consumers read only this generated index. They must never read the protected store or invoke export while reading, starting, refreshing, inspecting or diagnosing a workspace. Normal credential use, initialization, doctor, registration and orchestration do not require or regenerate the index. Existing initialization merely supplies the owning ignore template's exclusions.

A missing file is **unavailable**. A valid explicitly exported `entries: []` means **zero entries**. Invalid schema, duplicate IDs, wrong workspace identity or unsafe locator are **invalid/unavailable**, never an empty credential set. `generated_at` reports freshness; it does not assert current credential availability. A stale index may omit later edits until an explicit regeneration. No credential values are cached, and deleting this ignored local file is safe.
