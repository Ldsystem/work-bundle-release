from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]
ORCHESTRATION = REPO_ROOT / "scripts" / "orchestration"
sys.path.insert(0, str(ORCHESTRATION))

from artifact_store import CURRENT_CATALOG_PATH, family_policy, load_catalog, read_artifact, serialize_artifact, select_artifact_policy, canonical_artifact_path, write_artifact  # noqa: E402
import plans  # noqa: E402
import specs  # noqa: E402
import bounded_closure  # noqa: E402


LEGACY_CATALOG_V7 = REPO_ROOT / "references/assets/orchestration/contract/legacy/artifact-family-catalog-v7.yaml"
CATALOG = CURRENT_CATALOG_PATH


def _args(root: Path, **overrides: object) -> argparse.Namespace:
    values: dict[str, object] = {
        "workspace_root": str(root),
        "project_root": None,
        "id": "plan-stage4",
        "title": "Stage 4 plan",
        "purpose": "Create executable planning semantics",
        "component": "orchestration",
        "version": "1.0",
        "content_file": "",
        "status": "draft",
        "filename": None,
        "source_spec_id": "spec-stage4",
        "plan_id": None,
        "phase_id": None,
        "task_id": None,
        "kind": None,
        "handoff": None,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for relative in [
        ".work-bundle/orchestration/spec/active",
        ".work-bundle/orchestration/spec/archived",
        ".work-bundle/orchestration/plan/active",
        ".work-bundle/orchestration/plan/archived",
    ]:
        (tmp_path / relative).mkdir(parents=True)
    monkeypatch.setattr(bounded_closure, "resolve_working_workspace", lambda _root: None)
    monkeypatch.setattr("execution_context.resolve_workspace_root", lambda _args: tmp_path)
    for module in (plans, specs):
        monkeypatch.setattr(module, "resolve_workspace_root", lambda _args: tmp_path)
        if hasattr(module, "resolve_working_workspace"):
            monkeypatch.setattr(module, "resolve_working_workspace", lambda _root: None)
        monkeypatch.setattr(
            module,
            "orchestration_root",
            lambda _args: tmp_path / ".work-bundle/orchestration",
        )
        monkeypatch.setattr(module, "init_dirs", lambda _args: None)
        monkeypatch.setattr(
            module,
            "rel",
            lambda path, _args: Path(path).resolve().relative_to(tmp_path.resolve()).as_posix(),
        )
    spec_input = tmp_path / "spec-input.yaml"
    spec_input.write_text(
        yaml.safe_dump({
            "project": "demo",
            "source_knowledge": [],
            "related_handoffs": [],
            "tags": ["orchestration"],
            "execution_workspace": {"isolation": "existing", "profile": "default", "cleanup": "manual"},
            "initial_user_purpose": "Preserve exact suffixed source identifier and compile canonical task.",
            "requirement_breakdown": ["Preserve REQ-001A", "Compile canonical task"],
            "truth_basis": {
                "purpose": "Drive Stage 4",
                "as_is_evidence": ["Canonical plan tree"],
                "decision_authority": ["none-relevant"],
                "expected_delta": ["Compile canonical task"],
                "conflict_status": "clear",
            },
            "scope": {"read": ["scripts/"], "write": ["scripts/"], "effects": ["Fixture"]},
            "obligations": [
                {"id": "REQ-001A", "kind": "requirement", "text": "Preserve exact specification authority in the compiled task."},
                {"id": "AC-001", "kind": "acceptance", "text": "The canonical YAML task compiles from structured plan authority."},
            ],
            "business_flow": {
                "source_basis": {"kind": "authored", "availability": "unavailable", "repository_ids": [], "summary": "Fixture"},
                "nodes": [{"id": "bf-stage4", "title": "Stage 4", "summary": "Stage 4 entry", "repository_ids": []}],
            },
            "implementation_flow": {
                "nodes": [{"id": "if-stage4", "title": "Stage 4 impl", "summary": "Stage 4 impl", "repository_ids": [], "business_target_ids": ["bf-stage4"]}],
            },
            "knowledge_disposition": {"disposition": "not-needed", "rationale": "Fixture"},
            "semantic_model_disposition": {"disposition": "not-needed", "rationale": "Fixture"},
        }, sort_keys=False),
        encoding="utf-8",
    )
    specs.cmd_write_spec(
        argparse.Namespace(
            workspace_root=str(tmp_path), project_root=None, id="spec-stage4",
            title="Stage 4 source", purpose="Drive Stage 4", component="orchestration",
            version="1.0", content_file=str(spec_input), status="verified", filename=None,
        )
    )
    return tmp_path


def _write_yaml(path: Path, value: dict[str, object]) -> Path:
    path.write_text(yaml.safe_dump(value, sort_keys=False), encoding="utf-8")
    return path


def _plan_semantics() -> dict[str, object]:
    return {
        "source_coverage": [
            {
                "source_id": "REQ-001A",
                "obligation_kind": "requirement",
                "phase_ids": ["phase-stage4"],
                "task_ids": ["task-stage4"],
                "validation_ids": ["VAL-001"],
            }
        ],
        "authority": {"decision_authority": ["none-relevant"]},
        "strategy": {"summary": "One coherent phase and task."},
        "phase_index": [{"id": "phase-stage4", "order": 1}],
        "dependency_graph": {"edges": []},
        "risks": [],
        "validation_strategy": [{"id": "VAL-001", "kind": "process"}],
        "completion_criteria": ["REQ-001A and AC-001 are validated."],
        "knowledge_base_update": {"action": "update"},
        "semantic_loop": {"result": "converged"},
        "execution_workspace": {"isolation": "existing", "profile": "default", "cleanup": "manual"},
    }


def _phase_semantics() -> dict[str, object]:
    return {
        "order": 1,
        "source_ids": ["REQ-001A", "AC-001"],
        "depends_on": [],
        "task_index": [{"id": "task-stage4", "order": 1}],
        "barriers": [],
        "validation": [{"id": "VAL-001", "kind": "process"}],
        "completion_criteria": ["The task compiles."],
        "allocated_rules": [],
        "allocated_skills": ["dev-test-driven-development"],
    }


def test_phase_writer_round_trips_dependency_and_validation_authority(
    workspace: Path, tmp_path: Path,
) -> None:
    plan_input = _write_yaml(tmp_path / "plan.yaml", _plan_semantics())
    plans.cmd_write_plan(_args(workspace, content_file=str(plan_input)))
    semantic = {
        "order": 1,
        "source_ids": ["REQ-001A", "AC-001"],
        "depends_on": [],
        "task_index": [{"id": "task-stage4", "order": 1}],
        "barriers": [],
        "validation": [{"id": "VAL-001", "kind": "process"}],
        "completion_criteria": ["The contract is settled."],
        "allocated_rules": [],
        "allocated_skills": [],
    }
    phase_input = _write_yaml(tmp_path / "phase.yaml", semantic)
    plans.cmd_write_phase(_args(
        workspace, plan_id="plan-stage4", phase_id="phase-stage4",
        title="Contract boundary", content_file=str(phase_input), status="planned",
    ))
    stored = read_artifact(
        CATALOG, "phase", {"workspace_root": workspace}, identity="phase-stage4",
        state="active", bindings={"plan": "plan-stage4"},
    )["data"]
    assert stored["schema_version"] == 3
    assert {key: stored[key] for key in semantic} == semantic


def _task_semantics() -> dict[str, object]:
    return {
        "order": 1,
        "task_type": "implementation",
        "source_ids": ["REQ-001A", "AC-001"],
        "source_node_ids": ["if-stage4"],
        "source_obligations": [
            {
                "source_id": "REQ-001A",
                "semantic": "Preserve exact specification authority in the compiled task.",
            },
            {
                "source_id": "AC-001",
                "semantic": "The canonical YAML task compiles from structured plan authority.",
            },
        ],
        "truth_basis": {
            "purpose": "Preserve exact specification authority.",
            "as_is_evidence": ["Current compiler consumes structured tasks."],
            "decision_authority": ["none-relevant"],
            "expected_delta": ["Canonical YAML task compiles."],
            "conflict_status": "clear",
        },
        "depends_on": [],
        "source_files": ["scripts/orchestration/execution_context.py"],
        "target_files": ["scripts/orchestration/execution_context.py"],
        "target_symbols": ["_task_context"],
        "interfaces": {
            "consumes": ["REQ-001A"],
            "produces": [],
            "external_targets": [],
        },
        "steps": ["Adapt the canonical reader."],
        "validation": [
            {
                "id": "VAL-001", "kind": "process",
                "process": {
                    "argv": ["python3", "-m", "pytest", "-q"],
                    "repository_id": "work-bundle-main",
                    "working_directory": ".",
                    "timeout_seconds": 300,
                },
                "proves": ["AC-001"], "expected": "passed",
                "invariant_ids": ["INV-001"],
                "capability_reason": "The focused process check exercises compilation.",
            }
        ],
        "evidence_capability": {
            "result": "mapped",
            "reason": "The process check exercises compilation.",
            "invariants": [
                {
                    "id": "INV-001", "source_ids": ["AC-001"],
                    "invariant": "The canonical task compiles.", "boundary": "component",
                    "oracle": "VAL-001", "capability_reason": "The compiler is invoked directly.",
                    "freshness": "current_task_batch", "task_id": "task-stage4",
                    "evidence_ids": ["VAL-001"], "closure_result": "pending",
                }
            ],
        },
        "completion_criteria": ["The canonical task compiles."],
        "methodology": {"primary": "tdd", "required_skills": ["dev-test-driven-development"]},
        "executor_profile": {"capability": "judgment", "context_mode": "compiled-brief", "review_capability": "judgment"},
        "acceptance_review": {"required": False, "reviewer_independent": False, "verdict": "pending", "reviewed_head": "", "findings": []},
        "allocated_rules": [],
        "allocated_skills": ["dev-test-driven-development"],
        "handoff_contract": "executor-result-v2",
    }


def _create_tree(workspace: Path, tmp_path: Path) -> tuple[Path, Path, Path]:
    plan_input = _write_yaml(tmp_path / "plan.yaml", _plan_semantics())
    plans.cmd_write_plan(_args(workspace, content_file=str(plan_input)))
    phase = _phase_semantics()
    phase_input = _write_yaml(tmp_path / "phase.yaml", phase)
    plans.cmd_write_phase(
        _args(
            workspace, id=None, plan_id="plan-stage4", phase_id="phase-stage4",
            title="Stage 4 phase", content_file=str(phase_input), status="planned",
        )
    )
    task_input = _write_yaml(tmp_path / "task.yaml", _task_semantics())
    plans.cmd_write_task(
        _args(
            workspace, id=None, plan_id="plan-stage4", phase_id="phase-stage4",
            task_id="task-stage4", title="Stage 4 task", content_file=str(task_input),
            status="planned",
        )
    )
    root = workspace / ".work-bundle/orchestration/plan/active"
    return (
        root / "plan-stage4.plan.yaml",
        root / "plan-stage4/phase-stage4.phase.yaml",
        root / "plan-stage4/phase-stage4/task-stage4.task.yaml",
    )


def _store_peer(
    workspace: Path, task_id: str, *, depends_on: list[str], target_files: list[str],
) -> Path:
    peer = read_artifact(
        CATALOG, "task", {"workspace_root": workspace}, identity="task-stage4",
        state="active", bindings={"plan": "plan-stage4", "phase": "phase-stage4"},
    )["data"]
    peer.update(id=task_id, name=task_id, depends_on=depends_on, target_files=target_files)
    result = write_artifact(
        CATALOG, "task", {"workspace_root": workspace}, peer, state="active",
        bindings={"plan": "plan-stage4", "phase": "phase-stage4"},
    )
    return Path(str(result["path"]))


def _write_or_amend_task(
    workspace: Path, tmp_path: Path, *, command: str, task_id: str,
    depends_on: list[str], target_files: list[str],
) -> Path:
    semantic = _task_semantics()
    semantic["depends_on"] = depends_on
    semantic["target_files"] = target_files
    content = _write_yaml(tmp_path / f"{command}-{task_id}.yaml", semantic)
    args = _args(
        workspace, id=None, plan_id="plan-stage4", phase_id="phase-stage4",
        task_id=task_id, title=task_id, content_file=str(content), status="planned",
    )
    getattr(plans, f"cmd_{command}_task")(args)
    return (workspace / ".work-bundle/orchestration/plan/active/plan-stage4/phase-stage4"
            / f"{task_id}.task.yaml")


@pytest.mark.parametrize("command", ["write", "amend"])
@pytest.mark.parametrize("ordering", ["direct", "transitive", "reverse"])
def test_ordered_overlapping_task_write_is_admitted(
    workspace: Path, tmp_path: Path, command: str, ordering: str,
) -> None:
    _create_tree(workspace, tmp_path)
    if command == "amend":
        candidate_id = "task-stage4"
        peer_id = "task-peer"
        if ordering == "reverse":
            _store_peer(workspace, peer_id, depends_on=[candidate_id], target_files=["scripts/**"])
            dependencies: list[str] = []
        else:
            _store_peer(workspace, peer_id, depends_on=[], target_files=["scripts/**"])
            dependencies = [peer_id]
    else:
        candidate_id = "task-new"
        peer_id = "task-stage4"
        if ordering == "reverse":
            _store_peer(workspace, peer_id, depends_on=[], target_files=["tests/base.py"])
            _store_peer(workspace, "task-after", depends_on=[candidate_id], target_files=["scripts/**"])
            dependencies = []
        else:
            dependencies = [peer_id]
    if ordering == "transitive":
        _store_peer(workspace, "task-middle", depends_on=[peer_id], target_files=["tests/middle.py"])
        dependencies = ["task-middle"]

    result = _write_or_amend_task(
        workspace, tmp_path, command=command, task_id=candidate_id,
        depends_on=dependencies, target_files=["scripts/orchestration/execution_context.py"],
    )
    assert yaml.safe_load(result.read_text())["depends_on"] == dependencies


@pytest.mark.parametrize("command", ["write", "amend"])
@pytest.mark.parametrize("peer_scope", [["scripts/orchestration/execution_context.py"], ["scripts/**"]])
def test_unordered_overlapping_task_write_rejected_without_mutation(
    workspace: Path, tmp_path: Path, command: str, peer_scope: list[str],
) -> None:
    _create_tree(workspace, tmp_path)
    candidate_id = "task-new" if command == "write" else "task-stage4"
    if command == "write":
        _store_peer(workspace, "task-unordered", depends_on=[], target_files=peer_scope)
    else:
        _store_peer(workspace, "task-unordered", depends_on=[], target_files=peer_scope)
    candidate_path = (workspace / ".work-bundle/orchestration/plan/active/plan-stage4/phase-stage4"
                      / f"{candidate_id}.task.yaml")
    before = candidate_path.read_bytes() if candidate_path.exists() else None

    with pytest.raises(SystemExit, match="write ownership collides"):
        _write_or_amend_task(
            workspace, tmp_path, command=command, task_id=candidate_id,
            depends_on=[], target_files=["scripts/orchestration/execution_context.py"],
        )
    assert (candidate_path.read_bytes() if candidate_path.exists() else None) == before


@pytest.mark.parametrize("invalid", ["missing", "cycle"])
def test_reverse_overlap_rejects_invalid_peer_ancestry_before_mutation(
    workspace: Path, tmp_path: Path, invalid: str,
) -> None:
    _root_path, _phase_path, task_path = _create_tree(workspace, tmp_path)
    if invalid == "missing":
        peer_dependencies = ["task-stage4", "task-missing"]
    else:
        _store_peer(
            workspace, "task-cycle", depends_on=["task-peer"],
            target_files=["tests/cycle.py"],
        )
        peer_dependencies = ["task-stage4", "task-cycle"]
    _store_peer(
        workspace, "task-peer", depends_on=peer_dependencies,
        target_files=["scripts/orchestration/execution_context.py"],
    )
    before = task_path.read_bytes()

    with pytest.raises(SystemExit, match="dependency is not canonical|dependency cycle"):
        _write_or_amend_task(
            workspace, tmp_path, command="amend", task_id="task-stage4",
            depends_on=[], target_files=["scripts/orchestration/execution_context.py"],
        )
    assert task_path.read_bytes() == before


def test_catalog_v7_registers_planning_families() -> None:
    assert load_catalog(LEGACY_CATALOG_V7)["catalog_id"] == "artifact-family-catalog-v7"
    catalog = load_catalog(LEGACY_CATALOG_V7)
    for family, suffix in (
        ("root-plan", ".plan.yaml"),
        ("phase", ".phase.yaml"),
        ("task", ".task.yaml"),
    ):
        policy = family_policy(catalog, family)
        assert policy["representation"] == "yaml"
        assert policy["locator"]["template"].endswith(suffix)
        assert policy["index"]["path"].endswith(f"{family}-index.jsonl")
    assert family_policy(catalog, "phase")["schema"]["id"] == "phase-v2"
    assert family_policy(catalog, "task")["schema"]["id"] == "task-v3"
    assert family_policy(catalog, "executor-result")["schema"]["id"] == "executor-result-v2"


def test_current_phase_and_task_writers_emit_validation_contracts(
    workspace: Path, tmp_path: Path,
) -> None:
    _root_path, phase_path, task_path = _create_tree(workspace, tmp_path)

    phase = yaml.safe_load(phase_path.read_text(encoding="utf-8"))
    task = yaml.safe_load(task_path.read_text(encoding="utf-8"))

    assert phase["schema_version"] == 3
    assert task["schema_version"] == 5
    assert task["validation"][0]["id"] == "VAL-001"
    assert task["validation"][0]["process"]["timeout_seconds"] > 0
    assert "command" not in task["validation"][0]


@pytest.mark.parametrize("invalid_kind", ["incomplete", "legacy-command", "missing-id"])
def test_invalid_process_descriptor_is_rejected_before_mutation(
    workspace: Path, tmp_path: Path, invalid_kind: str,
) -> None:
    _root_path, _phase_path, task_path = _create_tree(workspace, tmp_path)
    before = task_path.read_bytes()
    invalid = _task_semantics()
    if invalid_kind == "incomplete":
        del invalid["validation"][0]["process"]["timeout_seconds"]
    elif invalid_kind == "legacy-command":
        invalid["validation"][0].pop("process")
        invalid["validation"][0]["command"] = "pytest -q"
    else:
        invalid["validation"][0].pop("id")
    content = _write_yaml(tmp_path / "invalid-process.yaml", invalid)

    with pytest.raises(SystemExit, match="schema validation failed"):
        plans.cmd_write_task(
            _args(
                workspace, id=None, plan_id="plan-stage4", phase_id="phase-stage4",
                task_id="task-stage4", title="Stage 4 task", content_file=str(content),
                status="planned",
            )
        )

    assert task_path.read_bytes() == before


def test_catalog_v7_reads_legacy_phase_and_task_without_rewriting(
    workspace: Path, tmp_path: Path,
) -> None:
    _root_path, phase_path, task_path = _create_tree(workspace, tmp_path)
    anchors = {"workspace_root": workspace}
    phase = yaml.safe_load(phase_path.read_text(encoding="utf-8"))
    phase["schema_version"] = 1
    write_artifact(
        LEGACY_CATALOG_V7, "phase", anchors, phase, state="active",
        bindings={"plan": "plan-stage4"},
    )
    task = yaml.safe_load(task_path.read_text(encoding="utf-8"))
    task["schema_version"] = 2
    task.pop("source_node_ids", None)
    task["handoff_contract"] = "executor-result-v1"
    task["validation"][0]["command"] = "pytest -q"
    task["validation"][0].pop("process")
    write_artifact(
        LEGACY_CATALOG_V7, "task", anchors, task, state="active",
        bindings={"plan": "plan-stage4", "phase": "phase-stage4"},
    )
    phase_before, task_before = phase_path.read_bytes(), task_path.read_bytes()

    assert read_artifact(
        LEGACY_CATALOG_V7, "phase", anchors, identity="phase-stage4", state="active",
        bindings={"plan": "plan-stage4"},
    )["data"]["schema_version"] == 1
    assert read_artifact(
        LEGACY_CATALOG_V7, "task", anchors, identity="task-stage4", state="active",
        bindings={"plan": "plan-stage4", "phase": "phase-stage4"},
    )["data"]["schema_version"] == 2
    assert phase_path.read_bytes() == phase_before
    assert task_path.read_bytes() == task_before


def test_task_accepts_multiple_process_validations(
    workspace: Path, tmp_path: Path,
) -> None:
    _plan, _phase, task_path = _create_tree(workspace, tmp_path)
    task = _task_semantics()
    extra = yaml.safe_load(yaml.safe_dump(task["validation"][0]))
    extra["id"] = "VAL-EXTRA"
    task["validation"].append(extra)
    content = _write_yaml(tmp_path / "extra-process-task.yaml", task)

    plans.cmd_write_task(
        _args(
            workspace, id=None, plan_id="plan-stage4", phase_id="phase-stage4",
            task_id="task-stage4", title="Stage 4 task", content_file=str(content),
            status="planned",
        )
    )

    assert len(yaml.safe_load(task_path.read_text())["validation"]) == 2


def test_validation_id_accepts_named_val_shape(
    workspace: Path, tmp_path: Path,
) -> None:
    plan_input = _write_yaml(tmp_path / "plan-named-validation.yaml", _plan_semantics())
    plans.cmd_write_plan(_args(workspace, content_file=str(plan_input)))
    phase = _phase_semantics()
    phase_input = _write_yaml(tmp_path / "phase-named-validation.yaml", phase)
    plans.cmd_write_phase(
        _args(
            workspace, id=None, plan_id="plan-stage4", phase_id="phase-stage4",
            task_id=None, title="Stage 4 phase", content_file=str(phase_input), status="planned",
        )
    )
    task = _task_semantics()
    task["validation"][0]["id"] = "VAL-FEATURE-UNIT"
    task_input = _write_yaml(tmp_path / "task-named-validation.yaml", task)

    plans.cmd_write_task(
        _args(
            workspace, id=None, plan_id="plan-stage4", phase_id="phase-stage4",
            task_id="task-stage4", title="Stage 4 task", content_file=str(task_input),
            status="planned",
        )
    )


def test_incomplete_external_target_authority_is_rejected_before_mutation(
    workspace: Path, tmp_path: Path,
) -> None:
    _root_path, _phase_path, task_path = _create_tree(workspace, tmp_path)
    before = task_path.read_bytes()
    invalid = _task_semantics()
    invalid["interfaces"]["external_targets"] = [
        {
            "target_id": "release-api",
            "permitted_actions": ["publish"],
            "purpose": "Attempt an action outside the closed bridge vocabulary.",
        }
    ]
    content = _write_yaml(tmp_path / "invalid-external-target.yaml", invalid)

    with pytest.raises(SystemExit, match="schema validation failed"):
        plans.cmd_write_task(
            _args(
                workspace, id=None, plan_id="plan-stage4", phase_id="phase-stage4",
                task_id="task-stage4", title="Stage 4 task", content_file=str(content),
                status="planned",
            )
        )

    assert task_path.read_bytes() == before


def test_write_read_and_index_canonical_plan_tree(workspace: Path, tmp_path: Path) -> None:
    root_path, phase_path, task_path = _create_tree(workspace, tmp_path)
    assert root_path.is_file() and phase_path.is_file() and task_path.is_file()
    assert not list(root_path.parent.rglob("*.md"))

    rows = plans.index_plans(_args(workspace))
    assert [(row["artifact_type"], row["id"]) for row in rows] == [
        ("phase", "phase-stage4"),
        ("root-plan", "plan-stage4"),
        ("task", "task-stage4"),
    ]
    task = read_artifact(
        CATALOG, "task", {"workspace_root": workspace}, identity="task-stage4",
        state="active", bindings={"plan": "plan-stage4", "phase": "phase-stage4"},
    )["data"]
    assert task["source_ids"] == ["REQ-001A", "AC-001"]


def test_task_repair_rejects_invalid_dependency_before_mutation(
    workspace: Path, tmp_path: Path,
) -> None:
    _root_path, _phase_path, task_path = _create_tree(workspace, tmp_path)
    before = task_path.read_bytes()
    repaired = _task_semantics()
    repaired["depends_on"] = ["task-missing"]
    content = _write_yaml(tmp_path / "invalid-task-repair.yaml", repaired)

    with pytest.raises(SystemExit, match="dependency is not canonical"):
        plans.cmd_write_task(
            _args(
                workspace, id=None, plan_id="plan-stage4", phase_id="phase-stage4",
                task_id="task-stage4", title="Stage 4 task", content_file=str(content),
                status="planned",
            )
        )

    assert task_path.read_bytes() == before


def test_task_repair_ignores_unrelated_invalid_dependency_graph(
    workspace: Path, tmp_path: Path,
) -> None:
    _root_path, _phase_path, task_path = _create_tree(workspace, tmp_path)
    unrelated = read_artifact(
        CATALOG, "task", {"workspace_root": workspace}, identity="task-stage4",
        state="active", bindings={"plan": "plan-stage4", "phase": "phase-stage4"},
    )["data"]
    unrelated.update(
        id="task-unrelated", name="Unrelated task", order=2,
        depends_on=["task-missing"], target_files=["scripts/unrelated.py"],
    )
    write_artifact(
        CATALOG, "task", {"workspace_root": workspace}, unrelated, state="active",
        bindings={"plan": "plan-stage4", "phase": "phase-stage4"},
    )

    repaired = _task_semantics()
    repaired["completion_criteria"] = ["The bounded repair remains valid."]
    content = _write_yaml(tmp_path / "bounded-task-repair.yaml", repaired)
    plans.cmd_write_task(
        _args(
            workspace, id=None, plan_id="plan-stage4", phase_id="phase-stage4",
            task_id="task-stage4", title="Stage 4 task", content_file=str(content),
            status="planned",
        )
    )

    assert yaml.safe_load(task_path.read_text())["completion_criteria"] == [
        "The bounded repair remains valid."
    ]


def test_amend_task_prevalidates_and_refreshes_only_its_compiled_brief(
    workspace: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    _root_path, _phase_path, task_path = _create_tree(workspace, tmp_path)
    capsys.readouterr()
    repaired = _task_semantics()
    repaired["completion_criteria"] = ["The focused amendment is compiled."]
    content = _write_yaml(tmp_path / "amend-task.yaml", repaired)

    plans.cmd_amend_task(
        _args(
            workspace, id=None, plan_id="plan-stage4", phase_id="phase-stage4",
            task_id="task-stage4", title="Stage 4 task", content_file=str(content),
            status="planned",
        )
    )

    output = json.loads(capsys.readouterr().out)
    assert output["mechanically_affected_tasks"] == ["task-stage4"]
    assert output["semantic_impact"] == "controller-assessment-required"
    assert yaml.safe_load(task_path.read_text())["completion_criteria"] == [
        "The focused amendment is compiled."
    ]
    brief = workspace / output["brief"]
    compiled = yaml.safe_load(brief.read_text())["task_brief"]
    assert compiled["task_id"] == "task-stage4"
    assert compiled["validation"][0]["process"] == {
        "argv": ["python3", "-m", "pytest", "-q"],
        "repository_id": "work-bundle-main",
        "working_directory": ".",
        "timeout_seconds": 300,
    }
    assert "command" not in compiled["validation"][0]


def test_amend_task_rejects_dropped_allocation_before_mutation(
    workspace: Path, tmp_path: Path,
) -> None:
    _root_path, _phase_path, task_path = _create_tree(workspace, tmp_path)
    before = task_path.read_bytes()
    invalid = _task_semantics()
    invalid["source_ids"] = ["AC-001"]
    invalid["source_obligations"] = [invalid["source_obligations"][1]]
    content = _write_yaml(tmp_path / "dropped-allocation.yaml", invalid)

    with pytest.raises(SystemExit, match="drops allocated source obligation"):
        plans.cmd_amend_task(
            _args(
                workspace, id=None, plan_id="plan-stage4", phase_id="phase-stage4",
                task_id="task-stage4", title="Stage 4 task", content_file=str(content),
                status="planned",
            )
        )

    assert task_path.read_bytes() == before
    assert not (workspace / ".work-bundle/runtime/execution/plan-stage4/task-stage4/task-brief.yaml").exists()


def test_structural_override_and_unverified_source_fail_before_mutation(
    workspace: Path, tmp_path: Path,
) -> None:
    bad = _plan_semantics()
    bad["id"] = "plan-evil"
    content = _write_yaml(tmp_path / "bad-plan.yaml", bad)
    with pytest.raises(SystemExit, match="structural field override"):
        plans.cmd_write_plan(_args(workspace, content_file=str(content)))
    assert not list((workspace / ".work-bundle/orchestration/plan/active").glob("*.plan.yaml"))

    specs.cmd_set_spec_status(
        argparse.Namespace(workspace_root=str(workspace), project_root=None, id="spec-stage4", status="draft")
    )
    content = _write_yaml(tmp_path / "plan.yaml", _plan_semantics())
    with pytest.raises(SystemExit, match="verified"):
        plans.cmd_write_plan(_args(workspace, content_file=str(content)))
    assert not list((workspace / ".work-bundle/orchestration/plan/active").glob("*.plan.yaml"))


def test_existing_plan_tree_is_updated_in_place_without_revision_copies(
    workspace: Path, tmp_path: Path,
) -> None:
    root_path, phase_path, task_path = _create_tree(workspace, tmp_path)
    plans.cmd_set_plan_status(_args(workspace, id="plan-stage4", status="verified"))
    plans.cmd_set_plan_status(_args(workspace, id="plan-stage4", status="draft"))

    plan_semantic = _plan_semantics()
    plan_semantic["completion_criteria"] = ["The complete current plan is semantically accurate."]
    plan_input = _write_yaml(tmp_path / "updated-plan.yaml", plan_semantic)
    plans.cmd_write_plan(_args(workspace, content_file=str(plan_input), status="draft"))

    phase_semantic = _phase_semantics()
    phase_semantic["completion_criteria"] = ["The complete current phase is semantically accurate."]
    phase_input = _write_yaml(tmp_path / "updated-phase.yaml", phase_semantic)
    plans.cmd_write_phase(
        _args(
            workspace, plan_id="plan-stage4", phase_id="phase-stage4",
            title="Updated Stage 4 phase", content_file=str(phase_input), status="planned",
        )
    )

    task_semantic = _task_semantics()
    task_semantic["completion_criteria"] = ["The complete current task is semantically accurate."]
    task_input = _write_yaml(tmp_path / "updated-task.yaml", task_semantic)
    plans.cmd_write_task(
        _args(
            workspace, plan_id="plan-stage4", phase_id="phase-stage4",
            task_id="task-stage4", title="Updated Stage 4 task",
            content_file=str(task_input), status="planned",
        )
    )

    root = workspace / ".work-bundle/orchestration/plan/active"
    assert sorted(path.name for path in root.glob("*.plan.yaml")) == ["plan-stage4.plan.yaml"]
    assert sorted(path.name for path in (root / "plan-stage4").glob("*.phase.yaml")) == ["phase-stage4.phase.yaml"]
    assert sorted(path.name for path in (root / "plan-stage4/phase-stage4").glob("*.task.yaml")) == ["task-stage4.task.yaml"]
    assert yaml.safe_load(root_path.read_text())["completion_criteria"] == [
        "The complete current plan is semantically accurate."
    ]
    assert yaml.safe_load(phase_path.read_text())["name"] == "Updated Stage 4 phase"
    assert yaml.safe_load(task_path.read_text())["name"] == "Updated Stage 4 task"


def test_verified_plan_rejects_child_updates_until_returned_to_draft(
    workspace: Path, tmp_path: Path,
) -> None:
    _root_path, _phase_path, task_path = _create_tree(workspace, tmp_path)
    plans.cmd_set_plan_status(_args(workspace, id="plan-stage4", status="verified"))
    before = task_path.read_bytes()
    task_semantic = _task_semantics()
    task_semantic["completion_criteria"] = ["Updated content"]
    task_input = _write_yaml(tmp_path / "updated-task.yaml", task_semantic)

    with pytest.raises(SystemExit, match="draft"):
        plans.cmd_write_task(
            _args(
                workspace, plan_id="plan-stage4", phase_id="phase-stage4",
                task_id="task-stage4", title="Updated Stage 4 task",
                content_file=str(task_input), status="planned",
            )
        )

    assert task_path.read_bytes() == before


def test_wrong_parent_preserves_existing_bytes(workspace: Path, tmp_path: Path) -> None:
    root_path, phase_path, task_path = _create_tree(workspace, tmp_path)
    before = {path: path.read_bytes() for path in (root_path, phase_path, task_path)}
    wrong = _write_yaml(tmp_path / "wrong-task.yaml", _task_semantics())
    with pytest.raises(SystemExit, match="parent|phase|canonical"):
        plans.cmd_write_task(
            _args(
                workspace, plan_id="plan-stage4", phase_id="phase-missing",
                task_id="task-other", title="Wrong", content_file=str(wrong), status="planned",
            )
        )
    assert {path: path.read_bytes() for path in before} == before


def test_schema_invalid_task_fails_before_mutation(workspace: Path, tmp_path: Path) -> None:
    _root_path, _phase_path, task_path = _create_tree(workspace, tmp_path)
    task_path.unlink()
    plans.index_plans(_args(workspace))
    invalid = _task_semantics()
    invalid["validation"] = "pytest -q"
    content = _write_yaml(tmp_path / "invalid-task.yaml", invalid)

    with pytest.raises(SystemExit, match="schema validation failed"):
        plans.cmd_write_task(
            _args(
                workspace, id=None, plan_id="plan-stage4", phase_id="phase-stage4",
                task_id="task-stage4", title="Invalid task", content_file=str(content),
                status="planned",
            )
        )

    assert not task_path.exists()


def test_task_source_obligations_must_exactly_bind_source_ids_before_write(
    workspace: Path, tmp_path: Path,
) -> None:
    _root_path, _phase_path, task_path = _create_tree(workspace, tmp_path)
    task_path.unlink()
    plans.index_plans(_args(workspace))
    invalid = _task_semantics()
    invalid["source_obligations"] = invalid["source_obligations"][:1]
    content = _write_yaml(tmp_path / "invalid-obligations.yaml", invalid)

    with pytest.raises(SystemExit, match="exactly bind source_ids"):
        plans.cmd_write_task(
            _args(
                workspace, id=None, plan_id="plan-stage4", phase_id="phase-stage4",
                task_id="task-stage4", title="Invalid task", content_file=str(content),
                status="planned",
            )
        )

    assert not task_path.exists()


def test_status_is_planning_only_and_phase_task_execution_state_is_deferred(
    workspace: Path, tmp_path: Path,
) -> None:
    root_path, _phase_path, _task_path = _create_tree(workspace, tmp_path)
    plans.cmd_set_plan_status(_args(workspace, id="plan-stage4", status="verified"))
    assert yaml.safe_load(root_path.read_text())["status"] == "verified"
    with pytest.raises(SystemExit, match="stage5-required"):
        plans.cmd_set_plan_status(
            _args(workspace, id="task-stage4", kind="task", plan_id="plan-stage4", status="Completed")
        )


def test_plan_qualification_transitions_are_monotonic(
    workspace: Path, tmp_path: Path,
) -> None:
    root_path, _phase_path, _task_path = _create_tree(workspace, tmp_path)
    plans.cmd_set_plan_status(_args(workspace, id="plan-stage4", status="verified"))
    plans.cmd_set_plan_status(_args(workspace, id="plan-stage4", status="draft"))
    assert yaml.safe_load(root_path.read_text())["status"] == "draft"

    plans.cmd_set_plan_status(_args(workspace, id="plan-stage4", status="verified"))
    plans.cmd_set_plan_status(_args(workspace, id="plan-stage4", status="superseded"))
    with pytest.raises(SystemExit, match="Invalid plan qualification transition"):
        plans.cmd_set_plan_status(_args(workspace, id="plan-stage4", status="verified"))
    with pytest.raises(SystemExit, match="Superseded"):
        plans.cmd_write_plan(
            _args(workspace, content_file=str(tmp_path / "plan.yaml"), status="draft")
        )
    assert yaml.safe_load(root_path.read_text())["status"] == "superseded"


def test_automatic_plan_ids_advance_without_collision(
    workspace: Path, tmp_path: Path,
) -> None:
    first = _write_yaml(tmp_path / "plan-one.yaml", _plan_semantics())
    second = _write_yaml(tmp_path / "plan-two.yaml", _plan_semantics())
    plans.cmd_write_plan(_args(workspace, id=None, content_file=str(first)))
    plans.cmd_write_plan(_args(workspace, id=None, content_file=str(second)))

    ids = [
        row["id"] for row in plans.index_plans(_args(workspace))
        if row["artifact_type"] == "root-plan"
    ]
    date = plans.now_date().replace("-", "")
    assert ids == [f"plan-{date}-001", f"plan-{date}-002"]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda value: value["source_coverage"][0].update(phase_ids=[], task_ids=[]),
        lambda value: value.update(
            execution_workspace={
                "isolation": "invented", "profile": "default", "cleanup": "manual",
            }
        ),
    ],
)
def test_root_plan_schema_rejects_empty_coverage_and_unknown_workspace_policy(
    workspace: Path, tmp_path: Path, mutate,
) -> None:
    semantic = _plan_semantics()
    mutate(semantic)
    content = _write_yaml(tmp_path / "invalid-plan.yaml", semantic)
    with pytest.raises(SystemExit, match="schema validation failed"):
        plans.cmd_write_plan(_args(workspace, content_file=str(content)))
    assert not list((workspace / ".work-bundle/orchestration/plan/active").glob("*.plan.yaml"))


