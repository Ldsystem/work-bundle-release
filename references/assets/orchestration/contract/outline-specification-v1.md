# Outline specification v1

The outline records the current overall purpose, boundaries, coarse outcomes,
provisional stages and completion intent. It contains no execution tasks and
does not authorize future-stage execution. Controllers choose whether this
optional form is useful and own semantic qualification, selection, acceptance,
omission and completion decisions.

`outline-specification-v1.schema.json` owns the front matter. Catalog v9 owns
Markdown representation, identity, canonical placement and derived projection:
`.work-bundle/orchestration/outline/{active|archived}/<outline-id>.outline.md`.
The body carries readable rationale, risks and pending decisions. Stage identity
and relationships come only from front matter, never headings or the index.

Required front matter is `artifact_type`, `schema_version`, `id`, `project`,
`title`, `purpose`, `status`, `date_created`, `last_updated`,
`source_knowledge`, `outcomes`, `boundaries`, `stages` and `completion`.
Outcomes/stages are nonempty; boundaries/source_knowledge may be empty.
Completion is `{state: open|completed|stopped, summary: text|null}`; closed
states require a nonempty summary. Qualification remains a controller decision.

Use `scaffold --family outline-specification-v1` for editable input, then
`write-outline --id outline-… --title … --purpose … --content-file …`.
The writer owns artifact type, schema version, identity, title, purpose,
qualification status and dates. Semantic input supplies `project`,
`source_knowledge`, `outcomes`, `boundaries`, `stages`, `completion` and the body.
Active content repair returns to draft at the same identity; archived records
and released schemas are immutable. `set-outline-status` records a supplied
qualification decision; structural success does not establish semantic quality.
`read-outline`, `list-outlines` and `index-outlines` use canonical structured
records. A valid write can succeed with a stale index; report `write_effect`
and `index_effect` separately and repair invalid siblings through their writers.

Outcomes and boundaries have stable, unique OUT/CON IDs, respectively. Roadmap
order is array order, not a task dependency graph. Each stage has a stable ID,
title, intended outcome, nonempty references to real outline source IDs,
disposition, nullable ordinary `specification_id`, nullable closure and nullable
reason. A specification belongs to one exact stage association. Proposed
rows can reserve an ID before its child exists, including in a qualified outline.
Selected rows require an
existing ordinary canonical specification in the same workspace and project.
An omitted row needs the controller's reason. A closed outline has no proposed
or selected rows and has a nonempty completion summary.

Bootstrap is three ordinary writes: author a draft outline with a proposed ID
reservation; author that unchanged `specification-v1` child with `write-spec`;
select the stage and qualify both artifacts. Planning uses the concrete child's
`source_spec_id`. The outline is never a plan source. Stage specifications have
complete local requirements, applicable purpose and boundaries, accepted
starting capability, interfaces, acceptance and validation in their normal
body. No specification schema extension or reciprocal binding is introduced.

Accepted rows require `{plan_id, final_review: {id, sha256}}` identifying the
exact ordinary final record for that stage. Omitted rows may carry the same
shape only for explicitly stopped stages. The referenced plan must name the
row's ordinary specification; the final record must bind the exact outline,
stage and specification and declare accepted/stopped accordingly. These checks
consume `final-workflow-review-v2`; catalog v9 selects its writer/scaffold
policy and retains the exact final-v1 branch for supported existing reads.
`final-workflow-review-v2.md` describes stage settlement and grouped archive.

All ordinary archive entry points retain exactly associated specifications,
plan members and result/review records while the outline is open. This guard
also applies to old catalog callers. Supersession and factual in-place repair
are separate from archival. Unrelated malformed outline candidates do not
block ordinary work; a malformed candidate explicitly naming the target
association reports its bounded diagnostic before mutation.

Roadmap and closure edits do not add an outline freshness identity to concrete
specifications, plans, workers or accepted results. Agents route changes that
actually affect meaning through the existing affected specification/plan repair
policy. There is no automatic whole-program requalification or test replay.

Settlement retains grouped canonical records while releasing task bindings.
First full settlement checks exact accepted authority, repository baselines,
reviewed candidate bytes and current binding ownership. Reviewed uncommitted
bytes can settle when their exact candidate and scope remain unchanged.
Task review manifests bind through their executor repository observations;
integrated advice requires an unambiguous declared Git basis. Each dirty repository needs
exact manifest coverage; clean peers need no additional review. Missing or
ambiguous candidate associations leave settlement unapplied.
The controller can amend settled active specifications/plans in place or assign
an integration adjustment to current-stage tasks. If the earlier completion
claim materially changes, reopen only that row as selected with closure null
before bounded repair; reassess its complete affected closure and refresh its
final reference after acceptance. Resume an old released task only with the
binding owner's exact-task fresh renewal. Unaffected siblings stay accepted.

`finalize-outline` consumes the latest exact terminal references and explicit
accepted/omitted dispositions. It archives every exact grouped family member,
including unaccepted or superseded results/reviews, without comparing settled
stages to later live HEAD or replaying their tests or product review. It does
not archive credentials, runtime secrets or ignored navigation caches.
