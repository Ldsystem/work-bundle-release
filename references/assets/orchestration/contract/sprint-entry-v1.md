# Sprint entry v1

`sprint-entry-v1.schema.json` owns the closed record. `append-sprint-entry`
accepts only semantic fields: `kind` (`comment`, `summary`, `progress`), literal
Markdown `text`, `target`, and optional `sprint_id`, `author`, `observed_at`,
`display_status`, `references`. The script supplies version 1, `entry-*` ID,
workspace identity and UTC `recorded_at`. Supplied author/status/prose are
annotations, not authentication, semantic diagnoses or completion verdicts.

Targets are `{type: workspace}`, `{type: activity, key, label?}`,
`{type: artifact, reference}`, or `{type: stage, outline, stage_id}`. References
use exact `type`, `id`, and catalog-owned locator `bindings` where required:
agenda, sprint, specification, outline-specification, root-plan, phase or task.
Stage ownership and current references resolve before append. Later missing
targets are read observations; history never substitutes for canonical facts.

Limits: text 16 KiB UTF-8; complete canonical JSON 32 KiB UTF-8; activity key
256 characters; display status 64; labels 160; at most 32 unique source
references. `observed_at` requires a timezone. A correction/summary is another
authored entry, not an edit to acceptance or an automatic lossy summary.