def test_per_family_indexes_are_deterministic_and_contain_no_fallback_fields(
    workspace: Path, tmp_path: Path,
) -> None:
    _create_tree(workspace, tmp_path)
    first = {
        path.name: path.read_bytes()
        for path in (workspace / ".work-bundle/orchestration/plan").glob("*-index.jsonl")
    }
    plans.index_plans(_args(workspace))
    second = {
        path.name: path.read_bytes()
        for path in (workspace / ".work-bundle/orchestration/plan").glob("*-index.jsonl")
    }
    assert first == second
    for payload in second.values():
        for line in payload.decode().splitlines():
            row = json.loads(line)
            assert row["id"]
            assert "path" not in row


def test_corrupt_derived_index_is_rebuilt_from_canonical_artifacts(
    workspace: Path, tmp_path: Path,
) -> None:
    root_path, _phase_path, _task_path = _create_tree(workspace, tmp_path)
    index = workspace / ".work-bundle/orchestration/plan/root-plan-index.jsonl"
    index.write_text("not-json\n", encoding="utf-8")

    rows = plans.index_plans(_args(workspace))

    assert root_path.is_file()
    assert any(row["id"] == "plan-stage4" for row in rows)
    assert json.loads(index.read_text().strip())["id"] == "plan-stage4"


