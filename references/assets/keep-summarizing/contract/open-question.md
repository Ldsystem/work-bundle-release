# Legacy knowledge watchpoints

Existing Markdown records under `open-questions/<perspective>/` remain readable
and explicitly selectable for transfer. This is a legacy data contract, not a
current authoring template. Pending decisions, ideas and todos use orchestration
agendas; specification-local Open Questions remain specification content.

Retained fields are `id`, `title`, `perspective`, `status` (`open|resolved`),
`created_at`, `updated_at`, `source_note_ids`, `trigger_terms`, `resolved_at`,
`resolved_by_note_id` and `resolution_summary`, plus literal Markdown body.
Note links are canonical IDs. Invalid or contradictory resolved records need an
agent decision; a migration does not invent missing dates or resolution prose.

`orch.py migrate-watchpoints --request-file <request>` previews an explicitly
selected transfer; `--apply` performs an authorized one. Its closed input schema
is `references/assets/orchestration/contract/watchpoint-migration-request-v1.schema.json`
relative to the resolved toolkit root. Sources/digests and selected companion
note-reference edits are explicit; output placement is owner-selected.

Transfer retains the oq ID, title, body, dates, state, context and note links.
New agenda kind is `decision`; source/resolution note links use typed identities.
It publishes the prospective valid destination/reference state before retiring
the old location. Canonical outcomes and stale disposable projections are
reported separately; unselected records and notes stay unchanged.

Use legacy list/match/index commands for unconverted records. After transfer,
read/update/resolve through the agenda owner; ordinary knowledge watchpoint
creation/update/resolution is unavailable.
