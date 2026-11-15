---
name: dev-create-task-plan
description: Create one lightweight plan for settled bounded work without an accepted execution packet, including a selected lightweight outline stage. Excludes routine task iterations.
---

# Create Task Plan

Use an accepted task packet when it already supplies sufficient scope and validation; do not create another plan or repeat its knowledge gateway. A new lightweight plan needs settled purpose, authority, expected delta, and bounded impact—not a predetermined algorithm. New unresolved architecture/API/data-model/workflow decisions, wider owners/repositories, migration/deployment outside approved effects, or parallel barriers return to full planning.

Establish the five-field Truth Basis below after repository preflight. For a new plan without already-qualified stage context, run one bounded `ks-what-is-helpful` query; carry reconciled authority or evidence-backed `none relevant`. An outline-selected lightweight stage consumes its qualified ordinary specification's carried context instead of repeating that retrieval. A material conflict stops the affected work. New as-is observations may extend evidence but cannot silently change purpose, authority, or expected delta.

Create one retained semantic YAML `task-plan-v3` (serialized 2) through `scaffold --family task-plan-v3` and `write-task-plan --title <title> --content-file <semantic-input> [--source-spec-id <exact-spec-id>]`. The native writer supplies identity/metadata and `.work-bundle/orchestration/plan/active/<id>.task-plan.yaml`; preserve that returned ID for active repairs through the same writer. A known specification is linked explicitly and stays scope authority; genuinely unbound work uses no guessed specification and stays within the authorized request and declared scope. The scaffold supplies editable semantic input, never a canonical file to copy into place. Explicit supported Markdown input remains compatibility through this same writer and family/ID namespace, without a legacy flag, forced migration or duplicate authority. Read `references/assets/orchestration/contract/task-plan-v1.md` and `semantic-flow-v1.md` for exact fields. Do not import full executor results, task-state or review-package machinery. Choose one Method from `tdd`, `systematic-debugging`, `direct`, or `loop-coding` for the actual change. TDD applies only with a useful regression oracle; when selected, ground, verify intended RED, implement/verify GREEN, then refactor and recheck affected behavior.

Use the same native worktree/navigation procedure described in `skills/orch-execute-plan/SKILL.md` when isolation is chosen. Collect/prepare a supported authorized source baseline once, carry its root/basis/query context, and inspect complete current bound-worktree/Git deltas. A local index is controller-selected, not required by this lightweight form; use existing provenance/status/terminal/owned-cleanup mechanics.

## Plan

```yaml
goal: <bounded outcome>
truth_basis:
  purpose: <why>
  as_is_evidence: [<current facts>]
  decision_authority: [<carried authority or none relevant>]
  expected_delta: [<observable change>]
  conflict_status: clear
methodology: {method: direct, capabilities: [<needed capability>]}
scope: {read: [<anchors>], write: [<exact authorized paths>], effects: [<authorized effects>]}
steps:
  - {id: step-owning-change, summary: <concrete bounded action>}
essential_checks: [<capable observation>]
stopping_conditions: [<completion or actual failure boundary>]
knowledge_disposition: {disposition: not-needed, rationale: <reason>}
outcome: null
```

Use optional interfaces, diagnostics, context and product links only when meaningful. Under an exact `source_spec_id`, embedded steps may carry `source_node_ids` and applicable `source_ids`; they consume the spec views without copies. Unbound work carries neither and needs no synthetic specification or model. Steps have stable local IDs, not task artifacts, per-step timestamps, status or acceptance gates.

## Scope and completion

For a selected v2 lightweight stage, a distinct agent advises on the complete current product and the controller assesses acceptance. Material repair receives appropriate affected-closure reassessment; add no separate plan review or final auditor. Use `settle-lightweight-stage` with compact outcome, delivery, actual observations and owned knowledge disposition in the outline row. Retain the canonical plan and its actual observations; its outcome is not another stage acceptance prerequisite. Do not create full result/review artifacts, plan-digest receipts or historical backfill for old inline settlements. The v2 outline contract owns its shape; standalone lightweight completion remains unchanged.

