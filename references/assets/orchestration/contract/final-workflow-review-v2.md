# Final workflow review v2

The controller records its closure decision through
`write-final-workflow-review --id final-… --plan-id plan-… --content-file …`.
The distinct final auditor gives compact advice on coverage, accepted decisions,
relevant observations, material defects, knowledge and repository facts; it
does not repeat product review. Writer success does not decide acceptance.

The maintained catalog selects `final-workflow-review-v2.schema.json` for current writes and
scaffolds at `.work-bundle/orchestration/review/final/{active|archived}/<plan-id>/<id>.final-workflow-review.yaml`.
Its explicit final-v1 branch preserves supported existing reads without
rewriting records. New/repair writes use schema_version 2. Active repairs retain
identity; archived final-review records and released schemas are immutable. Ordinary specification terminal metadata follows its own lifecycle contract without rewriting these historical decisions.

The required common fields remain `artifact_type`, `schema_version`, `id`,
`plan_id`, `specification_id`, `plan_identity`, `candidate_identity`,
`target_sha256`, `coverage`, `accepted_results`, `accepted_reviews`,
`test_outcomes`, `unresolved_material_defects`, `knowledge_disposition`,
`knowledge_return`, `repository_finalization`, `verdict`, `archive_ready`,
`reasons`, `date_created` and `last_updated`. The writer resolves owned
identities and exact references from the current plan and accepted records.
The immutable schema defines their shapes.

At final convergence, current authority coverage comes from current task bindings
or an exact-current integrated implementation review in `accepted_reviews`, bound
to this specification, complete plan identity and final candidate. The global
plan identity includes canonical specification content as well as the complete
plan tree, excluding lifecycle-only fields and normalizing line endings.
Task identities remain source-addressed to their applicable authority. With that
integrated advice, coherent historical task reviews and accepted results remain
unchanged historical facts: their mutual authority binding, exact record digests,
executor references and reviewed product targets must remain intact. Without
current integrated coverage, stale task authority still prevents closure. This
does not refresh old hashes, qualify new task acceptance, or promote a reviewer
verdict into the controller's decision. The controller assesses the current
complete product and states its disposition in the existing final decision and
reasons; no carry-forward record or additional review round is required.

V2 also requires these lifecycle fields:

- `stage_binding`: null for standalone work; for grouped work the writer
  resolves `{outline_id, stage_id}` from the outline's exact specification row.
- `stage_outcome`: null for standalone work; controller-authored
  `accepted | stopped` for a bound stage.
- `delivery`: null for standalone work; accepted stages require exactly
  `reference`, `instructions`, `observable_result` (safe nonempty text) and
  `limitations` (text array, possibly empty). A stopped stage may use null.

Delivery points to normal product files, commands, URLs or documents with
user-evaluable instructions and truthful limits. Exclude secrets and captured
logs. It requires no phase snapshot, bridge payload, test catalog, runner,
signing step or separate delivery task.

For a bound accepted stage, use verdict accept and truthful complete coverage.
For a controller-requested stopped stage, use verdict blocked, stage_outcome
stopped, actual accepted references, exact missing task IDs, unresolved claims
and a nonempty reason. Accepted references plus missing IDs must partition the
current plan; omitted work never becomes fabricated acceptance.

`finalize-reviewed-plan` validates the current exact chain and safe release
ownership, preflights exact bound execution resources and integrates accepted
committed scope into the persistent nonprotected working branch before releasing
task bindings. It records the row's exact
`{plan_id, final_review: {id, sha256}}` and reports `settled-retained`.
Grouped records stay active until group closure; archive_ready false describes
retention, not unfinished product. Pending/blocked knowledge follow-up stays
with its approved owner and does not veto acceptance, safe release or authorized
next-stage continuation. Refresh closure-only fields and the exact parent
reference through the owning writer/finalizer without reopening unaffected
product advice. Retry consumes that settlement after old worktree cleanup.

After canonical settlement/archive and binding release, the full active finalizer
marks and cleans eligible exact owned runtime checkouts and integrated branches.
Native checks preserve working/release refs, permanent source/store, live/shared,
dirty/untracked, changed-tip, user/harness and unintegrated resources. Report actual
retained/partial limits; a pending PR alone does not require retention. Normal
ignored caches may disappear with an eligible checkout; important private content
uses controller disposition/manual policy. Direct/lightweight paths use the same
order with existing identities and lifecycle owners, without full records solely
for cleanup. Existing historical archived retry remains retention-only.

