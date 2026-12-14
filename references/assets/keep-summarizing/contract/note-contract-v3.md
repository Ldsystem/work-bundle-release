# Durable Note v3

Current note writes emit `schema_version: 3` validated against [note-contract-v3.schema.json](note-contract-v3.schema.json) with `embedding: {include: true|false}`. Historical `schema_version: 2` ([note-contract-v2.schema.json](note-contract-v2.schema.json)) and unversioned v1 notes remain readable without silent rewrites; unsupported versions refuse. Run `ks.py guide mutate-knowledge` or `ks.py guide migrate-references` for exact CLI flags and schema ASTs.

## Embedding & Index Controls

- `embedding.include` (`true` or `false`) controls whether the note enters the derived vector index (`knowledge_chunk_vec`); notes with `embedding.include: false` remain searchable via SQLite FTS5 lexical recall.
- Context packs (`context-packs/*.md`) are excluded from SQLite note and vector indexes.

## Evidence Identity

- Orchestration references use exact catalog family + canonical ID (`type`, `id`) plus required locator namespace bindings (`plan`/`phase` for `task`; none for `specification`/`root-plan`). `source_note` uses a canonical note ID. Never store lifecycle `state` or resolved paths in orchestration/note references; archival changes transient resolution, not note bytes.
- Only genuine file evidence (`source_code`, `deployment_record`, `delivery_record`, `runtime_observation`) retains a protected workspace-relative `path` (never disguise orchestration artifacts as files; reference metadata never grants GUI file admission).

## Writes, Migration & Doctor

- Add/alter/remove references by passing the **complete resulting `evidence` array** through `ks.py mutate-knowledge`. New/replaced entries must resolve to valid targets; exact unchanged unavailable entries may survive unrelated scoped edits.
- `effect: deprecate` permits `superseded_by: []` when retiring a note without a replacement; `effect: supersede` requires at least one replacement note ID in `superseded_by`.
- Explicitly selected legacy conversion uses `ks.py migrate-references` (`--note <path> --expected-digest <sha256>`, `--notes <path>...`, or `--all`, with optional `--allow-partial` and `--dry-run`). Strict all-or-unchanged per note is the default; `--allow-partial` opts into converting resolvable references while preserving and reporting unresolved diagnostics.
- `ks.py doctor` reports `migration-required` while path-based artifact/note identities remain and reports stale or missing derived indexes via `inspect_index_freshness`.
