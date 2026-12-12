"""Contract schema tests for compiled-task-brief-v2, Catalog v16 ergonomics, and plan-execution-status phase_id."""
from __future__ import annotations

import copy
import json
from pathlib import Path
from urllib.parse import unquote, urlsplit

import jsonschema
import pytest
from referencing import Registry, Resource


REPO_ROOT = Path(__file__).resolve().parents[1]
ASSETS = REPO_ROOT / "references/assets"
CONTRACT = ASSETS / "orchestration/contract"
STATUS_SCHEMA_PATH = REPO_ROOT / "references/plan-execution-status-v1.schema.json"


def _load_contract_schema(name: str) -> dict:
    return json.loads((CONTRACT / f"{name}.schema.json").read_text(encoding="utf-8"))


def _retrieve_schema(uri: str) -> Resource:
    parsed = urlsplit(uri)
    assert parsed.scheme == "file"
    path = Path(unquote(parsed.path)).resolve()
    assert path.is_relative_to(ASSETS)
    return Resource.from_contents(json.loads(path.read_text(encoding="utf-8")))


REGISTRY = Registry(retrieve=_retrieve_schema)


def _validate_contract(name: str, instance: dict) -> None:
    schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$ref": (CONTRACT / f"{name}.schema.json").as_uri(),
    }
    jsonschema.Draft202012Validator(schema, registry=REGISTRY).validate(instance)


def _validate_brief_v2_standalone(instance: dict) -> None:
    schema = _load_contract_schema("compiled-task-brief-v2")
    jsonschema.Draft202012Validator(schema).validate(instance)


def _minimal_v2_brief() -> dict:
    return {
        "task_brief": {
            "schema_version": 2,
            "plan_id": "plan-demo",
            "phase_id": "phase-1-core",
            "task_id": "task-1-schemas",
            "depends_on": [],
            "accepted_dependencies": [],
            "source_ids": ["IFACE-001", "REQ-001", "CON-001", "VAL-001"],
            "goal": "Author slim compiled task brief contract",
            "steps": ["Author schema and tests."],
            "completion_criteria": ["All schema assertions pass."],
            "truth_basis": {
                "purpose": "Freeze producer-owned slim brief v2 contract.",
                "as_is_evidence": ["No compiled-task-brief-v2.schema.json exists yet."],
                "decision_authority": ["AUTH-001: Keep work-bundle-main standalone."],
                "expected_delta": ["Publish compiled-task-brief-v2.schema.json."],
                "conflict_status": "clear",
            },
            "obligations": [
                {
                    "id": "IFACE-001",
                    "kind": "interface",
                    "text": "Define canonical compiled-task-brief-v2 schema.",
                    "digest": "a" * 64,
                },
                {
                    "id": "REQ-001",
                    "kind": "requirement",
                    "text": "Emit single-source obligations without double prefixing.",
                    "digest": "b" * 64,
                    "origin_node_id": "if-schemas",
                },
                {
                    "id": "CON-001",
                    "kind": "constraint",
                    "text": "Remain standalone with zero external coupling.",
                    "digest": "c" * 64,
                },
                {
                    "id": "VAL-001",
                    "kind": "validation",
                    "text": "Automated schema tests verify positive and negative cases.",
                    "digest": "d" * 64,
                },
            ],
            "interfaces": {
                "consumes": ["IFACE-001"],
                "produces": [
                    {
                        "id": "if-schemas:out-contracts",
                        "contract": "IFACE-001",
                        "consumers": ["task-4-brief-compiler"],
                        "shape": "compiled-task-brief-v2.schema.json",
                    }
                ],
                "external_targets": [],
            },
            "files": {
                "path_base": "execution_root",
                "read": ["references/assets/orchestration/contract/task-v5.schema.json"],
                "write": ["references/assets/orchestration/contract/compiled-task-brief-v2.schema.json"],
                "forbidden": ["references/assets/orchestration/contract/task-v4.schema.json"],
            },
            "target_symbols": ["compiled-task-brief-v2.schema.json"],
            "methodology": {
                "primary": "dev-test-driven-development",
                "skills": ["orch-execute-plan", "dev-test-driven-development"],
            },
            "allocated_rules": [
                {
                    "id": "wb-truth-basis-evidence",
                    "requirement": "Verify every schema claim via pytest output.",
                }
            ],
            "executor_profile": {
                "capability": "standard",
                "context_mode": "compiled-brief",
                "review_capability": "judgment",
            },
            "evidence_applicability": {
                "metadata": {"required": False, "reasons": []},
                "repository": {"required": True, "reasons": ["source-editing"]},
                "codegraph": {"required": True, "reasons": ["source-analysis"]},
            },
            "workspace": {
                "root": "/workspace/demo",
            },
            "runtime_context": {
                "authority": "compiled",
                "histories": "runtime_lazy",
                "executor_retrieval": "forbidden",
            },
            "validation": [
                {
                    "id": "VAL-T1-SCHEMAS",
                    "kind": "process",
                    "invariant_ids": ["INV-T1"],
                    "capability_reason": "Runs jsonschema tests.",
                    "process": {
                        "argv": ["pytest", "tests/test_compiled_brief_v2_schema.py", "-q"],
                        "repository_id": "work-bundle-main",
                        "working_directory": ".",
                        "timeout_seconds": 120,
                    },
                },
                {
                    "id": "VAL-T1-INSPECT",
                    "kind": "inspection",
                    "invariant_ids": ["INV-T1"],
                    "capability_reason": "Independent code review.",
                    "mechanism": "Audit schema diff against IFACE-001.",
                },
            ],
            "evidence_capability": {
                "result": "mapped",
                "reason": "Direct schema test oracle.",
                "invariants": [
                    {
                        "id": "INV-T1",
                        "task_id": "task-1-schemas",
                        "boundary": "unit",
                        "capability_reason": "Direct jsonschema unit tests.",
                        "closure_result": "pending",
                        "evidence_ids": ["VAL-T1-SCHEMAS", "VAL-T1-INSPECT"],
                        "freshness": "current_task_batch",
                        "invariant": "Schema accepts valid v2 briefs and rejects legacy bloat.",
                        "oracle": "VAL-T1-SCHEMAS",
                        "source_ids": ["IFACE-001", "REQ-001", "CON-001", "VAL-001"],
                    }
                ],
            },
            "handoff_contract": "executor-result-v2",
            "review_required": True,
        }
    }


