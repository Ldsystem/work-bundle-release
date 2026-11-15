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

## Flow authority and navigation

Use the normalized source reader for supported Markdown/YAML; preserve explicit YAML AUTH IDs and complete allocated/applicable global authority. Assess expected business contracts, supplied observations/gaps and proposed solution actions as distinct meanings. Missing observations do not establish a defect; task counts, output names and valid graph/schema shapes do not establish fulfillment. `source_node_ids` and reverse task maps are traceability only, with no spec backlinks. Presentation-only labels/layout and trace changes preserve authority identity, while normative changes require existing affected-closure assessment. Model context cannot silently broaden an accepted specification. Preserve historical records/review hashes; selected conversion never forces pinned records through reacceptance or adds per-node review.

## Accepted continuation

The controller assesses advice against user purpose, accepted authority, product, and observations. Acceptance uses one `accepted-task-result-v3` with exact executor/review references, current task-authority and product identities, validation outcomes, material defects, and knowledge disposition. Repair that active identity; consumers use it without reconstructing history. Supported v1/v2 reads remain unchanged. Optional writer-owned UTC `started_at`/`accepted_at` observations are unavailable when missing and never gate acceptance.

## Final workflow review

One distinct auditor advises on coverage, accepted decisions, relevant current tests, material defects, knowledge follow-up, repository facts, and archive readiness. The controller records its closure decision in one `final-workflow-review-v2`. Load `references/assets/orchestration/contract/final-workflow-review-v2.md` for its fields and lifecycle; its explicit final-v1 branch preserves existing reads. Standalone finalization retains its current baseline, archive-ready and knowledge-return requirements. User-authorized finalization includes scoped local commits and necessary integration into the declared nonprotected working branch under `rule-work-bundle-repository-boundary`. A requested PR includes directed publication of the integrated working head toward its release target; protected/release merges, unrelated publication, release and installation need separate direction.

## Grouped settlement and closure

The controller declares the scope’s final disposition before archival; scripts check the existing family-specific status/closure, not a universal status list. Keep planned tasks and partial/blocked results unchanged as history. For direct standalone spec archival, resolve draft disposition first (`superseded` for retired intent); verified qualification alone is not implementation acceptance. Explicit supersession of an archived spec uses `set-spec-status --id <id> --status superseded` for terminal metadata only, without unarchiving, content edits, acceptance changes or another review.

Run `finalize-reviewed-plan` after controller-declared standalone closure and necessary scoped implementation commits. It preflights exact bound resources and integrates committed scope into the persistent working branch before archive and binding release, then cleans eligible exact owned checkout/branch resources. It archives the source specification, plan/phase/task files and every plan-bound result/review, including unaccepted or superseded evidence; a spec consumed by another active plan remains active. Retain these records through their owner; never replace archive with deletion/manual moves or purge old records. Report concrete retained/partial runtime limits. A pending PR alone does not prevent cleanup; an already-archived plan/final-review retry is retention-only with no fresh integration or product replay.

Finalization also settles the completed work's other owned temporary resources under `rule-work-bundle-lifecycle-authority` through their existing owners; see `orch-execute-plan`. Existing reasons/repository facts or the completion response carry actual cleanup and retained limits. No additional audit, retention record, schema field or product requalification is required for that disposition.

For an explicitly selected v2 lightweight stage, assess direct advice against the complete current stage product and ordinary spec, then use `settle-lightweight-stage` for the supplied inline outcome. It needs no implementation/final review record, separate final auditor or Git-clean gate. Retain its canonical task-plan and real observations, with no plan-digest acceptance prerequisite or backfill requirement for historical inline settlements. Material repair may need fresh affected-closure advice; unchanged observations stay valid. The steps below retain the full-stage procedure and shared group closure.

1. Assess the stage's normal integrated advice and actual result against its concrete specification. Record accepted/stopped scope; accepted scope requires safe `delivery` reference, instructions, observable result and limitations, while stopped scope may use null. No mandatory phase snapshot, bridge, runner or delivery-task class is implied.
2. Use the final writer and `finalize-reviewed-plan`: exact bound committed scope integrates before binding release and the row's final reference; eligible exact owned checkout/branch cleanup follows canonical settlement. Report `settled-retained`: grouped records stay active. Pending/blocked approved knowledge return remains owned follow-up and does not veto acceptance, safe release or already-authorized continuation. Direct/lightweight paths use the same dependency order through already-owned resource identities without full artifacts; see `orch-execute-plan`.
3. If active earlier scope changes, route in-place repair to its first current owner. Reopen only the affected completion claim as selected/closure null, review the complete affected closure and refresh its final reference after acceptance. Resume an old released task only through exact fresh binding renewal; preserve unaffected acceptance.
4. At controller-declared completed/stopped outline closure, consume latest exact full references or inline light settlements, explicit omissions and all actual canonical grouped descendants through `finalize-outline`, including unaccepted/superseded records. Do not replay old source HEAD, task reviews or tests. Resolve knowledge once through its approved owner with completed/not-needed return or truthful deferred disposition; add no group review artifact or product gate.

A started stage that is stopped records blocked/stopped with actual accepted references, exact missing coverage, unresolved claims and a reason; it never fabricates acceptance. An unstarted omission may have no closure. Safe release respects live execution/repair ownership.

## Self-check

- [ ] Exact candidate and required canonical identities are current; no direct canonical edits occurred.
- [ ] Review covers the complete relevant authority, not textual delta or unrelated workflow history.
- [ ] Genuine product/oracle changes were reassessed; unaffected valid work was preserved.
- [ ] Independent advice informs controller acceptance, never automatic rejection or approval.
- [ ] Final audit and mechanical finalization do not repeat product review or invent a verdict.
- [ ] Stage settlement, grouped archive and standalone archive are distinguished; delivery is safe and accepted milestones remain amendable while active.
- [ ] The owning script archived the complete closed scope, retained pending/grouped records, and preserved all specifications, plan files and evidence.
- [ ] Authorized finalization persisted scoped source/control-plane changes in local commits, or reported an explicit no-commit instruction, operation-policy restriction or concrete limitation; remote actions were separately authorized.
