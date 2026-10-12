# Accepted task result v3

`accepted-task-result-v3.schema.json`, registered by `artifact-family-catalog-v11.yaml`, retains the accepted-task-result family, canonical YAML locator, bindings, lifecycle and acceptance payload. The current writer emits version 3. The schema reads supported version 1 and 2 records with their existing field restrictions; reading does not migrate or backfill records.

Version 3 adds optional nullable UTC timestamp strings:

- `started_at` is the exact current task execution binding's recorded creation timestamp, an estimate of task start. The writer reads the first observation of that binding's current ownership, including a fresh binding after an authorized amendment. A missing binding or usable timestamp yields null; it never prevents acceptance. No specification date, task date or historical worker activity supplies a fallback.
- `accepted_at` is the native acceptance writer's UTC clock. An active bookkeeping rewrite with the same `product_identity` preserves its recorded acceptance and start observations, including null or absent observations. Unknown observations in old records remain unknown. A changed accepted product identity records its new acceptance instant and current binding start.

Both observations are writer-owned structural fields and cannot be supplied as semantic input or edited through a scaffold. They are optional observations, not acceptance authority, CPU time, active-worker time or timing accuracy requirements. Consumers may label `accepted_at - started_at` as an estimated wall-clock elapsed duration including waits and reviews. Missing, invalid or negative observations make that estimate unavailable rather than making the product fail.

Task-authority dependency identity uses the exact existing stored digest for version 1 and 2 records. Only version 3 uses canonical accepted-record serialization excluding `started_at` and `accepted_at`. Every other field remains in that dependency projection. Exact accepted-record references continue to use canonical stored byte digests, so observation edits remain visible to reference-integrity checks without staling a dependent task's semantic authority.

Existing acceptance, review, binding, path and lifecycle checks remain in their existing owners. The schema introduces no telemetry, attempt ledger, historical reconstruction, backfill, migration, routing change or new acceptance gate.