def test_public_entrypoint_writes_and_lists_canonical_plan_tree(tmp_path: Path) -> None:
    workspace_id = "wb-stage4-entrypoint"
    control = tmp_path / ".work-bundle"
    control.mkdir()
    (control / "project.yaml").write_text(
        "metadata_version: 4\nauthority: canonical\n"
        f"workspace: {{id: {workspace_id}, slug: stage4, mode: multi-repository}}\n"
        "control_plane: {schema_version: 1, repository: {remote: ''}, sync_policy: {mode: manual}}\n"
        "source_repositories:\n"
        "  - id: source\n    role: source\n    locator: {type: manual, value: fixture}\n"
        "    default_branch: main\n    workspace_binding: {type: member, name: source}\n"
        "    materialization: {required: true}\n    operation_policy: inherit\n",
        encoding="utf-8",
    )
    home = tmp_path / "home"
    config = home / ".work-bundle"
    (config / "registry").mkdir(parents=True)
    (config / "bootstrap.yaml").write_text(
        "bootstrap_version: v1\nauthority: canonical\n"
        f"work_bundle_root: {REPO_ROOT}\n"
        'project_registry: "$work_bundle_config_root/registry/projects.yaml"\n'
        'skill_registry: "$work_bundle_config_root/registry/skill-registry.yaml"\n',
        encoding="utf-8",
    )
    (config / "registry/projects.yaml").write_text(
        "registry_schema_version: 1\nprojects: []\ndevice_bindings:\n"
        f"  {workspace_id}:\n    slug: stage4\n    workspace_root: {tmp_path}\n"
        f"    control_plane_path: {control}\n    control_plane_remote: ''\n"
        "    observed_control_plane_head: ''\n    repositories:\n      source:\n"
        f"        project_root: {tmp_path / 'source'}\n        checkout_kind: manual\n"
        "        observed_branch: ''\n        observed_head: ''\n"
        "        observed_at: '2099-01-01T00:00:00Z'\n        git_common_dir: ''\n",
        encoding="utf-8",
    )
    spec_input = tmp_path / "spec.yaml"
    spec_input.write_text(
        yaml.safe_dump({
            "project": "demo",
            "source_knowledge": [],
            "related_handoffs": [],
            "tags": ["stage4"],
            "execution_workspace": {"isolation": "existing", "profile": "default", "cleanup": "manual"},
            "initial_user_purpose": "Preserve the exact ID.",
            "requirement_breakdown": ["Preserve REQ-001A"],
            "truth_basis": {
                "purpose": "Stage 4", "as_is_evidence": ["Fixture"],
                "decision_authority": ["none-relevant"], "expected_delta": ["Write plan tree"],
                "conflict_status": "clear",
            },
            "scope": {"read": ["source/"], "write": ["source/"], "effects": ["Fixture"]},
            "obligations": [
                {"id": "REQ-001A", "kind": "requirement", "text": "Preserve exact specification authority in the compiled task."},
                {"id": "AC-001", "kind": "acceptance", "text": "The canonical YAML task compiles from structured plan authority."},
            ],
            "business_flow": {
                "source_basis": {"kind": "authored", "availability": "unavailable", "repository_ids": [], "summary": "Fixture"},
                "nodes": [{"id": "bf-stage4", "title": "Entry", "summary": "Entry", "repository_ids": []}],
            },
            "implementation_flow": {
                "nodes": [{"id": "if-stage4", "title": "Impl", "summary": "Impl", "repository_ids": [], "business_target_ids": ["bf-stage4"]}],
            },
            "knowledge_disposition": {"disposition": "not-needed", "rationale": "Fixture"},
            "semantic_model_disposition": {"disposition": "not-needed", "rationale": "Fixture"},
        }, sort_keys=False),
        encoding="utf-8",
    )
    plan_input = _write_yaml(tmp_path / "plan.yaml", _plan_semantics())
    env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home)}
    env.pop("WB_CONFIG_ROOT", None)
    entry = str(REPO_ROOT / "scripts/orch.py")
    create_spec = subprocess.run(
        [
            sys.executable, entry, "write-spec", "--workspace-root", str(tmp_path),
            "--id", "spec-stage4", "--title", "Source", "--purpose", "Stage 4",
            "--component", "orchestration", "--status", "verified",
            "--content-file", str(spec_input),
        ],
        cwd=REPO_ROOT, env=env, text=True, capture_output=True, check=False,
    )
    assert create_spec.returncode == 0, create_spec.stderr
    create_plan = subprocess.run(
        [
            sys.executable, entry, "write-plan", "--workspace-root", str(tmp_path),
            "--id", "plan-stage4", "--source-spec-id", "spec-stage4",
            "--title", "Plan", "--purpose", "Stage 4", "--component", "orchestration",
            "--content-file", str(plan_input),
        ],
        cwd=REPO_ROOT, env=env, text=True, capture_output=True, check=False,
    )
    assert create_plan.returncode == 0, create_plan.stderr
    phase_input = _write_yaml(tmp_path / "phase.yaml", _phase_semantics())
    create_phase = subprocess.run(
        [
            sys.executable, entry, "write-phase", "--workspace-root", str(tmp_path),
            "--plan-id", "plan-stage4", "--phase-id", "phase-stage4",
            "--title", "Phase", "--content-file", str(phase_input),
        ],
        cwd=REPO_ROOT, env=env, text=True, capture_output=True, check=False,
    )
    assert create_phase.returncode == 0, create_phase.stderr
    task_semantic = _task_semantics()
    task_semantic["source_files"] = ["source/scripts/orchestration/plans.py"]
    task_semantic["target_files"] = ["source/scripts/orchestration/execution_context.py"]
    task_semantic["validation"][0]["process"]["repository_id"] = "source"
    task_input = _write_yaml(tmp_path / "task.yaml", task_semantic)
    create_task = subprocess.run(
        [
            sys.executable, entry, "write-task", "--workspace-root", str(tmp_path),
            "--plan-id", "plan-stage4", "--phase-id", "phase-stage4",
            "--task-id", "task-stage4", "--title", "Task",
            "--content-file", str(task_input),
        ],
        cwd=REPO_ROOT, env=env, text=True, capture_output=True, check=False,
    )
    assert create_task.returncode == 0, create_task.stderr
    listed = subprocess.run(
        [sys.executable, entry, "list-plans", "--workspace-root", str(tmp_path)],
        cwd=REPO_ROOT, env=env, text=True, capture_output=True, check=False,
    )
    assert listed.returncode == 0, listed.stderr
    rows = [json.loads(line) for line in listed.stdout.strip().splitlines()]
    assert [(row["artifact_type"], row["id"]) for row in rows] == [
        ("phase", "phase-stage4"),
        ("root-plan", "plan-stage4"),
        ("task", "task-stage4"),
    ]
    assert {row["path"] for row in rows} == {
        ".work-bundle/orchestration/plan/active/plan-stage4.plan.yaml",
        ".work-bundle/orchestration/plan/active/plan-stage4/phase-stage4.phase.yaml",
        ".work-bundle/orchestration/plan/active/plan-stage4/phase-stage4/task-stage4.task.yaml",
    }
    doctor = subprocess.run(
        [sys.executable, entry, "doctor", "--workspace-root", str(tmp_path)],
        cwd=REPO_ROOT, env=env, text=True, capture_output=True, check=False,
    )
    assert "invalid current planning families" not in doctor.stdout + doctor.stderr