def _full_v2_brief() -> dict:
    brief = _minimal_v2_brief()
    tb = brief["task_brief"]
    tb["depends_on"] = ["task-0-bootstrap"]
    tb["accepted_dependencies"] = [
        {
            "task_id": "task-0-bootstrap",
            "accepted_result_id": "accepted-0-bootstrap",
            "accepted_result_sha256": "1" * 64,
            "product_sha256": "2" * 64,
            "product_identity": {"kind": "commit", "sha256": "2" * 64},
            "executor_result": {"id": "result-0-bootstrap", "sha256": "3" * 64},
            "summary": "Bootstrapped contract registry.",
            "changes": [{"path": "scripts/core.py", "summary": "Initialized registry."}],
            "validation_outcomes": [{"id": "VAL-000", "result": "passed", "summary": "All passed."}],
            "accepted_at": "2026-12-12T10:00:00Z",
        },
        {
            "task_id": "task-0-fallback",
            "accepted_result_id": "accepted-0-fallback",
            "product_sha256": "4" * 64,
            "executor_result": {"id": "result-0-fallback", "sha256": "5" * 64},
            "summary": None,
            "changes": [],
        },
    ]
    tb["source_node_ids"] = ["if-schemas"]
    tb["source_flow_context"] = [
        {
            "specification_id": "spec-20261210-focus",
            "role": "context",
            "selected_node_ids": ["if-schemas"],
            "source_basis": {
                "kind": "semantic-model",
                "availability": "available",
                "model_id": "model-work-bundle",
                "summary": "Grounded in model-work-bundle.",
                "repository_ids": ["work-bundle-main"],
                "repository_revisions": {"work-bundle-main": "e3f8b38f03e43483d8d43d66ad3b70e7eae5bbeb"},
            },
            "nodes": [
                {
                    "id": "if-schemas",
                    "kind": "action",
                    "title": "Foundation Schemas",
                    "summary": "Publish slim v2 brief schema.",
                    "repository_ids": ["work-bundle-main"],
                    "entity_ref": {"model_id": "model-work-bundle", "node_id": "component-contracts"},
                    "obligation_ids": ["IFACE-001", "REQ-001"],
                    "business_target_ids": ["bf-brief-contract"],
                    "gap_ids": ["gap-001"],
                    "inputs": [
                        {
                            "description": "Upstream baseline",
                            "from": {"node_id": "if-upstream", "output_id": "out-base"},
                            "obligation_ids": ["CON-001"],
                        }
                    ],
                    "outputs": [
                        {
                            "id": "out-contracts",
                            "description": "Frozen schema contracts",
                            "obligation_ids": ["IFACE-001"],
                        }
                    ],
                }
            ],
            "business_targets": [
                {
                    "id": "bf-brief-contract",
                    "kind": "behavior",
                    "title": "Brief Schema Contract",
                    "summary": "Deliver slim compiled task briefs.",
                },
                {
                    "id": "bf-untyped-node",
                    "kind": None,
                    "title": "Untyped Business Target",
                    "summary": "Node without explicit kind.",
                },
            ],
            "target_gaps": [
                {
                    "id": "gap-001",
                    "kind": "redundancy-reduction",
                    "summary": "Eliminate duplicated brief authority sections.",
                    "obligation_ids": ["REQ-001"],
                }
            ],
            "upstream_contracts": [
                {
                    "node_id": "if-upstream",
                    "node_title": "Upstream Producer",
                    "output_id": "out-base",
                    "description": "Base contract shapes",
                    "obligation_ids": ["CON-001"],
                }
            ],
            "relations": [
                {
                    "id": "rel-1",
                    "source_id": "if-schemas",
                    "target_id": "if-compiler",
                    "kind": "constrains",
                    "label": "Schemas govern brief compiler",
                }
            ],
        }
    ]
    tb["decisions"] = [
        {
            "id": "DEC-003",
            "title": "Eliminate sidecar metric files",
            "rationale": "Compute brief metrics on demand in stage_events.py.",
            "obligation_ids": ["REQ-001"],
            "origin_node_id": "if-schemas",
        },
        {
            "id": "DEC-007",
            "title": "Single-source obligations",
            "rationale": "Emit obligations once in task_brief.obligations.",
        },
    ]
    tb["workspace"]["repository_id"] = "work-bundle-main"
    tb["files"]["path_base"] = "workspace_root"
    tb["outline_context"] = {
        "outline_id": "outline-focus",
        "stage_id": "stage-1-foundation",
        "stage_title": "Foundation Contracts",
        "intended_outcome": "Freeze v2 contracts.",
        "source_ids": ["OUT-001", "CON-001"],
        "outcomes": [{"id": "OUT-001", "statement": "Slim v2 brief published."}],
        "boundaries": [{"id": "CON-001", "statement": "No runtime sidecars."}],
        "contracts": [
            {
                "id": "CTR-001",
                "kind": "schema",
                "owner_stage_id": "stage-1-foundation",
                "consumer_stage_ids": ["stage-2-runtime"],
                "producer_module_id": "MOD-contracts",
                "consumer_module_ids": ["MOD-compiler"],
                "statement": "Brief envelope uses schema_version 2.",
                "source_ids": ["OUT-001"],
                "role": "produces",
            }
        ],
        "modules": [
            {
                "id": "MOD-contracts",
                "title": "Contracts",
                "responsibility": "Own schema contracts.",
                "owns": ["references/assets/orchestration/contract/"],
                "excludes": ["scripts/orchestration/execution_context.py"],
                "repository_id": "work-bundle-main",
            }
        ],
        "business_flow_outline": [
            {
                "id": "FLOW-001",
                "title": "Brief compilation flow",
                "kind": "primary",
                "steps": ["Validate schema", "Compile slim brief"],
                "stage_ids": ["stage-1-foundation"],
                "summary": "Primary compilation flow.",
            }
        ],
        "allocated_rules": ["wb-truth-basis-evidence"],
        "allocated_skills": ["orch-execute-plan"],
    }
    tb["remote_execution"] = {
        "selected_targets": [
            {
                "target_id": "remote.work-bundle-main.linux_dev",
                "repository_id": "work-bundle-main",
                "environment": "linux_dev",
                "selection": "explicit",
                "machine_id": "ubuntu-vm",
                "os_family": "linux",
                "mirror_slug": "work-bundle-main--linux_dev",
                "preferred_sync": "rsync",
            }
        ],
        "repositories": {
            "work-bundle-main": {
                "mode": "preferred",
                "default_environment": "linux_dev",
                "environments": {
                    "linux_dev": {
                        "os_family": "linux",
                        "preferred_sync": "rsync",
                        "bound": True,
                        "machine_id": "ubuntu-vm",
                        "mirror_slug": "work-bundle-main--linux_dev",
                        "arch": "x86_64",
                        "purpose": "Linux pytest runner",
                    },
                    "win_dev": {
                        "os_family": "windows",
                        "preferred_sync": "auto",
                        "bound": False,
                        "machine_id": None,
                        "mirror_slug": None,
                    },
                },
            }
        },
    }
    return brief


