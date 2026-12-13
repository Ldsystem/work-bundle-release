"""Self-contained end-to-end architecture orchestration closure pressure tests."""
from __future__ import annotations

import argparse
import copy
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
ORCHESTRATION = ROOT / "scripts/orchestration"
loaded_core = sys.modules.get("core")
loaded_core_path = Path(getattr(loaded_core, "__file__", "")) if loaded_core is not None else None
if loaded_core_path is not None and ORCHESTRATION not in loaded_core_path.parents:
    sys.modules.pop("core", None)
sys.path.insert(0, str(ORCHESTRATION))

import artifact_store as store  # noqa: E402
import dispatcher  # noqa: E402
import execution_context  # noqa: E402
import outlines  # noqa: E402
import plans  # noqa: E402
import review_identity  # noqa: E402
import specs  # noqa: E402

CONTRACT = ROOT / "references/assets/orchestration/contract"
LEGACY_CATALOG_V16 = CONTRACT / "legacy/artifact-family-catalog-v16.yaml"
CATALOG = store.CURRENT_CATALOG_PATH


def _init_canonical_workspace(tmp_path_factory: pytest.TempPathFactory, name: str) -> Path:
    root = tmp_path_factory.mktemp(name)
    (root / ".work-bundle/orchestration").mkdir(parents=True, exist_ok=True)
    metadata = root / ".work-bundle/project.yaml"
    metadata.write_text(
        yaml.safe_dump({
            "metadata_version": 4,
            "authority": "canonical",
            "workspace": {"id": f"wb-{name}", "slug": name, "mode": "multi-repository"},
            "control_plane": {
                "schema_version": 1,
                "repository": {"remote": ""},
                "sync_policy": {"mode": "manual"},
            },
            "source_repositories": [
                {
                    "id": repo_id,
                    "role": "source",
                    "locator": {"type": "manual", "value": f"fixture-{repo_id}"},
                    "default_branch": "main",
                    "workspace_binding": {"type": "member", "name": repo_id},
                    "materialization": {"required": True},
                    "operation_policy": "inherit",
                }
                for repo_id in ("core-svc", "ui-client")
            ],
        }),
        encoding="utf-8",
    )
    return root


def _write_lightweight_spec(root: Path, spec_id: str, *, project: str = "closure") -> None:
    data = {
        "artifact_type": "specification",
        "schema_version": 3,
        "id": spec_id,
        "title": f"Stage {spec_id}",
        "project": project,
        "status": "verified",
        "date_created": "2026-12-03",
        "last_updated": "2026-12-03",
        "purpose": f"Bounded scope for {spec_id}",
        "component": "closure",
        "version": "1",
        "source_knowledge": [],
        "related_handoffs": [],
        "tags": [],
        "execution_workspace": {"isolation": "existing", "profile": "default", "cleanup": "manual"},
        "initial_user_purpose": f"Bounded scope for {spec_id}",
        "requirement_breakdown": [f"Deliver {spec_id}"],
        "truth_basis": {
            "purpose": f"Bounded scope for {spec_id}",
            "as_is_evidence": ["Fixture"],
            "decision_authority": ["none-relevant"],
            "expected_delta": [f"Deliver {spec_id}"],
            "conflict_status": "clear",
        },
        "scope": {"read": ["src/"], "write": ["src/"], "effects": ["Fixture"]},
        "obligations": [{"id": "REQ-001", "kind": "requirement", "text": f"Deliver {spec_id}."}],
        "business_flow": {
            "source_basis": {"kind": "authored", "availability": "unavailable", "repository_ids": [], "summary": "Fixture"},
            "nodes": [{"id": "bf-1", "title": "Entry", "summary": "Entry", "repository_ids": []}],
        },
        "implementation_flow": {
            "nodes": [{"id": "if-1", "title": "Impl", "summary": "Impl", "repository_ids": [], "business_target_ids": ["bf-1"]}],
        },
        "knowledge_disposition": {"disposition": "not-needed", "rationale": "Fixture"},
        "semantic_model_disposition": {"disposition": "not-needed", "rationale": "Fixture"},
    }
    store.write_artifact(CATALOG, "specification", {"workspace_root": root}, data, state="active", body=None)


def _lightweight_settlement_file(root: Path, filename: str) -> Path:
    path = root / ".work-bundle/runtime" / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump({
            "outcome": "accepted",
            "reason": None,
            "closure": {
                "summary": "Stage settled cleanly.",
                "delivery": {
                    "reference": "src/delivered.py",
                    "instructions": "Run unit checks",
                    "observable_result": "Expected stage behavior observed",
                    "limitations": [],
                },
                "validation_outcomes": [
                    {"id": "VAL-STAGE", "result": "passed", "summary": "Stage regression passed"},
                ],
                "knowledge_disposition": {"action": "none", "reason": "Test fixture"},
            },
        }),
        encoding="utf-8",
    )
    return path


