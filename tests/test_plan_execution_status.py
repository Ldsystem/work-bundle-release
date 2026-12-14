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
ORCHESTRATION = ROOT / "scripts/orchestration"
loaded_core = sys.modules.get("core")
loaded_core_file = getattr(loaded_core, "__file__", None) if loaded_core is not None else None
loaded_core_path = Path(loaded_core_file) if isinstance(loaded_core_file, str) and loaded_core_file else None
if loaded_core is not None and (loaded_core_path is None or ORCHESTRATION not in loaded_core_path.parents):
    sys.modules.pop("core", None)
if not sys.path or sys.path[0] != str(ORCHESTRATION):
    sys.path.insert(0, str(ORCHESTRATION))
import execution_status  # noqa: E402
import review_identity  # noqa: E402


def _write_yaml(path: Path, data: dict) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump(data, sort_keys=False)
    path.write_text(text, encoding="utf-8")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _write_canonical_plan_tree(
    ws: Path,
    *,
    spec_id: str,
    plan_id: str,
    phase_id: str,
    tasks: list[dict],
    questions: list[dict] | None = None,
    state: str = "active",
) -> None:
    _write_yaml(ws / f".work-bundle/orchestration/spec/{state}/{spec_id}.spec.yaml", {
        "artifact_type": "specification",
        "schema_version": 2,
        "id": spec_id,
        "title": "Execution status test spec",
        "project": "status-test",
        "status": "verified",
        "date_created": "2026-11-21",
        "last_updated": "2026-11-21",
        "purpose": "Exercise plan execution status projection.",
        "component": "orchestration",
        "version": "1.0",
        "source_knowledge": [],
        "related_handoffs": [],
        "tags": ["orchestration"],
        "execution_workspace": {"isolation": "existing", "profile": "default", "cleanup": "manual"},
        "initial_user_purpose": "Exercise plan execution status projection.",
        "requirement_breakdown": ["Report canonical task authority divergence accurately."],
        "truth_basis": {
            "purpose": "Verify canonical divergence status",
            "as_is_evidence": ["Execution status projection"],
            "decision_authority": ["Specification fixture"],
            "expected_delta": ["Canonical task authority check"],
            "conflict_status": "clear",
        },
        "scope": {"read": ["scripts/orchestration/execution_status.py"], "write": ["src/current.py"], "effects": ["Status output"]},
        "obligations": [{"id": "REQ-001", "kind": "requirement", "text": "Report canonical task authority divergence."}],
        "context": {"questions": questions or []},
        "business_flow": {
            "source_basis": {
                "kind": "authored",
                "availability": "available",
                "summary": "Fixture behavior flow",
                "repository_ids": [],
            },
            "nodes": [{
                "id": "behavior-selected",
                "title": "Selected behavior",
                "summary": "Compute execution status.",
                "repository_ids": [],
                "obligation_ids": ["REQ-001"],
            }],
        },
        "implementation_flow": {
            "nodes": [{
                "id": "action-selected",
                "title": "Selected solution",
                "summary": "Compute status via review_identity.",
                "repository_ids": [],
                "business_target_ids": ["behavior-selected"],
            }],
        },
        "knowledge_disposition": {"disposition": "not-needed", "rationale": "Test fixture only."},
    })
    task_ids = [t["id"] for t in tasks]
    _write_yaml(ws / f".work-bundle/orchestration/plan/{state}/{plan_id}.plan.yaml", {
        "artifact_type": "root-plan",
        "schema_version": 1,
        "id": plan_id,
        "goal": "Verify plan status projection",
        "purpose": "Test status join",
        "component": "orchestration",
        "version": "1.0",
        "source_spec_id": spec_id,
        "status": "verified",
        "date_created": "2026-11-21",
        "last_updated": "2026-11-21",
        "source_coverage": [{"source_id": "REQ-001", "obligation_kind": "requirement", "task_ids": task_ids}],
        "authority": {"spec": spec_id},
        "strategy": {"method": "direct"},
        "phase_index": [{"id": phase_id, "order": 1}],
        "dependency_graph": {},
        "risks": [],
        "validation_strategy": [{"id": "VAL-001", "kind": "process"}],
        "completion_criteria": ["All status assertions pass."],
        "knowledge_base_update": {"action": "none"},
        "semantic_loop": {"status": "closed"},
        "execution_workspace": {"isolation": "existing", "profile": "default", "cleanup": "manual"},
    })
    _write_yaml(ws / f".work-bundle/orchestration/plan/{state}/{plan_id}/{phase_id}.phase.yaml", {
        "artifact_type": "phase",
        "schema_version": 1,
        "id": phase_id,
        "plan_id": plan_id,
        "name": "Phase One",
        "status": "planned",
        "order": 1,
        "date_created": "2026-11-21",
        "last_updated": "2026-11-21",
        "source_ids": ["REQ-001"],
        "depends_on": [],
        "task_index": [{"id": tid, "order": order} for order, tid in enumerate(task_ids, 1)],
        "barriers": [],
        "validation": [{}],
        "completion_criteria": ["Phase done."],
        "allocated_rules": [],
        "allocated_skills": [],
    })
    for order, spec in enumerate(tasks, 1):
        tid = spec["id"]
        _write_yaml(ws / f".work-bundle/orchestration/plan/{state}/{plan_id}/{phase_id}/{tid}.task.yaml", _task_payload(
            spec_id=spec_id,
            plan_id=plan_id,
            phase_id=phase_id,
            task_id=tid,
            order=order,
            depends_on=spec.get("depends_on"),
            target_files=spec.get("target_files"),
            steps=spec.get("steps"),
            last_updated=spec.get("last_updated", "2026-11-21"),
        ))


def _task_payload(
    *,
    spec_id: str,
    plan_id: str,
    phase_id: str,
    task_id: str,
    order: int,
    depends_on: list[str] | None = None,
    target_files: list[str] | None = None,
    steps: list[str] | None = None,
    last_updated: str = "2026-11-21",
) -> dict:
    return {
        "artifact_type": "task",
        "schema_version": 4,
        "id": task_id,
        "plan_id": plan_id,
        "phase_id": phase_id,
        "name": f"Task {task_id}",
        "status": "planned",
        "order": order,
        "task_type": "implementation",
        "date_created": "2026-11-21",
        "last_updated": last_updated,
        "source_ids": ["REQ-001"],
        "source_obligations": [{"source_id": "REQ-001", "semantic": "Report canonical task authority divergence."}],
        "truth_basis": {
            "purpose": "Verify canonical authority projection",
            "as_is_evidence": ["Execution status projection"],
            "decision_authority": ["REQ-001"],
            "expected_delta": ["Canonical task authority check"],
            "conflict_status": "clear",
        },
        "depends_on": list(depends_on or []),
        "source_files": [],
        "target_files": list(target_files or ["src/current.py"]),
        "target_symbols": ["collect_plan_execution_status"],
        "interfaces": {"consumes": [], "produces": [], "external_targets": []},
        "steps": list(steps or ["Implement status projection."]),
        "validation": [{
            "id": "VAL-001",
            "kind": "process",
            "invariant_ids": ["INV-001"],
            "proves": ["REQ-001"],
            "capability_reason": "Run pytest directly.",
            "expected": {"returncode": 0},
            "process": {
                "argv": ["python3", "-m", "pytest", "-q"],
                "repository_id": "repo-a",
                "working_directory": ".",
                "timeout_seconds": 300,
            },
        }],
        "evidence_capability": {
            "result": "mapped",
            "reason": "Direct test oracle.",
            "invariants": [{
                "id": "INV-001",
                "task_id": task_id,
                "boundary": "integration",
                "capability_reason": "Verified by pytest.",
                "closure_result": "pending",
                "evidence_ids": ["VAL-001"],
                "freshness": "current-head",
                "invariant": "Status remains accurate.",
                "oracle": "VAL-001",
                "source_ids": ["REQ-001"],
            }],
        },
        "completion_criteria": ["Status assertions pass."],
        "methodology": {"primary": "dev-test-driven-development", "skills": ["dev-test-driven-development"]},
        "executor_profile": {"capability": "judgment", "context_mode": "compiled-task-brief", "review_capability": "judgment"},
        "acceptance_review": {"required": True, "reviewer_role": "Reviewer"},
        "allocated_rules": [{"enforcement": "mandatory", "id": "wb-truth-basis-evidence", "requirement": "Verify evidence."}],
        "allocated_skills": [{"name": "orch-execute-plan", "purpose": "Execute task."}],
        "handoff_contract": "executor-result-v2",
        "source_node_ids": ["action-selected"],
    }