def _plan_record(phase_index: list[dict]) -> dict:
    return {
        "artifact_type": "root-plan",
        "schema_version": 1,
        "id": "plan-draft-demo",
        "goal": "Draft plan goal",
        "purpose": "Test empty draft phase_index",
        "component": "orchestration",
        "version": "1.0",
        "source_spec_id": "spec-demo",
        "status": "draft",
        "date_created": "2026-12-12",
        "last_updated": "2026-12-12",
        "source_coverage": [
            {"source_id": "REQ-001", "obligation_kind": "requirement", "phase_ids": ["phase-1"]}
        ],
        "authority": {"spec": "spec-demo"},
        "strategy": {"method": "direct"},
        "phase_index": phase_index,
        "dependency_graph": {},
        "risks": [],
        "validation_strategy": [{"id": "VAL-001", "kind": "process"}],
        "completion_criteria": ["Done"],
        "knowledge_base_update": {"action": "none"},
        "semantic_loop": {"status": "open"},
        "execution_workspace": {"isolation": "existing", "profile": "default", "cleanup": "manual"},
    }


def _phase_record(version: int, task_index: list[dict]) -> dict:
    record = {
        "artifact_type": "phase",
        "schema_version": version,
        "id": "phase-1-draft",
        "plan_id": "plan-draft-demo",
        "name": "Phase One",
        "status": "planned",
        "order": 1,
        "date_created": "2026-12-12",
        "last_updated": "2026-12-12",
        "source_ids": ["REQ-001"],
        "depends_on": [],
        "task_index": task_index,
        "barriers": [],
        "validation": [{"id": "VAL-001", "kind": "inspection"}],
        "completion_criteria": ["Phase done"],
        "allocated_rules": [],
        "allocated_skills": [],
    }
    if version == 2:
        record["delivery"] = {
            "mode": "final",
            "task_id": None,
            "snapshot": None,
            "bridges": {"config_env": "optional"},
            "test_catalog": [],
        }
    return record