Record actual changes, capable observations and limitations in the same record and compact outcome through `write-task-plan --id <id> --status completed|stopped|superseded --content-file <input>`. The outcome contains summary, validation_outcomes, controller_assessment and knowledge_disposition; include advice only when actually obtained. Failed/blocked/not-run observations are truthful evidence, not a reason to fabricate success or a reviewer. The controller supplies disposition; field presence proves no product verdict. Record dates are metadata, not invented execution/acceptance times.

Read/test paths are evidence anchors; `scope.write` is the write envelope. Amend this same canonical plan through its writer with exact additional paths and evidence **before writing them** when purpose, authority, outcome, owner, and validation boundary remain unchanged. File count or earlier authorized edits do not themselves require full orchestration. Material scope/authority changes do; never expand silently.

`verification-evidence-before-claim` owns bounded checks, reuse, and stopping. Capability is a floor, not permission for unlimited investigation. Intended checks are not observed evidence.

The lightweight owner resolves one final knowledge disposition: `none` completes without a writer; other approved dispositions use their `ks-*` owner and actual canonical/projection outcome. No heavy closure record or repeated approval is required for settled follow-up.

Archive a terminal standalone task-plan through `archive-task-plan --id <id>`; the script moves its retained bytes and rebuilds the disposable index. Grouped task-plans remain with their ordinary specification until `finalize-outline`. Old runtime active/archive files are migration inputs, not another ordinary producer.

Follow `rule-work-bundle-lifecycle-authority`: archive a completed standalone ordinary specification through `set-spec-status --id <id> --status archived` only after the controller declares closure. The native operation preflights and archives its terminal light plans first; nonterminal light or active full consumers still protect the specification. Direct archival requires `verified` or `superseded`; for replaced/abandoned draft intent, explicitly set `superseded` first. The script refuses unresolved draft disposition without choosing an outcome. An already-archived spec may be explicitly marked `superseded` through the same status command without reopening execution or editing content. The archive script retains the active-consumer guard. Grouped ordinary specifications stay retained until `finalize-outline`. Do not delete plan files or canonical orchestration evidence as cleanup; archive movement belongs to scripts.

Finish user-authorized finalization by persisting the scoped source/control-plane changes in their local repositories after archive movement and projection updates. Include the actual canonical task-plan and retained orchestration outcomes in scoped control-plane commits; exclude disposable runtime projections/caches, protected/local-only data and unrelated dirt. Report commit identities or a concrete limitation; do not ask again for local commit permission already supplied by finalization.

Before archive/settlement and release, integrate accepted committed isolated work through the native `orch-execute-plan` procedure into the persistent working branch; afterward clean only eligible exact owned checkout/branch resources. Standalone light plans use `archive-task-plan`; selected light stages use their inline settlement and retained grouped plan. Direct work needs no plan just for completion. Pending PRs do not force runtime retention. A requested PR includes necessary working-head publication toward its release target; protected/release propagation and unrelated remote actions need separate authority.

The same finalization settles owned temporary files, builds, package copies, deployment backups and containers under `rule-work-bundle-lifecycle-authority`, using the resource-owner procedure in `orch-execute-plan`. Put actual cleanup or concrete retained limits in this plan's existing outcome; add no cleanup artifact or full-workflow prerequisite.

## Descriptive repository and product links

Declare optional `repository_ids` when the involved portable source members are known; absence means undeclared and `[]` explicitly means none. This describes involvement, not write authority or execution binding. For retained lightweight plans, optional `related_artifacts` and `products` expose actual records/files through the GUI without full result/review artifacts. Use existing semantic-input writers and the exact contract at `references/assets/orchestration/contract/artifact-presentation-v1.md`; do not infer links from prose, add justification forms or backfill historical records. Ordinary repairs retain omitted existing metadata; explicit empty lists clear it.

## Self-check

- [ ] Authority and expected outcome are settled; writes and effects remain bounded.
- [ ] One plan/packet carries the applicable method, essential checks, and stopping conditions.
- [ ] Actual observations support the scoped claim and knowledge disposition.
- [ ] Script-owned archive movement retained the completed plan and applicable canonical records; pending/grouped scope and historical evidence remain intact.
- [ ] Grouped light work reused qualified context and supplied inline settlement, without a shadow full workflow or Git-clean acceptance gate.