def _write_accepted_task_result(
    ws: Path,
    *,
    accepted_id: str,
    plan_id: str,
    task_id: str,
    authority_identity: dict,
    review_id: str = "review-1",
    result_id: str = "result-1",
    state: str = "active",
) -> str:
    return _write_yaml(
        ws / f".work-bundle/orchestration/result/accepted/{state}/{plan_id}/{task_id}/{accepted_id}.accepted-task-result.yaml",
        {
            "artifact_type": "accepted-task-result",
            "schema_version": 3,
            "id": accepted_id,
            "plan_id": plan_id,
            "task_id": task_id,
            "authority_identity": authority_identity,
            "product_identity": {"kind": "worktree", "sha256": "1" * 64},
            "product_sha256": "1" * 64,
            "executor_result": {"id": result_id, "sha256": "2" * 64},
            "implementation_review": {"id": review_id, "sha256": "3" * 64},
            "validation_outcomes": [{"id": "VAL-001", "result": "passed", "summary": "ok"}],
            "unresolved_material_defects": [],
            "knowledge_disposition": {"action": "none", "reason": "No durable update required."},
            "knowledge_action": "none",
            "date_created": "2026-11-21",
            "last_updated": "2026-11-21",
        },
    )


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
    _write_canonical_plan_tree(
        ws,
        spec_id="spec-demo",
        plan_id="plan-demo",
        phase_id="phase-one",
        tasks=[
            {"id": "task-one"},
            {"id": "task-two"},
            {"id": "task-three"},
        ],
        questions=[
            {
                "id": "OQ-1",
                "uncertainty": "Unresolved blocker",
                "scope": "stage-1",
                "source": "spec",
                "blocking": True,
                "required_resolution": "Resolve blocker before execution",
                "advised_options": ["Confirm choice"],
            },
            {
                "id": "OQ-2",
                "uncertainty": "Non-blocking question",
                "scope": "stage-1",
                "source": "spec",
                "blocking": False,
                "required_resolution": "Optional follow-up",
                "advised_options": ["Proceed"],
            },
        ],
    )

    # Accepted task-one with stale authority hash (triggers amendment_divergence = True)
    _write_accepted_task_result(
        ws,
        accepted_id="accepted-one",
        plan_id="plan-demo",
        task_id="task-one",
        authority_identity={"id": "task-one", "sha256": "0" * 64},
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
    _write_canonical_plan_tree(
        ws,
        spec_id="spec-life",
        plan_id="plan-exec",
        phase_id="phase-1",
        tasks=[
            {"id": "task-a"},
            {"id": "task-b"},
        ],
    )
    # task-a is accepted with matching canonical task authority and had an accepted task review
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
    _write_accepted_task_result(
        ws,
        accepted_id="accepted-a",
        plan_id="plan-exec",
        task_id="task-a",
        authority_identity=review_identity.canonical_task_authority_identity(ws, "plan-exec", "task-a"),
        review_id="review-a",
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
    assert data["diagnostics"] == []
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


def test_plan_execution_status_canonical_authority_divergence_and_unavailable_diagnostics(tmp_path: Path):
    ws, _config = _setup_workspace(tmp_path, "wb-auth", "auth")
    _write_canonical_plan_tree(
        ws,
        spec_id="spec-auth",
        plan_id="plan-auth",
        phase_id="phase-1",
        tasks=[
            {"id": "task-a", "target_files": ["src/shared.py"]},
            {"id": "task-b", "depends_on": ["task-a"], "target_files": ["src/shared.py"]},
        ],
    )
    accepted_rel = ".work-bundle/orchestration/result/accepted/active/plan-auth/task-a/accepted-a.accepted-task-result.yaml"
    current_id, historical_id, *_ = review_identity._task_authority_identities(ws, "plan-auth", "task-a")
    assert current_id != historical_id

    _write_accepted_task_result(
        ws,
        accepted_id="accepted-a",
        plan_id="plan-auth",
        task_id="task-a",
        authority_identity=current_id,
    )
    matched = execution_status.collect_plan_execution_status(ws, plan_id="plan-auth")
    _validate(matched)
    assert matched["diagnostics"] == []
    assert matched["plans"][0]["amendment_divergence"] is False

    # Non-semantic presentation/timestamp edit does not change canonical task authority
    task_a_path = ws / ".work-bundle/orchestration/plan/active/plan-auth/phase-1/task-a.task.yaml"
    _write_yaml(
        task_a_path,
        _task_payload(
            spec_id="spec-auth",
            plan_id="plan-auth",
            phase_id="phase-1",
            task_id="task-a",
            order=1,
            target_files=["src/shared.py"],
            last_updated="2026-11-22",
        ),
    )
    task_a_path.write_text(task_a_path.read_text(encoding="utf-8") + "# presentation comment\n", encoding="utf-8")
    presentation_edited = execution_status.collect_plan_execution_status(ws, plan_id="plan-auth")
    _validate(presentation_edited)
    assert presentation_edited["diagnostics"] == []
    assert presentation_edited["plans"][0]["amendment_divergence"] is False

    # Accepted record using historical canonical-task-authority-v1 projection still validates cleanly
    _write_accepted_task_result(
        ws,
        accepted_id="accepted-a",
        plan_id="plan-auth",
        task_id="task-a",
        authority_identity=historical_id,
    )
    historical_matched = execution_status.collect_plan_execution_status(ws, plan_id="plan-auth")
    _validate(historical_matched)
    assert historical_matched["diagnostics"] == []
    assert historical_matched["plans"][0]["amendment_divergence"] is False

    # Semantic mutation to task authority flips amendment_divergence to True
    _write_yaml(
        task_a_path,
        _task_payload(
            spec_id="spec-auth",
            plan_id="plan-auth",
            phase_id="phase-1",
            task_id="task-a",
            order=1,
            target_files=["src/shared.py"],
            steps=["Implement mutated authority behavior."],
        ),
    )
    semantic_mutated = execution_status.collect_plan_execution_status(ws, plan_id="plan-auth")
    _validate(semantic_mutated)
    assert semantic_mutated["diagnostics"] == []
    assert semantic_mutated["plans"][0]["amendment_divergence"] is True

    # Missing canonical specification degrades cleanly into diagnostics without crashing
    (ws / ".work-bundle/orchestration/spec/active/spec-auth.spec.yaml").unlink()
    missing_spec = execution_status.collect_plan_execution_status(ws, plan_id="plan-auth")
    _validate(missing_spec)
    assert missing_spec["plans"][0]["amendment_divergence"] is None
    assert {"code": "WB_PLAN_STATUS_AUTHORITY_UNAVAILABLE", "plan_id": "plan-auth", "path": accepted_rel} in missing_spec["diagnostics"]

    # Symlinked task artifact is refused by ReadContext and leaves authority unavailable
    ws_link, _cfg_link = _setup_workspace(tmp_path, "wb-link", "link")
    _write_canonical_plan_tree(
        ws_link,
        spec_id="spec-link",
        plan_id="plan-link",
        phase_id="phase-1",
        tasks=[{"id": "task-a"}, {"id": "task-b"}],
    )
    _write_accepted_task_result(
        ws_link,
        accepted_id="accepted-a",
        plan_id="plan-link",
        task_id="task-a",
        authority_identity=review_identity.canonical_task_authority_identity(ws_link, "plan-link", "task-a"),
    )
    task_b_rel = ".work-bundle/orchestration/plan/active/plan-link/phase-1/task-b.task.yaml"
    task_b_path = ws_link / task_b_rel
    external_task = tmp_path / "external-task.yaml"
    external_task.write_text(task_b_path.read_text(encoding="utf-8"), encoding="utf-8")
    task_b_path.unlink()
    task_b_path.symlink_to(external_task)

    symlinked = execution_status.collect_plan_execution_status(ws_link, plan_id="plan-link")
    _validate(symlinked)
    assert symlinked["plans"][0]["amendment_divergence"] is None
    assert {"code": "WB_PLAN_STATUS_ARTIFACT_INVALID", "plan_id": "plan-link", "path": task_b_rel} in symlinked["diagnostics"]
    assert {
        "code": "WB_PLAN_STATUS_AUTHORITY_UNAVAILABLE",
        "plan_id": "plan-link",
        "path": ".work-bundle/orchestration/result/accepted/active/plan-link/task-a/accepted-a.accepted-task-result.yaml",
    } in symlinked["diagnostics"]


def test_plan_execution_status_archived_plan_final_review_and_filtering(tmp_path: Path):
    ws, _config = _setup_workspace(tmp_path, "wb-arch", "arch")
    _write_canonical_plan_tree(
        ws,
        spec_id="spec-arch",
        plan_id="plan-arch",
        phase_id="phase-1",
        tasks=[
            {"id": "task-a"},
            {"id": "task-b", "depends_on": ["task-a"]},
        ],
        state="archived",
    )
    auth_a = review_identity.canonical_task_authority_identity(
        ws, "plan-arch", "task-a", state="archived", finalization=True,
    )
    digest_a = _write_accepted_task_result(
        ws,
        accepted_id="accepted-a",
        plan_id="plan-arch",
        task_id="task-a",
        authority_identity=auth_a,
        state="archived",
    )
    # Retired accepted history with later lexicographical ID and stale hash on same date
    _write_accepted_task_result(
        ws,
        accepted_id="accepted-z-retired",
        plan_id="plan-arch",
        task_id="task-a",
        authority_identity={"id": "task-a", "sha256": "0" * 64},
        state="archived",
    )
    accepted_refs = [{"id": "accepted-a", "task_id": "task-a", "sha256": digest_a}]
    auth_b = review_identity._task_authority_identities(
        ws, "plan-arch", "task-b", state="archived", finalization=True, accepted_results=accepted_refs,
    )[0]
    digest_b = _write_accepted_task_result(
        ws,
        accepted_id="accepted-b",
        plan_id="plan-arch",
        task_id="task-b",
        authority_identity=auth_b,
        state="archived",
    )
    _write_yaml(
        ws / ".work-bundle/orchestration/review/final/archived/plan-arch/final-arch.final-workflow-review.yaml",
        {
            "artifact_type": "final-workflow-review",
            "schema_version": 2,
            "id": "final-arch",
            "plan_id": "plan-arch",
            "specification_id": "spec-arch",
            "accepted_results": [
                {"id": "accepted-a", "task_id": "task-a", "sha256": digest_a},
                {"id": "accepted-b", "task_id": "task-b", "sha256": digest_b},
            ],
            "verdict": "accept",
            "date_created": "2026-11-21",
            "last_updated": "2026-11-21",
        },
    )

    archived_data = execution_status.collect_plan_execution_status(ws, plan_id="plan-arch")
    _validate(archived_data)
    assert archived_data["diagnostics"] == []
    assert archived_data["plans"][0]["state"] == "archived"
    assert archived_data["plans"][0]["lifecycle_stage"] == "archived"
    assert archived_data["plans"][0]["stage_counts"]["accepted"] == 2
    assert archived_data["plans"][0]["amendment_divergence"] is False

    # Symlink placed in active/ under archived plan is caught by ReadContext before finalization load
    external_probe = tmp_path / "external-active-probe.yaml"
    external_probe.write_text("artifact_type: phase\n", encoding="utf-8")
    probe_path = ws / ".work-bundle/orchestration/plan/active/plan-arch/phase-probe.phase.yaml"
    probe_path.parent.mkdir(parents=True, exist_ok=True)
    probe_path.symlink_to(external_probe)
    archived_probe = execution_status.collect_plan_execution_status(ws, plan_id="plan-arch")
    _validate(archived_probe)
    assert archived_probe["plans"][0]["amendment_divergence"] is None
    assert any(
        d["code"] == "WB_PLAN_STATUS_AUTHORITY_UNAVAILABLE" and d.get("plan_id") == "plan-arch"
        for d in archived_probe["diagnostics"]
    )

    # Active plan ignores retired archived history, non-string task_id, orphan records,
    # and corrupt non-authority executor-result YAML
    ws_filt, _cfg_filt = _setup_workspace(tmp_path, "wb-filt", "filt")
    _write_canonical_plan_tree(
        ws_filt,
        spec_id="spec-filt",
        plan_id="plan-filt",
        phase_id="phase-1",
        tasks=[{"id": "task-a"}],
    )
    _write_accepted_task_result(
        ws_filt,
        accepted_id="accepted-z-retired",
        plan_id="plan-filt",
        task_id="task-a",
        authority_identity={"id": "task-a", "sha256": "0" * 64},
        state="archived",
    )
    _write_yaml(
        ws_filt / ".work-bundle/orchestration/result/accepted/active/plan-filt/task-a/accepted-bad-tid.accepted-task-result.yaml",
        {
            "artifact_type": "accepted-task-result",
            "schema_version": 3,
            "id": "accepted-bad-tid",
            "plan_id": "plan-filt",
            "task_id": ["bad"],
            "authority_identity": {"id": "task-a", "sha256": "0" * 64},
            "date_created": "2026-11-21",
            "last_updated": "2026-11-21",
        },
    )
    _write_accepted_task_result(
        ws_filt,
        accepted_id="accepted-orphan",
        plan_id="plan-filt",
        task_id="task-nonexistent",
        authority_identity={"id": "task-nonexistent", "sha256": "0" * 64},
    )
    corrupt_rel = ".work-bundle/orchestration/result/executor/active/plan-filt/task-a/result-corrupt.executor-result.yaml"
    corrupt_path = ws_filt / corrupt_rel
    corrupt_path.parent.mkdir(parents=True, exist_ok=True)
    corrupt_path.write_text(": [unclosed\n", encoding="utf-8")

    before_filt = execution_status.collect_plan_execution_status(ws_filt, plan_id="plan-filt")
    _validate(before_filt)
    assert before_filt["plans"][0]["stage_counts"]["accepted"] == 0
    assert before_filt["plans"][0]["amendment_divergence"] is None

    _write_accepted_task_result(
        ws_filt,
        accepted_id="accepted-a",
        plan_id="plan-filt",
        task_id="task-a",
        authority_identity=review_identity.canonical_task_authority_identity(ws_filt, "plan-filt", "task-a"),
    )
    after_filt = execution_status.collect_plan_execution_status(ws_filt, plan_id="plan-filt")
    _validate(after_filt)
    assert after_filt["plans"][0]["stage_counts"]["accepted"] == 1
    assert after_filt["plans"][0]["amendment_divergence"] is False
    assert after_filt["diagnostics"] == [{"code": "WB_PLAN_STATUS_ARTIFACT_INVALID", "plan_id": "plan-filt", "path": corrupt_rel}]


def test_review_identity_cached_tree_and_spec_match_uncached(tmp_path: Path, monkeypatch):
    ws, _config = _setup_workspace(tmp_path, "wb-ri-cache", "ri-cache")
    _write_canonical_plan_tree(
        ws,
        spec_id="spec-cache",
        plan_id="plan-cache",
        phase_id="phase-1",
        tasks=[
            {"id": "task-a", "target_files": ["src/shared.py"]},
            {"id": "task-b", "depends_on": ["task-a"], "target_files": ["src/shared.py"]},
            {"id": "task-c", "target_files": ["src/shared.py"]},
        ],
    )
    _write_accepted_task_result(
        ws,
        accepted_id="accepted-a",
        plan_id="plan-cache",
        task_id="task-a",
        authority_identity=review_identity.canonical_task_authority_identity(ws, "plan-cache", "task-a"),
    )
    uncached_identities = {
        tid: review_identity._task_authority_identities(ws, "plan-cache", tid)
        for tid in ("task-a", "task-b", "task-c")
    }
    tree = review_identity.load_canonical_plan_tree(ws, "plan-cache", state="active")
    spec_record = review_identity._canonical_specification_record(ws, "spec-cache")

    _write_canonical_plan_tree(
        ws,
        spec_id="spec-cache-arch",
        plan_id="plan-cache-arch",
        phase_id="phase-1",
        tasks=[
            {"id": "task-a"},
            {"id": "task-b", "depends_on": ["task-a"]},
        ],
        state="archived",
    )
    digest_arch_a = _write_accepted_task_result(
        ws,
        accepted_id="accepted-arch-a",
        plan_id="plan-cache-arch",
        task_id="task-a",
        authority_identity=review_identity.canonical_task_authority_identity(
            ws, "plan-cache-arch", "task-a", state="archived", finalization=True,
        ),
        state="archived",
    )
    arch_refs = [{"id": "accepted-arch-a", "task_id": "task-a", "sha256": digest_arch_a}]
    uncached_arch_b = review_identity._task_authority_identities(
        ws, "plan-cache-arch", "task-b", state="archived", finalization=True, accepted_results=arch_refs,
    )
    arch_tree = review_identity.load_canonical_plan_tree(ws, "plan-cache-arch", state="archived", finalization=True)
    arch_spec = review_identity._canonical_specification_record(ws, "spec-cache-arch")

    def _forbid(*_args, **_kwargs):
        raise AssertionError("cached caller must not reload plan tree or specification")

    monkeypatch.setattr(review_identity, "load_canonical_plan_tree", _forbid)
    monkeypatch.setattr(review_identity, "_canonical_specification_record", _forbid)

    for tid in ("task-a", "task-b", "task-c"):
        current_id, historical_id, *_ = uncached_identities[tid]
        assert review_identity._task_authority_identities(
            ws, "plan-cache", tid, plan_tree=tree, specification_record=spec_record,
        ) == uncached_identities[tid]
        assert review_identity.task_authority_identity_is_current(
            ws, "plan-cache", tid, current_id, plan_tree=tree, specification_record=spec_record,
        ) is True
        assert review_identity.task_authority_identity_is_current(
            ws, "plan-cache", tid, historical_id, plan_tree=tree, specification_record=spec_record,
        ) is True
        assert review_identity.task_authority_identity_is_current(
            ws, "plan-cache", tid, {"id": tid, "sha256": "0" * 64},
            plan_tree=tree, specification_record=spec_record,
        ) is False

    assert review_identity._task_authority_identities(
        ws, "plan-cache-arch", "task-b", state="archived", finalization=True,
        accepted_results=arch_refs, plan_tree=arch_tree, specification_record=arch_spec,
    ) == uncached_arch_b
    assert review_identity.task_authority_identity_is_current(
        ws, "plan-cache-arch", "task-b", uncached_arch_b[0], state="archived", finalization=True,
        accepted_results=arch_refs, plan_tree=arch_tree, specification_record=arch_spec,
    ) is True


def test_plan_execution_status_per_plan_authority_caching_clear_diverged_unavailable(tmp_path: Path, monkeypatch):
    ws, _config = _setup_workspace(tmp_path, "wb-status-cache", "status-cache")
    _write_canonical_plan_tree(
        ws,
        spec_id="spec-multi",
        plan_id="plan-multi",
        phase_id="phase-1",
        tasks=[
            {"id": "task-a", "target_files": ["src/shared.py"]},
            {"id": "task-b", "depends_on": ["task-a"], "target_files": ["src/shared.py"]},
            {"id": "task-c", "target_files": ["src/other.py"]},
        ],
    )
    for tid in ("task-a", "task-b", "task-c"):
        _write_accepted_task_result(
            ws,
            accepted_id=f"accepted-{tid}",
            plan_id="plan-multi",
            task_id=tid,
            authority_identity=review_identity.canonical_task_authority_identity(ws, "plan-multi", tid),
        )

    _write_canonical_plan_tree(
        ws,
        spec_id="spec-idle",
        plan_id="plan-no-acc",
        phase_id="phase-1",
        tasks=[{"id": "task-x"}],
    )

    _write_canonical_plan_tree(
        ws,
        spec_id="spec-arch-multi",
        plan_id="plan-arch-multi",
        phase_id="phase-1",
        tasks=[
            {"id": "task-a"},
            {"id": "task-b", "depends_on": ["task-a"]},
        ],
        state="archived",
    )
    auth_arch_a = review_identity.canonical_task_authority_identity(
        ws, "plan-arch-multi", "task-a", state="archived", finalization=True,
    )
    dig_arch_a = _write_accepted_task_result(
        ws,
        accepted_id="accepted-arch-a",
        plan_id="plan-arch-multi",
        task_id="task-a",
        authority_identity=auth_arch_a,
        state="archived",
    )
    refs_arch = [{"id": "accepted-arch-a", "task_id": "task-a", "sha256": dig_arch_a}]
    auth_arch_b = review_identity._task_authority_identities(
        ws, "plan-arch-multi", "task-b", state="archived", finalization=True, accepted_results=refs_arch,
    )[0]
    dig_arch_b = _write_accepted_task_result(
        ws,
        accepted_id="accepted-arch-b",
        plan_id="plan-arch-multi",
        task_id="task-b",
        authority_identity=auth_arch_b,
        state="archived",
    )
    _write_yaml(
        ws / ".work-bundle/orchestration/review/final/archived/plan-arch-multi/final-arch.final-workflow-review.yaml",
        {
            "artifact_type": "final-workflow-review",
            "schema_version": 2,
            "id": "final-arch",
            "plan_id": "plan-arch-multi",
            "specification_id": "spec-arch-multi",
            "accepted_results": [
                {"id": "accepted-arch-a", "task_id": "task-a", "sha256": dig_arch_a},
                {"id": "accepted-arch-b", "task_id": "task-b", "sha256": dig_arch_b},
            ],
            "verdict": "accept",
            "date_created": "2026-11-21",
            "last_updated": "2026-11-21",
        },
    )

    orig_load_tree = execution_status.load_canonical_plan_tree
    orig_load_spec = execution_status._canonical_specification_record
    orig_is_current = execution_status.task_authority_identity_is_current

    def _run_uncached(**kwargs):
        with monkeypatch.context() as mp:
            def _uncached_check(root, pid, tid, recorded, *, state=None, finalization=False,
                                accepted_results=None, plan_tree=None, specification_record=None):
                return orig_is_current(
                    root, pid, tid, recorded, state=state, finalization=finalization,
                    accepted_results=accepted_results, plan_tree=None, specification_record=None,
                )
            mp.setattr(execution_status, "task_authority_identity_is_current", _uncached_check)
            return execution_status.collect_plan_execution_status(ws, **kwargs)

    def _run_spied(**kwargs):
        tree_calls: list[str] = []
        spec_calls: list[str] = []
        check_calls: list[tuple[str, str, bool, bool]] = []

        def _spy_tree(root, pid, *, state=None, finalization=False):
            tree_calls.append(pid)
            return orig_load_tree(root, pid, state=state, finalization=finalization)

        def _spy_spec(root, sid):
            spec_calls.append(sid)
            return orig_load_spec(root, sid)

        def _spy_check(root, pid, tid, recorded, *, state=None, finalization=False,
                       accepted_results=None, plan_tree=None, specification_record=None):
            check_calls.append((pid, tid, plan_tree is not None, specification_record is not None))
            return orig_is_current(
                root, pid, tid, recorded, state=state, finalization=finalization,
                accepted_results=accepted_results, plan_tree=plan_tree, specification_record=specification_record,
            )

        with monkeypatch.context() as mp:
            mp.setattr(execution_status, "load_canonical_plan_tree", _spy_tree)
            mp.setattr(execution_status, "_canonical_specification_record", _spy_spec)
            mp.setattr(execution_status, "task_authority_identity_is_current", _spy_check)
            payload = execution_status.collect_plan_execution_status(ws, **kwargs)
        _validate(payload)
        return payload, tree_calls, spec_calls, check_calls

    # 1. Clear across active multi-task, idle plan, and archived multi-task
    clear_cached, tree_calls, spec_calls, check_calls = _run_spied()
    clear_uncached = _run_uncached()
    assert clear_cached["plans"] == clear_uncached["plans"]
    assert clear_cached["diagnostics"] == clear_uncached["diagnostics"] == []
    assert [p["amendment_divergence"] for p in clear_cached["plans"]] == [False, None, False]
    assert tree_calls == ["plan-multi"]
    assert spec_calls == ["spec-multi"]
    assert len(check_calls) == 3
    assert all(has_tree and has_spec for _, _, has_tree, has_spec in check_calls)

    # 2. Diverged when one accepted task is semantically mutated
    _write_yaml(
        ws / ".work-bundle/orchestration/plan/active/plan-multi/phase-1/task-b.task.yaml",
        _task_payload(
            spec_id="spec-multi",
            plan_id="plan-multi",
            phase_id="phase-1",
            task_id="task-b",
            order=2,
            depends_on=["task-a"],
            target_files=["src/shared.py"],
            steps=["Mutated step to trigger divergence."],
        ),
    )
    div_cached, tree_calls, spec_calls, check_calls = _run_spied(plan_id="plan-multi")
    div_uncached = _run_uncached(plan_id="plan-multi")
    assert div_cached["plans"] == div_uncached["plans"]
    assert div_cached["diagnostics"] == div_uncached["diagnostics"] == []
    assert div_cached["plans"][0]["amendment_divergence"] is True
    assert tree_calls == ["plan-multi"]
    assert spec_calls == ["spec-multi"]
    assert len(check_calls) == 3

    # 3. Unavailable when specification fails semantic validation during authority load
    spec_multi_path = ws / ".work-bundle/orchestration/spec/active/spec-multi.spec.yaml"
    spec_multi_orig = yaml.safe_load(spec_multi_path.read_text(encoding="utf-8"))
    spec_multi_bad = dict(spec_multi_orig)
    spec_multi_bad["implementation_flow"] = {
        "nodes": [{
            "id": "action-selected",
            "title": "Broken solution",
            "summary": "References unknown business node.",
            "repository_ids": [],
            "business_target_ids": ["behavior-missing"],
        }],
    }
    _write_yaml(spec_multi_path, spec_multi_bad)
    unavail_cached, tree_calls, spec_calls, check_calls = _run_spied(plan_id="plan-multi")
    unavail_uncached = _run_uncached(plan_id="plan-multi")
    assert unavail_cached["plans"] == unavail_uncached["plans"]
    assert unavail_cached["diagnostics"] == unavail_uncached["diagnostics"]
    assert unavail_cached["plans"][0]["amendment_divergence"] is None
    assert len(unavail_cached["diagnostics"]) == 3
    assert all(d["code"] == "WB_PLAN_STATUS_AUTHORITY_UNAVAILABLE" for d in unavail_cached["diagnostics"])
    assert tree_calls == ["plan-multi"]
    assert spec_calls == ["spec-multi"]
    assert check_calls == []

    # 4. Task-level failure on task-a/task-b leaves cached tree/spec usable for task-c (both None and diverged)
    _write_yaml(spec_multi_path, spec_multi_orig)
    _write_yaml(
        ws / ".work-bundle/orchestration/plan/active/plan-multi/phase-1/task-a.task.yaml",
        _task_payload(
            spec_id="spec-multi",
            plan_id="plan-multi",
            phase_id="phase-1",
            task_id="task-a",
            order=1,
            depends_on=["task-missing"],
            target_files=["src/shared.py"],
        ),
    )
    partial_cached, tree_calls, spec_calls, check_calls = _run_spied(plan_id="plan-multi")
    partial_uncached = _run_uncached(plan_id="plan-multi")
    assert partial_cached["plans"] == partial_uncached["plans"]
    assert partial_cached["diagnostics"] == partial_uncached["diagnostics"]
    assert partial_cached["plans"][0]["amendment_divergence"] is None
    assert len(partial_cached["diagnostics"]) == 2
    assert tree_calls == ["plan-multi"]
    assert spec_calls == ["spec-multi"]
    assert len(check_calls) == 3

    _write_yaml(
        ws / ".work-bundle/orchestration/plan/active/plan-multi/phase-1/task-c.task.yaml",
        _task_payload(
            spec_id="spec-multi",
            plan_id="plan-multi",
            phase_id="phase-1",
            task_id="task-c",
            order=3,
            target_files=["src/other.py"],
            steps=["Mutated independent task-c."],
        ),
    )
    partial_div_cached, tree_calls, spec_calls, check_calls = _run_spied(plan_id="plan-multi")
    partial_div_uncached = _run_uncached(plan_id="plan-multi")
    assert partial_div_cached["plans"] == partial_div_uncached["plans"]
    assert partial_div_cached["diagnostics"] == partial_div_uncached["diagnostics"]
    assert partial_div_cached["plans"][0]["amendment_divergence"] is True
    assert len(partial_div_cached["diagnostics"]) == 2
    assert tree_calls == ["plan-multi"]
    assert spec_calls == ["spec-multi"]
    assert len(check_calls) == 3


def test_blocking_open_questions_treats_all_resolved_markers_as_non_blocking():
    base = {
        "uncertainty": "Confirm behavior",
        "scope": "stage-1",
        "source": "spec",
        "blocking": True,
        "required_resolution": "Confirm choice",
        "advised_options": ["Option A"],
    }
    assert execution_status._blocking_open_questions({
        "context": {
            "questions": [
                {"id": "OQ-1", **base, "status": "resolved"},
                {"id": "OQ-2", **base, "status": "answered"},
                {"id": "OQ-3", **base, "status": "closed"},
                {"id": "OQ-4", **base, "resolved": True},
                {"id": "OQ-5", **base, "resolution": "Settled in DEC-1"},
                {"id": "OQ-6", **base, "blocking": False, "status": "open"},
            ],
        },
    }) == 0
    assert execution_status._blocking_open_questions({
        "context": {
            "questions": [
                {"id": "OQ-7", **base, "status": "open"},
                {"id": "OQ-8", **base, "status": "resolved", "resolved": True},
            ],
        },
    }) == 1
    assert execution_status._blocking_open_questions({
        "context": {"questions": [{"id": "OQ-9", **base}]},
    }) == 1


def test_set_task_progress_updates_projection_without_mutating_canonical_task(tmp_path: Path):
    ws, config = _setup_workspace(tmp_path, "wb-prog", "prog")
    _write_canonical_plan_tree(
        ws,
        spec_id="spec-prog",
        plan_id="plan-prog",
        phase_id="phase-1",
        tasks=[{"id": "task-1"}, {"id": "task-2"}],
    )
    task1_path = ws / ".work-bundle/orchestration/plan/active/plan-prog/phase-1/task-1.task.yaml"
    original_task1_bytes = task1_path.read_bytes()

    # Unknown task fails cleanly without writing runtime files
    bad = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/orch.py"),
            "set-task-progress",
            "--workspace-root",
            str(ws),
            "--config-root",
            str(config),
            "--plan-id",
            "plan-prog",
            "--task-id",
            "task-missing",
            "--state",
            "in-progress",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad.returncode != 0
    assert "WB_TASK_PROGRESS_TASK_NOT_FOUND" in bad.stderr
    assert not (ws / ".work-bundle/runtime/execution/plan-prog/task-missing/task-progress.json").exists()

    # Mark task-1 in-progress with owner + note
    proc = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/orch.py"),
            "set-task-progress",
            "--workspace-root",
            str(ws),
            "--config-root",
            str(config),
            "--plan-id",
            "plan-prog",
            "--task-id",
            "task-1",
            "--state",
            "in-progress",
            "--owner",
            "worker-a",
            "--note",
            "Implementing transport",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert out["state"] == "in_progress"
    assert out["source"] == "set-task-progress"
    assert out["owner"] == "worker-a"
    assert out["note"] == "Implementing transport"
    assert task1_path.read_bytes() == original_task1_bytes

    status1 = execution_status.collect_plan_execution_status(ws, plan_id="plan-prog")
    _validate(status1)
    assert status1["diagnostics"] == []
    p1 = status1["plans"][0]
    assert p1["lifecycle_stage"] == "executing"
    assert p1["stage_counts"] == {"total": 2, "planned": 1, "in_progress": 1, "completed": 0, "blocked": 0, "accepted": 0}
    assert p1["active_task_id"] == "task-1"
    assert p1["task_states"]["task-1"]["state"] == "in_progress"
    assert p1["task_states"]["task-1"]["basis"] == "runtime-progress"
    assert p1["task_states"]["task-1"]["owner"] == "worker-a"
    assert p1["task_states"]["task-1"]["note"] == "Implementing transport"
    assert p1["task_states"]["task-2"] == {"state": "planned", "basis": "declared"}

    # Repeated read yields deterministic task_states (no observed_at churn)
    status1_repeat = execution_status.collect_plan_execution_status(ws, plan_id="plan-prog")
    assert status1_repeat["plans"] == status1["plans"]

    # Transition task-1 to completed without re-passing --owner preserves owner
    proc2 = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/orch.py"),
            "set-task-progress",
            "--workspace-root",
            str(ws),
            "--config-root",
            str(config),
            "--plan-id",
            "plan-prog",
            "--task-id",
            "task-1",
            "--state",
            "completed",
            "--note",
            "Ready for review",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc2.returncode == 0, proc2.stderr
    out2 = json.loads(proc2.stdout)
    assert out2["state"] == "completed"
    assert out2["owner"] == "worker-a"

    # Mark task-2 blocked -> plan enters blocked stage and active_task_id points to task-2
    proc3 = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/orch.py"),
            "set-task-progress",
            "--workspace-root",
            str(ws),
            "--config-root",
            str(config),
            "--plan-id",
            "plan-prog",
            "--task-id",
            "task-2",
            "--state",
            "blocked",
            "--owner",
            "worker-b",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc3.returncode == 0, proc3.stderr
    status2 = execution_status.collect_plan_execution_status(ws, plan_id="plan-prog")
    _validate(status2)
    p2 = status2["plans"][0]
    assert p2["lifecycle_stage"] == "blocked"
    assert p2["active_task_id"] == "task-2"
    assert p2["stage_counts"] == {"total": 2, "planned": 0, "in_progress": 0, "completed": 1, "blocked": 1, "accepted": 0}

    # Reset task-2 back to planned with explicit empty --owner clears owner
    proc4 = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/orch.py"),
            "set-task-progress",
            "--workspace-root",
            str(ws),
            "--config-root",
            str(config),
            "--plan-id",
            "plan-prog",
            "--task-id",
            "task-2",
            "--state",
            "planned",
            "--owner",
            "",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc4.returncode == 0, proc4.stderr
    status3 = execution_status.collect_plan_execution_status(ws, plan_id="plan-prog")
    _validate(status3)
    p3 = status3["plans"][0]
    assert p3["lifecycle_stage"] == "executing"
    assert p3["stage_counts"] == {"total": 2, "planned": 1, "in_progress": 0, "completed": 1, "blocked": 0, "accepted": 0}
    assert p3["task_states"]["task-2"]["state"] == "planned"
    assert p3["task_states"]["task-2"]["basis"] == "declared"
    assert "owner" not in p3["task_states"]["task-2"]


def test_task_progress_precedence_and_corrupt_or_archived_handling(tmp_path: Path):
    ws, _config = _setup_workspace(tmp_path, "wb-prec", "prec")
    _write_canonical_plan_tree(
        ws,
        spec_id="spec-prec",
        plan_id="plan-prec",
        phase_id="phase-1",
        tasks=[{"id": "task-a"}, {"id": "task-b"}, {"id": "task-c"}, {"id": "task-d"}],
    )

    # task-a: accepted canonical artifact beats runtime progress
    execution_status.record_task_progress(ws, plan_id="plan-prec", task_id="task-a", state="blocked", owner="stale")
    _write_accepted_task_result(
        ws,
        accepted_id="accepted-a",
        plan_id="plan-prec",
        task_id="task-a",
        authority_identity=review_identity.canonical_task_authority_identity(ws, "plan-prec", "task-a"),
    )

    # task-b: canonical implementation-review repair beats runtime completed
    execution_status.record_task_progress(ws, plan_id="plan-prec", task_id="task-b", state="completed", owner="dev-b")
    _write_yaml(
        ws / ".work-bundle/orchestration/review/implementation/active/plan-prec/review-b.implementation-review.yaml",
        {
            "artifact_type": "implementation-review",
            "schema_version": 3,
            "id": "review-b",
            "plan_id": "plan-prec",
            "task_id": "task-b",
            "scope": "task",
            "verdict": "repair",
            "date_created": "2026-11-21",
            "last_updated": "2026-11-21",
        },
    )

    # task-c: runtime completed beats generic active execution-binding
    binding_c = ws / ".work-bundle/runtime/execution/plan-prec/task-c/execution-binding.json"
    binding_c.parent.mkdir(parents=True, exist_ok=True)
    binding_c.write_text(json.dumps({
        "workspace_id": "wb-prec",
        "plan_id": "plan-prec",
        "task_id": "task-c",
        "execution_id": "exec-c",
        "repository_id": "repo-a",
        "execution_path": str(tmp_path / "wt-c"),
        "ownership": _ownership("plan-prec", "task-c"),
    }), encoding="utf-8")
    execution_status.record_task_progress(ws, plan_id="plan-prec", task_id="task-c", state="completed", owner="dev-c")

    # task-d: corrupt task-progress.json emits diagnostic and falls back cleanly to planned
    corrupt = ws / ".work-bundle/runtime/execution/plan-prec/task-d/task-progress.json"
    corrupt.parent.mkdir(parents=True, exist_ok=True)
    corrupt.write_text("{broken json", encoding="utf-8")

    # Archived plan ignores runtime task-progress.json
    _write_yaml(ws / ".work-bundle/orchestration/plan/archived/plan-old.plan.yaml", {
        "artifact_type": "root-plan",
        "schema_version": 1,
        "id": "plan-old",
        "source_spec_id": "spec-prec",
        "status": "verified",
        "phase_index": [{"id": "phase-old", "order": 1}],
    })
    _write_yaml(ws / ".work-bundle/orchestration/plan/archived/plan-old/phase-old.phase.yaml", {
        "artifact_type": "phase",
        "schema_version": 1,
        "id": "phase-old",
        "plan_id": "plan-old",
        "order": 1,
        "task_index": [{"id": "task-old", "order": 1}],
    })
    _write_yaml(ws / ".work-bundle/orchestration/plan/archived/plan-old/phase-old/task-old.task.yaml", {
        "artifact_type": "task",
        "schema_version": 5,
        "id": "task-old",
        "plan_id": "plan-old",
        "phase_id": "phase-old",
        "order": 1,
        "status": "planned",
    })
    execution_status.record_task_progress(ws, plan_id="plan-old", task_id="task-old", state="in_progress")

    data = execution_status.collect_plan_execution_status(ws)
    _validate(data)
    active = next(p for p in data["plans"] if p["plan_id"] == "plan-prec")
    archived = next(p for p in data["plans"] if p["plan_id"] == "plan-old")

    assert active["task_states"]["task-a"] == {"state": "accepted", "basis": "accepted-result"}
    assert active["task_states"]["task-b"]["state"] == "blocked"
    assert active["task_states"]["task-b"]["basis"] == "implementation-review"
    assert active["task_states"]["task-c"]["state"] == "completed"
    assert active["task_states"]["task-c"]["basis"] == "runtime-progress"
    assert active["task_states"]["task-c"]["owner"] == "dev-c"
    assert active["task_states"]["task-d"] == {"state": "planned", "basis": "declared"}
    assert active["stage_counts"] == {"total": 4, "planned": 1, "in_progress": 0, "completed": 1, "blocked": 1, "accepted": 1}
    assert any(d["code"] == "WB_PLAN_STATUS_PROGRESS_INVALID" for d in data["diagnostics"])

    assert archived["lifecycle_stage"] == "archived"
    assert archived["task_states"]["task-old"] == {"state": "planned", "basis": "declared"}


def test_build_task_brief_and_result_writers_sync_runtime_progress(tmp_path: Path):
    import argparse
    import execution_context
    import handoffs
    import review_runtime

    ws, config = _setup_workspace(tmp_path, "wb-hooks", "hooks")
    (ws / "repo-a").mkdir(parents=True, exist_ok=True)
    (ws / "repo-a/README.md").write_text("# Demo\n", encoding="utf-8")

    # Canonical spec-v3, plan-v1, phase-v1, task-v4 fixture for real writer hooks
    _write_yaml(
        ws / ".work-bundle/orchestration/spec/active/spec-hooks.spec.yaml",
        {
            "artifact_type": "specification",
            "schema_version": 2,
            "id": "spec-hooks",
            "title": "Hooks Spec",
            "project": "hooks",
            "initial_user_purpose": "Verify runtime progress hooks",
            "purpose": "Verify runtime progress hooks",
            "component": "repo-a",
            "repository_ids": ["repo-a"],
            "version": "1",
            "status": "verified",
            "date_created": "2026-12-02",
            "last_updated": "2026-12-02",
            "truth_basis": {
                "purpose": "Verify runtime progress sync hooks.",
                "as_is_evidence": ["Direct fixture evidence."],
                "decision_authority": ["none-relevant"],
                "expected_delta": ["Track runtime task progress."],
                "conflict_status": "clear",
            },
            "obligations": [
                {"id": "REQ-1", "kind": "requirement", "text": "Track runtime task progress."}
            ],
            "requirement_breakdown": ["Track runtime task progress."],
            "business_flow": {
                "source_basis": {
                    "kind": "authored",
                    "availability": "available",
                    "repository_ids": ["repo-a"],
                    "summary": "Fixture",
                },
                "nodes": [
                    {
                        "id": "bf-1",
                        "kind": "behavior",
                        "title": "Runtime progress",
                        "summary": "Track runtime task progress.",
                        "repository_ids": ["repo-a"],
                        "obligation_ids": ["REQ-1"],
                    }
                ],
                "relations": [],
                "observations": [],
                "gaps": [],
            },
            "implementation_flow": {
                "nodes": [
                    {
                        "id": "if-1",
                        "kind": "component",
                        "title": "Hooks impl",
                        "summary": "Hooks impl",
                        "repository_ids": ["repo-a"],
                        "business_target_ids": ["bf-1"],
                        "obligation_ids": ["REQ-1"],
                    }
                ],
                "relations": [],
            },
            "scope": {"read": ["repo-a/"], "write": ["repo-a/"], "forbidden": [], "non_goals": [], "effects": []},
            "context": {"decisions": [], "questions": [], "knowledge": []},
            "knowledge_disposition": {"disposition": "not-needed", "rationale": "Test fixture"},
            "semantic_model_disposition": {"disposition": "not-needed", "rationale": "Test fixture"},
            "execution_workspace": {"isolation": "required", "profile": "default", "cleanup": "after_integration"},
            "source_knowledge": [],
            "related_handoffs": [],
            "tags": ["hooks"],
        },
    )
    _write_yaml(
        ws / ".work-bundle/orchestration/plan/active/plan-hooks.plan.yaml",
        {
            "artifact_type": "root-plan",
            "schema_version": 1,
            "id": "plan-hooks",
            "goal": "Hooks fixture plan",
            "purpose": "Verify runtime progress sync hooks.",
            "component": "repo-a",
            "version": "1.0",
            "source_spec_id": "spec-hooks",
            "status": "verified",
            "date_created": "2026-12-02",
            "last_updated": "2026-12-02",
            "authority": {"decision_authority": ["none-relevant"]},
            "strategy": {"summary": "Single-task hook fixture"},
            "dependency_graph": {"edges": []},
            "risks": [],
            "source_coverage": [
                {
                    "source_id": "REQ-1",
                    "obligation_kind": "requirement",
                    "phase_ids": ["phase-1"],
                    "task_ids": ["task-1"],
                    "validation_ids": ["VAL-1"],
                }
            ],
            "validation_strategy": [{"id": "VAL-1", "kind": "inspection"}],
            "phase_index": [{"id": "phase-1", "order": 1}],
            "completion_criteria": ["Hooks verified."],
            "knowledge_base_update": {"action": "none"},
            "semantic_loop": {"result": "converged"},
            "execution_workspace": {"isolation": "required", "profile": "default", "cleanup": "after_integration"},
        },
    )
    _write_yaml(
        ws / ".work-bundle/orchestration/plan/active/plan-hooks/phase-1.phase.yaml",
        {
            "artifact_type": "phase",
            "schema_version": 1,
            "id": "phase-1",
            "plan_id": "plan-hooks",
            "name": "Phase 1",
            "status": "planned",
            "order": 1,
            "date_created": "2026-12-02",
            "last_updated": "2026-12-02",
            "depends_on": [],
            "source_ids": ["REQ-1"],
            "barriers": [],
            "task_index": [{"id": "task-1", "order": 1}],
            "validation": [{"id": "VAL-1", "kind": "inspection"}],
            "completion_criteria": ["Task done."],
            "allocated_rules": [],
            "allocated_skills": [],
        },
    )
    task_path = ws / ".work-bundle/orchestration/plan/active/plan-hooks/phase-1/task-1.task.yaml"
    _write_yaml(
        task_path,
        {
            "artifact_type": "task",
            "schema_version": 4,
            "id": "task-1",
            "plan_id": "plan-hooks",
            "phase_id": "phase-1",
            "name": "Hooks fixture task",
            "status": "planned",
            "order": 1,
            "task_type": "implementation",
            "date_created": "2026-12-02",
            "last_updated": "2026-12-02",
            "repository_ids": ["repo-a"],
            "depends_on": [],
            "source_ids": ["REQ-1"],
            "source_node_ids": ["bf-1", "if-1"],
            "source_obligations": [{"source_id": "REQ-1", "semantic": "Track runtime task progress."}],
            "truth_basis": {
                "purpose": "Track runtime task progress.",
                "as_is_evidence": ["Fixture"],
                "decision_authority": ["none-relevant"],
                "expected_delta": ["Runtime progress synced"],
                "conflict_status": "clear",
            },
            "source_files": ["repo-a/README.md"],
            "target_files": ["repo-a/README.md"],
            "target_symbols": ["README"],
            "interfaces": {"consumes": [], "produces": ["REQ-1"], "external_targets": []},
            "steps": ["Execute check."],
            "validation": [
                {
                    "id": "VAL-1",
                    "kind": "inspection",
                    "mechanism": "Inspect README.md",
                    "capability_reason": "Prose inspection",
                    "expected": "matches",
                    "invariant_ids": ["INV-1"],
                    "proves": ["REQ-1"],
                }
            ],
            "evidence_capability": {
                "result": "mapped",
                "reason": "Direct oracle",
                "invariants": [
                    {
                        "id": "INV-1",
                        "invariant": "Progress sync invariant",
                        "boundary": "integration",
                        "oracle": "VAL-1",
                        "evidence_ids": ["VAL-1"],
                        "source_ids": ["REQ-1"],
                        "task_id": "task-1",
                        "capability_reason": "Direct oracle",
                        "freshness": "current_task_batch",
                        "closure_result": "pending",
                    }
                ],
            },
            "completion_criteria": ["Check passes."],
            "methodology": {"primary": "direct", "required_skills": []},
            "executor_profile": {"capability": "judgment", "context_mode": "compiled-brief", "review_capability": "judgment"},
            "acceptance_review": {"required": False},
            "allocated_rules": [],
            "allocated_skills": [],
            "handoff_contract": "executor-result-v2",
        },
    )

    # 1. build_task_brief automatically records in_progress without worktree binding flags
    brief_path = execution_context.build_task_brief(
        argparse.Namespace(
            workspace_root=str(ws),
            config_root=str(config),
            task=str(task_path),
            _resolved_root=str(ws),
        )
    )
    assert brief_path.is_file()
    progress_file = ws / ".work-bundle/runtime/execution/plan-hooks/task-1/task-progress.json"
    assert progress_file.is_file()
    prog_doc = json.loads(progress_file.read_text(encoding="utf-8"))
    assert prog_doc["state"] == "in_progress"
    assert prog_doc["source"] == "build-task-brief"

    st_running = execution_status.collect_plan_execution_status(ws, plan_id="plan-hooks")
    _validate(st_running)
    assert st_running["plans"][0]["lifecycle_stage"] == "executing"
    assert st_running["plans"][0]["stage_counts"]["in_progress"] == 1
    assert st_running["plans"][0]["task_states"]["task-1"]["state"] == "in_progress"

    # 2. write_executor_result automatically syncs task-progress.json -> completed
    result_input = tmp_path / "result-1.yaml"
    _write_yaml(
        result_input,
        {
            "result_state": "implemented",
            "summary": "Implemented hooks",
            "changes": [{"path": "repo-a/README.md", "summary": "Updated demo"}],
            "validation_observations": [
                {"id": "VAL-1", "result": "passed", "summary": "Passed"},
            ],
            "unresolved_product_blockers": [],
            "task_fit": {"status": "complete", "summary": "Matches task scope"},
            "repository_observations": {},
            "codegraph_observations": {},
            "delegation": {},
            "knowledge_disposition": {"action": "none", "reason": "No durable note change"},
        },
    )
    written_res = handoffs.write_executor_result(
        argparse.Namespace(
            workspace_root=str(ws),
            config_root=str(config),
            id="result-1",
            plan_id="plan-hooks",
            task_id="task-1",
            phase_id="phase-1",
            content_file=str(result_input),
            _resolved_root=str(ws),
        )
    )
    prog_done = json.loads(progress_file.read_text(encoding="utf-8"))
    assert prog_done["state"] == "completed"
    assert prog_done["source"] == "write-executor-result"

    # 3. write_accepted_task_result automatically clears advisory task-progress.json
    accepted_input = tmp_path / "accepted-1.yaml"
    _write_yaml(
        accepted_input,
        {
            "product_identity": {"kind": "worktree", "sha256": "a" * 64},
            "executor_result": {"id": "result-1", "sha256": written_res["digest"]},
            "implementation_review": None,
            "validation_outcomes": [{"id": "VAL-1", "result": "passed", "summary": "Passed"}],
            "unresolved_material_defects": [],
            "knowledge_disposition": {"action": "none", "reason": "Test fixture"},
        },
    )
    review_runtime.write_accepted_task_result(
        argparse.Namespace(
            workspace_root=str(ws),
            config_root=str(config),
            id="accepted-1",
            plan_id="plan-hooks",
            task_id="task-1",
            content_file=str(accepted_input),
            _resolved_root=str(ws),
        )
    )
    assert not progress_file.exists()
    st_acc = execution_status.collect_plan_execution_status(ws, plan_id="plan-hooks")
    _validate(st_acc)
    assert st_acc["plans"][0]["lifecycle_stage"] == "accepted"
    assert st_acc["plans"][0]["task_states"]["task-1"] == {"state": "accepted", "basis": "accepted-result"}


def test_blocking_open_questions_scans_root_and_flowchart_nodes_deduplicated_by_id(tmp_path: Path):
    base = {
        "uncertainty": "Confirm contract detail",
        "scope": "stage-1",
        "source": "spec",
        "blocking": True,
        "required_resolution": "Confirm choice",
        "advised_options": ["Option A"],
    }
    spec_doc = {
        "context": {
            "questions": [
                {"id": "OQ-ROOT", **base, "status": "open"},
                {"id": "OQ-RESOLVED-ROOT", **base, "status": "resolved"},
            ]
        },
        "business_flow": {
            "nodes": [
                {
                    "id": "bf-1",
                    "context": {
                        "questions": [
                            {"id": "OQ-BF", **base},
                            {"id": "OQ-BF-NONBLOCK", **base, "blocking": False},
                            {"id": "OQ-BF-RESOLVED", **base, "resolution": "Settled in DEC-1"},
                        ]
                    },
                }
            ]
        },
        "implementation_flow": {
            "nodes": [
                {
                    "id": "if-1",
                    "context": {
                        "questions": [
                            {"id": "OQ-IF", **base, "status": "open"},
                            {"id": "OQ-BF", **base, "status": "open"},  # duplicate ID across views
                            {"id": "OQ-IF-CLOSED", **base, "resolved": True},
                        ]
                    },
                }
            ]
        },
    }
    assert execution_status._blocking_open_questions(spec_doc) == 3

    # End-to-end plan-execution-status enters blocked stage even when only flowchart nodes hold blocking questions.
    ws, _config = _setup_workspace(tmp_path, "wb-node-oq", "node-oq")
    _write_canonical_plan_tree(
        ws,
        spec_id="spec-node-oq",
        plan_id="plan-node-oq",
        phase_id="phase-one",
        tasks=[{"id": "task-one"}],
        questions=[],
    )
    spec_path = ws / ".work-bundle/orchestration/spec/active/spec-node-oq.spec.yaml"
    stored_spec = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
    stored_spec["business_flow"]["nodes"][0]["context"] = {
        "questions": [{"id": "OQ-NODE-BLOCK", **base}]
    }
    stored_spec["implementation_flow"]["nodes"][0]["context"] = {
        "questions": [
            {"id": "OQ-NODE-BLOCK", **base},  # duplicate ID must count once
            {"id": "OQ-IMPL-BLOCK", **base},
        ]
    }
    _write_yaml(spec_path, stored_spec)

    payload = execution_status.collect_plan_execution_status(ws, plan_id="plan-node-oq")
    _validate(payload)
    assert payload["diagnostics"] == []
    assert payload["plans"][0]["blocking_open_questions"] == 2
    assert payload["plans"][0]["lifecycle_stage"] == "blocked"


def test_blocking_open_questions_case_insensitive_dedup_and_root_union(tmp_path: Path):
    base = {
        "uncertainty": "Confirm contract detail",
        "scope": "stage-1",
        "source": "spec",
        "blocking": True,
        "required_resolution": "Confirm choice",
        "advised_options": ["Option A"],
    }

    # (a) Mixed-case duplicate IDs across root and flowchart nodes count once with first-occurrence precedence.
    mixed_case_spec = {
        "context": {
            "questions": [
                {"id": "OQ-SHARED", **base, "status": "open"},
                {"id": "OQ-FIRST-RESOLVED", **base, "status": "resolved"},
            ]
        },
        "business_flow": {
            "nodes": [
                {
                    "id": "bf-1",
                    "context": {
                        "questions": [
                            {"id": "oq-shared", **base, "status": "open"},
                            {"id": "oq-first-resolved", **base, "status": "open"},
                        ]
                    },
                }
            ]
        },
        "implementation_flow": {
            "nodes": [
                {
                    "id": "if-1",
                    "context": {
                        "questions": [
                            {"id": "Oq-Shared", **base, "status": "resolved"},
                            {"id": "OQ-UNIQUE-NODE", **base, "status": "open"},
                        ]
                    },
                }
            ]
        },
    }
    assert execution_status._blocking_open_questions(mixed_case_spec) == 2

    # (b) Empty context dict alongside open_questions still counts blocking open_questions,
    # and when both context.questions and open_questions exist, context.questions takes first-occurrence precedence.
    empty_ctx_spec = {
        "context": {},
        "open_questions": [
            {"id": "OQ-LEGACY-1", **base, "status": "open"},
            {"id": "oq-legacy-1", **base, "status": "open"},
            {"id": "OQ-LEGACY-RESOLVED", **base, "status": "resolved"},
            {"id": "OQ-LEGACY-2", **base, "status": "open"},
        ],
    }
    assert execution_status._blocking_open_questions(empty_ctx_spec) == 2

    both_roots_spec = {
        "context": {
            "questions": [
                {"id": "OQ-PRECEDENCE", **base, "status": "resolved"},
                {"id": "OQ-CTX-ONLY", **base, "status": "open"},
            ]
        },
        "open_questions": [
            {"id": "oq-precedence", **base, "status": "open"},
            {"id": "OQ-OPEN-ONLY", **base, "status": "open"},
        ],
    }
    assert execution_status._blocking_open_questions(both_roots_spec) == 2

    # End-to-end plan-execution-status projection with context: {} + open_questions + mixed-case node duplicate.
    ws, _config = _setup_workspace(tmp_path, "wb-oq-parity", "oq-parity")
    _write_canonical_plan_tree(
        ws,
        spec_id="spec-oq-parity",
        plan_id="plan-oq-parity",
        phase_id="phase-one",
        tasks=[{"id": "task-one"}],
        questions=[],
    )
    spec_path = ws / ".work-bundle/orchestration/spec/active/spec-oq-parity.spec.yaml"
    stored_spec = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
    stored_spec["context"] = {}
    stored_spec["open_questions"] = [
        {"id": "OQ-SHARED", **base, "status": "open"},
    ]
    stored_spec["business_flow"]["nodes"][0]["context"] = {
        "questions": [
            {"id": "oq-shared", **base, "status": "open"},
        ]
    }
    _write_yaml(spec_path, stored_spec)

    payload = execution_status.collect_plan_execution_status(ws, plan_id="plan-oq-parity")
    _validate(payload)
    assert payload["diagnostics"] == []
    assert payload["plans"][0]["blocking_open_questions"] == 1
    assert payload["plans"][0]["lifecycle_stage"] == "blocked"


def test_plan_execution_status_projects_optional_binding_phase_id_and_tolerates_historical(tmp_path: Path):
    ws, _config = _setup_workspace(tmp_path, "wb-bind-phase", "bind-phase")
    _write_canonical_plan_tree(
        ws,
        spec_id="spec-bp",
        plan_id="plan-bp",
        phase_id="phase-one",
        tasks=[
            {"id": "task-with-phase"},
            {"id": "task-historical"},
            {"id": "task-null-phase"},
            {"id": "task-bad-phase"},
        ],
    )
    wt = tmp_path / "wt-bp"
    wt.mkdir()

    def _write_binding(tid: str, extra: dict) -> None:
        path = ws / f".work-bundle/runtime/execution/plan-bp/{tid}/execution-binding.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "workspace_id": "wb-bind-phase",
            "plan_id": "plan-bp",
            "task_id": tid,
            "execution_id": f"exec-{tid}",
            "repository_id": "repo-a",
            "execution_path": str(wt),
            "ownership": _ownership("plan-bp", tid),
            **extra,
        }), encoding="utf-8")

    _write_binding("task-with-phase", {"phase_id": "phase-one"})
    _write_binding("task-historical", {})
    _write_binding("task-null-phase", {"phase_id": None})
    _write_binding("task-bad-phase", {"phase_id": "../escape"})

    payload = execution_status.collect_plan_execution_status(ws, plan_id="plan-bp")
    _validate(payload)
    by_task = {row["task_id"]: row for row in payload["plans"][0]["bindings"]}
    assert by_task["task-with-phase"]["phase_id"] == "phase-one"
    assert "phase_id" not in by_task["task-historical"]
    assert by_task["task-null-phase"]["phase_id"] is None
    assert "task-bad-phase" not in by_task
    assert any(
        d["code"] == "WB_PLAN_STATUS_BINDING_INVALID" and "task-bad-phase" in str(d.get("path"))
        for d in payload["diagnostics"]
    )


