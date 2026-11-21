# Durable Note v2

Current note writes emit `schema_version: 2` validated against [note-contract-v2.schema.json](note-contract-v2.schema.json) (remaining fields/lifecycle follow [note-contract-v1.md](note-contract-v1.md)). Absent version remains historical v1 on read; unsupported versions refuse. Run `ks.py guide mutate-knowledge` or `ks.py guide migrate-references` for exact CLI flags and schema ASTs.

## Evidence Identity

- Orchestration references use exact catalog family + canonical ID (`type`, `id`) plus required locator namespace bindings (`plan`/`phase` for `task`; none for `specification`/`root-plan`). `source_note` uses a canonical note ID. Never store lifecycle `state` or resolved paths in orchestration/note references; archival changes transient resolution, not note bytes.
- Only genuine file evidence (`source_code`, `deployment_record`, `delivery_record`, `runtime_observation`) retains a protected workspace-relative `path` (never disguise orchestration artifacts as files; reference metadata never grants GUI file admission).

## Writes, Migration & Doctor

- Add/alter/remove references by passing the **complete resulting `evidence` array** through `ks.py mutate-knowledge`. New/replaced entries must resolve to valid targets; exact unchanged unavailable/v1 entries may survive unrelated scoped edits.
- Explicitly selected legacy conversion uses `ks.py migrate-references --note <path> --expected-digest <sha256> [--dry-run]`: all-or-unchanged per note using maintained catalog readers (never filename guessing or fleet sweeps).
- `ks.py doctor` reports `migration-required` while path-based artifact/note identities remain—a mechanical gate on declaring a store migrated, not on historical reading, unrelated scoped writes, GUI presentation, or orchestration acceptance.
