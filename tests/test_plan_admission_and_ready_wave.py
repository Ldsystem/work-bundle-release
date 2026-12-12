"""Tests for static plan admission (orch.py validate-plan), composition-edge wiring,
portable v4 prefix validation, advisory ready-wave scheduling, and next-action-candidates alignment.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import yaml
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = REPO_ROOT / "scripts"
ORCHESTRATION = SCRIPTS / "orchestration"
for path_str in (str(ORCHESTRATION), str(SCRIPTS)):
    if path_str not in sys.path:
        sys.path.insert(0, path_str)

import artifact_store
import dispatcher
import documents
import execution_context
import outlines
import plans
import specs


def _write_yaml(path: Path, payload: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    return path


def _snapshot(root: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(root)): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def _bind_workspace(monkeypatch: pytest.MonkeyPatch, ws: Path) -> None:
    for mod in (outlines, specs, plans, documents, execution_context):
        if hasattr(mod, "resolve_workspace_root"):
            monkeypatch.setattr(mod, "resolve_workspace_root", lambda _args, root=ws: root)
        if hasattr(mod, "resolve_working_workspace"):
            monkeypatch.setattr(mod, "resolve_working_workspace", lambda _root: None)
    for mod in (outlines, specs, plans):
        if hasattr(mod, "rel"):
            monkeypatch.setattr(mod, "rel", lambda path, _args, root=ws: Path(path).relative_to(root).as_posix())


def _v4_workspace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    member_id: str = "core-repo",
    binding_name: str = "core-dir",
) -> Path:
    ws = tmp_path / "ws"
    (ws / ".work-bundle/orchestration/spec/active").mkdir(parents=True, exist_ok=True)
    (ws / ".work-bundle/orchestration/plan/active").mkdir(parents=True, exist_ok=True)
    (ws / ".work-bundle/orchestration/outline/active").mkdir(parents=True, exist_ok=True)
    (ws / binding_name).mkdir(parents=True, exist_ok=True)
    metadata = {
        "metadata_version": 4,
        "authority": "canonical",
        "workspace": {"id": "wb-admission-test", "slug": "admission-test", "mode": "multi-repository"},
        "control_plane": {"schema_version": 1, "repository": {"remote": ""}, "sync_policy": {"mode": "manual"}},
        "source_repositories": [
            {
                "id": member_id,
                "role": "source",
                "remote": {"canonical": "https://example.invalid/core.git", "aliases": []},
                "default_branch": "main",
                "workspace_binding": {"type": "member", "name": binding_name},
                "materialization": {"required": True},
                "operation_policy": "inherit",
            }
        ],
    }
    _write_yaml(ws / ".work-bundle/project.yaml", metadata)
    _bind_workspace(monkeypatch, ws)
    return ws


def _base_flow_spec(
    *,
    impl_nodes: list[dict],
    impl_relations: list[dict] | None = None,
    biz_nodes: list[dict] | None = None,
    biz_gaps: list[dict] | None = None,
    obligations: list[dict] | None = None,
    repo_id: str = "core-repo",
) -> dict:
    bf: dict = {
        "source_basis": {
            "kind": "authored",
            "availability": "available",
            "summary": "Flow-first admission fixture",
            "repository_ids": [repo_id],
        },
        "nodes": biz_nodes or [
            {
                "id": "bf-entry",
                "title": "Business Entry",
                "kind": "capability",
                "semantic_state": "proposed",
                "summary": "Descriptive business flow node",
                "repository_ids": [repo_id],
                "obligation_ids": ["REQ-001"],
                "outputs": [{"id": "biz-out", "description": "Descriptive business output", "obligation_ids": ["REQ-001"]}],
            }
        ],
        "relations": [],
    }
    if biz_gaps:
        bf["gaps"] = biz_gaps
    return {
        "project": "admission",
        "repository_ids": [repo_id],
        "source_knowledge": [{"id": "AUTH-001", "path": "notes/arch.md", "constraint": "Keep standalone"}],
        "related_handoffs": [],
        "tags": ["admission"],
        "execution_workspace": {"isolation": "existing", "profile": "default", "cleanup": "manual"},
        "initial_user_purpose": "Verify flow-first plan admission and scheduling.",
        "requirement_breakdown": ["Produce upstream", "Consume downstream"],
        "truth_basis": {
            "purpose": "Flow-first admission spec",
            "as_is_evidence": ["Fixture verified"],
            "decision_authority": ["AUTH-001"],
            "expected_delta": ["Admission verified"],
            "conflict_status": "clear",
        },
        "scope": {"read": ["src/**"], "write": ["src/**"], "effects": ["Local tests"], "non_goals": []},
        "obligations": obligations or [
            {"id": "REQ-001", "kind": "requirement", "text": "Produce upstream payload."},
            {"id": "REQ-002", "kind": "requirement", "text": "Transform intermediate payload."},
            {"id": "REQ-003", "kind": "requirement", "text": "Deliver final output."},
        ],
        "business_flow": bf,
        "implementation_flow": {
            "nodes": impl_nodes,
            "relations": impl_relations or [],
        },
        "knowledge_disposition": {"disposition": "not-needed", "rationale": "Test fixture"},
        "semantic_model_disposition": {"disposition": "not-needed", "rationale": "Test fixture"},
    }


def _plan_payload(
    *,
    source_coverage: list[dict] | None = None,
    dependency_graph: dict | None = None,
    phase_index: list[dict] | None = None,
    phase_ids: list[str] | None = None,
    task_ids: list[str] | None = None,
) -> dict:
    default_coverage = [
        {
            "source_id": "REQ-001",
            "obligation_kind": "requirement",
            "phase_ids": list(phase_ids or ["phase-1"]),
            "task_ids": list(task_ids or ["task-1"]),
            "validation_ids": ["VAL-001"],
        }
    ]
    payload: dict = {
        "source_coverage": source_coverage if source_coverage is not None else default_coverage,
        "authority": {"decision_authority": ["AUTH-001"]},
        "strategy": {"summary": "Test admission strategy"},
        "dependency_graph": dependency_graph if dependency_graph is not None else {"nodes": [], "edges": []},
        "risks": [],
        "validation_strategy": [{"id": "VAL-001", "kind": "process"}],
        "completion_criteria": ["All checks pass"],
        "knowledge_base_update": {"action": "none", "reason": "Test"},
        "semantic_loop": {"mode": "standard"},
        "execution_workspace": {"isolation": "existing", "profile": "default", "cleanup": "manual"},
    }
    if phase_index is not None:
        payload["phase_index"] = phase_index
    return payload


def _phase_payload(
    *,
    order: int = 1,
    depends_on: list[str] | None = None,
    barriers: list[dict] | None = None,
    source_ids: list[str] | None = None,
    task_index: list[dict] | None = None,
) -> dict:
    payload: dict = {
        "order": order,
        "source_ids": source_ids or ["REQ-001"],
        "depends_on": list(depends_on or []),
        "barriers": list(barriers or []),
        "validation": [{"kind": "inspection", "mechanism": "Phase test"}],
        "completion_criteria": ["Phase checks pass"],
        "allocated_rules": [],
        "allocated_skills": [],
    }
    if task_index is not None:
        payload["task_index"] = task_index
    return payload


def _task_payload(
    *,
    order: int,
    source_node_ids: list[str],
    target_files: list[str],
    depends_on: list[str] | None = None,
    interfaces: dict | None = None,
    source_ids: list[str] | None = None,
    invariant_source_ids: list[str] | None = None,
    repo_id: str = "core-repo",
) -> dict:
    payload: dict = {
        "order": order,
        "task_type": "implementation",
        "source_node_ids": source_node_ids,
        "truth_basis": {
            "purpose": "Admission task",
            "as_is_evidence": ["Spec verified"],
            "decision_authority": ["AUTH-001"],
            "expected_delta": ["Implemented"],
            "conflict_status": "clear",
        },
        "depends_on": list(depends_on or []),
        "source_files": ["core-dir/src/common.py"],
        "target_files": target_files,
        "target_symbols": ["handler"],
        "steps": ["Implement and verify"],
        "validation": [{
            "id": "VAL-001",
            "kind": "process",
            "invariant_ids": ["INV-001"],
            "capability_reason": "Direct process oracle",
            "process": {"argv": ["python3", "-V"], "repository_id": repo_id, "working_directory": ".", "timeout_seconds": 30},
        }],
        "evidence_capability": {
            "result": "mapped",
            "reason": "Direct test",
            "invariants": [{
                "id": "INV-001",
                "invariant": "Task invariant holds",
                "boundary": "integration",
                "source_ids": invariant_source_ids or source_ids or ["REQ-001"],
                "oracle": "VAL-001",
                "capability_reason": "Direct process oracle",
                "freshness": "current-run",
            }],
        },
        "completion_criteria": ["Passes tests"],
        "methodology": {"primary": "tdd", "skills": ["dev-test-driven-development"]},
        "executor_profile": {"capability": "judgment", "context_mode": "compiled-brief", "review_capability": "judgment"},
        "acceptance_review": {"required": False},
        "allocated_rules": [],
        "allocated_skills": [],
        "handoff_contract": "executor-result-v2",
    }
    if interfaces is not None:
        payload["interfaces"] = interfaces
    if source_ids is not None:
        payload["source_ids"] = source_ids
    return payload


def _cli_write_spec(parser: argparse.ArgumentParser, ws: Path, spec_id: str, spec_data: dict) -> None:
    sf = _write_yaml(ws.parent / f"{spec_id}.yaml", spec_data)
    specs.cmd_write_spec(parser.parse_args([
        "write-spec", "--id", spec_id, "--title", spec_id, "--purpose", "test",
        "--component", "core", "--status", "verified", "--content-file", str(sf),
    ]))


def _cli_write_plan(parser: argparse.ArgumentParser, ws: Path, plan_id: str, spec_id: str, plan_data: dict) -> None:
    pf = _write_yaml(ws.parent / f"{plan_id}.yaml", plan_data)
    plans.cmd_write_plan(parser.parse_args([
        "write-plan", "--id", plan_id, "--source-spec-id", spec_id, "--title", plan_id,
        "--purpose", "test", "--component", "core", "--status", "draft", "--content-file", str(pf),
    ]))


def _cli_write_phase(parser: argparse.ArgumentParser, ws: Path, plan_id: str, phase_id: str, phase_data: dict) -> None:
    pf = _write_yaml(ws.parent / f"{phase_id}.yaml", phase_data)
    plans.cmd_write_phase(parser.parse_args([
        "write-phase", "--plan-id", plan_id, "--phase-id", phase_id,
        "--title", phase_id, "--content-file", str(pf),
    ]))


def _cli_write_task(
    parser: argparse.ArgumentParser, ws: Path, plan_id: str, phase_id: str, task_id: str, task_data: dict
) -> None:
    tf = _write_yaml(ws.parent / f"{task_id}.yaml", task_data)
    plans.cmd_write_task(parser.parse_args([
        "write-task", "--plan-id", plan_id, "--phase-id", phase_id,
        "--task-id", task_id, "--title", task_id, "--content-file", str(tf),
    ]))


def _write_accepted_result(
    ws: Path,
    *,
    accepted_id: str,
    plan_id: str,
    task_id: str,
    unresolved_defects: list[str] | None = None,
) -> None:
    data = {
        "artifact_type": "accepted-task-result",
        "schema_version": 3,
        "id": accepted_id,
        "plan_id": plan_id,
        "task_id": task_id,
        "authority_identity": {"id": f"auth-{task_id}", "sha256": "c" * 64},
        "product_identity": {"kind": "worktree", "sha256": "b" * 64},
        "product_sha256": "b" * 64,
        "executor_result": {"id": f"result-{task_id}", "sha256": "a" * 64},
        "implementation_review": None,
        "validation_outcomes": [{"id": "VAL-001", "result": "passed", "summary": "Passed in test"}],
        "unresolved_material_defects": list(unresolved_defects or []),
        "knowledge_disposition": {"action": "none", "reason": "Test fixture"},
        "knowledge_action": "none",
        "date_created": "2026-12-12",
        "last_updated": "2026-12-12",
    }
    catalog = artifact_store.load_catalog(plans.CATALOG_PATH)
    policy = artifact_store.family_policy(catalog, "accepted-task-result")
    path = artifact_store.canonical_artifact_path(
        policy, {"workspace_root": ws}, identity=accepted_id, state="active",
        bindings={"plan": plan_id, "task": task_id},
    )
    _write_yaml(path, data)


# ---------------------------------------------------------------------------
# 1. Primary implementation_flow inputs[].from admission & _mechanically_affected_tasks
# ---------------------------------------------------------------------------

def test_validate_plan_enforces_unique_owner_implementation_flow_edges_and_skips_business_and_self(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("WB_CONFIG_ROOT", str(tmp_path / "empty-cfg"))
    ws = _v4_workspace(tmp_path, monkeypatch)
    parser = dispatcher.build_parser()

    spec_data = _base_flow_spec(
        impl_nodes=[
            {
                "id": "if-a",
                "title": "Producer A",
                "kind": "component",
                "semantic_state": "proposed",
                "summary": "Produces out-a",
                "repository_ids": ["core-repo"],
                "business_target_ids": ["bf-entry"],
                "obligation_ids": ["REQ-001"],
                "inputs": [{"from": {"node_id": "bf-entry", "output_id": "biz-out"}, "description": "Descriptive biz input"}],
                "outputs": [{"id": "out-a", "description": "Output A", "obligation_ids": ["REQ-001"]}],
            },
            {
                "id": "if-a-internal",
                "title": "Internal helper in same task as A",
                "kind": "component",
                "semantic_state": "proposed",
                "summary": "Consumes if-a:out-a inside the same task",
                "repository_ids": ["core-repo"],
                "business_target_ids": ["bf-entry"],
                "obligation_ids": ["REQ-001"],
                "inputs": [{"from": {"node_id": "if-a", "output_id": "out-a"}, "description": "Self-edge"}],
                "outputs": [{"id": "out-a2", "description": "Output A2", "obligation_ids": ["REQ-001"]}],
            },
            {
                "id": "if-b",
                "title": "Middle B",
                "kind": "component",
                "semantic_state": "proposed",
                "summary": "Consumes if-a:out-a",
                "repository_ids": ["core-repo"],
                "business_target_ids": ["bf-entry"],
                "obligation_ids": ["REQ-002"],
                "inputs": [{"from": {"node_id": "if-a", "output_id": "out-a"}, "description": "From A"}],
                "outputs": [{"id": "out-b", "description": "Output B", "obligation_ids": ["REQ-002"]}],
            },
            {
                "id": "if-c",
                "title": "Final C",
                "kind": "component",
                "semantic_state": "proposed",
                "summary": "Consumes if-a:out-a and if-b:out-b",
                "repository_ids": ["core-repo"],
                "business_target_ids": ["bf-entry"],
                "obligation_ids": ["REQ-003"],
                "inputs": [
                    {"from": {"node_id": "if-a", "output_id": "out-a"}, "description": "Transitive from A"},
                    {"from": {"node_id": "if-b", "output_id": "out-b"}, "description": "Direct from B"},
                ],
                "outputs": [{"id": "out-c", "description": "Output C", "obligation_ids": ["REQ-003"]}],
            },
        ],
    )
    _cli_write_spec(parser, ws, "spec-flow", spec_data)
    _cli_write_plan(parser, ws, "plan-flow", "spec-flow", _plan_payload(task_ids=["task-a"]))
    _cli_write_phase(parser, ws, "plan-flow", "phase-1", _phase_payload(order=1))

    # task-a owns both if-a and if-a-internal (self-edge + descriptive business_flow input: both MUST be ignored!)
    _cli_write_task(
        parser, ws, "plan-flow", "phase-1", "task-a",
        _task_payload(order=1, source_node_ids=["if-a", "if-a-internal"], target_files=["core-dir/a.py"]),
    )
    # task-b omits depends_on AND deliberately clears interfaces.consumes -> primary inputs[].from STILL catches it!
    _cli_write_task(
        parser, ws, "plan-flow", "phase-1", "task-b",
        _task_payload(
            order=2, source_node_ids=["if-b"], target_files=["core-dir/b.py"],
            depends_on=[], interfaces={"consumes": [], "produces": ["if-b:out-b"], "external_targets": []},
            invariant_source_ids=["REQ-002"],
        ),
    )
    # task-c depends ONLY on task-b; once task-b depends on task-a, transitive closure satisfies if-a:out-a
    _cli_write_task(
        parser, ws, "plan-flow", "phase-1", "task-c",
        _task_payload(
            order=3, source_node_ids=["if-c"], target_files=["core-dir/c.py"],
            depends_on=["task-b"], interfaces={"consumes": [], "produces": ["if-c:out-c"], "external_targets": []},
            invariant_source_ids=["REQ-003"],
        ),
    )
    capsys.readouterr()

    # Check read-only draft CLI validate-plan exits 1 on hard failure without modifying files
    before = _snapshot(ws)
    with pytest.raises(SystemExit) as caught:
        plans.cmd_validate_plan(parser.parse_args(["validate-plan", "--plan-id", "plan-flow"]))
    assert caught.value.code == 1
    assert _snapshot(ws) == before
    report = json.loads(capsys.readouterr().out)
    assert report["valid"] is False
    assert report["plan_status"] == "draft"
    missing_pairs = {
        (e["consumer_task_id"], e["producer_task_id"], e["edge"])
        for e in report["errors"]
        if e["code"] == "flow.missing-composition-dependency"
    }
    assert ("task-b", "task-a", "if-a:out-a") in missing_pairs
    assert ("task-c", "task-a", "if-a:out-a") in missing_pairs

    # _mechanically_affected_tasks sees task-b and task-c through implementation_flow inputs[].from even without depends_on/interfaces
    all_tasks = plans._current_plan_tasks(argparse.Namespace(workspace_root=str(ws), project_root=None), "plan-flow")
    affected = plans._mechanically_affected_tasks(
        argparse.Namespace(workspace_root=str(ws), project_root=None), all_tasks["task-a"],
    )
    assert affected == ["task-a", "task-b", "task-c"]

    # Add depends_on: ["task-a"] to task-b -> both task-b (direct) and task-c (transitive via task-b) now pass!
    _cli_write_task(
        parser, ws, "plan-flow", "phase-1", "task-b",
        _task_payload(
            order=2, source_node_ids=["if-b"], target_files=["core-dir/b.py"],
            depends_on=["task-a"], interfaces={"consumes": [], "produces": ["if-b:out-b"], "external_targets": []},
            invariant_source_ids=["REQ-002"],
        ),
    )
    capsys.readouterr()
    plans.cmd_validate_plan(parser.parse_args(["validate-plan", "--plan-id", "plan-flow"]))
    ok_report = json.loads(capsys.readouterr().out)
    assert ok_report["valid"] is True, ok_report["errors"]
    assert ok_report["errors"] == []


def test_split_node_ownership_and_uncovered_producer_determinacy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("WB_CONFIG_ROOT", str(tmp_path / "empty-cfg"))
    ws = _v4_workspace(tmp_path, monkeypatch)
    parser = dispatcher.build_parser()

    spec_data = _base_flow_spec(
        impl_nodes=[
            {
                "id": "if-split",
                "title": "Split Node",
                "kind": "component",
                "semantic_state": "proposed",
                "summary": "Split across two tasks",
                "repository_ids": ["core-repo"],
                "business_target_ids": ["bf-entry"],
                "obligation_ids": ["REQ-001"],
                "outputs": [
                    {"id": "out-1", "description": "Owned by split-1", "obligation_ids": ["REQ-001"]},
                    {"id": "out-ambig", "description": "Ambiguous ownership", "obligation_ids": ["REQ-001"]},
                ],
            },
            {
                "id": "if-uncovered",
                "title": "Uncovered Producer",
                "kind": "component",
                "semantic_state": "proposed",
                "summary": "Not mapped to any task",
                "repository_ids": ["core-repo"],
                "business_target_ids": ["bf-entry"],
                "obligation_ids": ["REQ-002"],
                "outputs": [{"id": "out-u", "description": "Uncovered output", "obligation_ids": ["REQ-002"]}],
            },
            {
                "id": "if-consumer",
                "title": "Consumer",
                "kind": "component",
                "semantic_state": "proposed",
                "summary": "Consumes split & uncovered outputs",
                "repository_ids": ["core-repo"],
                "business_target_ids": ["bf-entry"],
                "obligation_ids": ["REQ-003"],
                "inputs": [
                    {"from": {"node_id": "if-split", "output_id": "out-1"}, "description": "Unique split output"},
                    {"from": {"node_id": "if-split", "output_id": "out-ambig"}, "description": "Ambiguous split output"},
                    {"from": {"node_id": "if-uncovered", "output_id": "out-u"}, "description": "Uncovered producer"},
                ],
            },
        ],
        biz_gaps=[{
            "id": "GAP-001",
            "kind": "node-or-branch-addition",
            "targets": [{"kind": "node", "ids": ["bf-entry"]}],
            "summary": "Uncovered business gap",
        }],
    )
    _cli_write_spec(parser, ws, "spec-split", spec_data)
    _cli_write_plan(parser, ws, "plan-split", "spec-split", _plan_payload(task_ids=["task-s1", "task-s2"]))
    _cli_write_phase(parser, ws, "plan-split", "phase-1", _phase_payload(order=1))

    # Two tasks split if-split; ONLY task-s1 declares if-split:out-1 in interfaces.produces; neither declares if-split:out-ambig
    _cli_write_task(
        parser, ws, "plan-split", "phase-1", "task-s1",
        _task_payload(
            order=1, source_node_ids=["if-split"], target_files=["core-dir/s1.py"],
            interfaces={"consumes": [], "produces": ["if-split:out-1"], "external_targets": []},
        ),
    )
    _cli_write_task(
        parser, ws, "plan-split", "phase-1", "task-s2",
        _task_payload(
            order=2, source_node_ids=["if-split"], target_files=["core-dir/s2.py"],
            interfaces={"consumes": [], "produces": [], "external_targets": []},
        ),
    )
    _cli_write_task(
        parser, ws, "plan-split", "phase-1", "task-cons",
        _task_payload(
            order=3, source_node_ids=["if-consumer"], target_files=["core-dir/cons.py"],
            depends_on=[], interfaces={"consumes": [], "produces": [], "external_targets": []},
            invariant_source_ids=["REQ-003"],
        ),
    )
    capsys.readouterr()

    # Unique split producer if-split:out-1 MUST hard-fail; ambiguous split & uncovered producer & uncovered gap are observations ONLY
    rep = plans.validate_plan(ws, "plan-split")
    assert rep["valid"] is False
    assert [e["edge"] for e in rep["errors"] if e["code"] == "flow.missing-composition-dependency"] == ["if-split:out-1"]
    obs_codes = {obs["code"] for obs in rep["observations"]}
    assert {
        "flow.ambiguous-split-producer",
        "flow.uncovered-producer",
        "flow.uncovered-implementation-node",
        "flow.uncovered-business-gap",
    } <= obs_codes

    # Adding depends_on: ["task-s1"] makes plan valid (exits 0 despite advisory observations!)
    _cli_write_task(
        parser, ws, "plan-split", "phase-1", "task-cons",
        _task_payload(
            order=3, source_node_ids=["if-consumer"], target_files=["core-dir/cons.py"],
            depends_on=["task-s1"], interfaces={"consumes": [], "produces": [], "external_targets": []},
            invariant_source_ids=["REQ-003"],
        ),
    )
    capsys.readouterr()
    plans.cmd_validate_plan(parser.parse_args(["validate-plan", "--plan-id", "plan-split"]))
    ok_rep = json.loads(capsys.readouterr().out)
    assert ok_rep["valid"] is True
    assert ok_rep["errors"] == []
    assert ok_rep["summary"]["observation_count"] >= 4


# ---------------------------------------------------------------------------
# 2. Canonical contract tokens, cross-phase coherence, barriers & dependency_graph
# ---------------------------------------------------------------------------

def test_contract_tokens_cross_phase_coherence_barriers_and_dependency_graph(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("WB_CONFIG_ROOT", str(tmp_path / "empty-cfg"))
    ws = _v4_workspace(tmp_path, monkeypatch)
    parser = dispatcher.build_parser()

    spec_data = _base_flow_spec(
        impl_nodes=[
            {
                "id": "if-p1",
                "title": "Phase 1 Producer",
                "kind": "component",
                "semantic_state": "proposed",
                "summary": "Produces API-001",
                "repository_ids": ["core-repo"],
                "business_target_ids": ["bf-entry"],
                "obligation_ids": ["REQ-001"],
                "outputs": [{"id": "out-p1", "description": "P1 output", "obligation_ids": ["REQ-001"]}],
            },
            {
                "id": "if-p2",
                "title": "Phase 2 Consumer",
                "kind": "component",
                "semantic_state": "proposed",
                "summary": "Consumes CTR-001 and API-001",
                "repository_ids": ["core-repo"],
                "business_target_ids": ["bf-entry"],
                "obligation_ids": ["REQ-002"],
            },
        ],
    )
    _cli_write_spec(parser, ws, "spec-ctr", spec_data)

    # Create outline-v3 declaring CTR-001 linked to spec-ctr
    outline_data = {
        "project": "admission",
        "repository_ids": ["core-repo"],
        "source_knowledge": [],
        "outcomes": [{"id": "OUT-001", "statement": "Deliver cross-stage contract"}],
        "boundaries": [{"id": "CON-001", "statement": "Keep boundaries clean"}],
        "business_flow_outline": [
            {
                "id": "FLOW-001",
                "title": "Primary Flow",
                "kind": "primary",
                "steps": ["Produce CTR-001", "Consume CTR-001"],
                "stage_ids": ["stage-0", "stage-1"],
            }
        ],
        "modules": [
            {
                "id": "MOD-core",
                "title": "Core Module",
                "responsibility": "Own CTR-001",
                "owns": ["contracts"],
                "excludes": [],
                "repository_id": "core-repo",
            }
        ],
        "contracts": [
            {
                "id": "CTR-001",
                "kind": "schema",
                "owner_stage_id": "stage-0",
                "consumer_stage_ids": ["stage-1"],
                "producer_module_id": "MOD-core",
                "consumer_module_ids": ["MOD-core"],
                "statement": "Cross-stage API contract",
                "source_ids": ["OUT-001"],
            }
        ],
        "stages": [
            {
                "id": "stage-0",
                "title": "Upstream",
                "intended_outcome": "Produce CTR-001",
                "source_ids": ["OUT-001"],
                "disposition": "proposed",
                "execution_path": "full",
                "specification_id": None,
                "produces_contract_ids": ["CTR-001"],
                "closure": None,
                "reason": None,
            },
            {
                "id": "stage-1",
                "title": "Current",
                "intended_outcome": "Consume CTR-001",
                "source_ids": ["OUT-001"],
                "disposition": "selected",
                "execution_path": "full",
                "specification_id": "spec-ctr",
                "consumes_contract_ids": ["CTR-001"],
                "closure": None,
                "reason": None,
            },
        ],
        "completion": {"state": "open", "summary": None},
    }
    of = _write_yaml(tmp_path / "outline.yaml", outline_data)
    outlines.cmd_write_outline(parser.parse_args([
        "write-outline", "--id", "outline-ctr", "--title", "Outline",
        "--purpose", "Contract tests", "--status", "verified",
        "--schema-version", "3", "--content-file", str(of),
    ]))
    _cli_write_plan(
        parser, ws, "plan-ctr", "spec-ctr",
        _plan_payload(
            task_ids=["task-p1"],
            dependency_graph={
                "nodes": ["task-p1", "task-dangling"],
                "edges": [{"from": "task-p1", "to": "task-p2"}],
                "custom_freeform_note": {"arbitrary": True},
            }
        ),
    )
    _cli_write_phase(
        parser, ws, "plan-ctr", "phase-1",
        _phase_payload(
            order=1,
            depends_on=[],
            barriers=[
                {"id": "bar-dangling", "participants": ["task-p1", "task-missing"], "after_phases": ["phase-missing"]},
                {"id": "bar-freeform", "custom_condition": "manual check"},
            ],
        ),
    )
    # phase-2 omits depends_on: ["phase-1"] even though task-p2 depends on task-p1
    _cli_write_phase(parser, ws, "plan-ctr", "phase-2", _phase_payload(order=2, depends_on=[]))

    _cli_write_task(
        parser, ws, "plan-ctr", "phase-1", "task-p1",
        _task_payload(
            order=1, source_node_ids=["if-p1"], target_files=["core-dir/p1.py"],
            interfaces={"consumes": ["CTR-001"], "produces": ["if-p1:out-p1", "API-001"], "external_targets": []},
        ),
    )
    _cli_write_task(
        parser, ws, "plan-ctr", "phase-2", "task-p2",
        _task_payload(
            order=1, source_node_ids=["if-p2"], target_files=["core-dir/p2.py"],
            depends_on=["task-p1"],
            invariant_source_ids=["REQ-002"],
            interfaces={
                "consumes": [
                    "CTR-999",
                    "if-p1:missing-out",
                    "Uses API-001 and prose IFACE-999",
                ],
                "produces": [],
                "external_targets": [],
            },
        ),
    )
    capsys.readouterr()

    rep = plans.validate_plan(ws, "plan-ctr")
    assert rep["valid"] is False
    error_codes = {e["code"] for e in rep["errors"]}
    assert {
        "phase.cross-phase-coherence",
        "contract.unresolved-ctr",
        "contract.unresolved-node-output",
        "barrier.dangling-task-ref",
        "barrier.dangling-phase-ref",
        "dependency_graph.dangling-task-ref",
    } <= error_codes
    obs_codes = {o["code"] for o in rep["observations"]}
    assert {
        "contract.unmatched-advisory-token",
        "barrier.unrecognized-shape",
        "dependency_graph.unrecognized-shape",
    } <= obs_codes

    # Fix all hard errors while keeping prose unmatched IFACE-999 + free-form barrier/graph shapes -> valid=True!
    _cli_write_plan(
        parser, ws, "plan-ctr", "spec-ctr",
        _plan_payload(
            task_ids=["task-p1"],
            dependency_graph={
                "nodes": ["task-p1", "task-p2"],
                "edges": [{"from": "task-p1", "to": "task-p2"}],
                "custom_freeform_note": {"arbitrary": True},
            }
        ),
    )
    _cli_write_phase(
        parser, ws, "plan-ctr", "phase-1",
        _phase_payload(
            order=1, depends_on=[],
            barriers=[
                {"id": "bar-valid", "participants": ["task-p1"], "convergence_owner": "task-p2"},
                {"id": "bar-freeform", "custom_condition": "manual check"},
            ],
        ),
    )
    _cli_write_phase(parser, ws, "plan-ctr", "phase-2", _phase_payload(order=2, depends_on=["phase-1"]))
    _cli_write_task(
        parser, ws, "plan-ctr", "phase-2", "task-p2",
        _task_payload(
            order=1, source_node_ids=["if-p2"], target_files=["core-dir/p2.py"],
            depends_on=["task-p1"],
            invariant_source_ids=["REQ-002"],
            interfaces={
                "consumes": ["CTR-001", "Uses API-001 and prose IFACE-999"],
                "produces": [],
                "external_targets": [],
            },
        ),
    )
    ok_rep = plans.validate_plan(ws, "plan-ctr")
    assert ok_rep["valid"] is True, ok_rep["errors"]
    assert ok_rep["errors"] == []
    assert {"contract.unmatched-advisory-token", "barrier.unrecognized-shape", "dependency_graph.unrecognized-shape"} <= {
        o["code"] for o in ok_rep["observations"]
    }

    # Verify intra-plan API-001 missing depends_on hard-fails
    _cli_write_task(
        parser, ws, "plan-ctr", "phase-2", "task-p2",
        _task_payload(
            order=1, source_node_ids=["if-p2"], target_files=["core-dir/p2.py"],
            depends_on=[],
            invariant_source_ids=["REQ-002"],
            interfaces={"consumes": ["API-001"], "produces": [], "external_targets": []},
        ),
    )
    missing_api = plans.validate_plan(ws, "plan-ctr")
    assert missing_api["valid"] is False
    assert any(
        e["code"] == "contract.missing-producer-dependency" and e["token"] == "API-001"
        for e in missing_api["errors"]
    )


# ---------------------------------------------------------------------------
# 3. Portable v4 prefix validation reads zero device_bindings / CodeGraph
# ---------------------------------------------------------------------------

def test_validate_plan_portable_v4_prefixes_never_reads_registry_or_codegraph(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WB_CONFIG_ROOT", str(tmp_path / "nonexistent-config"))
    ws = _v4_workspace(tmp_path, monkeypatch, member_id="svc-core", binding_name="services-core")
    parser = dispatcher.build_parser()

    spec_data = _base_flow_spec(
        repo_id="svc-core",
        impl_nodes=[{
            "id": "if-svc", "title": "Service", "kind": "component",
            "semantic_state": "proposed", "summary": "Svc", "repository_ids": ["svc-core"],
            "business_target_ids": ["bf-entry"], "obligation_ids": ["REQ-001"],
        }],
    )
    _cli_write_spec(parser, ws, "spec-p", spec_data)
    _cli_write_plan(parser, ws, "plan-p", "spec-p", _plan_payload(task_ids=["task-p1"]))
    _cli_write_phase(parser, ws, "plan-p", "phase-1", _phase_payload(order=1))
    _cli_write_task(
        parser, ws, "plan-p", "phase-1", "task-p1",
        _task_payload(
            order=1, source_node_ids=["if-svc"],
            target_files=["services-core/src/a.py", ".work-bundle/orchestration/docs/guide.md"],
            repo_id="svc-core",
        ),
    )

    # Poison registry / bootstrap / CodeGraph entrypoints to prove validate-plan never touches them
    import core as orch_core
    monkeypatch.setattr(
        orch_core._infrastructure, "load_project_registry",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("device registry must not be read")),
    )
    monkeypatch.setattr(
        orch_core._infrastructure, "load_bootstrap",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("bootstrap must not be read")),
    )
    if hasattr(execution_context, "inspect_codegraph"):
        monkeypatch.setattr(
            execution_context, "inspect_codegraph",
            lambda *a, **kw: (_ for _ in ()).throw(AssertionError("CodeGraph must not be read")),
        )

    ok_rep = plans.validate_plan(ws, "plan-p")
    assert ok_rep["valid"] is True, ok_rep["errors"]

    # Corrupt stored task target_files to unprefixed path on disk -> validate-plan rejects portably
    task_path = ws / ".work-bundle/orchestration/plan/active/plan-p/phase-1/task-p1.task.yaml"
    stored = yaml.safe_load(task_path.read_text(encoding="utf-8"))
    stored["target_files"] = ["src/unprefixed.py"]
    task_path.write_text(yaml.safe_dump(stored, sort_keys=False), encoding="utf-8")

    bad_rep = plans.validate_plan(ws, "plan-p")
    assert bad_rep["valid"] is False
    assert any(e["code"] == "task.target-prefix-invalid" for e in bad_rep["errors"])


# ---------------------------------------------------------------------------
# 4. Advisory orch.py ready-wave & next-action-candidates alignment
# ---------------------------------------------------------------------------

def test_ready_wave_advisory_scheduling_barriers_acceptance_and_next_action_alignment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("WB_CONFIG_ROOT", str(tmp_path / "empty-cfg"))
    ws = _v4_workspace(tmp_path, monkeypatch)
    parser = dispatcher.build_parser()

    spec_data = _base_flow_spec(
        impl_nodes=[
            {
                "id": "if-1", "title": "T1", "kind": "component",
                "semantic_state": "proposed", "summary": "T1", "repository_ids": ["core-repo"],
                "business_target_ids": ["bf-entry"], "obligation_ids": ["REQ-001"],
            },
            {
                "id": "if-2", "title": "T2", "kind": "component",
                "semantic_state": "proposed", "summary": "T2", "repository_ids": ["core-repo"],
                "business_target_ids": ["bf-entry"], "obligation_ids": ["REQ-002"],
            },
            {
                "id": "if-3", "title": "T3", "kind": "component",
                "semantic_state": "proposed", "summary": "T3", "repository_ids": ["core-repo"],
                "business_target_ids": ["bf-entry"], "obligation_ids": ["REQ-003"],
            },
        ],
    )
    _cli_write_spec(parser, ws, "spec-wave", spec_data)
    _cli_write_plan(parser, ws, "plan-wave", "spec-wave", _plan_payload())
    _cli_write_phase(
        parser, ws, "plan-wave", "phase-1",
        _phase_payload(
            order=1, depends_on=[],
            barriers=[{"id": "bar-converge", "participants": ["task-1", "task-2"], "convergence_owner": "task-3"}],
        ),
    )
    _cli_write_phase(parser, ws, "plan-wave", "phase-2", _phase_payload(order=2, depends_on=["phase-1"]))

    _cli_write_task(
        parser, ws, "plan-wave", "phase-1", "task-1",
        _task_payload(order=1, source_node_ids=["if-1"], target_files=["core-dir/shared.py"]),
    )
    _cli_write_task(
        parser, ws, "plan-wave", "phase-1", "task-2",
        _task_payload(order=2, source_node_ids=["if-2"], target_files=["core-dir/two.py"]),
    )
    # task-3 depends on task-1 and overlaps core-dir/shared.py (valid because task-1 is an ancestor) + barrier on (task-1, task-2)
    _cli_write_task(
        parser, ws, "plan-wave", "phase-1", "task-3",
        _task_payload(
            order=3, source_node_ids=["if-3"], target_files=["core-dir/shared.py"],
            depends_on=["task-1"],
        ),
    )
    # task-4 is in phase-2 (depends on phase-1) with no explicit task depends_on
    _cli_write_task(
        parser, ws, "plan-wave", "phase-2", "task-4",
        _task_payload(order=1, source_node_ids=["if-3"], target_files=["core-dir/four.py"]),
    )
    capsys.readouterr()

    # Run CLI ready-wave on draft plan: strictly read-only, exits 0, reports draft observation
    before = _snapshot(ws)
    plans.cmd_ready_wave(parser.parse_args(["ready-wave", "--plan-id", "plan-wave"]))
    assert _snapshot(ws) == before
    wave1 = json.loads(capsys.readouterr().out)
    assert wave1["advisory"] is True
    assert wave1["ready_task_ids"] == ["task-1", "task-2"]
    assert wave1["accepted_tasks"] == []
    assert any(obs["code"] == "ready_wave.draft_plan" for obs in wave1["observations"])
    blocked_map1 = {item["task_id"]: {r["code"] for r in item["reasons"]} for item in wave1["blocked_tasks"]}
    assert "unaccepted_dependencies" in blocked_map1["task-3"]
    assert "unaccepted_barrier_participants" in blocked_map1["task-3"]
    assert "unaccepted_overlapping_ancestors" in blocked_map1["task-3"]
    assert "unaccepted_phase_dependency" in blocked_map1["task-4"]

    # next-action-candidates aligns: emits only ready tasks (task-1, task-2), NOT blocked task-3 or task-4
    documents.cmd_next_action_candidates(argparse.Namespace(workspace_root=str(ws), project_root=None))
    actions1 = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert sorted(a["task_id"] for a in actions1 if a["action"] == "continue-task") == ["task-1", "task-2"]

    # Record an accepted result WITH unresolved_material_defects -> MUST NOT count as accepted!
    _write_accepted_result(
        ws, accepted_id="accepted-t1-defective", plan_id="plan-wave", task_id="task-1",
        unresolved_defects=["DEF-1"],
    )
    wave_defective = plans.compute_ready_wave(ws, "plan-wave")
    assert wave_defective["accepted_tasks"] == []

    # Replace with clean canonical active accepted-task-result-v3 for task-1 -> task-3 still blocked by barrier participant task-2!
    (ws / ".work-bundle/orchestration/result/accepted/active/plan-wave/task-1/accepted-t1-defective.accepted-task-result.yaml").unlink()
    _write_accepted_result(ws, accepted_id="accepted-t1", plan_id="plan-wave", task_id="task-1")
    wave2 = plans.compute_ready_wave(ws, "plan-wave")
    assert wave2["accepted_tasks"] == ["task-1"]
    assert wave2["ready_task_ids"] == ["task-2"]
    blocked_map2 = {item["task_id"]: {r["code"] for r in item["reasons"]} for item in wave2["blocked_tasks"]}
    assert "unaccepted_barrier_participants" in blocked_map2["task-3"]

    # Accept task-2 -> barrier satisfied & overlapping ancestor task-1 accepted -> task-3 is now ready!
    _write_accepted_result(ws, accepted_id="accepted-t2", plan_id="plan-wave", task_id="task-2")
    wave3 = plans.compute_ready_wave(ws, "plan-wave")
    assert wave3["ready_task_ids"] == ["task-3"]
    assert "task-4" in {item["task_id"] for item in wave3["blocked_tasks"]}

    # Accept task-3 -> all phase-1 tasks accepted -> phase-2 task-4 is now ready!
    _write_accepted_result(ws, accepted_id="accepted-t3", plan_id="plan-wave", task_id="task-3")
    wave4 = plans.compute_ready_wave(ws, "plan-wave")
    assert wave4["ready_task_ids"] == ["task-4"]


def test_ready_wave_and_next_action_candidates_detect_write_scope_overlap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("WB_CONFIG_ROOT", str(tmp_path / "empty-cfg"))
    ws = _v4_workspace(tmp_path, monkeypatch)
    parser = dispatcher.build_parser()

    spec_data = _base_flow_spec(
        impl_nodes=[
            {
                "id": "if-x", "title": "X", "kind": "component",
                "semantic_state": "proposed", "summary": "X", "repository_ids": ["core-repo"],
                "business_target_ids": ["bf-entry"], "obligation_ids": ["REQ-001"],
            },
        ],
    )
    _cli_write_spec(parser, ws, "spec-ov", spec_data)
    _cli_write_plan(parser, ws, "plan-ov", "spec-ov", _plan_payload(task_ids=["task-x"]))
    _cli_write_phase(parser, ws, "plan-ov", "phase-1", _phase_payload(order=1))
    _cli_write_task(
        parser, ws, "plan-ov", "phase-1", "task-x",
        _task_payload(order=1, source_node_ids=["if-x"], target_files=["core-dir/pkg/**"]),
    )
    _cli_write_task(
        parser, ws, "plan-ov", "phase-1", "task-y",
        _task_payload(order=2, source_node_ids=["if-x"], target_files=["core-dir/other.py"]),
    )
    # Simulate an unvalidated draft overlap directly on disk so ready-wave & next-action-candidates observe it
    ty_path = ws / ".work-bundle/orchestration/plan/active/plan-ov/phase-1/task-y.task.yaml"
    ty_data = yaml.safe_load(ty_path.read_text(encoding="utf-8"))
    ty_data["target_files"] = ["core-dir/pkg/sub.py"]
    ty_path.write_text(yaml.safe_dump(ty_data, sort_keys=False), encoding="utf-8")
    capsys.readouterr()

    wave = plans.compute_ready_wave(ws, "plan-ov")
    assert wave["ready_task_ids"] == ["task-x"]
    assert any(
        c["task_id"] == "task-y" and "task-x" in c["conflicts_with"]
        for c in wave["write_scope_conflicts"]
    )
    blocked = {item["task_id"]: {r["code"] for r in item["reasons"]} for item in wave["blocked_tasks"]}
    assert "write_scope_conflict" in blocked["task-y"]

    documents.cmd_next_action_candidates(argparse.Namespace(workspace_root=str(ws), project_root=None))
    actions = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert [a["task_id"] for a in actions if a["action"] == "continue-task"] == ["task-x"]
