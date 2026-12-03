# Outline and Contract Propagation Guide

Compact artifact-mapping reference for `orch-design-architecture`. For live CLI flags and compiled JSON Schema ASTs, run `orch.py guide <command>`; for full schema contracts, read `references/assets/orchestration/contract/outline-specification-v3.md` and `references/assets/orchestration/contract/semantic-flow-v1.md`.

## Artifact Mapping Across the Four Steps

| Step | Multi-Stage Roadmap (`outline-specification-v3`) | Active Stage (`specification-v3`) | Execution Tree (`phase-v3` / `task-v5`) |
| --- | --- | --- | --- |
| 1. Evidence audit | `source_knowledge`, `outcomes` (`OUT-*`), `boundaries` (`CON-*`), `repository_ids` | `source_knowledge` (`AUTH-*`), `truth_basis`, `scope` | Carried `truth_basis` and `source_obligations` |
| 2. Business flows first | `business_flow_outline` (`FLOW-*` with `kind`, `steps`, `stage_ids`) | `business_flow` nodes, `outputs`, `inputs[].from`, `relations` | `source_node_ids` + read-only `source_flow_context` (`upstream_contracts`, `relations`) |
| 3. Module fences & contracts | `modules` (`MOD-*`), `contracts` (`CTR-*`), stage `produces_contract_ids` / `consumes_contract_ids` | `implementation_flow` nodes (`business_target_ids`, `outputs`, `inputs[].from`) and single-source `obligations` | Task `interfaces.produces` / `interfaces.consumes` citing `node_id:output_id`, `CTR-*`, `API-*`, `IFACE-*`, `CON-*` |
| 4. Propagation & closure | Root/stage `allocated_rules`, `allocated_skills`; reconcile settled seam changes via `write-outline` | Active stage qualification and bounded `semantic_model_disposition` | Phase `allocated_rules` / `allocated_skills` inherit into compiled task briefs; task overrides same rule ID |

## Canonical Contract Tokens

Use exact tokens in task `interfaces.produces` and `interfaces.consumes` string entries so peer impact analysis and task authority projections match deterministically:
- Flow producer outputs: `<node_id>:<output_id>` (for example, `if-core:outline-v3-contract`)
- Named cross-stage/interface contracts: `CTR-*`, `API-*`, `IFACE-*`, `CON-*`
- Keep external execution descriptors in `interfaces.external_targets`; never rely on free-form URLs, ports, or prose labels as contract tokens.

## Contract Reconciliation Boundary

- **Within owned task scope**: update the contract and reconcile every owned consumer before claiming completion.
- **Across sibling or upstream stages**: halt local workarounds or stubs, report concrete failing runtime evidence and affected consumers, and escalate to the controller for bounded contract reconciliation. Once a cross-stage `CTR-*` contract settles with a material change, update the parent `.outline.yaml` via `orch.py write-outline`.