def _task_record(version: int) -> dict:
    record = {
        "artifact_type": "task",
        "schema_version": version,
        "id": "task-1-demo",
        "plan_id": "plan-demo",
        "phase_id": "phase-1-demo",
        "name": "Demo task",
        "status": "planned",
        "order": 1,
        "task_type": "code",
        "date_created": "2026-12-12",
        "last_updated": "2026-12-12",
        "source_ids": ["REQ-001"],
        "source_obligations": [{"source_id": "REQ-001", "semantic": "Implement requirement."}],
        "truth_basis": {
            "purpose": "Demo task",
            "as_is_evidence": ["Observed baseline"],
            "decision_authority": ["AUTH-001"],
            "expected_delta": ["Updated schema"],
            "conflict_status": "clear",
        },
        "depends_on": [],
        "source_files": ["src/a.py"],
        "target_files": ["src/a.py"],
        "target_symbols": ["func_a"],
        "interfaces": {"external_targets": []},
        "steps": ["Edit file."],
        "validation": [{"kind": "inspection", "mechanism": "Review diff."}],
        "evidence_capability": {"result": "mapped", "reason": "Inspection", "invariants": []},
        "completion_criteria": ["Diff reviewed."],
        "methodology": {"primary": "direct"},
        "executor_profile": {
            "capability": "standard",
            "context_mode": "compiled-brief",
            "review_capability": "judgment",
        },
        "acceptance_review": {"required": False},
        "allocated_rules": [],
        "allocated_skills": [],
        "handoff_contract": "executor-result-v1" if version == 2 else "executor-result-v2",
    }
    if version == 4:
        record["source_node_ids"] = ["if-node-1"]
    return record


