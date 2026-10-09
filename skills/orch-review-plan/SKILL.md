---
name: orch-review-plan
description: Give independent product advice, record controller acceptance, or audit final closure. Excludes routine fixture progress; reviewers do not control scope or acceptance.
---

# Review WorkBundle Implementation and Closure

Product review and final closure are different judgments. Use `orch-artifact-authoring` and the respective canonical writers: `write-implementation-review`, `write-accepted-task-result`, and `write-final-workflow-review`. Never directly edit canonical files or retain active revision copies. Separate target write effects from stale sibling indexes; route each sibling to its owner. Writer success is not acceptance.

## Implementation review

Build the exact target through `build-implementation-review-candidate`: commit mode uses `--candidate-commit`; worktree mode uses `--base-commit`. Persisted `target.base_commit` is unchanged. Scaffolds and ID conventions from the shared workflow supply structure, not judgment.

A reviewer distinct from the implementor assesses the frozen product against the complete current task authority closure: named specification obligations, applicable root/phase authority, task/dependencies, accepted dependency results, connected interfaces/ownership, edge behavior, and capable observations. Integrated review covers every planned feature and acceptance obligation.

The controller determines the impact of a product, authority, or oracle change. Review its complete affected closure, not just changed lines, while preserving unaffected advice and acceptance. Routine fixture or bookkeeping changes with unchanged product meaning and valid observations do not themselves demand another review. A corrected false pass does invalidate its affected claim. Follow `verification-evidence-before-claim`; never relabel stale canonical bindings as current.

Give advisory `accept`, `repair`, or `blocked` findings from product correctness in the current `implementation-review-v3`. Its `authority_identity` binds task scope to the task closure and integrated scope to the plan tree. Supporting-state defects are not product findings unless the product becomes ambiguous, unsafe, inaccessible, or unreviewable.

## Accepted continuation

The controller assesses advice against user purpose, accepted authority, product, and observations. Acceptance uses one `accepted-task-result-v2` with exact executor/review references, current task-authority and product identities, validation outcomes, material defects, and knowledge disposition. Repair that active identity; consumers use it without reconstructing history.

## Final workflow review

One distinct auditor advises on coverage, accepted decisions, current tests, material defects, knowledge follow-up, repository facts, and archive readiness—not another code review or validation replay. The controller records its closure decision in one `final-workflow-review-v1`. Finalization checks references, lifecycle, clean baselines, destinations, indexes, and binding release; delivery remains separately authorized.

## Self-check

- [ ] Exact candidate and required canonical identities are current; no direct canonical edits occurred.
- [ ] Review covers the complete relevant authority, not textual delta or unrelated workflow history.
- [ ] Genuine product/oracle changes were reassessed; unaffected valid work was preserved.
- [ ] Independent advice informs controller acceptance, never automatic rejection or approval.
- [ ] Final audit and mechanical finalization do not repeat product review or invent a verdict.
