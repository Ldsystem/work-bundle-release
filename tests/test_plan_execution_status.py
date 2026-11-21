"""Tests for bounded orch.py plan-execution-status projection and worktree rule budgets."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker
import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts/orchestration") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts/orchestration"))
import execution_status  # noqa: E402


def _write_yaml(path: Path, data: dict) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump(data, sort_keys=False)
    path.write_text(text, encoding="utf-8")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _setup_workspace(tmp_path: Path, workspace_id: str, slug: str) -> tuple[Path, Path]:
    ws = tmp_path / slug
    (ws / ".work-bundle").mkdir(parents=True)
    (ws / "repo-a").mkdir(parents=True)
    _write_yaml(ws / ".work-bundle/project.yaml", {
        "metadata_version": 4,
        "authority": "canonical",
        "workspace": {"id": workspace_id, "slug": slug, "mode": "multi-repository"},
        "control_plane": {
            "schema_version": 1,
            "repository": {"remote": "https://example.invalid/control-plane.git"},
            "sync_policy": {"mode": "manual"},
        },
        "source_repositories": [
            {
                "id": "repo-a",
                "role": "source",
                "default_branch": "main",
                "locator": {"type": "manual", "value": "repo-a"},
                "remote": {"canonical": "https://example.invalid/repo-a.git"},
                "workspace_binding": {"type": "member", "name": "repo-a"},
                "materialization": {"required": True},
                "operation_policy": "inherit",
            }
        ],
    })
    config = tmp_path / f"config-{slug}"
    config.mkdir(parents=True)
    registry_path = config / "registry/projects.yaml"
    _write_yaml(registry_path, {
        "registry_schema_version": 1,
        "projects": [{"slug": slug}],
        "device_bindings": {
            workspace_id: {
                "slug": slug,
                "workspace_root": str(ws.resolve()),
                "repositories": {
                    "repo-a": {
                        "project_root": str((ws / "repo-a").resolve()),
                        "checkout_kind": "manual",
                        "observed_branch": "",
                        "observed_head": "",
                        "observed_at": "2026-11-21T13:00:00Z",
                        "git_common_dir": "",
                    }
                },
            }
        },
    })
    (config / "bootstrap.yaml").write_text(
        f'bootstrap_version: v1\nauthority: canonical\nwork_bundle_root: "{ROOT}"\n'
        f'project_registry: "{registry_path}"\n'
        f'skill_registry: "{config / "skills.yaml"}"\n',
        encoding="utf-8",
    )
    return ws, config


def _ownership(
    plan_id: str,
    task_id: str,
    *,
    state: str = "active",
    current_owner: str | None = None,
    repair_owner: str | None = None,
    rereview_owner: str | None = None,
    releasable: bool = False,
) -> dict:
    owner = current_owner or task_id
    return {
        "binding_id": f"binding:{plan_id}:{task_id}",
        "target_kind": "isolated_worktree",
        "state": state,
        "original_owner": task_id,
        "current_owner": owner,
        "reason": "binding created",
        "repair_owner": repair_owner,
        "rereview_owner": rereview_owner,
        "releasable": releasable,
        "history": [
            {
                "transition_id": "transition-1",
                "from": "active",
                "to": state,
                "owner": owner,
                "reason": "binding created",
                "timestamp": "2026-11-21T13:00:00Z",
            }
        ],
    }


def _validate(payload: dict) -> None:
    schema = json.loads((ROOT / "references/plan-execution-status-v1.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(payload)


def test_plan_execution_status_joins_stages_questions_bindings_and_amendment_divergence(tmp_path: Path):
    ws, config = _setup_workspace(tmp_path, "wb-status-test", "status-test")
    _write_yaml(ws / ".work-bundle/orchestration/spec/active/spec-demo.spec.yaml", {
        "artifact_type": "specification",
        "schema_version": 2,
        "id": "spec-demo",
        "status": "verified",
        "context": {
            "questions": [
                {"id": "OQ-1", "blocking": True, "uncertainty": "Unresolved blocker"},
                {"id": "OQ-2", "blocking": False, "resolution": "done", "uncertainty": "Resolved"},
            ],
        },
    })
    _write_yaml(ws / ".work-bundle/orchestration/plan/active/plan-demo.plan.yaml", {
        "artifact_type": "root-plan",
        "schema_version": 1,
        "id": "plan-demo",
        "source_spec_id": "spec-demo",
        "status": "verified",
        "phase_index": [{"id": "phase-one", "order": 1}],
    })
    _write_yaml(ws / ".work-bundle/orchestration/plan/active/plan-demo/phase-one.phase.yaml", {
        "artifact_type": "phase",
        "schema_version": 1,
        "id": "phase-one",
        "plan_id": "plan-demo",
        "order": 1,
        "task_index": [
            {"id": "task-one", "order": 1},
            {"id": "task-two", "order": 2},
            {"id": "task-three", "order": 3},
        ],
    })
    for order, tid in enumerate(("task-one", "task-two", "task-three"), 1):
        _write_yaml(ws / f".work-bundle/orchestration/plan/active/plan-demo/phase-one/{tid}.task.yaml", {
            "artifact_type": "task",
            "schema_version": 4,
            "id": tid,
            "plan_id": "plan-demo",
            "phase_id": "phase-one",
            "order": order,
        })

    # Accepted task-one with stale authority hash (triggers amendment_divergence = True)
    _write_yaml(
        ws / ".work-bundle/orchestration/result/accepted/active/plan-demo/task-one/accepted-one.accepted-task-result.yaml",
        {
            "artifact_type": "accepted-task-result",
            "schema_version": 3,
            "id": "accepted-one",
            "plan_id": "plan-demo",
            "task_id": "task-one",
            "authority_identity": {"id": "task-one", "sha256": "0" * 64},
            "date_created": "2026-11-21",
            "last_updated": "2026-11-21",
        },
    )
    # Active execution binding on task-two pointing to present checkout + active state file
    wt = tmp_path / "wt-dir"
    wt.mkdir()
    state_file = tmp_path / "runtime/wb-status-test/exec-2/.state/repo-a.json"
    state_file.parent.mkdir(parents=True)
    state_file.write_text(json.dumps({"execution_workspace_state": {"lifecycle_status": "active"}}), encoding="utf-8")

    binding_file = ws / ".work-bundle/runtime/execution/plan-demo/task-two/execution-binding.json"
    binding_file.parent.mkdir(parents=True)
    binding_file.write_text(json.dumps({
        "workspace_id": "wb-status-test",
        "plan_id": "plan-demo",
        "task_id": "task-two",
        "execution_id": "exec-2",
        "repository_id": "repo-a",
        "execution_path": str(wt),
        "runtime_root": str(tmp_path / "runtime"),
        "state_path": str(state_file),
        "ownership": _ownership("plan-demo", "task-two"),
    }), encoding="utf-8")

    proc = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/orch.py"),
            "plan-execution-status",
            "--workspace-root",
            str(ws),
            "--config-root",
            str(config),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    _validate(data)
    assert data["workspace_id"] == "wb-status-test"
    assert data["diagnostics"] == []
    assert len(data["plans"]) == 1
    plan = data["plans"][0]
    assert plan["plan_id"] == "plan-demo"
    assert plan["lifecycle_stage"] == "blocked"  # due to OQ-1
    assert plan["blocking_open_questions"] == 1
    assert plan["stage_counts"] == {"total": 3, "planned": 1, "in_progress": 1, "completed": 0, "blocked": 0, "accepted": 1}
    assert plan["active_phase_id"] == "phase-one"
    assert plan["active_task_id"] == "task-two"
    assert plan["amendment_divergence"] is True
    assert len(plan["bindings"]) == 1
    assert plan["bindings"][0]["ownership_state"] == "active"
    assert plan["bindings"][0]["current_owner"] == "task-two"
    assert plan["bindings"][0]["checkout_presence"] == "present"
    assert plan["bindings"][0]["lifecycle_status"] == "active"


def test_plan_execution_status_joins_provenance_and_lifecycle_transitions(tmp_path: Path):
    ws, _config = _setup_workspace(tmp_path, "wb-life", "life")
    _write_yaml(ws / ".work-bundle/orchestration/spec/active/spec-life.spec.yaml", {
        "artifact_type": "specification",
        "schema_version": 2,
        "id": "spec-life",
        "status": "verified",
        "context": {"questions": []},
    })
    _write_yaml(ws / ".work-bundle/orchestration/plan/active/plan-exec.plan.yaml", {
        "artifact_type": "root-plan",
        "schema_version": 1,
        "id": "plan-exec",
        "source_spec_id": "spec-life",
        "status": "verified",
        "phase_index": [{"id": "phase-1", "order": 1}],
    })
    _write_yaml(ws / ".work-bundle/orchestration/plan/active/plan-exec/phase-1.phase.yaml", {
        "artifact_type": "phase",
        "schema_version": 1,
        "id": "phase-1",
        "plan_id": "plan-exec",
        "order": 1,
        "task_index": [{"id": "task-a", "order": 1}, {"id": "task-b", "order": 2}],
    })
    digest_a = _write_yaml(ws / ".work-bundle/orchestration/plan/active/plan-exec/phase-1/task-a.task.yaml", {
        "artifact_type": "task",
        "schema_version": 4,
        "id": "task-a",
        "plan_id": "plan-exec",
        "phase_id": "phase-1",
        "order": 1,
    })
    _write_yaml(ws / ".work-bundle/orchestration/plan/active/plan-exec/phase-1/task-b.task.yaml", {
        "artifact_type": "task",
        "schema_version": 4,
        "id": "task-b",
        "plan_id": "plan-exec",
        "phase_id": "phase-1",
        "order": 2,
    })
    # task-a is accepted with matching digest and had an accepted task review
    _write_yaml(
        ws / ".work-bundle/orchestration/review/implementation/active/plan-exec/review-a.implementation-review.yaml",
        {
            "artifact_type": "implementation-review",
            "schema_version": 3,
            "id": "review-a",
            "plan_id": "plan-exec",
            "task_id": "task-a",
            "scope": "task",
            "verdict": "accept",
            "date_created": "2026-11-21",
            "last_updated": "2026-11-21",
        },
    )
    _write_yaml(
        ws / ".work-bundle/orchestration/result/accepted/active/plan-exec/task-a/accepted-a.accepted-task-result.yaml",
        {
            "artifact_type": "accepted-task-result",
            "schema_version": 3,
            "id": "accepted-a",
            "plan_id": "plan-exec",
            "task_id": "task-a",
            "authority_identity": {"id": "task-a", "sha256": digest_a},
            "date_created": "2026-11-21",
            "last_updated": "2026-11-21",
        },
    )
    # task-b has binding overridden in completion-provenance-v1.json as repair_owned
    binding_file = ws / ".work-bundle/runtime/execution/plan-exec/task-b/execution-binding.json"
    binding_file.parent.mkdir(parents=True)
    binding_file.write_text(json.dumps({
        "workspace_id": "wb-life",
        "plan_id": "plan-exec",
        "task_id": "task-b",
        "execution_id": "exec-b",
        "repository_id": "repo-a",
        "execution_path": str(tmp_path / "missing-wt"),
        "runtime_root": str(tmp_path / "runtime"),
        "state_path": str(tmp_path / "runtime/wb-life/exec-b/.state/repo-a.json"),
        "ownership": _ownership("plan-exec", "task-b"),
    }), encoding="utf-8")
    prov_file = ws / ".work-bundle/runtime/completion-provenance/completion-provenance-v1.json"
    prov_file.parent.mkdir(parents=True)
    prov_file.write_text(json.dumps({
        "schema": "completion-provenance-store-v1",
        "bindings": {
            "binding:plan-exec:task-b": _ownership(
                "plan-exec",
                "task-b",
                state="repair_owned",
                current_owner="repair-worker",
                repair_owner="repair-worker",
            ),
        },
    }), encoding="utf-8")

    # Second plan in archived state
    _write_yaml(ws / ".work-bundle/orchestration/plan/archived/plan-old.plan.yaml", {
        "artifact_type": "root-plan",
        "schema_version": 1,
        "id": "plan-old",
        "source_spec_id": "spec-life",
        "status": "verified",
        "phase_index": [],
    })

    data = execution_status.collect_plan_execution_status(ws)
    _validate(data)
    assert [p["plan_id"] for p in data["plans"]] == ["plan-exec", "plan-old"]
    active_plan = data["plans"][0]
    assert active_plan["lifecycle_stage"] == "executing"
    assert active_plan["amendment_divergence"] is False
    assert active_plan["active_task_id"] == "task-b"
    assert active_plan["stage_counts"] == {"total": 2, "planned": 0, "in_progress": 1, "completed": 0, "blocked": 0, "accepted": 1}
    assert active_plan["bindings"][0]["ownership_state"] == "repair_owned"
    assert active_plan["bindings"][0]["current_owner"] == "repair-worker"
    assert active_plan["bindings"][0]["checkout_presence"] == "missing"
    assert data["plans"][1]["lifecycle_stage"] == "archived"

    # Once task-b finishes with a reviewed executor-result, plan enters reviewing stage
    _write_yaml(
        ws / ".work-bundle/orchestration/result/executor/reviewed/plan-exec/task-b/result-b.executor-result.yaml",
        {
            "artifact_type": "executor-result",
            "schema_version": 2,
            "id": "result-b",
            "plan_id": "plan-exec",
            "phase_id": "phase-1",
            "task_id": "task-b",
            "result_state": "implemented",
            "date_created": "2026-11-21",
            "last_updated": "2026-11-21",
        },
    )
    reviewed_data = execution_status.collect_plan_execution_status(ws, plan_id="plan-exec")
    _validate(reviewed_data)
    assert reviewed_data["plans"][0]["lifecycle_stage"] == "reviewing"
    assert reviewed_data["plans"][0]["stage_counts"]["completed"] == 1


def test_plan_execution_status_handles_absent_runtime_and_filters(tmp_path: Path):
    ws, config = _setup_workspace(tmp_path, "wb-empty", "empty")
    _write_yaml(ws / ".work-bundle/orchestration/spec/active/spec-s.spec.yaml", {
        "artifact_type": "specification",
        "schema_version": 2,
        "id": "spec-s",
        "status": "verified",
        "context": {"questions": []},
    })
    _write_yaml(ws / ".work-bundle/orchestration/plan/active/plan-s.plan.yaml", {
        "artifact_type": "root-plan",
        "schema_version": 1,
        "id": "plan-s",
        "source_spec_id": "spec-s",
        "status": "verified",
        "phase_index": [{"id": "phase-1", "order": 1}],
    })
    proc = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/orch.py"),
            "plan-execution-status",
            "--workspace-root",
            str(ws),
            "--config-root",
            str(config),
            "--plan-id",
            "plan-s",
            "--state",
            "active",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    _validate(data)
    assert data["plans"][0]["lifecycle_stage"] == "settled"
    assert data["plans"][0]["bindings"] == []
    assert data["plans"][0]["amendment_divergence"] is None