def _status_payload(binding: dict) -> dict:
    return {
        "schema_version": 1,
        "workspace_id": "ws-demo",
        "observed_at": "2026-12-12T12:00:00Z",
        "plans": [
            {
                "plan_id": "plan-demo",
                "state": "active",
                "plan_status": "verified",
                "source_spec_id": "spec-demo",
                "spec_status": "verified",
                "spec_state": "active",
                "lifecycle_stage": "executing",
                "blocking_open_questions": 0,
                "stage_counts": {
                    "total": 1,
                    "planned": 0,
                    "in_progress": 1,
                    "completed": 0,
                    "blocked": 0,
                    "accepted": 0,
                },
                "active_phase_id": "phase-1-demo",
                "active_task_id": "task-1-demo",
                "bindings": [binding],
                "amendment_divergence": False,
            }
        ],
        "diagnostics": [],
    }


def _binding_entry(**extra: object) -> dict:
    entry: dict[str, object] = {
        "task_id": "task-1-demo",
        "execution_id": "exec-1",
        "repository_id": "work-bundle-main",
        "ownership_state": "active",
        "current_owner": "task-1-demo",
        "checkout_presence": "present",
        "lifecycle_status": "active",
    }
    entry.update(extra)
    return entry


# ---------------------------------------------------------------------------
# 1. Meta-schema & standalone checks
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    ["compiled-task-brief-v2", "plan-v2", "phase-v3", "task-v5"],
)
def test_updated_contract_schemas_are_well_formed_draft_2020_12(name: str) -> None:
    schema = _load_contract_schema(name)
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["$id"] == name
    jsonschema.Draft202012Validator.check_schema(schema)


def test_plan_execution_status_schema_is_well_formed() -> None:
    schema = json.loads(STATUS_SCHEMA_PATH.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)


def test_compiled_brief_v2_schema_is_standalone_with_zero_external_coupling() -> None:
    raw = (CONTRACT / "compiled-task-brief-v2.schema.json").read_text(encoding="utf-8")
    for forbidden_token in (
        "work-bundle-gui",
        "execution-flow",
        "personal-agent-practices",
        "everything-is-mcp",
        "agent-control-plane",
    ):
        assert forbidden_token not in raw


# ---------------------------------------------------------------------------
# 2. compiled-task-brief-v2.schema.json positive & negative cases
# ---------------------------------------------------------------------------


def test_compiled_brief_v2_accepts_minimal_and_full_slim_briefs() -> None:
    minimal = _minimal_v2_brief()
    full = _full_v2_brief()

    _validate_brief_v2_standalone(minimal)
    _validate_brief_v2_standalone(full)
    _validate_contract("compiled-task-brief-v2", minimal)
    _validate_contract("compiled-task-brief-v2", full)


