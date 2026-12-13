# Accepted Task Result (`accepted-task-result-v4` Current / `v3` Historical)

Under Catalog v17 (`active-catalog.json` / `artifact-family-catalog-v17.yaml`), current writes emit `accepted-task-result-v4.schema.json` (`schema_version: 4`), retiring duplicate top-level `product_sha256` and `knowledge_action` aliases in favor of canonical nested `product_identity.sha256` and `knowledge_disposition.action` (indexes still project both fields from nested paths). `accepted-task-result-v3.schema.json` (and historical v1/v2 records) remain readable under `read_variants` without migration or backfill.

Writer-owned optional nullable UTC timestamp observations (introduced in v3 and retained in v4):

- `started_at` is the exact current task execution binding's recorded creation timestamp, an estimate of task start. The writer reads the first observation of that binding's current ownership, including a fresh binding after an authorized amendment. A missing binding or usable timestamp yields null; it never prevents acceptance. No specification date, task date or historical worker activity supplies a fallback.
- `accepted_at` is the native acceptance writer's UTC clock. An active bookkeeping rewrite with the same `product_identity` preserves its recorded acceptance and start observations, including null or absent observations. Unknown observations in old records remain unknown. A changed accepted product identity records its new acceptance instant and current binding start.

Both observations are writer-owned structural fields and cannot be supplied as semantic input or edited through a scaffold. They are optional observations, not acceptance authority, CPU time, active-worker time or timing accuracy requirements. Consumers may label `accepted_at - started_at` as an estimated wall-clock elapsed duration including waits and reviews. Missing, invalid or negative observations make that estimate unavailable rather than making the product fail.

Task-authority dependency identity uses the exact existing stored digest for version 1 and 2 records. Version 3 and 4 records use canonical accepted-record serialization excluding `started_at` and `accepted_at`. Every other field remains in that dependency projection. Exact accepted-record references continue to use canonical stored byte digests, so observation edits remain visible to reference-integrity checks without staling a dependent task's semantic authority.

Existing acceptance, review, binding, path and lifecycle checks remain in their existing owners. The schema introduces no telemetry, attempt ledger, historical reconstruction, backfill, migration, routing change or new acceptance gate.
