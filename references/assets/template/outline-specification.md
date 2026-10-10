---
project: "<workspace-project>"
source_knowledge: []
outcomes:
  - id: OUT-001
    statement: "<current overall outcome>"
boundaries:
  - id: CON-001
    statement: "<boundary or non-goal>"
stages:
  - id: stage-initial
    title: "<initial concrete stage>"
    intended_outcome: "<observable initial outcome>"
    source_ids: [OUT-001, CON-001]
    disposition: proposed
    specification_id: spec-initial
    closure: null
    reason: null
  - id: stage-future
    title: "<provisional next stage>"
    intended_outcome: "<coarse future outcome>"
    source_ids: [OUT-001]
    disposition: proposed
    specification_id: null
    closure: null
    reason: null
completion:
  state: open
  summary: null
---
# Rationale

<Why this outline is useful and what current overall purpose it serves.>

## Risks and pending decisions

<State future uncertainty explicitly. Concrete stage requirements belong in its
ordinary specification. Future rows do not authorize execution.>

For mixed execution paths, use the v2 scaffold and explicit
`write-outline --schema-version 2`; add `execution_path` to its stage rows.
This input remains the supported full-only v1 form.

## Overall completion intent

<Describe what the controller intends to judge at closure, including boundaries
and how unresolved scope will be named if the program is stopped.>