@pytest.mark.parametrize(
    "case",
    [
        "top-level-compiled-context-metrics",
        "top-level-extra-field",
        "unwrapped-brief",
        "wrong-schema-version-1",
        "missing-phase-id",
        "legacy-capability-projection",
        "legacy-semantic-authority",
        "legacy-requirements",
        "legacy-constraints",
        "invalid-obligation-kind-acceptance",
        "invalid-obligation-kind-decision",
        "invalid-obligation-kind-guideline",
        "invalid-obligation-digest",
        "obligation-extra-field",
        "decision-extra-alternatives",
        "decision-extra-references",
        "node-context-forbidden",
        "node-source-refs-forbidden",
        "node-inline-obligations-forbidden",
        "relation-context-forbidden",
        "upstream-contract-obligation-text-leak",
        "business-target-extra-context",
        "target-gap-extra-targets",
        "invalid-files-path-base",
        "missing-files-path-base",
        "escalated-truth-basis-conflict",
        "outline-context-open-questions-forbidden",
        "outline-context-source-knowledge-forbidden",
        "accepted-dependency-extra-field",
    ],
)
def test_compiled_brief_v2_rejects_legacy_bloated_and_malformed_shapes(case: str) -> None:
    brief = _full_v2_brief()
    tb = brief["task_brief"]

    if case == "top-level-compiled-context-metrics":
        brief["compiled_context_metrics"] = {"task_brief_bytes": 10}
    elif case == "top-level-extra-field":
        brief["extra"] = True
    elif case == "unwrapped-brief":
        brief = copy.deepcopy(tb)
    elif case == "wrong-schema-version-1":
        tb["schema_version"] = 1
    elif case == "missing-phase-id":
        tb.pop("phase_id")
    elif case == "legacy-capability-projection":
        tb["capability_projection"] = {"traversal": "runtime_only"}
    elif case == "legacy-semantic-authority":
        tb["semantic_authority"] = {"records": {}}
    elif case == "legacy-requirements":
        tb["requirements"] = ["REQ-001: duplicated"]
    elif case == "legacy-constraints":
        tb["constraints"] = ["CON-001: duplicated"]
    elif case == "invalid-obligation-kind-acceptance":
        tb["obligations"][0]["kind"] = "acceptance"
    elif case == "invalid-obligation-kind-decision":
        tb["obligations"][0]["kind"] = "decision"
    elif case == "invalid-obligation-kind-guideline":
        tb["obligations"][0]["kind"] = "guideline"
    elif case == "invalid-obligation-digest":
        tb["obligations"][0]["digest"] = "not-a-sha256"
    elif case == "obligation-extra-field":
        tb["obligations"][0]["context"] = {}
    elif case == "decision-extra-alternatives":
        tb["decisions"][0]["alternatives"] = ["Rejected option"]
    elif case == "decision-extra-references":
        tb["decisions"][0]["references"] = []
    elif case == "node-context-forbidden":
        tb["source_flow_context"][0]["nodes"][0]["context"] = {"rationale": "bloated"}
    elif case == "node-source-refs-forbidden":
        tb["source_flow_context"][0]["nodes"][0]["source_refs"] = [
            {
                "kind": "codegraph",
                "repository_id": "work-bundle-main",
                "source_node_id": "sym:x",
                "reference": {"type": "source_code", "path": "a.py", "relation": "observes"},
            }
        ]
    elif case == "node-inline-obligations-forbidden":
        tb["source_flow_context"][0]["nodes"][0]["obligations"] = [
            {"id": "REQ-001", "kind": "requirement", "text": "duplicated prose"}
        ]
    elif case == "relation-context-forbidden":
        tb["source_flow_context"][0]["relations"][0]["context"] = {"rationale": "bloated"}
    elif case == "upstream-contract-obligation-text-leak":
        tb["source_flow_context"][0]["upstream_contracts"][0]["obligations"] = [
            {"id": "CON-001", "text": "leaked upstream prose"}
        ]
    elif case == "business-target-extra-context":
        tb["source_flow_context"][0]["business_targets"][0]["context"] = {}
    elif case == "target-gap-extra-targets":
        tb["source_flow_context"][0]["target_gaps"][0]["targets"] = [{"kind": "node", "ids": ["bf-brief-contract"]}]
    elif case == "invalid-files-path-base":
        tb["files"]["path_base"] = "repo_root"
    elif case == "missing-files-path-base":
        tb["files"].pop("path_base")
    elif case == "escalated-truth-basis-conflict":
        tb["truth_basis"]["conflict_status"] = "escalate"
    elif case == "outline-context-open-questions-forbidden":
        tb["outline_context"]["open_questions"] = []
    elif case == "outline-context-source-knowledge-forbidden":
        tb["outline_context"]["source_knowledge"] = []
    elif case == "accepted-dependency-extra-field":
        tb["accepted_dependencies"][0]["full_diff"] = "diff --git a/x b/x"
    else:  # pragma: no cover
        raise AssertionError(f"Unhandled case: {case}")

    with pytest.raises(jsonschema.ValidationError):
        _validate_brief_v2_standalone(brief)


