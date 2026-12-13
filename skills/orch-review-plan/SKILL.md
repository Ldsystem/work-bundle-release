---
name: orch-review-plan
description: Give independent product advice, record controller acceptance, or audit final closure. Excludes routine fixture progress; reviewers do not control scope or acceptance.
---

# Review WorkBundle Implementation and Closure

Product review and final closure are distinct judgments. Follow `orch-artifact-authoring` and `bottom-up-composition-and-closure`, using canonical writers (`write-implementation-review`, `write-accepted-task-result`, `write-final-workflow-review`, `finalize-reviewed-plan`, `settle-lightweight-stage`, `finalize-outline`; `--content-file -` reads stdin). Never hand-edit canonical files or keep active revision copies; writer success is not acceptance.

Run `orch.py guide execution-and-review` for exact CLI flags and Catalog v17 schema ASTs. Contract reference: `references/assets/orchestration/contract/final-workflow-review-v2.md`.

## Implementation Review

1. Freeze the review target via `orch.py build-implementation-review-candidate` (`--candidate-commit` for commit mode; `--base-commit` for worktree mode).
2. A distinct reviewer evaluates the frozen product bottom-up against complete current authority closure: task `implementation_flow` outputs/seams (`inputs[].from`, `outputs[]`, outline `CTR-*`/`MOD-*` fences, exact-pinned `accepted_dependencies`), spec obligations, slice-relevant decisions, root/phase authority, edge behavior, and capable observations. Integrated review proves whole-scope closure against `business_flow` targets (`business_target_ids`) and `gaps` (`gap_ids`).
3. For product, authority, or oracle changes, review complete affected closure (not changed lines only) while preserving unaffected acceptance. Routine fixture/bookkeeping edits with valid observations need no extra review; a corrected false pass invalidates its claim. Never relabel stale bindings as current.
4. Record advisory `accept`, `repair`, or `blocked` findings in `implementation-review-v4` (nested `target.sha256`, no top-level `target_sha256` alias; task scope binds to task closure; integrated scope binds to plan tree). Supporting-state issues are product findings only if they make the product ambiguous, unsafe, inaccessible, or unreviewable.
5. **Carrier-aware flow authority & hash stability**: preserve explicit YAML `AUTH-NNN` IDs and global authority. Assess `business_flow` targets/gaps and `implementation_flow` seams distinctly; graph shapes, task counts, or `source_node_ids` never prove fulfillment. Review hashes bind slice decisions, selected `inputs[].from`/`outputs[]` ports, and task-bound outline `CTR-*`/stage rules (preserving historical compatibility); presentation/trace edits and auto-derived sibling `files.forbidden` keep authority identity stable, while normative obligation/decision/contract edits require affected-closure assessment.

## Accepted Continuation

Controller assesses independent advice against purpose, authority, product, and observations, recording acceptance in one `accepted-task-result-v4` (nested `product_identity.sha256`, `knowledge_disposition.action`, exact executor/review refs, task-authority identity, validations, material defects). Repair that active identity in place.

## Final Workflow Review & Standalone Closure

- One distinct auditor advises on coverage, decisions, tests, material defects, knowledge follow-up, semantic-model reconciliation, repo facts, and archive readiness. Controller records closure in one `final-workflow-review-v3` (schema-required `semantic_model_disposition`, nested `candidate_identity.sha256`, `repository_finalization.repositories: []` allowed for repo-less plans with zero non-released source bindings). When `.work-bundle/semantic/` is missing on coordinated closure, bootstrap via `orch.py write-semantic-model`; when existing models are affected, reconcile via `orch.py amend-semantic-model` before closing (`amended`, or `not-needed` only when unaffected).
- Authorized finalization includes scoped local commits and integration into the nonprotected working branch (`rule-work-bundle-repository-boundary`). Requested PRs publish the working head; protected/release merges need separate authorization.
- Controller declares disposition before archival; keep planned tasks and partial/blocked results as history. Standalone spec archival settles draft disposition first (`superseded` for retired intent); terminal supersession uses `orch.py set-spec-status --id <id> --status superseded`.
- Run `orch.py finalize-reviewed-plan` after controller closure and scoped commits: it preflights resources, integrates committed scope before release, cleans eligible owned worktrees/branches, emits a non-blocking `semantic_model_observation` if `required` remains unamended, archives source spec (unless shared by another active plan), plan tree, and bound results/reviews, and prunes emptied active dirs plus released staging (preserving `completion-provenance-v1.json`). Never delete/move canonical records; settle other resources via `rule-work-bundle-lifecycle-authority`.

## Grouped Outline Settlement & Closure

- **Lightweight outline stage**: assess direct advice against stage product and `task-plan-v4` (bound via `outline-specification-v4` `stage.task_plan_id` or optional spec), bootstrap/reconcile `.work-bundle/semantic/`, then run `orch.py settle-lightweight-stage` (retains plan and observations; no full review record or Git-clean gate).
- **Full outline stage**:
  1. Assess integrated advice against the stage spec; accepted scope requires safe `delivery` ref, instructions, observable result, and limitations (`null` allowed for stopped scope). Reconcile settled cross-stage `CTR-*` changes via `orch.py write-outline`.
  2. Write `final-workflow-review-v3` and run `finalize-reviewed-plan` (integrates before release and row final ref; cleans eligible checkouts/branches; reports `settled-retained` while grouped records stay active). Pending approved knowledge return never vetoes continuation.
  3. Earlier-stage changes repair in place, reopen only the affected row (`selected`/closure null), review affected closure, and refresh its final ref. Resuming released tasks needs fresh binding renewal.
  4. At controller-declared outline closure, run `orch.py finalize-outline` consuming latest full refs, light settlements, direct `task_plan_id` plans, omissions, and grouped descendants without replaying old HEAD/tests, pruning released staging for finalized plans. Resolve knowledge once through its owner.

## Runtime Rules

- `bottom-up-composition-and-closure`: `rules/bottom-up-composition-and-closure.md`
- `orch-artifact-authoring`: `rules/orchestration/orch-artifact-authoring.md`
- `orch-handoff-required`: `rules/orchestration/orch-handoff-required.md`
- `orch-orchestration-boundary`: `rules/orchestration/orch-orchestration-boundary.md`
- `orch-bounded-closure`: `rules/orchestration/orch-bounded-closure.md` (bounded/forced closure)

## Self-check

- [ ] Candidate and carrier-aware authority identities are current; no direct canonical edits occurred.
- [ ] Bottom-up `implementation_flow` seams and integrated `business_flow` targets/gaps were verified across affected closure; unaffected valid work preserved.
- [ ] Independent advice informed controller acceptance; owning script archived closed scope and settled local commits/resources cleanly.
