# Outline and Contract Propagation Guide

Compact artifact-mapping reference for `orch-design-architecture`. For live CLI flags and compiled JSON Schema ASTs, run `orch.py guide <command>`; for full schema contracts, read `references/assets/orchestration/contract/outline-specification-v3.md` and `references/assets/orchestration/contract/semantic-flow-v1.md`.

## Artifact Mapping Across the Four Steps

| Step | Single-Source Roadmap (`outline-specification-v4`) | Active Stage (`specification-v4` or light `task-plan-v4` via `scaffold --outline-id --stage-id`) | Execution Tree (`phase-v4` / `task-v6` / slim v2 `task-brief.yaml`) |
| --- | --- | --- | --- |
| 1. Evidence audit | `source_knowledge`, `outcomes` (`OUT-*`), `boundaries` (`CON-*`), `repository_ids` | `source_knowledge` (`AUTH-*`), `truth_basis`, `scope`, `resolved_context.outline_stage.open_questions` | Carried `truth_basis`, `phase_id`, single-home `decisions[]` |
| 2. Business flows first (top-down carrier) | `business_flow_outline` (`FLOW-*` with `kind`, `steps`, `stage_ids`) | Hydrated via `business_flow_seeds` into `business_flow` nodes, `outputs`, `gaps`, and node-centered obligations/decisions/questions (root strictly global); lightweight stages may bind directly via `stage.task_plan_id` | `source_node_ids` + read-only `source_flow_context` (`business_targets`, `target_gaps`, `upstream_contracts`, `relations`) |
| 3. Module fences & contracts (bottom-up carrier) | `modules` (`MOD-*`), `contracts` (`CTR-*`), stage `produces_contract_ids` / `consumes_contract_ids` | Hydrated via `implementation_flow_seeds` into `implementation_flow` (`business_target_ids`, `gap_ids`, `outputs`, `inputs[].from`) and node-centered obligations | Sliced via `scaffold --family task-v6 --source-node-id`; `interfaces.produces`/`consumes` cite `node_id:output_id`, `CTR-*`, `API-*`, `IFACE-*`, `CON-*`; validated by `orch.py validate-plan` |
| 4. Zero-duplication projection & closure | Root/stage `allocated_rules`, `allocated_skills` owned once here (never duplicated onto `specification-v4`); reconcile settled seam changes via `write-outline` | Active stage qualification + required `semantic_model_disposition` (`inherited_allocations` read-only in scaffold) | `build-task-brief` resolves `outlines.specification_association` to inherit outline root → stage → phase → task rules & non-shadowing skills and surface stage `CTR-*`/`MOD-*`; `review_identity` hashes slice decisions, `implementation_flow` ports, and task-bound outline `CTR-*`/stage rules |

## Canonical Contract Tokens

Use exact tokens in task `interfaces.produces` and `interfaces.consumes` string entries so `validate-plan`, peer impact analysis, and review-identity projections match deterministically:
- Flow producer outputs: `<node_id>:<output_id>` (for example, `if-core:outline-v4-contract`)
- Named cross-stage/interface contracts: `CTR-*`, `API-*`, `IFACE-*`, `CON-*`
- Keep external execution descriptors in `interfaces.external_targets`; never rely on free-form URLs, ports, or prose labels as contract tokens.

## Contract Reconciliation Boundary

- **Within owned task scope**: update the contract and reconcile every owned consumer before claiming completion.
- **Across sibling or upstream stages**: halt local workarounds or stubs, report concrete failing runtime evidence and affected consumers, and escalate to the controller for bounded contract reconciliation. Once a cross-stage `CTR-*` contract settles with a material change, update the parent `.outline.yaml` via `orch.py write-outline`.
