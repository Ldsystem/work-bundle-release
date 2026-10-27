# Outline specification v2

An optional outline groups ordinary `specification-v1` stages. The controller
chooses each stage's execution path from its settled scope and coordination
needs. The roadmap supplies no future execution authority or cross-stage DAG.

`outline-specification-v2.schema.json` owns the current shape and the exact v1
read branch. Catalog v10 keeps the existing identity, Markdown representation,
location, retention and index policy. Ordinary specifications are unchanged.

## Authoring and selection

Use `scaffold --family outline-specification-v2` for semantic input and
`write-outline --schema-version 2` for explicit adoption. Existing calls create
v1 or retain the target's current version; the v1 scaffold and producer stay
supported. An explicit in-place upgrade preserves accepted full associations.
Released v1 definitions remain unchanged. Content repair returns the same
outline to draft; qualification remains the controller's supplied decision.

V2 adds `execution_path: null | lightweight | full` to each stage. Proposed
rows may be unselected; selected/accepted rows require an explicit path and
their ordinary spec. Proposed future rows can reserve absent child IDs while
the outline is qualified; selection requires the actual canonical child.
Choose the path in the existing stage rationale, not a
score or new approval artifact. Omitted unstarted rows may have null closure.

Full closures retain `{plan_id, final_review: {id, sha256}}`. Full planning,
review, settlement and standalone finalization retain their current procedures.
First full settlement preserves exact accepted authority, repository baselines,
reviewed candidate bytes, scope and binding ownership. Known reviewed
uncommitted bytes may settle without a commit. Standalone finalization keeps
its clean repository requirement.
Task review manifests bind through their executor repository observations;
integrated advice requires an unambiguous declared Git basis. Each dirty repository needs
exact manifest coverage; clean peers need no additional review. Missing or
ambiguous candidate associations leave settlement unapplied.

Lightweight uses one retained canonical task-plan and carries the
qualified stage context. Its closure is:

```yaml
summary: Current bounded outcome
delivery:
  reference: Product or document location
  instructions: How to inspect or use it
  observable_result: What is available
  limitations: []
validation_outcomes:
  - id: Relevant check
    result: passed # passed | failed | blocked | not-run
    summary: Actual observation
knowledge_disposition:
  action: none # none | update | supersede | reclassify
  reason: No durable change, approved return, or owned deferred follow-up
```

Accepted light scope requires delivery; stopped light scope may use null.
The row's disposition/reason remains the sole stage decision. The actual canonical
task-plan retains its execution account; neither it nor a plan digest is a new
settlement prerequisite. No review receipt, full-plan record or evidence digest
is needed, and old inline settlements require no plan backfill. Tests and independent
advice inform controller acceptance; the script does not interpret sufficiency.

## Supplied settlement and lifecycle

`settle-lightweight-stage --outline-id … --stage-id … --content-file …`
consumes `{outcome: accepted|stopped, reason: null|text, closure: …}`.
Stopped scope requires a reason. First settlement requires the exact selected
light row in an active/open/qualified outline and an active/qualified ordinary
spec. Canonical shape, association, transition, destinations and live full
ownership are checked before mutation. It writes only the row and lifecycle
date, preserving unrelated rows and outline qualification. Known scoped
uncommitted work is not a Git-clean gate; the operation performs no Git write.

Exact unchanged retry reports unchanged without old runtime files, product
replay or a new review. Applied canonical and stale index effects are separate.
Current read/list/state/related views expose the actual path and lifecycle.
Light closures have a spec edge and inline facts, never invented full-plan edges.
Actual retained task-plans resolve independently through their exact optional
source_spec association; their outcomes do not issue another stage verdict.

Reopen a materially changed completion claim as selected/closure null and repair
its existing scope in place. Preserve unaffected acceptance. Light work may
escalate to full after scope is settled; retain useful observations without
fabricating task acceptance. An active full execution owner prevents switching
its stage to light. Deferred knowledge has its existing owner, not a new gate.

`finalize-outline` consumes supplied terminal rows and exact actual group
membership, retaining records until explicit completed/stopped closure. Archive
ordinary specs, actual full descendants, canonical task-plans associated with
those specs and the outline's inline light facts.
Do not require old runtime plans, replay historical product evidence, or add a
group review. Publication and installation remain separately authorized.
