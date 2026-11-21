# Outline Specification v1

Optional grouping record capturing overall purpose, boundaries, coarse outcomes, provisional stages, and completion intent at `.work-bundle/orchestration/outline/{active|archived}/<outline-id>.outline.md`. Contains no execution tasks and authorizes no future-stage execution; controllers own qualification, selection, acceptance, omission, and completion.

Run `orch.py guide write-outline` or `orch.py guide specifications-and-outlines` for exact CLI flags, front-matter schema AST, and `set-outline-status` / `finalize-outline` contracts.

## Stage Association & Lifecycle Semantics

- Stage identity and relationships live solely in front matter (never Markdown headings or derived indexes). Outcomes (`OUT-*`) and boundaries (`CON-*`) have unique stable IDs; roadmap order is array order, not a task DAG.
- **Bootstrap**: draft outline with a proposed `specification_id` reservation → author that unchanged ordinary spec via `write-spec` → select the stage row and qualify both. Plans bind only the concrete child `source_spec_id`, never the outline.
- **Closure references**: accepted rows require `{plan_id, final_review: {id, sha256}}` matching an exact `final-workflow-review-v2` bound to that outline, stage, and spec; omitted rows carry this shape only for explicitly stopped stages (unstarted omissions require a reason and `null` closure). A closed outline has no `proposed` or `selected` rows and a nonempty completion summary.
- **Retention & settlement**: while open, all ordinary archive commands retain associated specs, plans, and results/reviews. Roadmap/closure edits never add an outline freshness identity to concrete specs, plans, or workers (no whole-program requalification). First full settlement checks accepted authority, baselines, reviewed candidate bytes, and binding ownership (reviewed uncommitted bytes may settle when candidate/scope match; missing/ambiguous associations refuse).
- **In-place amendment & `finalize-outline`**: active settled stages remain amendable in place; if an earlier completion claim materially changes, reopen only that row (`selected`/closure `null`), reassess affected closure, and refresh its final reference (renew released task bindings only when resuming that exact task). `finalize-outline` archives all exact grouped descendants without replaying old HEAD/tests. See [Final workflow review v2](final-workflow-review-v2.md).
