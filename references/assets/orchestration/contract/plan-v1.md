# Root Plan Semantic Contract

Schema-owned YAML authored via `orch.py write-plan` (never supply front matter, filenames, or injected structural fields). Run `orch.py guide write-plan` or `orch.py guide plans-and-tasks` for exact CLI flags and `plan-v2` schema AST.

## Decomposition & Cost Semantics

- Cite the verified specification by `source_spec_id` (presentation paths are not authority). Every authoritative production path needs one production owner; reject helper-only allocation.
- Form the smallest sufficient development runtime from current named obligations: omit or defer burdens that do not improve the current outcome or capable local oracle, and exclude release-only work unless currently required. Retain every necessary component even when expensive; place the cheapest capable early probe before costly compile/startup/integration steps when it can falsify a consequential assumption.
- Responsibility ownership does not dictate packet size: one owner may hold multiple dependency-ordered packets. Choose one coherent task when splitting leaves an unstable intermediate state; choose ordered packets when each predecessor yields a usable accepted result; choose contract-decoupled parallel packets only across a stable existing or task-produced boundary with disjoint write scopes (overlapping writes require strict dependency order and accepted predecessor results). Use one explicit default phase when no dependency, contract-stabilization, convergence, or capability boundary justifies a split. If execution proves a task under-decomposed, reslice only the affected unaccepted authority region.

## Admission, Repair & Freshness Authority

- Every task declares `evidence_capability`: `mapped` with a lightest-capable task-local oracle for validation-bearing obligations, or `no_validation_bearing_obligation` with a concrete reason.
- Run canonical static task admission before initial semantic review (structural facts only—never semantic completeness). Distinct reviewers assess the complete tree (initial/global) or complete affected semantic authority closure (bounded repair via `orch.py amend-task` after returning the root plan to `draft`); controller owns qualification. Plan/spec revisions do not consume post-execution review rounds.
- **Freshness projections**: global plan identity (`canonical-yaml-plan-tree-v2`) covers the full plan tree + canonical spec content (excluding lifecycle-only fields). Task review uses narrower `canonical-task-authority-v1` (named spec obligations, transitive dependencies, applicable root/phase allocations, accepted dependency results, and only mechanically overlapping peer ownership/shared interfaces—peer-private paths and unrelated spec prose do not invalidate task reviews). Optional `repository_ids` follow [Artifact presentation metadata](artifact-presentation-v1.md).
