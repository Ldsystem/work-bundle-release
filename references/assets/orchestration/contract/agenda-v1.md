# Agenda v1

Schema: `agenda-v1.schema.json`; registered in Catalog v17 (`active-catalog.json` / `artifact-family-catalog-v17.yaml`).
Canonical YAML: `.work-bundle/orchestration/agenda/{active|archived}/{id}.agenda.yaml`.

Semantic payload requires `title`, `kind: decision|idea|todo`, `status: open|resolved|dismissed`, nonempty Markdown `description`, `tags`, `links` and `resolution`. Open records have null resolution; terminal records supply `{summary, closed_at}`. Optional `context: {perspective, trigger_terms}` preserves supplied classification without requiring a knowledge perspective.

Links contain `type`, `id`, optional empty `bindings` and `relation: related|source|resolution|implementation`. Types are agenda, sprint, specification, outline-specification and source_note. They resolve exact same-workspace canonical identities, including archived targets; a later broken link is an observation, not an acceptance failure.

Scripts own artifact_type, schema_version, id, workspace_id, date_created, last_updated and canonical placement. New IDs are agenda-*; selected watchpoint migration preserves safe oq-* IDs. Released schemas are immutable. Callers submit semantic input (`--content-file -` reads stdin), not complete canonical copies.

`write-agenda` creates or updates in place; replacement requires the exact current digest. `get-agenda` and bounded `list-agendas` read canonical records and report reference/invalid-candidate observations. `archive-agenda` consumes caller intent, terminal state and current digest; it moves only the selected record. `index-agendas` regenerates its JSONL projection. Applied writes and stale indexes are reported separately. `orch.py doctor` reports active agendas carrying terminal status (`resolved`/`dismissed`) as read-only hygiene findings.

Agendas express supplied planning outcomes, never executable qualification, task acceptance or a required step before implementation. Selected migration belongs to its explicit transfer command, not ordinary capture.
