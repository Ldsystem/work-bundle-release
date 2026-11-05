# Task v3 semantic contract

The current `task` family is schema-owned YAML selected by current `artifact-family-catalog-v14.yaml`. Supply semantic YAML to `write-task`; the store injects `artifact_type`, `schema_version`, `id`, `plan_id`, `phase_id`, `name`, `status: planned`, `date_created`, and `last_updated` and writes the canonical `.task.yaml` path. The v3 schema keeps exact v2 records readable while current writes emit only schema version 3.

Semantic input requires:

```yaml
order: 1
task_type: implementation
source_ids: [REQ-001A, AC-001]
source_obligations:
  - source_id: REQ-001A
    semantic: <complete allocated requirement meaning>
  - source_id: AC-001
    semantic: <complete allocated acceptance meaning>
truth_basis:
  purpose: <bounded outcome>
  as_is_evidence: [<exact current evidence>]
  decision_authority: [none-relevant]
  expected_delta: [<observable result>]
  conflict_status: clear
depends_on: []
source_files: [path/to/source.py]
target_files: [path/to/source.py]
target_symbols: [module.symbol]
interfaces: {consumes: [API-001], produces: [], external_targets: []}
steps: [<concrete action>]
validation:
  - id: VAL-001
    kind: process
    process:
      argv: [python3, -m, pytest, -q, path/to/test.py]
      repository_id: work-bundle-main
      working_directory: .
      timeout_seconds: 300
    proves: [AC-001]
    expected: passed
    invariant_ids: [INV-001]
    capability_reason: <why this oracle is capable>
evidence_capability:
  result: mapped
  reason: <why validation applies>
  invariants:
    - id: INV-001
      source_ids: [AC-001]
      invariant: <observable claim>
      boundary: component
      oracle: VAL-001
      capability_reason: <why the boundary and oracle are sufficient>
      freshness: current_task_batch
      task_id: task-001
      evidence_ids: [VAL-001]
      closure_result: pending
completion_criteria: [<measurable criterion>]
methodology: {primary: <selected-method>, required_skills: []}
executor_profile: {capability: judgment, context_mode: compiled-brief, review_capability: judgment}
acceptance_review: {required: false, reviewer_independent: false, verdict: pending, reviewed_head: '', findings: []}
allocated_rules: []
allocated_skills: []
handoff_contract: executor-result-v2
```

`source_obligations` is required and binds every `source_ids` entry exactly once to a non-empty `semantic` value. The task scaffold fills known values from its resolved source context into this editable input. The existing source-unit extractor recognizes headings, list bullets and table first cells containing named IDs, plus ordered authority aliases from `source_knowledge`. Carry each allocated unit's complete meaning; the compiler consumes this task-local snapshot rather than reparsing the specification body. The author remains responsible for semantic completeness and allocation.

Every current `kind: process` validation requires its canonical `id` and one closed `process` descriptor. `argv` is an argument vector, not shell text; repository, working directory, and timeout bind the target and bound. Inspection uses its named `mechanism` instead. Select `tdd`, `systematic-debugging`, `direct`, or `loop-coding` and only applicable required skills; the template does not select a method for the agent.

`interfaces.external_targets` is the only current task authority for effects outside the declared repository. Each closed row carries exactly `target_id`, `permitted_actions`, and `purpose`; permitted actions are closed to `configure`, `start`, `readiness`, `stop`, and `run`. Every affected task declares its targets; an empty array declares none.

`decision_authority` is semantically distinct from generic `source_ids`. Use `none-relevant` only when the verified specification carries no accepted authority, otherwise use its ordered `AUTH-NNN` aliases; the compiler resolves `AUTH-NNN: <carried constraint>`. A conflict status of `escalate` routes `decision-blocked`. `EXC-*`, rejected, deferred, candidate, background, blocked, or superseded authority never enters executor briefs.

Use `no_validation_bearing_obligation` only with a non-empty reason and no invariants. Otherwise every validation-bearing obligation has a task-owned invariant, `capability_reason`, `freshness`, and a capable oracle. Exact suffixed IDs such as `REQ-001A` remain intact.

The compiler validates canonical family, parent bindings, source IDs, dependencies, safe exact scope, structured validation, and authority aliases. It does not decide semantic completeness, appropriate decomposition, evidence sufficiency, or acceptance. Independent advice informs the controller’s judgment against accepted authority and the actual product.

Each task is a coherent bounded execution packet: its source neighborhood, deliverable, capable local validation, review boundary, and repair frontier should let one executor implement and verify the result without unfinished sibling work. A production responsibility may contain several dependency-ordered tasks under one production owner; `depends_on` alone does not prove distinct packets. Keep work together when an intermediate state would be unstable or unreviewable. When ordered tasks reuse a target file, strict dependency order and the predecessor's canonical accepted result are required before successor execution; unordered overlap is rejected. Existing source IDs, interfaces, dependencies, validation, and accepted handoffs express this without a new schema field or contract artifact. A distinct reviewer assesses packet coherence in the existing full-plan or affected-closure review; the controller/orchestrator owns qualification.

Task authority follows the task and its directed dependency closure. In root and phase allocations, explicit task selectors take precedence over phase, source or validation-ID fallback; a shared allocation projects only the applicable members. A connected peer contributes its overlapping write paths and shared interface declarations, not its private paths, unrelated requirements or other interfaces. Shared source IDs alone do not make a peer a dependency. Allocate each governing specification requirement or interface decision to the task or its dependency closure; genuinely global policy remains global. Identity checks report freshness, not semantic acceptance, and do not rewrite historical reviews or accepted results.

Optional `repository_ids` describe involved source members; see [Artifact presentation metadata](artifact-presentation-v1.md). Current compatible extension schemas preserve existing serialized versions and do not require historical backfill.