# ---------------------------------------------------------------------------
# 3. plan-v2 & phase-v3 inline minItems: 0 relaxation (v1/v2 frozen intact)
# ---------------------------------------------------------------------------


def test_plan_v2_admits_empty_phase_index_while_plan_v1_rejects_it() -> None:
    plan_v2 = _load_contract_schema("plan-v2")
    plan_v1 = _load_contract_schema("plan-v1")
    assert plan_v2["properties"]["phase_index"]["minItems"] == 0
    assert plan_v1["properties"]["phase_index"]["minItems"] == 1

    empty_plan = _plan_record([])
    _validate_contract("plan-v2", empty_plan)
    with pytest.raises(jsonschema.ValidationError):
        _validate_contract("plan-v1", empty_plan)

    populated = _plan_record([{"id": "phase-1-core", "order": 1}])
    _validate_contract("plan-v2", populated)
    _validate_contract("plan-v1", populated)

    invalid_entry = _plan_record([{"id": "bad-id", "order": 0}])
    with pytest.raises(jsonschema.ValidationError):
        _validate_contract("plan-v2", invalid_entry)


@pytest.mark.parametrize("version", [1, 2])
def test_phase_v3_admits_empty_task_index_on_both_branches_while_phase_v2_rejects_it(version: int) -> None:
    phase_v3 = _load_contract_schema("phase-v3")
    phase_v2 = _load_contract_schema("phase-v2")
    assert phase_v3["oneOf"][0]["properties"]["task_index"]["minItems"] == 0
    assert phase_v3["oneOf"][1]["properties"]["task_index"]["minItems"] == 0
    assert phase_v2["$defs"]["taskIndex"]["minItems"] == 1

    empty_phase = _phase_record(version, [])
    _validate_contract("phase-v3", empty_phase)
    with pytest.raises(jsonschema.ValidationError):
        _validate_contract("phase-v2", empty_phase)

    populated = _phase_record(version, [{"id": "task-1-core", "order": 1}])
    _validate_contract("phase-v3", populated)
    _validate_contract("phase-v2", populated)

    invalid_entry = _phase_record(version, [{"id": "bad-task", "order": 0}])
    with pytest.raises(jsonschema.ValidationError):
        _validate_contract("phase-v3", invalid_entry)


# ---------------------------------------------------------------------------
# 4. task-v5 strictly mutually exclusive oneOf (2 | 3 | 4) & optional forbidden_files
# ---------------------------------------------------------------------------


def test_task_v5_uses_three_strictly_mutually_exclusive_oneof_branches() -> None:
    task_v5 = _load_contract_schema("task-v5")
    assert len(task_v5["oneOf"]) == 3
    assert task_v5["oneOf"][0] == {"$ref": "task-v4.schema.json#/oneOf/0"}
    assert task_v5["oneOf"][1]["properties"]["schema_version"] == {"const": 3}
    assert task_v5["oneOf"][2]["properties"]["schema_version"] == {"const": 4}
    assert "forbidden_files" in task_v5["oneOf"][1]["properties"]
    assert "forbidden_files" in task_v5["oneOf"][2]["properties"]
    assert "forbidden_files" not in task_v5["oneOf"][1]["required"]
    assert "forbidden_files" not in task_v5["oneOf"][2]["required"]

    # Check mutual exclusivity explicitly: each version matches exactly one branch.
    for version in (2, 3, 4):
        sample = _task_record(version)
        matched_branches = []
        for idx in range(3):
            branch_schema = {
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "$ref": (CONTRACT / "task-v5.schema.json").as_uri() + f"#/oneOf/{idx}",
            }
            validator = jsonschema.Draft202012Validator(branch_schema, registry=REGISTRY)
            if validator.is_valid(sample):
                matched_branches.append(idx)
        assert matched_branches == [version - 2]


