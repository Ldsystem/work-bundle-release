# Retained Task Plan v1

`task-plan` is one compact lightweight execution record, independent of the full YAML root-plan/phase/task workflow. Its immutable base schema is `task-plan-v1.schema.json`; current catalog v14 selects the compatible `task-plan-v2.schema.json` extension. Optional repository involvement, typed related records and current/exact-commit products follow [Artifact presentation metadata](artifact-presentation-v1.md). Existing records and serialized versions remain valid without migration.

Use `scaffold --family task-plan-v1` for semantic input and body guidance. Supply the Markdown body and optional front matter containing `outcome` and selected optional presentation fields to `write-task-plan --title <title> --content-file <input> [--id <task-plan-id>] [--source-spec-id <exact-spec-id>] [--status <status>]`. Omitted ID is generated natively. Omitted specification means genuinely unbound work; never infer it from a filename, title, chronology or current page.

The writer supplies `artifact_type: task-plan`, `schema_version: 1`, canonical ID, derived project context, title, exact optional `source_spec_id`, declared status, and creation/update metadata. A linked plan inherits its exact canonical parent's `project` label; a genuinely unbound plan uses `metadata.workspace.slug`. Specification `project` is semantic context and need not equal the workspace slug. One native derivation serves ordinary writes and migration preflight; labels do not establish workspace identity. These fields cannot be overridden in semantic front matter. The canonical path is `.work-bundle/orchestration/plan/{active|archived}/{id}.task-plan.md`; the optional `source_spec` relationship is not an identity namespace. Typed references are `{type: task-plan, id: <id>}`. A non-null source specification must resolve exactly in the same workspace before writing; existing archive checks retain parent/child project consistency. Released schemas/catalogs and archived content are immutable. Active repairs use the same ID and retain the original creation metadata; source binding conflicts refuse before mutation.

Status is supplied by the controller: `draft`, `active`, `completed`, `stopped`, or `superseded`. This is neither full-plan qualification nor a script-issued product verdict. `draft` and `active` carry `outcome: null`. A terminal disposition supplies one closed compact outcome:

```yaml
outcome:
  summary: <actual changes and material limitations>
  validation_outcomes: [] # Truthful failed/blocked/not-run observations are valid.
  controller_assessment: <the controller's supplied assessment>
  knowledge_disposition: <action and reason>
  # advice: [<actual advice, only when obtained>]
```

No reviewer is structurally required. Empty validation observations may truthfully mean not run; neither a completion block nor passing tests proves acceptance. Record metadata dates are not execution/acceptance times. Preserve actual existing attempts, reviews and evidence; concise new recording does not authorize deleting their history or replacing it with summaries.

The concise body carries goal, five-field Truth Basis, selected method, capabilities, exact read/write envelope and forbidden effects, interfaces, steps, essential checks/optional diagnostics/stopping conditions, actual completion observations and knowledge disposition. The schema owns structure; agents own these sections' meaning and sufficiency. A linked ordinary specification stays scope authority. Unbound work stays within the authorized request and declared scope. No full result/review tree, per-attempt copies, transcript archive, receipt chain or new acceptance gate is introduced.

`read-task-plan --id <id>` returns the canonical store envelope with real family, identity, schema, lifecycle path/state, validated optional binding, metadata and Markdown body. `list-task-plans [--state active|archived] [--status <status>]` emits ordinary JSON rows with real family, ID, source association, schema, path/state and status. Listing rebuilds the small disposable `task-plan-index.jsonl`; deleting that projection cannot delete or change the canonical plan. Invalid sibling/index effects are reported separately from an applied valid write. Canonical identity collisions have no chosen winner.

`archive-task-plan --id <id>` resolves the exact active/archived family identity; no runtime path is accepted. A supplied terminal status and valid outcome are required before movement. Preflight checks the exact source association, grouped retention and safe destination; retry preserves historical bytes. Standalone spec archive preflights all linked active light plans, refuses nonterminal/full consumers, then moves terminal lights before its spec. Grouped records remain until `finalize-outline`, which includes every actual canonical task-plan associated through its ordinary specs. Public read navigation/state/related use those exact relationships across lifecycle locations; deleted derived indexes confer no new authority.

Lifecycle integration is owned by the existing native archive/finalization procedures. A plan's observations do not replace outline-v2 inline stage settlement or create another stage acceptance owner. Retention does not authorize release merge, push, publication or installation.