def test_l3_suppresses_false_divergence_for_archived_outline_settled_and_integrated_converged(
    tmp_path: Path, monkeypatch,
):
    # 1. Archived plan with stale/historical accepted authority emits False (not True), and None when 0 accepted.
    ws_arch, _ = _setup_workspace(tmp_path, "wb-l3-arch", "l3-arch")
    _write_canonical_plan_tree(
        ws_arch,
        spec_id="spec-l3-arch",
        plan_id="plan-l3-arch",
        phase_id="phase-1",
        tasks=[{"id": "task-a"}],
        state="archived",
    )
    _write_accepted_task_result(
        ws_arch,
        accepted_id="accepted-a",
        plan_id="plan-l3-arch",
        task_id="task-a",
        authority_identity={"id": "task-a", "sha256": "0" * 64},
        state="archived",
    )
    _write_canonical_plan_tree(
        ws_arch,
        spec_id="spec-l3-arch-empty",
        plan_id="plan-l3-arch-empty",
        phase_id="phase-1",
        tasks=[{"id": "task-a"}],
        state="archived",
    )
    arch_status = execution_status.collect_plan_execution_status(ws_arch)
    _validate(arch_status)
    assert arch_status["diagnostics"] == []
    by_arch_pid = {p["plan_id"]: p for p in arch_status["plans"]}
    assert by_arch_pid["plan-l3-arch"]["amendment_divergence"] is False
    assert by_arch_pid["plan-l3-arch-empty"]["amendment_divergence"] is None

    # 2. Outline-settled stage (accepted & omitted) suppresses false divergence, while reopening restores drift and symlink fails closed.
    ws_out, _ = _setup_workspace(tmp_path, "wb-l3-out", "l3-out")
    _write_canonical_plan_tree(
        ws_out,
        spec_id="spec-l3-out",
        plan_id="plan-l3-out",
        phase_id="phase-1",
        tasks=[{"id": "task-a"}, {"id": "task-b"}],
    )
    _write_accepted_task_result(
        ws_out,
        accepted_id="accepted-a",
        plan_id="plan-l3-out",
        task_id="task-a",
        authority_identity={"id": "task-a", "sha256": "0" * 64},
    )
    unsettled = execution_status.collect_plan_execution_status(ws_out, plan_id="plan-l3-out")
    _validate(unsettled)
    assert unsettled["plans"][0]["amendment_divergence"] is True

    outline_path = ws_out / ".work-bundle/orchestration/outline/active/outline-l3.outline.yaml"

    def _write_outline(disposition: str, closure: dict | None) -> None:
        _write_yaml(outline_path, {
            "artifact_type": "outline-specification",
            "schema_version": 4,
            "id": "outline-l3",
            "project": "status-test",
            "title": "L3 outline",
            "purpose": "Test settled stage divergence suppression",
            "status": "verified",
            "date_created": "2026-11-21",
            "last_updated": "2026-11-21",
            "source_knowledge": [],
            "outcomes": [{"id": "OUT-1", "statement": "Outcome"}],
            "boundaries": [],
            "stages": [{
                "id": "stage-1",
                "title": "Stage 1",
                "intended_outcome": "Deliver stage 1",
                "source_ids": ["OUT-1"],
                "disposition": disposition,
                "specification_id": "spec-l3-out",
                "closure": closure,
                "reason": "Omitted in fixture" if disposition == "omitted" else None,
                "execution_path": "full",
            }],
            "completion": {"state": "open", "summary": None},
        })

    stage_closure = {"plan_id": "plan-l3-out", "final_review": {"id": "final-l3", "sha256": "a" * 64}}
    for settled_disposition in ("accepted", "omitted"):
        _write_outline(settled_disposition, stage_closure)
        settled_status = execution_status.collect_plan_execution_status(ws_out, plan_id="plan-l3-out")
        _validate(settled_status)
        assert settled_status["diagnostics"] == []
        assert settled_status["plans"][0]["amendment_divergence"] is False

    _write_outline("selected", None)
    reopened_status = execution_status.collect_plan_execution_status(ws_out, plan_id="plan-l3-out")
    _validate(reopened_status)
    assert reopened_status["plans"][0]["amendment_divergence"] is True

    _write_outline("accepted", stage_closure)
    task_b_path = ws_out / ".work-bundle/orchestration/plan/active/plan-l3-out/phase-1/task-b.task.yaml"
    ext_task = tmp_path / "ext-l3-task.yaml"
    ext_task.write_text(task_b_path.read_text(encoding="utf-8"), encoding="utf-8")
    task_b_path.unlink()
    task_b_path.symlink_to(ext_task)
    symlink_settled = execution_status.collect_plan_execution_status(ws_out, plan_id="plan-l3-out")
    _validate(symlink_settled)
    assert symlink_settled["plans"][0]["amendment_divergence"] is None
    assert any(
        d["code"] == "WB_PLAN_STATUS_AUTHORITY_UNAVAILABLE" and d.get("plan_id") == "plan-l3-out"
        for d in symlink_settled["diagnostics"]
    )

    # 3. Active plan converged by accepted final-workflow-review + current scope: integrated review (reusing cached tree/spec).
    ws_conv, _ = _setup_workspace(tmp_path, "wb-l3-conv", "l3-conv")
    _write_canonical_plan_tree(
        ws_conv,
        spec_id="spec-l3-conv",
        plan_id="plan-l3-conv",
        phase_id="phase-1",
        tasks=[{"id": "task-a"}, {"id": "task-b", "depends_on": ["task-a"]}],
    )
    dig_a = _write_accepted_task_result(
        ws_conv,
        accepted_id="accepted-a",
        plan_id="plan-l3-conv",
        task_id="task-a",
        authority_identity={"id": "task-a", "sha256": "0" * 64},
    )
    dig_b = _write_accepted_task_result(
        ws_conv,
        accepted_id="accepted-b",
        plan_id="plan-l3-conv",
        task_id="task-b",
        authority_identity=review_identity.canonical_task_authority_identity(ws_conv, "plan-l3-conv", "task-b"),
    )
    assert execution_status.collect_plan_execution_status(ws_conv, plan_id="plan-l3-conv")["plans"][0]["amendment_divergence"] is True

    plan_id_narrowed = review_identity.canonical_plan_tree_identity(ws_conv, "plan-l3-conv")
    cand_sha = "c" * 64
    integ_path = ws_conv / ".work-bundle/orchestration/review/implementation/active/plan-l3-conv/review-integrated.implementation-review.yaml"
    integ_dig = _write_yaml(integ_path, {
        "artifact_type": "implementation-review",
        "schema_version": 4,
        "id": "review-integrated",
        "plan_id": "plan-l3-conv",
        "task_id": None,
        "scope": "integrated",
        "specification_id": "spec-l3-conv",
        "authority_identity": plan_id_narrowed,
        "target": {"kind": "commit", "base_commit": "a" * 40, "manifest": [], "sha256": cand_sha},
        "verdict": "repair",
        "date_created": "2026-11-21",
        "last_updated": "2026-11-21",
    })
    final_path = ws_conv / ".work-bundle/orchestration/review/final/active/plan-l3-conv/final-conv.final-workflow-review.yaml"
    final_doc = {
        "artifact_type": "final-workflow-review",
        "schema_version": 3,
        "id": "final-conv",
        "plan_id": "plan-l3-conv",
        "specification_id": "spec-l3-conv",
        "plan_identity": plan_id_narrowed,
        "candidate_identity": {"kind": "commit", "sha256": cand_sha},
        "accepted_results": [
            {"id": "accepted-a", "task_id": "task-a", "sha256": dig_a},
            {"id": "accepted-b", "task_id": "task-b", "sha256": dig_b},
        ],
        "accepted_reviews": [{"id": "review-integrated", "sha256": integ_dig}],
        "verdict": "accept",
        "date_created": "2026-11-21",
        "last_updated": "2026-11-21",
    }
    _write_yaml(final_path, final_doc)

    tree_loads: list[str] = []
    spec_loads: list[str] = []
    orig_tree = execution_status.load_canonical_plan_tree
    orig_spec = execution_status._canonical_specification_record
    with monkeypatch.context() as mp:
        mp.setattr(execution_status, "load_canonical_plan_tree", lambda r, p, **kw: (tree_loads.append(p), orig_tree(r, p, **kw))[1])
        mp.setattr(execution_status, "_canonical_specification_record", lambda r, s: (spec_loads.append(s), orig_spec(r, s))[1])
        converged = execution_status.collect_plan_execution_status(ws_conv, plan_id="plan-l3-conv")
    _validate(converged)
    assert converged["diagnostics"] == []
    assert converged["plans"][0]["amendment_divergence"] is False
    assert tree_loads == ["plan-l3-conv"]
    assert spec_loads == ["spec-l3-conv"]

    # Closure bookkeeping edits on YAML flow spec and root plan keep integrated convergence current.
    spec_conv_path = ws_conv / ".work-bundle/orchestration/spec/active/spec-l3-conv.spec.yaml"
    spec_conv_doc = yaml.safe_load(spec_conv_path.read_text(encoding="utf-8"))
    spec_conv_doc["knowledge_disposition"] = {"disposition": "required", "rationale": "Closure bookkeeping update."}
    spec_conv_doc["semantic_model_disposition"] = {"disposition": "amended", "rationale": "Model reconciled at closure."}
    _write_yaml(spec_conv_path, spec_conv_doc)
    plan_conv_path = ws_conv / ".work-bundle/orchestration/plan/active/plan-l3-conv.plan.yaml"
    plan_conv_doc = yaml.safe_load(plan_conv_path.read_text(encoding="utf-8"))
    plan_conv_doc["risks"] = [{"risk": "Closure bookkeeping note"}]
    plan_conv_doc["knowledge_base_update"] = {"action": "update", "reason": "Bookkeeping update."}
    _write_yaml(plan_conv_path, plan_conv_doc)
    after_bookkeeping = execution_status.collect_plan_execution_status(ws_conv, plan_id="plan-l3-conv")
    _validate(after_bookkeeping)
    assert after_bookkeeping["diagnostics"] == []
    assert after_bookkeeping["plans"][0]["amendment_divergence"] is False

    # Non-accept final verdict or missing integrated review does not suppress drift.
    _write_yaml(final_path, {**final_doc, "verdict": "repair"})
    assert execution_status.collect_plan_execution_status(ws_conv, plan_id="plan-l3-conv")["plans"][0]["amendment_divergence"] is True
    _write_yaml(final_path, {**final_doc, "accepted_reviews": []})
    assert execution_status.collect_plan_execution_status(ws_conv, plan_id="plan-l3-conv")["plans"][0]["amendment_divergence"] is True

    # Semantic mutation after integrated convergence restores amendment_divergence: True.
    _write_yaml(final_path, final_doc)
    _write_yaml(
        ws_conv / ".work-bundle/orchestration/plan/active/plan-l3-conv/phase-1/task-b.task.yaml",
        _task_payload(
            spec_id="spec-l3-conv",
            plan_id="plan-l3-conv",
            phase_id="phase-1",
            task_id="task-b",
            order=2,
            depends_on=["task-a"],
            steps=["Mutated after integrated convergence."],
        ),
    )
    assert execution_status.collect_plan_execution_status(ws_conv, plan_id="plan-l3-conv")["plans"][0]["amendment_divergence"] is True

