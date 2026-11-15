# Retained Task Plan v1

`task-plan` is one compact lightweight execution record, independent of the full YAML root-plan/phase/task workflow. Catalog 15 selects `task-plan-v3.schema.json` (serialized 2) for new semantic YAML and reads the immutable v1/v2 Markdown schemas as explicit compatibility variants. Optional repository involvement, typed related records and current/exact-commit products follow [Artifact presentation metadata](artifact-presentation-v1.md). Existing records and serialized versions remain valid without migration.

Use `scaffold --family task-plan-v3` for editable semantic YAML containing goal, five-field Truth Basis, methodology/capabilities, read/write/effect scope, stable embedded steps, essential checks, stopping conditions, knowledge disposition and outcome. Omit unused interfaces, diagnostics and context. Supply that semantic payload to `write-task-plan --title <title> --content-file <input> [--id <task-plan-id>] [--source-spec-id <exact-spec-id>] [--status <status>]`. Omitted ID is generated natively. Omitted specification means genuinely unbound work; never infer it from a filename, title, chronology or current page.

The writer supplies `artifact_type: task-plan`, `schema_version: 2` for new YAML, canonical ID, derived project context, title, exact optional `source_spec_id`, declared status, and creation/update metadata. A linked plan inherits its exact canonical parent's `project` label; a genuinely unbound plan uses `metadata.workspace.slug`. Specification `project` is semantic context and need not equal the workspace slug. One native derivation serves ordinary writes and migration preflight; labels do not establish workspace identity. These fields cannot be overridden in semantic input. The canonical path is `.work-bundle/orchestration/plan/{active|archived}/{id}.task-plan.yaml`; the optional `source_spec` relationship is not an identity namespace. Typed references are `{type: task-plan, id: <id>}`. A non-null source specification must resolve exactly in the same workspace before writing; existing archive checks retain parent/child project consistency. Released schemas/catalogs and archived content are immutable. Active repairs use the same ID and retain the original creation metadata; source binding conflicts refuse before mutation.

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

The one semantic record carries goal, five-field Truth Basis, selected method, capabilities, exact read/write envelope and forbidden effects, interfaces, steps, essential checks/optional diagnostics/stopping conditions, actual completion observations and knowledge disposition. The schema owns structure; agents own the fields' meaning and sufficiency. A linked ordinary specification stays scope authority. Unbound work stays within the authorized request and declared scope. No full result/review tree, per-attempt copies, transcript archive, receipt chain or new acceptance gate is introduced.

`read-task-plan --id <id>` returns the canonical store envelope with real family, identity, schema, lifecycle path/state, validated optional binding, metadata and the actual YAML payload or supported Markdown body. `list-task-plans [--state active|archived] [--status <status>]` emits ordinary JSON rows with real family, ID, source association, schema, path/state and status. Listing rebuilds the small disposable `task-plan-index.jsonl`; deleting that projection cannot delete or change the canonical plan. Invalid sibling/index effects are reported separately from an applied valid write. Canonical identity collisions have no chosen winner.

`archive-task-plan --id <id>` resolves the exact active/archived family identity; no runtime path is accepted. A supplied terminal status and valid outcome are required before movement. Preflight checks the exact source association, grouped retention and safe destination; retry preserves historical bytes. Standalone spec archive preflights all linked active light plans, refuses nonterminal/full consumers, then moves terminal lights before its spec. Grouped records remain until `finalize-outline`, which includes every actual canonical task-plan associated through its ordinary specs. Public read navigation/state/related use those exact relationships across lifecycle locations; deleted derived indexes confer no new authority.

Lifecycle integration is owned by the existing native archive/finalization procedures. A plan's observations do not replace outline-v2 inline stage settlement or create another stage acceptance owner. Retention does not authorize release merge, push, publication or installation.

## Source links and compatibility

Under an exact non-null `source_spec_id`, embedded steps may carry `source_node_ids` beside applicable `source_ids`; standalone steps carry neither. Steps keep stable local IDs, not full task-family artifacts, timestamps, statuses or per-step acceptance. A linked plan consumes both specification views without copies or backlinks. The derived loaded-context task map separates direct links from descendant aggregation and unloaded coverage from zero; it establishes no fulfillment.

Explicit supported Markdown input remains readable/repairable through the same writer, using serialized 1 and `.task-plan.md` with `scaffold --family task-plan-v1` for compatibility input only. No legacy flag, forced conversion or duplicate authority is introduced. The shared store rejects same family/ID collisions across format/lifecycle locations before mutation. New ordinary work uses YAML; historical archived bytes and acceptance remain intact. See [Semantic flows](semantic-flow-v1.md) for selected conversion, optional independent models and authority boundaries.