The controller also settles the completed scope's other owned temporary resources
under `rule-work-bundle-lifecycle-authority`, using the resource-owning scripts.
The native finalizer's worktree cleanup is not an arbitrary filesystem or Docker
prune. Consumed staging/intermediates/package copies and completed containers
follow their owners; deployment binary backups rotate after controller-confirmed
stability. Existing reasons/repository facts or the completion response report
actual removal and concrete retained limits. No new field, receipt, audit or
product-acceptance gate is introduced; canonical history and data recovery remain
protected.

First standalone finalization retains its existing archive-ready, knowledge-return
and current baseline prerequisites. Eligible temporary workspaces use their
normal cleanup policy; delivery must not depend on retaining a disposable
worktree as a mandatory snapshot.

For retained permanent in-place source, exact accepted task review manifests may
cover earlier reviewed paths through declared task dependencies and write scope
in the same proven native source/store. Overlapping declared owners must form
an ordered dependency chain; current committed bytes come from the last owner
with an exact accepted manifest, independent of review-list order. Historical
manifests and references remain intact. Declared paths omitted from all accepted
source manifests must remain unchanged from each owner's exact review commit/base
to the final HEAD.
Unordered overlap, missing ownership/evidence and worktree or staged
changes to owned source refuse; unrelated local edits remain retained.

Standalone `finalize-reviewed-plan` archives its source specification, complete
plan tree and every canonical plan-bound result/review, including unaccepted
and superseded evidence. A specification used by another active plan remains
active. Accepted references establish the accepted outcome, not the complete
archive set. Existing archives are retained; finalization/cleanup never deletes
specifications, plans or orchestration evidence. Script-owned transitions
preserve historical bytes and rebuild derived indexes, with no new acceptance
record or product requalification.

An explicitly superseded standalone plan uses `set-plan-status --id <plan-id>
--status archived` to retain its complete tree and evidence, even when the
retired attempt has incomplete acceptance and no final review. This is retention,
not acceptance; it leaves the specification active. Archive these predecessors
before explicitly archiving a specification; active consumers still prevent its
movement. Grouped plans remain subject to outline retention. When both a plan
and its supplied final review are already archived, `finalize-reviewed-plan`
retries only exact retention and safe release: it does not compare historical
acceptance to later source/specification changes or archive the specification.

User permission to finalize authorizes scoped local source/control-plane commits
under `rule-work-bundle-repository-boundary`. Reuse valid implementation commits;
commit accepted implementation before working integration and archival where required,
then persist archive and projection changes. The controller uses ordinary scoped
Git; native integration stages no files or implementation commits, while its safe
Git merge may create a merge commit. `archive_ready` is the
controller's scope-level decision, not a state propagated into each artifact.
Explicit no-commit instructions and repository operation restrictions prevail.
Report commits or concrete limitations; no extra receipt or product gate is added.
Necessary local integration into the declared nonprotected working branch is
included. A requested PR additionally permits directed publication of that integrated
working head toward its intended release target. Local finalization alone permits
no push/PR; protected/release merges, unrelated publication, force pushes, protection
edits, release and installation require separate direction.

At controller-declared outline completion or stopping, `finalize-outline`
preflights canonical membership, exact terminal references, remaining-stage
dispositions, safe destinations and current cleanup ownership. It archives the
outline, associated ordinary specifications and every exact grouped plan
descendant/result/review, including unaccepted and superseded records.
Terminal references establish settlement, not the complete archive member list.
Settled stages do not need historical HEAD, old source cleanliness, current
task review, or test replay. Later source changes remain valid new observations;
actual regressions return to their current affected owner.

Active settlement is amendable. If a repair changes a stage's completion claim,
the controller reopens only that row as selected/closure null, repairs its
ordinary spec/plan in place and requalifies the affected closure. Renew an old
released task binding only if that exact task resumes, with fresh identity,
scope, workspace and baseline. Refresh the latest final reference after
acceptance; preserve unaffected accepted siblings and factual observations.
