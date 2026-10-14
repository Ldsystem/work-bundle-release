# Durable note v2

The current note writer emits `schema_version: 2` and validates front matter with [note-contract-v2.schema.json](note-contract-v2.schema.json). The remaining note fields, lifecycle/status semantics, perspective ownership and Markdown body follow the released [v1 contract](note-contract-v1.md). An absent version remains historical v1 on read; unsupported versions are invalid, never guessed or rewritten automatically.

## Evidence identity

```yaml
schema_version: 2
evidence:
  - type: specification
    id: spec-feature
    relation: confirms
  - type: task
    id: task-parser
    bindings: {plan: plan-feature, phase: phase-core}
    relation: validates
  - type: source_note
    id: ks-stable-design
    relation: derives_from
  - type: source_code
    path: member/src/parser.py
    relation: implements
```

Orchestration references use the **actual catalog family** and canonical ID (`type:id`), with catalog binding names. Required namespace bindings are locator variables excluding `state` and `id`; optional relationship bindings, when supplied, must agree. A task requires `plan` and `phase`; a specification or root plan requires neither. `source_note` uses a canonical knowledge note ID. No reference stores lifecycle state or resolved location. Catalog validation supplies a transient `resolved.path/state` or bounded `missing|ambiguous|invalid` observation; it does not establish relevance or acceptance.

Only genuine `source_code`, `deployment_record`, `delivery_record` and `runtime_observation` file evidence retains a protected workspace-relative `path`. File labels must not disguise orchestration artifacts. Reference metadata alone never grants GUI file admission.

## Writes and selected migration

Create/add/alter/remove references by passing the **complete resulting evidence array** through `mutate-knowledge`; these are not separate lifecycle commands. Necessary shape/version/digest/serialization checks precede replacement. New or replaced references require exact mechanically valid targets. Exact unchanged references may remain unavailable or retain v1 path shape on a scoped existing-note update; this does not authorize adding another legacy reference or asserting availability. Removing a broken reference or editing prose does not require unrelated cleanup. Archival changes resolution, not canonical note bytes.

For an explicitly selected historical note, invoke `scripts/ks.py migrate-references --project <slug> --note <knowledge-relative-path> --expected-digest sha256:<current-bytes> [--dry-run]`. The operation parses only declared targets using maintained catalog readers, never filename-derived identity. Every legacy artifact reference must convert or the entire selected note and its projections stay unchanged, with bounded convertible/unresolved observations. Genuine files and unrelated metadata/body/status are preserved. Apply uses the existing one-record transaction; projection failure preserves valid canonical replacement and reports stale projections. There is no automatic sweep, target movement, ledger, review gate or semantic decision.

An explicitly selected native knowledge-store doctor reports `migration-required` and non-success while path-based artifact/note identities remain. This is a mechanical gate on declaring that store migrated, not a gate on historical reading, unrelated scoped writes, GUI presentation or orchestration acceptance. Diagnosis does not mutate or migrate anything, and absent v1 version alone is not a finding.
