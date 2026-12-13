# Artifact presentation metadata

Current Catalog v17 (`active-catalog.json` / `artifact-family-catalog-v17.yaml`) retains optional presentation metadata across `outline-specification-v4`, `specification-v4`, `plan-v2`, `phase-v4`, `task-v6`, and `task-plan-v4` (preserving read-only compatibility for prior extension schemas under `read_variants`). These fields add optional navigation descriptions, not execution or lifecycle state. Released schemas/catalogs (archived under `contract/legacy/`) and historical records stay intact.

## Repository involvement

Outline, specification, root-plan, phase, task and task-plan accept optional
`repository_ids: [<portable source-member ID>, ...]`. Missing means undeclared;
`[]` explicitly means no source repository involved. The agent declares relevant
scope; do not infer it from paths, parents or workspace membership. This is
involvement, not ownership, write permission or an execution binding. Schema
validation enforces unique IDs; writers check newly declared IDs against portable
workspace members before mutation. Retained IDs remain readable after a member
disappears. Ordinary repairs preserve omitted metadata; explicit empty lists clear it.

Labels are excluded from plan/task semantic authority projections. They change no
obligation, source target, dependency evidence, review or acceptance. Ordinary
writer qualification stays in place; controllers assess semantic impact without
automatic rereview. No backfill or workspace migration is required.

## Lightweight navigation

Task-plans also accept these optional semantic-input fields:

```yaml
related_artifacts:
  - type: implementation-review
    id: review-example
    bindings: {plan: plan-example}
products:
  - repository_id: toolkit
    path: src/example.py
  - repository_id: toolkit
    path: README.md
    commit: 0123456789abcdef0123456789abcdef01234567
```

`related_artifacts` reuses typed `{type,id,bindings?}` references for canonical
orchestration families. Supply exact plan/phase/task/source_spec namespaces when
required by that family. Target existence is not a write gate: readers admit an
exact current target or report unavailable. Links neither require full results/
reviews, imply acceptance nor create children for automatic archive movement.

Product paths are exact canonical repository-relative files: no absolute,
parent/dot/empty segment, drive, backslash, control-character or glob syntax.
The optional commit is a full lowercase 40-character Git ID. Without it the
link denotes current working content; with it viewers use exact historical Git
admission and never substitute current content. Missing targets/objects remain
unavailable. A link does not retain a commit, promise squash/rebase durability,
create a file or authorize repository access.

Retained task-plans are presented alongside specification-level roots with an
explicit family, without counting them as specifications or inventing phases/
tasks. Existing source-spec navigation, outcomes and legacy Markdown reads remain
available. Detail/viewer reads stay demand-driven, bounded and freshly admitted.
Ordinary CLI and workflows need no external viewer, new prerequisite or acceptance record.
