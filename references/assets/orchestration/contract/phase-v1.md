# Phase v1 semantic contract

The `phase` family is schema-owned YAML. Supply semantic YAML to `write-phase`; the store injects `artifact_type`, `schema_version: 1`, `id`, `plan_id`, `name`, `status: planned`, `date_created`, and `last_updated` and writes the canonical `.phase.yaml` path. The maintained family catalog selects the released reader for stored records.

Use `scaffold --family phase-v1 --plan-id <plan-id> --phase-id <phase-id>` for current ordinary phase input. The released phase-v2 schema remains a reader for stored v1/v2 records; current authoring uses the v1 semantic fields below.

Semantic input requires `order`, `source_ids`, `depends_on`, `task_index`, `barriers`, `validation`, `completion_criteria`, `allocated_rules`, and `allocated_skills`.

A phase coordinates an evidenced dependency, contract-stabilization, convergence, or coherent capability boundary. Its completion criteria identify the accepted intermediate outputs and capable validation needed at that boundary. Use one default phase when no useful split exists. Do not optimize task or phase cardinality; weigh execution, context, coordination, validation, review, and repair cost.

Task ordering and dependencies must agree with `task_index`. Overlapping write paths require strict dependency order and the predecessor's canonical accepted result before successor execution. Contract-decoupled parallel work uses a stable existing or task-produced boundary and identifies participants, readiness evidence, release conditions, forbidden sibling validation, and the convergence owner where applicable. Place joint validation at convergence and work sequentially while the shared boundary is unsettled.

Responsibilities assign ownership; tasks remain coherent bounded execution packets. When execution proves material under-decomposition, reslice only the affected unaccepted authority region. Validation sufficiency, phase completion, and acceptance remain controller judgments informed by independent advice; scripts check declared shape, bindings, and graph invariants.

Optional `repository_ids` describe involved source members; see [Artifact presentation metadata](artifact-presentation-v1.md). Current compatible extension schemas preserve existing serialized versions and do not require historical backfill.
