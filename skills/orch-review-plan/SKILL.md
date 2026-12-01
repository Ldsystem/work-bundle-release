---
name: orch-review-plan
description: Give independent product advice, record controller acceptance, or audit final closure. Excludes routine fixture progress; reviewers do not control scope or acceptance.
---

# Review WorkBundle Implementation and Closure

Product review and final closure are distinct judgments. Follow `orch-artifact-authoring` and use canonical writers (`write-implementation-review`, `write-accepted-task-result`, `write-final-workflow-review`, `finalize-reviewed-plan`, `settle-lightweight-stage`, `finalize-outline`). Never hand-edit canonical files or keep active revision copies; writer success is not acceptance.

Run `orch.py guide execution-and-review` for exact CLI flags and schema ASTs. Contract reference: `references/assets/orchestration/contract/final-workflow-review-v2.md`.

## Implementation Review

1. Freeze the exact review target via `orch.py build-implementation-review-candidate` (`--candidate-commit` for commit mode; `--base-commit` for worktree mode).
2. A reviewer distinct from the implementor evaluates the frozen product against the complete current authority closure: named spec obligations, root/phase authority, task/dependencies, accepted dependency results, connected interfaces/ownership, edge behavior, and capable observations. Integrated review covers every planned feature and acceptance obligation.
3. For product, authority, or oracle changes, review the complete affected closure (not changed lines only) while preserving unaffected advice/acceptance. Routine fixture/bookkeeping changes with unchanged product meaning and valid observations need no extra review; a corrected false pass invalidates its affected claim. Never relabel stale bindings as current.
4. Record advisory `accept`, `repair`, or `blocked` findings in `implementation-review-v3` (task scope binds to task closure; integrated scope binds to plan tree). Supporting-state issues are product findings only if they make the product ambiguous, unsafe, inaccessible, or unreviewable.
5. **Flow authority**: preserve explicit YAML `AUTH-NNN` IDs and global authority. Assess business contracts, observations/gaps, and solution actions distinctly; graph shapes, task counts, or `source_node_ids` traceability do not establish fulfillment. Presentation/trace changes preserve authority identity; normative changes require affected-closure assessment.

## Accepted Continuation

The controller assesses independent advice against user purpose, accepted authority, product, and observations, recording acceptance in one `accepted-task-result-v3` (exact executor/review refs, current task-authority and product identities, validation outcomes, material defects, knowledge disposition). Repair that active identity in place.

## Final Workflow Review & Standalone Closure

- One distinct auditor advises on coverage, accepted decisions, current tests, material defects, knowledge follow-up, semantic-model reconciliation, repository facts, and archive readiness. Controller records closure in one `final-workflow-review-v2` (including `semantic_model_disposition`). When `.work-bundle/semantic/` exists and accepted work adds, materially alters, or retires a modeled capability, component, or boundary, reconcile affected nodes/relations and `basis.repository_revisions` via `orch.py amend-semantic-model` before closing (marking `amended`, or `not-needed` when no model or architectural change applies).
- User-authorized finalization includes scoped local commits and integration into the declared nonprotected working branch (`rule-work-bundle-repository-boundary`). A requested PR authorizes directed head publication toward its release target; protected/release merges and unrelated remote actions need separate authorization.
- Controller declares final disposition before archival; keep planned tasks and partial/blocked results unchanged as history. Direct standalone spec archival resolves draft disposition first (`superseded` for retired intent); explicit supersession of an archived spec uses `orch.py set-spec-status --id <id> --status superseded` for terminal metadata only.
- Run `orch.py finalize-reviewed-plan` after controller closure and scoped commits: it preflights bound resources, integrates committed scope before archive/binding release, cleans eligible owned worktrees/branches, emits a non-blocking `semantic_model_observation` if `semantic_model_disposition: required` remains unamended, and archives the source spec (unless consumed by another active plan), plan/phase/task files, and all plan-bound results/reviews. Never replace archival with deletion or manual moves. Settle other owned temporary resources via their owners (`rule-work-bundle-lifecycle-authority`).

## Grouped Outline Settlement & Closure

- **v2 lightweight stage**: assess direct advice against the stage product and ordinary spec, reconcile any affected `.work-bundle/semantic/` model via `orch.py amend-semantic-model`, then run `orch.py settle-lightweight-stage` (retains canonical task-plan and observations; no full review record or Git-clean gate).
- **Full outline stage**:
  1. Assess integrated advice against the stage spec; accepted scope requires safe `delivery` ref, instructions, observable result, and limitations (`null` allowed for stopped scope).
  2. Write `final-workflow-review-v2` and run `finalize-reviewed-plan` (integrates before release and row final ref; cleans eligible checkouts/branches; reports `settled-retained` while grouped records stay active). Pending approved knowledge return does not veto acceptance or authorized continuation.
  3. Active earlier-stage changes route in-place repair to the owning spec/plan, reopen only the affected row (`selected`/closure null), review complete affected closure, and refresh its final ref. Resuming a released task requires fresh binding renewal.
  4. At controller-declared outline closure, run `orch.py finalize-outline` consuming latest full refs, inline light settlements, omissions, and all grouped descendants without replaying old HEAD/tests. Resolve knowledge once through its owner; stopped stages record actual coverage/blockers and never fabricate acceptance.

## Runtime Rules

- `orch-artifact-authoring`: `rules/orchestration/orch-artifact-authoring.md`
- `orch-handoff-required`: `rules/orchestration/orch-handoff-required.md`
- `orch-orchestration-boundary`: `rules/orchestration/orch-orchestration-boundary.md`
- `orch-bounded-closure`: `rules/orchestration/orch-bounded-closure.md` (when auditing or closing bounded/forced closure)

## Self-check

- [ ] Candidate and canonical identities are current; no direct canonical edits occurred.
- [ ] Review covered complete affected authority closure; unaffected valid work preserved.
- [ ] Independent advice informed controller acceptance without automatic approval/rejection.
- [ ] Owning script archived complete closed scope, preserved all evidence, and settled eligible local commits/resources cleanly.