def test_plan_listing_resolves_workspace_once_per_call(workspace, tmp_path, monkeypatch):
    _create_tree(workspace, tmp_path)
    calls = []
    def resolve(args):
        calls.append(args.workspace_root)
        return workspace
    monkeypatch.setattr(plans, "resolve_workspace_root", resolve)
    first = plans.index_plans(_args(workspace))
    assert len(first) == 3
    assert len(calls) == 1
    assert plans.index_plans(_args(workspace)) == first
    assert len(calls) == 2  # No context retained across operations.


def test_write_task_validates_portable_remote_targets_without_local_bindings(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _plan, _phase, task_path = _create_tree(workspace, tmp_path)
    monkeypatch.setenv("WB_CONFIG_ROOT", str(tmp_path / "empty-config"))
    (workspace / "work-bundle-main").mkdir(exist_ok=True)
    metadata = {
        "metadata_version": 4,
        "authority": "canonical",
        "workspace": {"id": "wb-planremote", "slug": "planremote", "mode": "multi-repository"},
        "control_plane": {"schema_version": 1, "repository": {"remote": ""}, "sync_policy": {"mode": "manual"}},
        "source_repositories": [
            {
                "id": "work-bundle-main",
                "role": "source",
                "remote": {"canonical": "https://example.invalid/wb.git", "aliases": []},
                "default_branch": "main",
                "workspace_binding": {"type": "member", "name": "work-bundle-main"},
                "materialization": {"required": True},
                "operation_policy": "inherit",
                "remote_execution": {
                    "schema_version": 1,
                    "mode": "required",
                    "default_environment": "linux-amd64",
                    "environments": {"linux-amd64": {"os_family": "linux"}},
                },
            }
        ],
    }
    (workspace / ".work-bundle/project.yaml").write_text(yaml.safe_dump(metadata), encoding="utf-8")

    # Valid declared remote.<repo>.<env> succeeds on an unbound host during write-task + amend-task
    valid = _task_semantics()
    valid["source_files"] = ["work-bundle-main/scripts/a.py"]
    valid["target_files"] = ["work-bundle-main/scripts/a.py"]
    valid["interfaces"]["external_targets"] = [
        {"target_id": "remote.work-bundle-main.linux-amd64", "permitted_actions": ["run"], "purpose": "Run Linux pytest"}
    ]
    valid_file = _write_yaml(tmp_path / "valid-remote-task.yaml", valid)
    plans.cmd_write_task(
        _args(
            workspace, id=None, plan_id="plan-stage4", phase_id="phase-stage4",
            task_id="task-stage4", title="Stage 4 task", content_file=str(valid_file), status="planned",
        )
    )
    stored = yaml.safe_load(task_path.read_text(encoding="utf-8"))
    assert stored["interfaces"]["external_targets"][0]["target_id"] == "remote.work-bundle-main.linux-amd64"
    plans.cmd_amend_task(
        _args(
            workspace, id=None, plan_id="plan-stage4", phase_id="phase-stage4",
            task_id="task-stage4", title="Stage 4 task", content_file=str(valid_file), status="planned",
        )
    )

    # Undeclared env fails during amend-task (via compile_task_candidate) before mutating canonical task
    before = task_path.read_bytes()
    invalid = _task_semantics()
    invalid["source_files"] = ["work-bundle-main/scripts/a.py"]
    invalid["target_files"] = ["work-bundle-main/scripts/a.py"]
    invalid["interfaces"]["external_targets"] = [
        {"target_id": "remote.work-bundle-main.unknown-env", "permitted_actions": ["run"], "purpose": "Invalid env"}
    ]
    invalid_file = _write_yaml(tmp_path / "invalid-remote-task.yaml", invalid)
    with pytest.raises(SystemExit, match="undeclared environment 'unknown-env'"):
        plans.cmd_amend_task(
            _args(
                workspace, id=None, plan_id="plan-stage4", phase_id="phase-stage4",
                task_id="task-stage4", title="Stage 4 task", content_file=str(invalid_file), status="planned",
            )
        )
    assert task_path.read_bytes() == before

    # Valid plan qualifies to verified on an unbound host via static_plan_task_admission
    plans.cmd_set_plan_status(_args(workspace, id="plan-stage4", status="verified"))
    assert yaml.safe_load(_plan.read_text(encoding="utf-8"))["status"] == "verified"


def test_draft_plan_and_phase_omit_indexes_and_atomically_upsert_sorted_by_order(
    workspace: Path, tmp_path: Path
) -> None:
    plan_sem = _plan_semantics()
    plan_sem.pop("phase_index")
    plan_sem["source_coverage"] = [
        {
            "source_id": "REQ-001A",
            "obligation_kind": "requirement",
            "phase_ids": ["phase-first"],
            "task_ids": ["task-first", "task-second"],
            "validation_ids": ["VAL-001"],
        }
    ]
    plan_file = _write_yaml(tmp_path / "draft-plan.yaml", plan_sem)
    plans.cmd_write_plan(
        _args(
            workspace, id="plan-ergo", source_spec_id="spec-stage4",
            title="Ergonomic Plan", purpose="Test empty draft indexes",
            component="orchestration", version="1", content_file=str(plan_file), status="draft",
        )
    )
    root_path = workspace / ".work-bundle/orchestration/plan/active/plan-ergo.plan.yaml"
    assert yaml.safe_load(root_path.read_text(encoding="utf-8"))["phase_index"] == []

    # Empty phase_index fails validate-plan (plan.empty-phase-index) and verification
    empty_plan_rep = plans.validate_plan(workspace, "plan-ergo")
    assert empty_plan_rep["valid"] is False
    assert any(e["code"] == "plan.empty-phase-index" for e in empty_plan_rep["errors"])
    with pytest.raises(SystemExit, match="static-admission-blocked"):
        plans.cmd_set_plan_status(_args(workspace, id="plan-ergo", status="verified"))

    # Write phase-second (order 2) without task_index -> atomically upserts root phase_index
    p2_sem = _phase_semantics()
    p2_sem.pop("task_index")
    p2_sem["order"] = 2
    p2_file = _write_yaml(tmp_path / "phase-2.yaml", p2_sem)
    plans.cmd_write_phase(
        _args(
            workspace, id=None, plan_id="plan-ergo", phase_id="phase-second",
            title="Second Phase", content_file=str(p2_file), status="planned",
        )
    )
    assert yaml.safe_load(root_path.read_text(encoding="utf-8"))["phase_index"] == [
        {"id": "phase-second", "order": 2}
    ]
    p2_path = workspace / ".work-bundle/orchestration/plan/active/plan-ergo/phase-second.phase.yaml"
    assert yaml.safe_load(p2_path.read_text(encoding="utf-8"))["task_index"] == []

    # Empty task_index fails validate-plan (phase.empty-task-index) and verification
    empty_phase_rep = plans.validate_plan(workspace, "plan-ergo")
    assert empty_phase_rep["valid"] is False
    assert any(e["code"] == "phase.empty-task-index" for e in empty_phase_rep["errors"])
    with pytest.raises(SystemExit, match="static-admission-blocked"):
        plans.cmd_set_plan_status(_args(workspace, id="plan-ergo", status="verified"))

    # Write phase-first (order 1) without task_index -> root phase_index sorted by order
    p1_sem = _phase_semantics()
    p1_sem.pop("task_index")
    p1_sem["order"] = 1
    p1_file = _write_yaml(tmp_path / "phase-1.yaml", p1_sem)
    plans.cmd_write_phase(
        _args(
            workspace, id=None, plan_id="plan-ergo", phase_id="phase-first",
            title="First Phase", content_file=str(p1_file), status="planned",
        )
    )
    assert yaml.safe_load(root_path.read_text(encoding="utf-8"))["phase_index"] == [
        {"id": "phase-first", "order": 1},
        {"id": "phase-second", "order": 2},
    ]

    # Updating root plan while omitting phase_index preserves existing phase_index
    plans.cmd_write_plan(
        _args(
            workspace, id="plan-ergo", source_spec_id="spec-stage4",
            title="Ergonomic Plan Updated", purpose="Preserve index",
            component="orchestration", version="1", content_file=str(plan_file), status="draft",
        )
    )
    assert yaml.safe_load(root_path.read_text(encoding="utf-8"))["phase_index"] == [
        {"id": "phase-first", "order": 1},
        {"id": "phase-second", "order": 2},
    ]

    # Write task-second (order 2) then task-first (order 1) -> phase-first.task_index sorted by order
    t2_sem = _task_semantics()
    t2_sem["order"] = 2
    t2_sem["target_files"] = ["scripts/orchestration/second.py"]
    t2_sem["evidence_capability"]["invariants"][0]["task_id"] = "task-second"
    t2_file = _write_yaml(tmp_path / "t2.yaml", t2_sem)
    plans.cmd_write_task(
        _args(
            workspace, id=None, plan_id="plan-ergo", phase_id="phase-first",
            task_id="task-second", title="Second Task", content_file=str(t2_file), status="planned",
        )
    )
    t1_sem = _task_semantics()
    t1_sem["order"] = 1
    t1_sem["target_files"] = ["scripts/orchestration/first.py"]
    t1_sem["evidence_capability"]["invariants"][0]["task_id"] = "task-first"
    t1_file = _write_yaml(tmp_path / "t1.yaml", t1_sem)
    plans.cmd_write_task(
        _args(
            workspace, id=None, plan_id="plan-ergo", phase_id="phase-first",
            task_id="task-first", title="First Task", content_file=str(t1_file), status="planned",
        )
    )
    p1_path = workspace / ".work-bundle/orchestration/plan/active/plan-ergo/phase-first.phase.yaml"
    assert yaml.safe_load(p1_path.read_text(encoding="utf-8"))["task_index"] == [
        {"id": "task-first", "order": 1},
        {"id": "task-second", "order": 2},
    ]

    # Write one task into phase-second and verify plan admission succeeds
    t3_sem = _task_semantics()
    t3_sem["order"] = 1
    t3_sem["target_files"] = ["scripts/orchestration/third.py"]
    t3_sem["evidence_capability"]["invariants"][0]["task_id"] = "task-third"
    t3_file = _write_yaml(tmp_path / "t3.yaml", t3_sem)
    plans.cmd_write_task(
        _args(
            workspace, id=None, plan_id="plan-ergo", phase_id="phase-second",
            task_id="task-third", title="Third Task", content_file=str(t3_file), status="planned",
        )
    )
    plans.cmd_set_plan_status(_args(workspace, id="plan-ergo", status="verified"))
    assert yaml.safe_load(root_path.read_text(encoding="utf-8"))["status"] == "verified"


def test_write_and_amend_task_derive_flowchart_and_mechanical_fields_preserving_overrides(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import specs

    monkeypatch.setenv("WB_CONFIG_ROOT", str(tmp_path / "empty-config"))
    (workspace / "core-svc").mkdir(exist_ok=True)
    metadata = {
        "metadata_version": 4,
        "authority": "canonical",
        "workspace": {"id": "wb-ergo-flow", "slug": "ergo-flow", "mode": "multi-repository"},
        "control_plane": {"schema_version": 1, "repository": {"remote": ""}, "sync_policy": {"mode": "manual"}},
        "source_repositories": [
            {
                "id": "core-svc",
                "role": "source",
                "remote": {"canonical": "https://example.invalid/core-svc.git", "aliases": []},
                "default_branch": "main",
                "workspace_binding": {"type": "member", "name": "core-svc"},
                "materialization": {"required": True},
                "operation_policy": "inherit",
            }
        ],
    }
    (workspace / ".work-bundle/project.yaml").write_text(yaml.safe_dump(metadata), encoding="utf-8")

    spec_data = {
        "project": "ergo",
        "repository_ids": ["core-svc"],
        "source_knowledge": [{"id": "AUTH-001", "path": "notes/arch.md", "constraint": "Keep standalone"}],
        "related_handoffs": [],
        "tags": ["flow"],
        "execution_workspace": {"isolation": "existing", "profile": "default", "cleanup": "manual"},
        "initial_user_purpose": "Derive omitted task fields from flowchart specification-v3.",
        "requirement_breakdown": ["Upstream producer", "Downstream consumer"],
        "truth_basis": {
            "purpose": "Test flowchart derivation",
            "as_is_evidence": ["Verified flow spec"],
            "decision_authority": ["AUTH-001"],
            "expected_delta": ["Task writer derives omitted fields"],
            "conflict_status": "clear",
        },
        "scope": {"read": ["core-svc/**"], "write": ["core-svc/**"], "effects": ["Tests"], "non_goals": []},
        "obligations": [
            {"id": "REQ-001", "kind": "requirement", "text": "Upstream contract"},
            {"id": "REQ-002", "kind": "requirement", "text": "Downstream consumer"},
            {"id": "AUTH-002", "kind": "constraint", "text": "UPSTREAM-ONLY MUST NOT BE SCRAPED"},
        ],
        "business_flow": {
            "source_basis": {
                "kind": "authored",
                "availability": "available",
                "summary": "Test flow",
                "repository_ids": ["core-svc"],
            },
            "nodes": [
                {
                    "id": "bf-root",
                    "title": "Business root",
                    "kind": "capability",
                    "semantic_state": "proposed",
                    "summary": "Business process",
                    "repository_ids": ["core-svc"],
                    "obligation_ids": ["REQ-001"],
                }
            ],
            "relations": [],
        },
        "implementation_flow": {
            "nodes": [
                {
                    "id": "if-upstream",
                    "title": "Upstream producer",
                    "kind": "component",
                    "semantic_state": "proposed",
                    "summary": "Produces out-up",
                    "repository_ids": ["core-svc"],
                    "business_target_ids": ["bf-root"],
                    "obligation_ids": ["REQ-001"],
                    "outputs": [{"id": "out-up", "description": "Upstream output", "obligation_ids": ["REQ-001"]}],
                },
                {
                    "id": "if-downstream",
                    "title": "Downstream consumer",
                    "kind": "component",
                    "semantic_state": "proposed",
                    "summary": "Consumes out-up and produces out-down",
                    "repository_ids": ["core-svc"],
                    "business_target_ids": ["bf-root"],
                    "obligation_ids": ["REQ-002"],
                    "obligations": [
                        {"id": "REQ-003", "kind": "requirement", "text": "Inline node obligation"}
                    ],
                    "inputs": [
                        {
                            "from": {"node_id": "if-upstream", "output_id": "out-up"},
                            "description": "Upstream contract",
                            "obligation_ids": ["AUTH-002"],
                        }
                    ],
                    "outputs": [{"id": "out-down", "description": "Downstream output", "obligation_ids": ["REQ-002"]}],
                },
            ],
            "relations": [
                {"id": "rel-1", "source_id": "if-upstream", "target_id": "if-downstream", "kind": "feeds"}
            ],
        },
        "knowledge_disposition": {"disposition": "not-needed", "rationale": "Test"},
        "semantic_model_disposition": {"disposition": "not-needed", "rationale": "Test"},
    }
    spec_file = _write_yaml(tmp_path / "flow-spec.yaml", spec_data)
    specs.cmd_write_spec(
        _args(
            workspace, id="spec-flow-ergo", title="Flow Spec", purpose="Derive",
            component="core", version="1", content_file=str(spec_file), status="verified",
        )
    )
    plan_sem = _plan_semantics()
    plan_sem.pop("phase_index")
    plan_sem["source_coverage"] = [
        {"source_id": "REQ-002", "obligation_kind": "requirement", "phase_ids": ["phase-flow"], "task_ids": ["task-down"], "validation_ids": ["VAL-1"]}
    ]
    plan_file = _write_yaml(tmp_path / "plan-flow.yaml", plan_sem)
    plans.cmd_write_plan(
        _args(
            workspace, id="plan-flow-ergo", source_spec_id="spec-flow-ergo",
            title="Flow Plan", purpose="Test derivation", component="core",
            version="1", content_file=str(plan_file), status="draft",
        )
    )
    phase_sem = _phase_semantics()
    phase_sem.pop("task_index")
    phase_sem["source_ids"] = ["REQ-002", "REQ-003"]
    phase_file = _write_yaml(tmp_path / "phase-flow.yaml", phase_sem)
    plans.cmd_write_phase(
        _args(
            workspace, id=None, plan_id="plan-flow-ergo", phase_id="phase-flow",
            title="Flow Phase", content_file=str(phase_file), status="planned",
        )
    )

    # Omit source_ids, source_obligations, interfaces, repository_ids, and mechanical evidence_capability fields
    minimal_task = {
        "order": 1,
        "task_type": "implementation",
        "source_node_ids": ["if-downstream"],
        "truth_basis": {
            "purpose": "Derive omitted task fields",
            "as_is_evidence": ["Verified flow spec"],
            "decision_authority": ["AUTH-001"],
            "expected_delta": ["Downstream implemented"],
            "conflict_status": "clear",
        },
        "depends_on": [],
        "source_files": ["core-svc/src/base.py"],
        "target_files": ["core-svc/src/downstream.py"],
        "target_symbols": ["run_downstream"],
        "steps": ["Implement downstream"],
        "validation": [{
            "id": "VAL-1",
            "kind": "process",
            "invariant_ids": ["INV-1"],
            "capability_reason": "Direct test",
            "process": {"argv": ["python3", "-V"], "repository_id": "core-svc", "working_directory": ".", "timeout_seconds": 30},
        }],
        "evidence_capability": {
            "result": "mapped",
            "reason": "Direct test",
            "invariants": [{
                "id": "INV-1",
                "invariant": "Downstream invariant",
                "boundary": "integration",
                "source_ids": ["REQ-002", "REQ-003"],
                "oracle": "VAL-1",
                "capability_reason": "Direct test",
                "freshness": "current-run",
            }],
        },
        "completion_criteria": ["Passes checks"],
        "methodology": {"primary": "tdd", "skills": ["dev-test-driven-development"]},
        "executor_profile": {"capability": "judgment", "context_mode": "compiled-brief", "review_capability": "judgment"},
        "acceptance_review": {"required": False},
        "allocated_rules": [],
        "allocated_skills": [],
        "handoff_contract": "executor-result-v2",
    }
    task_file = _write_yaml(tmp_path / "task-down.yaml", minimal_task)
    plans.cmd_write_task(
        _args(
            workspace, id=None, plan_id="plan-flow-ergo", phase_id="phase-flow",
            task_id="task-down", title="Downstream Task", content_file=str(task_file), status="planned",
        )
    )
    task_path = workspace / ".work-bundle/orchestration/plan/active/plan-flow-ergo/phase-flow/task-down.task.yaml"
    stored = yaml.safe_load(task_path.read_text(encoding="utf-8"))
    assert stored["source_ids"] == ["REQ-002", "REQ-003"]
    assert "AUTH-002" not in stored["source_ids"]
    assert {item["source_id"] for item in stored["source_obligations"]} == {"REQ-002", "REQ-003"}
    assert stored["interfaces"] == {
        "consumes": ["if-upstream:out-up"],
        "produces": ["if-downstream:out-down"],
        "external_targets": [],
    }
    assert stored["repository_ids"] == ["core-svc"]
    inv = stored["evidence_capability"]["invariants"][0]
    assert inv["task_id"] == "task-down"
    assert inv["closure_result"] == "pending"
    assert inv["evidence_ids"] == ["VAL-1"]

    # Explicit caller overrides in amend-task are preserved (not overwritten by derived defaults)
    override_task = {
        **minimal_task,
        "validation": [
            *minimal_task["validation"],
            {
                "id": "VAL-EXTRA",
                "kind": "process",
                "invariant_ids": ["INV-1"],
                "capability_reason": "Extra override oracle",
                "process": {"argv": ["python3", "-V"], "repository_id": "core-svc", "working_directory": ".", "timeout_seconds": 30},
            },
        ],
        "interfaces": {"consumes": ["if-upstream:out-up"], "produces": ["if-downstream:out-down", "API-CUSTOM"], "external_targets": []},
    }
    override_task["evidence_capability"] = {
        "result": "mapped",
        "reason": "Direct test",
        "invariants": [{
            **minimal_task["evidence_capability"]["invariants"][0],
            "task_id": "task-down",
            "closure_result": "pending",
            "evidence_ids": ["VAL-1"],
        }],
    }
    override_file = _write_yaml(tmp_path / "task-down-override.yaml", override_task)
    plans.cmd_amend_task(
        _args(
            workspace, id=None, plan_id="plan-flow-ergo", phase_id="phase-flow",
            task_id="task-down", title="Downstream Task", content_file=str(override_file), status="planned",
        )
    )
    amended = yaml.safe_load(task_path.read_text(encoding="utf-8"))
    assert "API-CUSTOM" in amended["interfaces"]["produces"]
    assert amended["evidence_capability"]["invariants"][0]["evidence_ids"] == ["VAL-1"]

    # Explicit non-pending closure_result is preserved (not silently overwritten to pending) and rejected by brief compiler
    bad_closure = {
        **override_task,
        "evidence_capability": {
            "result": "mapped",
            "reason": "Direct test",
            "invariants": [{
                **override_task["evidence_capability"]["invariants"][0],
                "closure_result": "verified",
            }],
        },
    }
    bad_closure_file = _write_yaml(tmp_path / "task-bad-closure.yaml", bad_closure)
    with pytest.raises(SystemExit, match="closure_result must be initialized to pending"):
        plans.cmd_amend_task(
            _args(
                workspace, id=None, plan_id="plan-flow-ergo", phase_id="phase-flow",
                task_id="task-down", title="Downstream Task", content_file=str(bad_closure_file), status="planned",
            )
        )

    # Caller-supplied partial source_obligations MUST STILL be rejected
    partial_task = {
        **minimal_task,
        "source_ids": ["REQ-002", "REQ-003"],
        "source_obligations": [{"source_id": "REQ-002", "semantic": "REQ-002: Downstream consumer"}],
    }
    partial_file = _write_yaml(tmp_path / "task-partial.yaml", partial_task)
    with pytest.raises(SystemExit, match="exactly bind source_ids"):
        plans.cmd_write_task(
            _args(
                workspace, id=None, plan_id="plan-flow-ergo", phase_id="phase-flow",
                task_id="task-down", title="Partial", content_file=str(partial_file), status="planned",
            )
        )


def test_write_task_validates_portable_v4_prefixes_without_device_bindings(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _create_tree(workspace, tmp_path)
    monkeypatch.setenv("WB_CONFIG_ROOT", str(tmp_path / "no-registry-config"))
    metadata = {
        "metadata_version": 4,
        "authority": "canonical",
        "workspace": {"id": "wb-prefix", "slug": "prefix", "mode": "multi-repository"},
        "control_plane": {"schema_version": 1, "repository": {"remote": ""}, "sync_policy": {"mode": "manual"}},
        "source_repositories": [
            {
                "id": "core-repo",
                "role": "source",
                "remote": {"canonical": "https://example.invalid/core.git", "aliases": []},
                "default_branch": "main",
                "workspace_binding": {"type": "member", "name": "core-dir"},
                "materialization": {"required": True},
                "operation_policy": "inherit",
            }
        ],
    }
    (workspace / ".work-bundle/project.yaml").write_text(yaml.safe_dump(metadata), encoding="utf-8")

    # Unprefixed path fails early at write-task
    bad_unprefixed = _task_semantics()
    bad_unprefixed["target_files"] = ["src/app.py"]
    bad_file = _write_yaml(tmp_path / "bad-unprefixed.yaml", bad_unprefixed)
    with pytest.raises(SystemExit, match="declared member prefix"):
        plans.cmd_write_task(
            _args(
                workspace, id=None, plan_id="plan-stage4", phase_id="phase-stage4",
                task_id="task-stage4", title="Bad", content_file=str(bad_file), status="planned",
            )
        )

    # Unknown prefix fails early at write-task
    bad_unknown = _task_semantics()
    bad_unknown["target_files"] = ["other-dir/src/app.py"]
    bad_unknown_file = _write_yaml(tmp_path / "bad-unknown.yaml", bad_unknown)
    with pytest.raises(SystemExit, match="declared member prefix"):
        plans.cmd_write_task(
            _args(
                workspace, id=None, plan_id="plan-stage4", phase_id="phase-stage4",
                task_id="task-stage4", title="Bad", content_file=str(bad_unknown_file), status="planned",
            )
        )

    # Valid workspace_binding.name prefix and .work-bundle/ path succeed without device bindings
    good = _task_semantics()
    good["target_files"] = ["core-dir/src/app.py", ".work-bundle/orchestration/docs/note.md"]
    good["validation"][0]["process"]["repository_id"] = "core-repo"
    good_file = _write_yaml(tmp_path / "good-prefix.yaml", good)
    plans.cmd_write_task(
        _args(
            workspace, id=None, plan_id="plan-stage4", phase_id="phase-stage4",
            task_id="task-stage4", title="Good", content_file=str(good_file), status="planned",
        )
    )