def test_end_to_end_optin_architecture_outline_v3_to_spec_v3_brief_and_peer_matching(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    ws = _init_canonical_workspace(tmp_path_factory, "closure-e2e")
    for mod in (outlines, specs, plans, execution_context):
        monkeypatch.setattr(mod, "resolve_workspace_root", lambda _args, root=ws: root)
        if hasattr(mod, "resolve_working_workspace"):
            monkeypatch.setattr(mod, "resolve_working_workspace", lambda _root: None)
    for mod in (outlines, specs, plans):
        monkeypatch.setattr(mod, "rel", lambda path, _args, root=ws: Path(path).relative_to(root).as_posix())

    parser = dispatcher.build_parser()

    # 1. Author pure-YAML outline-specification-v3 with opt-in orch-design-architecture
    outline_semantic = {
        "project": "closure",
        "repository_ids": ["core-svc", "ui-client"],
        "source_knowledge": [{"path": "notes/arch.md", "constraint": "Outline stays coarse without cross-stage task DAG"}],
        "outcomes": [{"id": "OUT-001", "statement": "End-to-end flow-first contracts across stages"}],
        "boundaries": [{"id": "CON-001", "statement": "Respect frozen contracts without stubs"}],
        "business_flow_outline": [
            {
                "id": "FLOW-001",
                "title": "Primary Contract Flow",
                "kind": "primary",
                "steps": ["Author typed contract", "Consume contract downstream"],
                "stage_ids": ["stage-core", "stage-ui"],
            }
        ],
        "modules": [
            {
                "id": "MOD-core",
                "title": "Core Contract Owner",
                "responsibility": "Own schema and validation mechanics",
                "owns": ["contract schema", "validator"],
                "excludes": ["UI rendering"],
                "repository_id": "core-svc",
            },
            {
                "id": "MOD-ui",
                "title": "UI Reader",
                "responsibility": "Present validated contracts read-only",
                "owns": ["contract view"],
                "excludes": ["schema mutation"],
                "repository_id": "ui-client",
            },
        ],
        "contracts": [
            {
                "id": "CTR-001",
                "kind": "schema",
                "owner_stage_id": "stage-core",
                "consumer_stage_ids": ["stage-ui"],
                "producer_module_id": "MOD-core",
                "consumer_module_ids": ["MOD-ui"],
                "statement": "Pure-YAML outline v3 payload contract",
                "source_ids": ["OUT-001", "CON-001"],
            }
        ],
        "allocated_rules": ["pattern-first-composition", "bottom-up-composition-and-closure"],
        "allocated_skills": ["orch-design-architecture"],
        "stages": [
            {
                "id": "stage-core",
                "title": "Core Contracts",
                "intended_outcome": "Deliver validated schema and propagation",
                "source_ids": ["OUT-001", "CON-001"],
                "disposition": "proposed",
                "specification_id": "spec-stage-core",
                "closure": None,
                "reason": None,
                "execution_path": "full",
                "produces_contract_ids": ["CTR-001"],
                "allocated_rules": ["pattern-first-composition", "bottom-up-composition-and-closure"],
                "allocated_skills": ["orch-design-architecture"],
            },
            {
                "id": "stage-ui",
                "title": "UI Presentation",
                "intended_outcome": "Render contracts read-only",
                "source_ids": ["OUT-001"],
                "disposition": "proposed",
                "specification_id": None,
                "closure": None,
                "reason": None,
                "execution_path": None,
                "consumes_contract_ids": ["CTR-001"],
            },
        ],
        "completion": {"state": "open", "summary": None},
        "notes": "Opt-in flow-first architecture roadmap.",
    }
    outline_input = ws / "outline-v3-input.yaml"
    outline_input.write_text(yaml.safe_dump(outline_semantic, sort_keys=False), encoding="utf-8")
    outlines.cmd_write_outline(parser.parse_args([
        "write-outline", "--id", "outline-arch", "--title", "Flow-First Architecture",
        "--purpose", "Coordinate core and UI contracts", "--content-file", str(outline_input),
    ]))
    assert capsys.readouterr().out.strip() == ".work-bundle/orchestration/outline/active/outline-arch.outline.yaml"

    # 2. Author child stage specification-v3 with external upstream producer + touching relations
    spec_semantic = {
        "project": "closure",
        "repository_ids": ["core-svc"],
        "source_knowledge": [{"id": "AUTH-001", "path": "notes/arch.md", "constraint": "Keep core standalone"}],
        "related_handoffs": [],
        "tags": ["architecture"],
        "execution_workspace": {"isolation": "existing", "profile": "default", "cleanup": "manual"},
        "initial_user_purpose": "Implement core contract store and consumer propagation.",
        "requirement_breakdown": ["Deliver CTR-001 producer", "Propagate CTR-001 into downstream tasks"],
        "truth_basis": {
            "purpose": "Bind producer and consumer tasks cleanly",
            "as_is_evidence": ["Outline outline-arch reserves spec-stage-core"],
            "decision_authority": ["AUTH-001"],
            "expected_delta": ["Typed contracts flow from spec into worker briefs"],
            "conflict_status": "clear",
        },
        "scope": {"read": ["src/**"], "write": ["src/**"], "effects": ["Local edits and tests"], "non_goals": ["UI edits"]},
        "obligations": [
            {"id": "REQ-001", "kind": "requirement", "text": "Produce CTR-001 contract runtime."},
            {"id": "REQ-002", "kind": "requirement", "text": "Consume CTR-001 in downstream integration."},
            {"id": "CON-001", "kind": "constraint", "text": "Respect frozen contracts without stubs."},
        ],
        "business_flow": {
            "source_basis": {
                "kind": "authored",
                "availability": "available",
                "summary": "Grounded in outline-arch",
                "repository_ids": ["core-svc"],
            },
            "nodes": [
                {
                    "id": "bf-upstream-design",
                    "kind": "capability",
                    "title": "Upstream Architecture Outline",
                    "summary": "External upstream design producer not allocated to consumer task.",
                    "semantic_state": "proposed",
                    "repository_ids": ["core-svc"],
                    "obligations": [
                        {"id": "CON-999", "kind": "constraint", "text": "PRIVATE UPSTREAM TEXT MUST NOT LEAK"},
                    ],
                    "outputs": [
                        {
                            "id": "outline-contract-bundle",
                            "description": "Typed CTR-001 outline contract bundle",
                            "obligation_ids": ["CON-999"],
                        }
                    ],
                },
                {
                    "id": "bf-core-runtime",
                    "kind": "capability",
                    "title": "Core Runtime Delivery",
                    "summary": "Implements and consumes typed contracts.",
                    "semantic_state": "proposed",
                    "repository_ids": ["core-svc"],
                    "inputs": [
                        {
                            "description": "Consume upstream outline contract bundle",
                            "from": {"node_id": "bf-upstream-design", "output_id": "outline-contract-bundle"},
                            "obligation_ids": ["CON-999"],
                        }
                    ],
                    "outputs": [
                        {"id": "runtime-api", "description": "Validated runtime contract", "obligation_ids": ["REQ-001"]},
                    ],
                    "obligation_ids": ["REQ-001", "REQ-002", "CON-001"],
                },
            ],
            "relations": [
                {
                    "id": "rel-upstream-to-runtime",
                    "source_id": "bf-upstream-design",
                    "target_id": "bf-core-runtime",
                    "kind": "feeds",
                    "obligation_ids": ["REQ-001"],
                }
            ],
        },
        "implementation_flow": {
            "nodes": [
                {
                    "id": "if-core-store",
                    "kind": "component",
                    "title": "Core Store",
                    "summary": "Owns CTR-001 schema and store",
                    "semantic_state": "proposed",
                    "repository_ids": ["core-svc"],
                    "business_target_ids": ["bf-core-runtime"],
                    "outputs": [
                        {"id": "outline-v3-runtime", "description": "Store runtime", "obligation_ids": ["REQ-001"]},
                    ],
                    "obligation_ids": ["REQ-001"],
                },
                {
                    "id": "if-core-consumer",
                    "kind": "component",
                    "title": "Contract Consumer",
                    "summary": "Consumes if-core-store:outline-v3-runtime",
                    "semantic_state": "proposed",
                    "repository_ids": ["core-svc"],
                    "business_target_ids": ["bf-core-runtime"],
                    "inputs": [
                        {
                            "description": "Consume store runtime output",
                            "from": {"node_id": "if-core-store", "output_id": "outline-v3-runtime"},
                            "obligation_ids": ["REQ-001"],
                        }
                    ],
                    "obligation_ids": ["REQ-002", "CON-001"],
                },
                {
                    "id": "if-core-noise",
                    "kind": "component",
                    "title": "Unrelated Auxiliary Utility",
                    "semantic_state": "proposed",
                    "summary": "Unrelated task node used to prove non-matching interfaces do not couple",
                    "repository_ids": ["core-svc"],
                    "business_target_ids": ["bf-core-runtime"],
                    "obligation_ids": ["REQ-002"],
                },
            ],
            "relations": [
                {
                    "id": "rel-store-to-consumer",
                    "source_id": "if-core-store",
                    "target_id": "if-core-consumer",
                    "kind": "feeds",
                }
            ],
        },
        "knowledge_disposition": {"disposition": "not-needed", "rationale": "Closure fixture"},
        "semantic_model_disposition": {"disposition": "not-needed", "rationale": "Closure fixture"},
    }
    spec_input = ws / "spec-core.yaml"
    spec_input.write_text(yaml.safe_dump(spec_semantic, sort_keys=False), encoding="utf-8")
    specs.cmd_write_spec(parser.parse_args([
        "write-spec", "--id", "spec-stage-core", "--title", "Core Contracts Spec",
        "--purpose", "Core contract runtime", "--component", "core", "--content-file", str(spec_input),
    ]))
    capsys.readouterr()
    specs.cmd_set_spec_status(parser.parse_args(["set-spec-status", "--id", "spec-stage-core", "--status", "verified"]))
    capsys.readouterr()

    # Select stage-core and qualify outline-arch
    outline_semantic["stages"][0]["disposition"] = "selected"
    outline_input.write_text(yaml.safe_dump(outline_semantic, sort_keys=False), encoding="utf-8")
    outlines.cmd_write_outline(parser.parse_args([
        "write-outline", "--id", "outline-arch", "--title", "Flow-First Architecture",
        "--purpose", "Coordinate core and UI contracts", "--content-file", str(outline_input),
    ]))
    outlines.cmd_set_outline_status(parser.parse_args(["set-outline-status", "--id", "outline-arch", "--status", "verified"]))
    capsys.readouterr()

    # 3. Compile plan -> phase (with inherited rules/skills) -> peer tasks
    plan_semantic = {
        "source_coverage": [
            {"source_id": "REQ-001", "obligation_kind": "requirement", "phase_ids": ["phase-core"], "task_ids": ["task-producer"]},
            {"source_id": "REQ-002", "obligation_kind": "requirement", "phase_ids": ["phase-core"], "task_ids": ["task-consumer", "task-noise"]},
            {"source_id": "CON-001", "obligation_kind": "constraint", "phase_ids": ["phase-core"], "task_ids": ["task-consumer"]},
        ],
        "authority": {"decision_authority": ["AUTH-001"]},
        "strategy": {"summary": "Deliver store then consumer."},
        "phase_index": [{"id": "phase-core", "order": 1}],
        "dependency_graph": {"nodes": ["task-producer", "task-consumer", "task-noise"], "edges": []},
        "risks": [],
        "validation_strategy": [{"id": "VAL-001", "kind": "process"}],
        "completion_criteria": ["All tasks verified"],
        "knowledge_base_update": {"action": "none", "reason": "Fixture"},
        "semantic_loop": {"mode": "standard"},
        "execution_workspace": {"isolation": "existing", "profile": "default", "cleanup": "manual"},
    }
    plan_file = ws / "plan.yaml"
    plan_file.write_text(yaml.safe_dump(plan_semantic, sort_keys=False), encoding="utf-8")
    plans.cmd_write_plan(parser.parse_args([
        "write-plan", "--id", "plan-core", "--source-spec-id", "spec-stage-core",
        "--title", "Core Plan", "--purpose", "Core delivery", "--component", "core",
        "--content-file", str(plan_file),
    ]))

    phase_semantic = {
        "order": 1,
        "source_ids": ["REQ-001", "REQ-002", "CON-001"],
        "depends_on": [],
        "task_index": [
            {"id": "task-producer", "order": 1},
            {"id": "task-consumer", "order": 2},
            {"id": "task-noise", "order": 3},
        ],
        "barriers": [],
        "validation": [{"kind": "inspection", "mechanism": "Phase tests"}],
        "completion_criteria": ["Phase checks pass"],
        "allocated_rules": [
            {"id": "pattern-first-composition", "requirement": "Phase pattern-first requirement"},
            {"id": "bottom-up-composition-and-closure", "requirement": "Phase bottom-up requirement"},
        ],
        "allocated_skills": ["orch-design-architecture", {"name": "orch-execute-plan"}],
    }
    phase_file = ws / "phase.yaml"
    phase_file.write_text(yaml.safe_dump(phase_semantic, sort_keys=False), encoding="utf-8")
    plans.cmd_write_phase(parser.parse_args([
        "write-phase", "--plan-id", "plan-core", "--phase-id", "phase-core",
        "--title", "Core Phase", "--content-file", str(phase_file),
    ]))

    def _task_payload(
        *,
        task_id: str,
        order: int,
        source_ids: list[str],
        obligations: list[dict],
        source_node_ids: list[str],
        target_files: list[str],
        interfaces: dict,
        allocated_rules: list,
        allocated_skills: list,
        depends_on: list[str] | None = None,
    ) -> dict:
        return {
            "order": order,
            "task_type": "implementation",
            "source_ids": source_ids,
            "source_node_ids": source_node_ids,
            "source_obligations": obligations,
            "truth_basis": {
                "purpose": "Closure task",
                "as_is_evidence": ["Spec verified"],
                "decision_authority": ["AUTH-001"],
                "expected_delta": ["Task implemented"],
                "conflict_status": "clear",
            },
            "depends_on": list(depends_on or []),
            "source_files": ["core-svc/src/base.py"],
            "target_files": target_files,
            "target_symbols": ["handler"],
            "interfaces": interfaces,
            "steps": ["Implement and verify"],
            "validation": [{
                "id": "VAL-001",
                "kind": "process",
                "invariant_ids": ["INV-001"],
                "capability_reason": "Direct process oracle verifies runtime boundary",
                "process": {"argv": ["python3", "-V"], "repository_id": "core-svc", "working_directory": ".", "timeout_seconds": 30},
            }],
            "evidence_capability": {
                "result": "mapped",
                "reason": "Direct test",
                "invariants": [{
                    "id": "INV-001",
                    "invariant": "Task runtime contract invariant holds",
                    "boundary": "integration",
                    "source_ids": source_ids,
                    "task_id": task_id,
                    "evidence_ids": ["VAL-001"],
                    "oracle": "VAL-001",
                    "capability_reason": "Direct process oracle",
                    "freshness": "current-run",
                    "closure_result": "pending",
                }],
            },
            "completion_criteria": ["Passes checks"],
            "methodology": {"primary": "tdd", "skills": ["dev-test-driven-development"]},
            "executor_profile": {"capability": "judgment", "context_mode": "compiled-brief", "review_capability": "judgment"},
            "acceptance_review": {"required": False},
            "allocated_rules": allocated_rules,
            "allocated_skills": allocated_skills,
            "handoff_contract": "executor-result-v2",
        }

    for tid, payload in (
        (
            "task-producer",
            _task_payload(
                task_id="task-producer",
                order=1,
                source_ids=["REQ-001"],
                obligations=[{"source_id": "REQ-001", "semantic": "REQ-001: Produce CTR-001 contract runtime."}],
                source_node_ids=["if-core-store"],
                target_files=["core-svc/src/store.py"],
                interfaces={
                    "consumes": [],
                    "produces": ["if-core-store:outline-v3-runtime", "CTR-001: pure-YAML outline contract"],
                    "external_targets": [],
                },
                allocated_rules=[],
                allocated_skills=[],
            ),
        ),
        (
            "task-consumer",
            _task_payload(
                task_id="task-consumer",
                order=2,
                source_ids=["REQ-002", "CON-001"],
                obligations=[
                    {"source_id": "REQ-002", "semantic": "REQ-002: Consume CTR-001 in downstream integration."},
                    {"source_id": "CON-001", "semantic": "CON-001: Respect frozen contracts without stubs."},
                ],
                source_node_ids=["bf-core-runtime", "if-core-consumer"],
                target_files=["core-svc/src/consumer.py"],
                interfaces={
                    "consumes": ["Consumes if-core-store:outline-v3-runtime and CTR-001"],
                    "produces": [],
                    "external_targets": [],
                },
                allocated_rules=[
                    {"id": "bottom-up-composition-and-closure", "requirement": "Task override: prove consumer integration"},
                    "verification-evidence-before-claim",
                ],
                allocated_skills=[{"id": "dev-code-review"}],
                depends_on=[],
            ),
        ),
        (
            "task-noise",
            _task_payload(
                task_id="task-noise",
                order=3,
                source_ids=["REQ-002"],
                obligations=[{"source_id": "REQ-002", "semantic": "REQ-002: Consume CTR-001 in downstream integration."}],
                source_node_ids=["if-core-noise"],
                target_files=["core-svc/src/noise.py"],
                interfaces={
                    "consumes": ["http://localhost:8080/health", "note: unrelated label"],
                    "produces": ["db-host:5432"],
                    "external_targets": [{
                        "target_id": "service.dev.box",
                        "permitted_actions": ["run"],
                        "purpose": "Inspect CTR-001 if-core-store:outline-v3-runtime remotely",
                    }],
                },
                allocated_rules=[],
                allocated_skills=[],
            ),
        ),
    ):
        tf = ws / f"{tid}.yaml"
        tf.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
        plans.cmd_write_task(parser.parse_args([
            "write-task", "--plan-id", "plan-core", "--phase-id", "phase-core",
            "--task-id", tid, "--title", tid, "--content-file", str(tf),
        ]))
    capsys.readouterr()

    # Negative admission check: task-consumer missing depends_on: [task-producer] fails validate-plan
    missing_dep_report = plans.validate_plan(ws, "plan-core")
    assert missing_dep_report["valid"] is False
    assert any(
        err["code"] == "flow.missing-composition-dependency"
        and err["consumer_task_id"] == "task-consumer"
        and err["producer_task_id"] == "task-producer"
        for err in missing_dep_report["errors"]
    )

    # Restore depends_on: ["task-producer"] on task-consumer -> validate-plan passes cleanly
    consumer_with_dep = _task_payload(
        task_id="task-consumer",
        order=2,
        source_ids=["REQ-002", "CON-001"],
        obligations=[
            {"source_id": "REQ-002", "semantic": "REQ-002: Consume CTR-001 in downstream integration."},
            {"source_id": "CON-001", "semantic": "CON-001: Respect frozen contracts without stubs."},
        ],
        source_node_ids=["bf-core-runtime", "if-core-consumer"],
        target_files=["core-svc/src/consumer.py"],
        interfaces={
            "consumes": ["Consumes if-core-store:outline-v3-runtime and CTR-001"],
            "produces": [],
            "external_targets": [],
        },
        allocated_rules=[
            {"id": "bottom-up-composition-and-closure", "requirement": "Task override: prove consumer integration"},
            "verification-evidence-before-claim",
        ],
        allocated_skills=[{"id": "dev-code-review"}],
        depends_on=["task-producer"],
    )
    consumer_tf = ws / "task-consumer.yaml"
    consumer_tf.write_text(yaml.safe_dump(consumer_with_dep, sort_keys=False), encoding="utf-8")
    plans.cmd_write_task(parser.parse_args([
        "write-task", "--plan-id", "plan-core", "--phase-id", "phase-core",
        "--task-id", "task-consumer", "--title", "task-consumer", "--content-file", str(consumer_tf),
    ]))
    capsys.readouterr()
    admitted_report = plans.validate_plan(ws, "plan-core")
    assert admitted_report["valid"] is True, admitted_report["errors"]

    # 4. Verify compiled task brief inheritance + external upstream_contracts + touching relations
    consumer_task_path = ws / ".work-bundle/orchestration/plan/active/plan-core/phase-core/task-consumer.task.yaml"
    brief = execution_context.static_task_brief(ws, consumer_task_path)
    assert brief["allocated_rules"] == [
        {"id": "pattern-first-composition", "requirement": "Phase pattern-first requirement"},
        {"id": "bottom-up-composition-and-closure", "requirement": "Task override: prove consumer integration"},
        {"id": "verification-evidence-before-claim", "requirement": "Apply this allocated rule."},
    ]
    assert brief["methodology"]["skills"] == [
        "orch-design-architecture",
        "dev-test-driven-development",
        "orch-execute-plan",
        "dev-code-review",
    ]
    flow_ctx = brief["source_flow_context"][0]
    assert flow_ctx["role"] == "context"
    upstream_pairs = {(row["node_id"], row["output_id"]) for row in flow_ctx["upstream_contracts"]}
    assert upstream_pairs == {
        ("bf-upstream-design", "outline-contract-bundle"),
        ("if-core-store", "outline-v3-runtime"),
    }
    assert "PRIVATE UPSTREAM TEXT MUST NOT LEAK" not in json.dumps(brief)
    assert "CON-999" not in {row["id"] for row in brief["obligations"]}
    assert {rel["id"] for rel in flow_ctx["relations"]} == {"rel-upstream-to-runtime", "rel-store-to-consumer"}

    # 5. Verify guarded peer contract-token matching & historical exact-string review hash retention
    all_tasks = plans._current_plan_tasks(argparse.Namespace(workspace_root=str(ws), project_root=None), "plan-core")
    affected = plans._mechanically_affected_tasks(
        argparse.Namespace(workspace_root=str(ws), project_root=None), all_tasks["task-producer"],
    )
    assert affected == ["task-consumer", "task-producer"]

    identities = review_identity._task_authority_identities(ws, "plan-core", "task-producer")
    assert len(identities) >= 3
    current_token_id, prior_exact_id = identities[0], identities[-1]
    assert current_token_id != prior_exact_id
    assert review_identity.task_authority_identity_is_current(ws, "plan-core", "task-producer", current_token_id) is True
    assert review_identity.task_authority_identity_is_current(ws, "plan-core", "task-producer", prior_exact_id) is True


def test_standalone_and_lightweight_rule_triggers_activate_without_optin_skill() -> None:
    index = yaml.safe_load((ROOT / "rules/index.yaml").read_text(encoding="utf-8"))
    by_id = {entry["id"]: entry for entry in index["rules"]}

    pfc = by_id["pattern-first-composition"]
    buc = by_id["bottom-up-composition-and-closure"]
    for entry in (pfc, buc):
        assert entry["load"] == "conditional"
        assert entry["enforcement"] == "must"
        assert entry["requires"] == []
        joined = " ".join(entry["applies_when"]).lower()
        assert "standalone" in joined and "lightweight" in joined
        assert "orch-design-architecture" not in joined

    assert "outline" in " ".join(pfc["applies_when"]).lower()
    assert "specification" in " ".join(pfc["applies_when"]).lower()
    assert "phase" in " ".join(buc["applies_when"]).lower()
    assert "task" in " ".join(buc["applies_when"]).lower()

    assert len((ROOT / "rules/pattern-first-composition.md").read_text(encoding="utf-8").split()) <= 300
    assert len((ROOT / "rules/bottom-up-composition-and-closure.md").read_text(encoding="utf-8").split()) <= 300
    assert len((ROOT / "skills/orch-design-architecture/SKILL.md").read_text(encoding="utf-8").split()) <= 600


def test_legacy_outline_md_and_v3_outline_yaml_coexist_across_update_settle_index_and_archive(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    ws = _init_canonical_workspace(tmp_path_factory, "closure-coexist")
    _write_lightweight_spec(ws, "spec-legacy-light")
    _write_lightweight_spec(ws, "spec-v3-light")
    monkeypatch.setattr(outlines, "resolve_workspace_root", lambda _args: ws)
    monkeypatch.setattr(outlines, "resolve_working_workspace", lambda _root: None)
    monkeypatch.setattr(outlines, "rel", lambda path, _args: Path(path).relative_to(ws).as_posix())
    parser = dispatcher.build_parser()

    # Legacy v2 Markdown outline (seeded read-only via historical catalog; settled & closed)
    v2_data = {
        "artifact_type": "outline-specification",
        "schema_version": 2,
        "id": "outline-legacy",
        "title": "Legacy V2",
        "project": "closure",
        "status": "verified",
        "date_created": "2026-12-03",
        "last_updated": "2026-12-03",
        "purpose": "Preserve read-only legacy markdown outline compatibility",
        "source_knowledge": [],
        "outcomes": [{"id": "OUT-001", "statement": "Legacy markdown outcome"}],
        "boundaries": [],
        "stages": [{
            "id": "stage-legacy",
            "title": "Legacy Stage",
            "intended_outcome": "Legacy delivery",
            "source_ids": ["OUT-001"],
            "disposition": "accepted",
            "specification_id": "spec-legacy-light",
            "closure": yaml.safe_load(_lightweight_settlement_file(ws, "seed-legacy.yaml").read_text(encoding="utf-8"))["closure"],
            "reason": None,
            "execution_path": "lightweight",
        }],
        "completion": {"state": "completed", "summary": "Completed outline-legacy"},
    }
    legacy_policy = store.family_policy(store.load_catalog(LEGACY_CATALOG_V16), "outline-specification")
    legacy_md_variant = next(v for v in store.family_variants(legacy_policy) if v["representation"] == "markdown-front-matter")
    legacy_path = store.canonical_artifact_path(legacy_md_variant, {"workspace_root": ws}, identity="outline-legacy", state="active")
    store.atomic_write_bytes(legacy_path, store.serialize_artifact(legacy_md_variant, v2_data, "# Legacy Notes\n"))

    # Active Markdown outline refuses in-place write mutation under Catalog v17
    md_file = ws / "legacy-v2.md"
    md_file.write_bytes(store.serialize_markdown_mapping({"project": "closure"}, "# Legacy Notes\n"))
    with pytest.raises(SystemExit, match="retired"):
        outlines.cmd_write_outline(parser.parse_args([
            "write-outline", "--id", "outline-legacy", "--title", "Legacy V2 Updated",
            "--purpose", "Preserve markdown workflow", "--content-file", str(md_file),
        ]))

    # Pure-YAML v4 outline in the same workspace
    v3_semantic = {
        "project": "closure",
        "repository_ids": ["core-svc"],
        "source_knowledge": [],
        "outcomes": [{"id": "OUT-001", "statement": "Pure-YAML outcome"}],
        "boundaries": [],
        "contracts": [{
            "id": "CTR-001",
            "kind": "schema",
            "owner_stage_id": "stage-v3",
            "statement": "Coexisting v4 contract",
            "source_ids": ["OUT-001"],
        }],
        "stages": [{
            "id": "stage-v3",
            "title": "V3 Stage",
            "intended_outcome": "V3 delivery",
            "source_ids": ["OUT-001"],
            "disposition": "selected",
            "specification_id": "spec-v3-light",
            "closure": None,
            "reason": None,
            "execution_path": "lightweight",
            "produces_contract_ids": ["CTR-001"],
        }],
        "completion": {"state": "open", "summary": None},
    }
    yaml_file = ws / "current-v3.yaml"
    yaml_file.write_text(yaml.safe_dump(v3_semantic, sort_keys=False), encoding="utf-8")
    outlines.cmd_write_outline(parser.parse_args([
        "write-outline", "--id", "outline-v3", "--title", "Current V3",
        "--purpose", "Pure YAML outline", "--content-file", str(yaml_file),
    ]))
    assert capsys.readouterr().out.strip() == ".work-bundle/orchestration/outline/active/outline-v3.outline.yaml"

    # Qualify and settle canonical YAML outline while legacy Markdown outline coexists read-only
    outlines.cmd_set_outline_status(parser.parse_args(["set-outline-status", "--id", "outline-v3", "--status", "verified"]))
    capsys.readouterr()
    settle_file = _lightweight_settlement_file(ws, "settle-outline-v3.yaml")
    outlines.cmd_settle_lightweight_stage(parser.parse_args([
        "settle-lightweight-stage", "--outline-id", "outline-v3", "--stage-id", "stage-v3",
        "--content-file", str(settle_file),
    ]))
    assert json.loads(capsys.readouterr().out)["status"] == "settled-retained"

    indexed = outlines.index_outlines(argparse.Namespace(workspace_root=str(ws), project_root=None))
    assert sorted(row["id"] for row in indexed) == ["outline-legacy", "outline-v3"]

    # Close canonical YAML outline, then archive BOTH (legacy closed Markdown + closed canonical YAML)
    rec = outlines.read_outline(argparse.Namespace(id="outline-v3"))
    closed = copy.deepcopy(rec["data"])
    closed["completion"] = {"state": "completed", "summary": "Completed outline-v3"}
    sem = {k: v for k, v in closed.items() if k not in outlines.STRUCTURAL_INPUT_FIELDS}
    yaml_file.write_text(yaml.safe_dump(sem, sort_keys=False), encoding="utf-8")
    outlines.cmd_write_outline(parser.parse_args([
        "write-outline", "--id", "outline-v3", "--title", closed["title"],
        "--purpose", closed["purpose"], "--content-file", str(yaml_file),
    ]))
    capsys.readouterr()
    for oid in ("outline-legacy", "outline-v3"):
        outlines.cmd_finalize_outline(parser.parse_args(["finalize-outline", "--id", oid]))
        assert json.loads(capsys.readouterr().out)["status"] == "archived"

    assert (ws / ".work-bundle/orchestration/outline/archived/outline-legacy.outline.md").is_file()
    assert (ws / ".work-bundle/orchestration/outline/archived/outline-v3.outline.yaml").is_file()


def test_isolated_toolkit_and_synthetic_global_rules_validate_and_catch_duplicates(tmp_path: Path) -> None:
    home = tmp_path / "home"
    proj = tmp_path / "workspace"
    proj.mkdir(parents=True)
    global_rules = home / ".work-bundle/rules"
    global_rules.mkdir(parents=True)
    (home / ".work-bundle/bootstrap.yaml").write_text(
        "\n".join([
            "bootstrap_version: v1",
            "authority: canonical",
            f"work_bundle_root: {ROOT}",
            "project_registry: $work_bundle_config_root/registry/projects.yaml",
            "skill_registry: $work_bundle_config_root/registry/skill-registry.yaml",
        ]) + "\n",
        encoding="utf-8",
    )
    (global_rules / "synthetic-global-craft.md").write_text(
        "---\n"
        "id: synthetic-global-craft\n"
        "applies_when:\n"
        "  - a synthetic global craft task runs\n"
        "enforcement: must\n"
        "load: conditional\n"
        "requires:\n"
        "  - pattern-first-composition\n"
        "---\n\n"
        "# Synthetic Global Craft\n\n"
        "## Purpose\n\nVerify isolated cross-scope global validation.\n\n"
        "## Must\n\n- Keep global rule IDs disjoint from toolkit core rules.\n\n"
        "## Must Not\n\n- Duplicate a toolkit core rule ID in the global store.\n",
        encoding="utf-8",
    )
    env = {
        **os.environ,
        "HOME": str(home),
        "USERPROFILE": str(home),
        "WB_WORK_BUNDLE_ROOT": str(ROOT),
    }
    base = [sys.executable, str(ROOT / "scripts/wb.py")]
    created = subprocess.run(
        [*base, "create-rules", "--scope", "global", "--project-root", str(proj)],
        cwd=ROOT, env=env, capture_output=True, text=True, check=False,
    )
    assert created.returncode == 0, created.stdout + created.stderr
    validated = subprocess.run(
        [*base, "validate-rules", "--scope", "global", "--project-root", str(proj)],
        cwd=ROOT, env=env, capture_output=True, text=True, check=False,
    )
    assert validated.returncode == 0, validated.stdout + validated.stderr
    assert json.loads(validated.stdout)["failures"] == []

    # Injecting a duplicate rule ID colliding with toolkit core rule must fail
    (global_rules / "pattern-first-composition.md").write_text(
        "---\n"
        "id: pattern-first-composition\n"
        "applies_when:\n"
        "  - duplicate collision probe\n"
        "enforcement: must\n"
        "load: conditional\n"
        "requires: []\n"
        "---\n\n"
        "# Duplicate\n\n## Purpose\n\nCollision probe.\n\n## Must\n\n- Fail.\n\n## Must Not\n\n- Pass.\n",
        encoding="utf-8",
    )
    subprocess.run(
        [*base, "create-rules", "--scope", "global", "--project-root", str(proj)],
        cwd=ROOT, env=env, capture_output=True, text=True, check=True,
    )
    collision = subprocess.run(
        [*base, "validate-rules", "--scope", "global", "--project-root", str(proj)],
        cwd=ROOT, env=env, capture_output=True, text=True, check=False,
    )
    assert collision.returncode == 1
    assert any("duplicate_rule_id:pattern-first-composition" in item for item in json.loads(collision.stdout)["failures"])