@pytest.mark.parametrize("version", [3, 4])
def test_task_v5_allows_optional_forbidden_files_on_v3_and_v4_without_mutating_v3_or_v4_schemas(
    version: int,
) -> None:
    base = _task_record(version)
    _validate_contract("task-v5", base)

    with_empty = copy.deepcopy(base)
    with_empty["forbidden_files"] = []
    _validate_contract("task-v5", with_empty)

    with_paths = copy.deepcopy(base)
    with_paths["forbidden_files"] = ["references/frozen.schema.json", "docs/**"]
    with_paths["repository_ids"] = ["work-bundle-main"]
    _validate_contract("task-v5", with_paths)

    # Released task-v3 and task-v4 remain byte-intact and reject forbidden_files.
    if version == 3:
        with pytest.raises(jsonschema.ValidationError):
            _validate_contract("task-v3", with_paths)
        with pytest.raises(jsonschema.ValidationError):
            _validate_contract("task-v4", with_paths)

    # Malformed forbidden_files entries are rejected.
    bad_empty_str = copy.deepcopy(base)
    bad_empty_str["forbidden_files"] = [""]
    with pytest.raises(jsonschema.ValidationError):
        _validate_contract("task-v5", bad_empty_str)

    bad_type = copy.deepcopy(base)
    bad_type["forbidden_files"] = [123]
    with pytest.raises(jsonschema.ValidationError):
        _validate_contract("task-v5", bad_type)


def test_task_v5_keeps_v2_read_only_legacy_and_v3_without_source_node_ids() -> None:
    v2 = _task_record(2)
    _validate_contract("task-v5", v2)
    _validate_contract("task-v4", v2)

    v2_forbidden = copy.deepcopy(v2)
    v2_forbidden["forbidden_files"] = ["src/frozen.py"]
    with pytest.raises(jsonschema.ValidationError):
        _validate_contract("task-v5", v2_forbidden)

    v2_nodes = copy.deepcopy(v2)
    v2_nodes["source_node_ids"] = ["if-node-1"]
    with pytest.raises(jsonschema.ValidationError):
        _validate_contract("task-v5", v2_nodes)

    v3_nodes = _task_record(3)
    v3_nodes["source_node_ids"] = ["if-node-1"]
    with pytest.raises(jsonschema.ValidationError):
        _validate_contract("task-v5", v3_nodes)


# ---------------------------------------------------------------------------
# 5. plan-execution-status-v1.schema.json optional nullable_safe_id phase_id
# ---------------------------------------------------------------------------


def test_plan_execution_status_v1_admits_optional_nullable_safe_id_phase_id() -> None:
    schema = json.loads(STATUS_SCHEMA_PATH.read_text(encoding="utf-8"))
    binding_def = schema["$defs"]["task_binding_entry"]
    assert "phase_id" not in binding_def["required"]
    assert binding_def["properties"]["phase_id"] == {"$ref": "#/$defs/nullable_safe_id"}

    validator = jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())
    # Historical binding without phase_id remains valid.
    validator.validate(_status_payload(_binding_entry()))
    # Binding with valid safe_id phase_id is valid.
    validator.validate(_status_payload(_binding_entry(phase_id="phase-1-foundation")))
    # Binding with null phase_id is valid.
    validator.validate(_status_payload(_binding_entry(phase_id=None)))

    for bad_phase_id in ("", "../escape", "bad phase id", 42):
        with pytest.raises(jsonschema.ValidationError):
            validator.validate(_status_payload(_binding_entry(phase_id=bad_phase_id)))
