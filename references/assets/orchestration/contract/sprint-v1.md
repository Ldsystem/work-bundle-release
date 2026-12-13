# Sprint v1

Schema: `sprint-v1.schema.json`; registered in Catalog v17 (`active-catalog.json` / `artifact-family-catalog-v17.yaml`).
Canonical YAML: `.work-bundle/orchestration/sprint/{active|archived}/{id}.sprint.yaml`.

Semantic payload requires `title`, `goal`, `status: planned|active|closed` and `members` (empty permitted). Optional ISO `start_date` / `end_date` must be ordered when both occur.

Each member contains `type: agenda|specification|outline-specification`, `id` and optional empty `bindings`. Preserve user-supplied member order. Duplicate typed identities refuse; the same record may belong to different sprints. Current members must resolve in the same workspace before writing; later unavailable references remain explicit read observations.

Scripts own artifact_type, schema_version, sprint-* id, workspace_id, date_created, last_updated and placement. `write-sprint` takes semantic input (`--content-file -` reads stdin); replacements require exact current digest. `get-sprint`, bounded `list-sprints` and `index-sprints` use canonical state and disposable projections. `archive-sprint` requires caller-supplied closed state/current digest and moves only this grouping.

Sprint grouping is optional presentation/planning context, not a dependency DAG, phase or acceptance authority. Closing, editing, archiving or deleting an index never changes member content, qualification or retained acceptance. Specifications remain independent execution roots; missing grouping cannot block ordinary orchestration.
