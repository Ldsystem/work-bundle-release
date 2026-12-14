from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest
import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]
ORCHESTRATION = REPO_ROOT / "scripts" / "orchestration"
loaded_core = sys.modules.get("core")
loaded_core_path = Path(getattr(loaded_core, "__file__", "")) if loaded_core is not None else None
if loaded_core_path is not None and ORCHESTRATION not in loaded_core_path.parents:
    sys.modules.pop("core", None)
sys.path.insert(0, str(ORCHESTRATION))

from artifact_store import family_policy, load_catalog, read_artifact, write_artifact  # noqa: E402
import dispatcher  # noqa: E402
import artifact_store  # noqa: E402
import execution_context  # noqa: E402
import handoffs  # noqa: E402
import plan_finalization  # noqa: E402
import plans  # noqa: E402
import review_identity  # noqa: E402
import review_runtime  # noqa: E402


LEGACY_CATALOG_V12 = REPO_ROOT / "references/assets/orchestration/contract/legacy/artifact-family-catalog-v12.yaml"
CATALOG = LEGACY_CATALOG_V12


def _args(root: Path, **overrides: object) -> argparse.Namespace:
    values: dict[str, object] = {
        "workspace_root": str(root),
        "project_root": None,
        "id": None,
        "plan_id": None,
        "phase_id": None,
        "task_id": None,
        "state": None,
        "current_state": None,
        "target_state": None,
        "scope": None,
        "content_file": None,
        "source_root": None,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / ".work-bundle/orchestration").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.email", "stage5@example.invalid"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.name", "Stage 5"], check=True)
    source = tmp_path / "src/current.py"
    source.parent.mkdir(parents=True)
    source.write_text("print('committed')\n", encoding="utf-8")
    (tmp_path / ".gitignore").write_text(".work-bundle/\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "src/current.py", ".gitignore"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-qm", "base"], check=True)
    monkeypatch.setattr(handoffs, "resolve_workspace_root", lambda _args: tmp_path)
    monkeypatch.setattr(
        review_runtime, "resolve_workspace_root", lambda _args: tmp_path, raising=False
    )
    monkeypatch.setattr(plans, "resolve_workspace_root", lambda _args: tmp_path)
    return tmp_path


def _write_yaml(tmp_path: Path, name: str, data: dict[str, object], *, flow: bool = False) -> Path:
    path = tmp_path / name
    path.write_text(
        yaml.safe_dump(data, sort_keys=False, default_flow_style=flow), encoding="utf-8"
    )
    return path


def _executor_semantics() -> dict[str, object]:
    return {
        "result_state": "implemented",
        "summary": "Implemented the bounded task.",
        "changes": [{"path": "src/current.py", "summary": "Added current behavior."}],
        "validation_observations": [
            {"id": "VAL-001", "command": "pytest -q", "result": "passed", "summary": "Focused test passed."}
        ],
        "unresolved_product_blockers": [],
        "task_fit": {"status": "complete", "summary": "The planned task is implemented."},
        "repository_observations": {"repository_id": "source", "baseline": "abc123", "dirty": True},
        "codegraph_observations": {"status": "no-index", "summary": "Repository is not indexed."},
        "delegation": {"agent_id": "worker-1", "role": "implementor"},
        "knowledge_disposition": {"action": "update", "reason": "Stable boundary changed."},
    }


def _candidate(root: Path, *, kind: str = "worktree") -> dict[str, object]:
    base = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"], check=True,
        capture_output=True, text=True,
    ).stdout.strip()
    return execution_context.build_implementation_review_candidate(
        source_root=root, kind=kind, changed_paths=["src/current.py"],
        **({"candidate_commit": base} if kind == "commit" else {"base_commit": base}),
    )


def _review_semantics(
    candidate: dict[str, object],
    *,
    authority_identity: dict[str, str] | None = None,
    verdict: str = "accept",
) -> dict[str, object]:
    return {
        "scope": "task",
        "specification_id": "spec-stage5",
        "authority_identity": authority_identity or {"id": "task-stage5", "sha256": "1" * 64},
        "target": candidate,
        "implementor_agent_id": "worker-1",
        "reviewer": {"agent_id": "reviewer-1"},
        "reviewed_obligations": [
            {"source_id": "REQ-001", "status": "satisfied", "summary": "Source and tests cover the obligation."}
        ],
        "focused_observations": [
            {"id": "VAL-001", "result": "passed", "summary": "Focused behavior passed."}
        ],
        "verdict": verdict,
        "findings": [],
    }


def _write_stage5_plan_tree(
    workspace: Path, *, review_required: bool = True
) -> dict[str, str]:
    anchors = {"workspace_root": workspace}
    today = "2026-09-20"
    specification = {
        "artifact_type": "specification", "schema_version": 1, "id": "spec-stage5",
        "title": "Stage 5", "project": "test", "status": "verified",
        "date_created": today, "last_updated": today,
        "purpose": "Verify finalization", "component": "orchestration", "version": "1",
        "source_knowledge": [], "related_handoffs": [], "tags": ["orchestration"],
        "execution_workspace": {"isolation": "existing", "profile": "test", "cleanup": "manual"},
    }
    write_artifact(
        CATALOG, "specification", anchors, specification, state="active",
        body=(
            "# Stage 5\n\n"
            "- **DEC-001:** Use the direct implementation-review authority model globally.\n"
            "- **DEC-090:** Use an unrelated optional policy.\n"
            "- **REQ-009:** Complete Stage 5 finalization.\n"
            "- **REQ-010:** Implement peer behavior.\n"
        ),
    )
    plan = {
        "artifact_type": "root-plan", "schema_version": 1, "id": "plan-stage5",
        "goal": "Finish Stage 5", "purpose": "Verify finalization", "component": "orchestration",
        "version": "1", "source_spec_id": "spec-stage5", "status": "verified",
        "date_created": today, "last_updated": today,
        "source_coverage": [{"source_id": "REQ-009", "obligation_kind": "requirement", "task_ids": ["task-stage5"]}],
        "authority": {
            "spec": "spec-stage5", "decision_ids": ["DEC-001"],
            "aliases": {
                "DEC-001": "Use the direct implementation-review authority model globally.",
                "DEC-090": "Use an unrelated optional policy.",
            },
        },
        "strategy": {
            "method": "direct",
            "production_owners": {"primary": "task-stage5"},
        },
        "phase_index": [{"id": "phase-stage5", "order": 1}], "dependency_graph": {},
        "risks": [], "validation_strategy": [{"id": "VAL-001", "kind": "process"}],
        "completion_criteria": ["Archived mechanically"], "knowledge_base_update": {"action": "none"},
        "semantic_loop": {"status": "closed"},
        "execution_workspace": {"isolation": "existing", "profile": "test", "cleanup": "manual"},
    }
    plan_written = write_artifact(
        CATALOG, "root-plan", anchors, plan, state="active",
        bindings={"source_spec": "spec-stage5"},
    )
    phase = {
        "artifact_type": "phase", "schema_version": 1, "id": "phase-stage5", "plan_id": "plan-stage5",
        "name": "Stage 5", "status": "planned", "order": 1, "date_created": today, "last_updated": today,
        "source_ids": ["REQ-009"], "depends_on": [], "task_index": [{"id": "task-stage5", "order": 1}],
        "barriers": [], "validation": [{}], "completion_criteria": ["Done"], "allocated_rules": [], "allocated_skills": [],
    }
    write_artifact(
        CATALOG, "phase", anchors, phase, state="active",
        bindings={"plan": "plan-stage5"},
    )
    task = {
        "artifact_type": "task", "schema_version": 3, "id": "task-stage5", "plan_id": "plan-stage5",
        "phase_id": "phase-stage5", "name": "Finalize", "status": "planned", "order": 1,
        "task_type": "implementation", "date_created": today, "last_updated": today,
        "source_ids": ["REQ-009"],
        "source_obligations": [{"source_id": "REQ-009", "semantic": "Complete Stage 5 finalization."}],
        "truth_basis": {"purpose": "finalize", "as_is_evidence": ["current"], "decision_authority": ["spec"], "expected_delta": ["archive"], "conflict_status": "clear"},
        "depends_on": [], "source_files": [], "target_files": ["src/current.py"], "target_symbols": ["main"],
        "interfaces": {"consumes": [], "produces": [], "external_targets": []}, "steps": ["finalize"],
        "validation": [{"id": "VAL-001", "kind": "process", "process": {"argv": ["python3", "-m", "pytest", "-q"], "repository_id": "work-bundle-main", "working_directory": ".", "timeout_seconds": 300}}],
        "evidence_capability": {"result": "mapped", "reason": "test", "invariants": []},
        "completion_criteria": ["Done"], "methodology": {"name": "tdd"},
        "executor_profile": {"capability": "implementation", "context_mode": "bounded", "review_capability": "none"},
        "acceptance_review": {"required": review_required}, "allocated_rules": [], "allocated_skills": [],
        "handoff_contract": "executor-result-v2",
    }
    write_artifact(
        CATALOG, "task", anchors, task, state="active",
        bindings={"plan": "plan-stage5", "phase": "phase-stage5"},
    )
    plan_path = Path(str(plan_written["path"]))
    return review_runtime.plan_review_identity(workspace, plan_path)


def _task_authority(workspace: Path, task_id: str = "task-stage5") -> dict[str, str]:
    return review_identity.canonical_task_authority_identity(
        workspace, "plan-stage5", task_id
    )


def _write_peer_task(workspace: Path, *, symbol: str = "peer") -> None:
    anchors = {"workspace_root": workspace}
    phase_record = read_artifact(
        CATALOG, "phase", anchors, identity="phase-stage5", state="active",
        bindings={"plan": "plan-stage5"},
    )
    phase = dict(phase_record["data"])
    if not any(item.get("id") == "task-peer" for item in phase["task_index"]):
        phase["task_index"].append({"id": "task-peer", "order": 2})
        write_artifact(
            CATALOG, "phase", anchors, phase, state="active",
            bindings={"plan": "plan-stage5"},
        )

    primary = read_artifact(
        CATALOG, "task", anchors, identity="task-stage5", state="active",
        bindings={"plan": "plan-stage5", "phase": "phase-stage5"},
    )["data"]
    peer = json.loads(json.dumps(primary))
    peer.update(
        {
            "id": "task-peer",
            "name": "Peer",
            "order": 2,
            "source_ids": ["REQ-010"],
            "source_obligations": [
                {"source_id": "REQ-010", "semantic": "Implement peer behavior."}
            ],
            "depends_on": [],
            "target_files": ["src/peer.py"],
            "target_symbols": [symbol],
        }
    )
    write_artifact(
        CATALOG, "task", anchors, peer, state="active",
        bindings={"plan": "plan-stage5", "phase": "phase-stage5"},
    )


def _set_primary_dependencies(workspace: Path, dependencies: list[str]) -> None:
    anchors = {"workspace_root": workspace}
    task = dict(read_artifact(
        CATALOG, "task", anchors, identity="task-stage5", state="active",
        bindings={"plan": "plan-stage5", "phase": "phase-stage5"},
    )["data"])
    task["depends_on"] = dependencies
    write_artifact(
        CATALOG, "task", anchors, task, state="active",
        bindings={"plan": "plan-stage5", "phase": "phase-stage5"},
    )


def test_current_catalog_registers_exact_stage5_families_and_policies() -> None:
    legacy = load_catalog(LEGACY_CATALOG_V12)
    assert legacy["catalog_id"] == "artifact-family-catalog-v12"
    catalog = load_catalog(artifact_store.CURRENT_CATALOG_PATH)
    assert catalog["catalog_id"] == "artifact-family-catalog-v17"
    for family in (
        "executor-result",
        "implementation-review",
        "accepted-task-result",
        "final-workflow-review",
    ):
        policy = family_policy(catalog, family)
        assert policy["representation"] == "yaml"
        assert policy["anchor"] == "workspace_root"
        assert policy["lifecycle"]["authority"] == "location"
        assert policy["index"]["format"] == "jsonl"

    executor = family_policy(catalog, "executor-result")
    assert executor["locator"]["template"] == (
        ".work-bundle/orchestration/result/executor/{state}/{plan}/{task}/{id}.executor-result.yaml"
    )
    assert executor["lifecycle"]["transitions"]["active"] == ["reviewed", "superseded", "archived"]
    assert family_policy(catalog, "implementation-review")["schema"] == {
        "id": "implementation-review-v4",
        "path": "implementation-review-v4.schema.json",
    }
    assert family_policy(catalog, "accepted-task-result")["schema"] == {
        "id": "accepted-task-result-v4",
        "path": "accepted-task-result-v4.schema.json",
    }
    assert family_policy(catalog, "final-workflow-review")["schema"] == {
        "id": "final-workflow-review-v3",
        "path": "final-workflow-review-v3.schema.json",
    }


def test_executor_result_round_trip_inline_block_index_and_transition(
    workspace: Path, tmp_path: Path,
) -> None:
    _write_stage5_plan_tree(workspace)
    first = _write_yaml(tmp_path, "first.yaml", _executor_semantics())
    second = _write_yaml(tmp_path, "second.yaml", _executor_semantics(), flow=True)
    for identity, content in (("result-stage5-a", first), ("result-stage5-b", second)):
        handoffs.cmd_write_executor_result(
            _args(
                workspace,
                id=identity,
                plan_id="plan-stage5",
                task_id="task-stage5",
                content_file=str(content),
            )
        )

    rows = handoffs.list_executor_results(_args(workspace))
    assert [row["id"] for row in rows] == ["result-stage5-a", "result-stage5-b"]
    assert rows[0]["task_id"] == rows[1]["task_id"] == "task-stage5"
    handoffs.cmd_transition_executor_result(
        _args(
            workspace,
            id="result-stage5-a",
            plan_id="plan-stage5",
            task_id="task-stage5",
            current_state="active",
            target_state="reviewed",
        )
    )
    stored = read_artifact(
        CATALOG,
        "executor-result",
        {"workspace_root": workspace},
        identity="result-stage5-a",
        state="reviewed",
        bindings={"plan": "plan-stage5", "task": "task-stage5"},
    )
    assert stored["data"]["result_state"] == "implemented"


def test_catalog_v7_reads_legacy_executor_result_without_rewriting(
    workspace: Path,
) -> None:
    legacy = _executor_semantics()
    legacy.update(
        artifact_type="executor-result", schema_version=1,
        id="result-legacy", plan_id="plan-stage5", phase_id="phase-stage5",
        task_id="task-stage5", date_created="2026-09-20", last_updated="2026-09-20",
    )
    written = write_artifact(
        CATALOG, "executor-result", {"workspace_root": workspace}, legacy,
        state="active", bindings={"plan": "plan-stage5", "task": "task-stage5"},
    )
    path = Path(str(written["path"]))
    before = path.read_bytes()

    stored = read_artifact(
        CATALOG, "executor-result", {"workspace_root": workspace},
        identity="result-legacy", state="active",
        bindings={"plan": "plan-stage5", "task": "task-stage5"},
    )

    assert stored["data"]["schema_version"] == 1
    assert path.read_bytes() == before


def test_executor_result_rejects_overrides_and_updates_active_identity_in_place(
    workspace: Path, tmp_path: Path,
) -> None:
    _write_stage5_plan_tree(workspace)
    bad = _executor_semantics()
    bad["verdict"] = "accept"
    content = _write_yaml(tmp_path, "bad.yaml", bad)
    with pytest.raises(SystemExit, match="forbidden|schema validation"):
        handoffs.cmd_write_executor_result(
            _args(
                workspace,
                id="result-stage5",
                plan_id="plan-stage5",
                task_id="task-stage5",
                content_file=str(content),
            )
        )
    assert not list(workspace.rglob("*.executor-result.yaml"))

    content = _write_yaml(tmp_path, "good.yaml", _executor_semantics())
    args = _args(
        workspace,
        id="result-stage5",
        plan_id="plan-stage5",
        task_id="task-stage5",
        content_file=str(content),
    )
    handoffs.cmd_write_executor_result(args)
    path = next(workspace.rglob("*.executor-result.yaml"))
    created = yaml.safe_load(path.read_text(encoding="utf-8"))["date_created"]
    repaired = _executor_semantics()
    repaired["summary"] = "Implemented the corrected bounded task."
    repaired_input = _write_yaml(tmp_path, "repaired.yaml", repaired)
    handoffs.cmd_write_executor_result(
        _args(
            workspace,
            id="result-stage5",
            plan_id="plan-stage5",
            task_id="task-stage5",
            content_file=str(repaired_input),
        )
    )
    stored = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert stored["date_created"] == created
    assert stored["summary"] == "Implemented the corrected bounded task."
    assert len(list(workspace.rglob("*.executor-result.yaml"))) == 1


def test_review_accepted_result_and_final_review_form_compact_current_chain(
    workspace: Path, tmp_path: Path,
) -> None:
    plan_identity = _write_stage5_plan_tree(workspace)
    executor_input = _write_yaml(tmp_path, "executor.yaml", _executor_semantics())
    handoffs.cmd_write_executor_result(
        _args(
            workspace,
            id="result-stage5",
            plan_id="plan-stage5",
            task_id="task-stage5",
            content_file=str(executor_input),
        )
    )
    executor_path = next(workspace.rglob("*.executor-result.yaml"))
    executor_digest = hashlib.sha256(executor_path.read_bytes()).hexdigest()

    candidate = _candidate(workspace)
    review_input = _write_yaml(
        tmp_path, "review.yaml",
        _review_semantics(candidate, authority_identity=_task_authority(workspace), verdict="repair"),
    )
    review_runtime.cmd_write_implementation_review(
        _args(
            workspace,
            id="review-stage5",
            plan_id="plan-stage5",
            task_id="task-stage5",
            source_root=str(workspace),
            content_file=str(review_input),
        )
    )
    review_path = next(workspace.rglob("*.implementation-review.yaml"))
    review_digest = hashlib.sha256(review_path.read_bytes()).hexdigest()

    accepted_input = _write_yaml(
        tmp_path,
        "accepted.yaml",
        {
            "product_identity": {"kind": "worktree", "sha256": candidate["sha256"]},
            "executor_result": {"id": "result-stage5", "sha256": executor_digest},
            "implementation_review": {"id": "review-stage5", "sha256": review_digest},
            "validation_outcomes": [{"id": "VAL-001", "result": "passed", "summary": "Focused pass."}],
            "unresolved_material_defects": [],
            "knowledge_disposition": {"action": "update", "reason": "Stable boundary changed."},
        },
    )
    review_runtime.cmd_write_accepted_task_result(
        _args(
            workspace,
            id="accepted-stage5",
            plan_id="plan-stage5",
            task_id="task-stage5",
            content_file=str(accepted_input),
        )
    )
    accepted_path = next(workspace.rglob("*.accepted-task-result.yaml"))
    accepted_digest = hashlib.sha256(accepted_path.read_bytes()).hexdigest()
    accepted_stored = yaml.safe_load(accepted_path.read_text(encoding="utf-8"))
    assert accepted_stored["schema_version"] == 4
    assert "product_sha256" not in accepted_stored
    assert "knowledge_action" not in accepted_stored
    assert accepted_stored["authority_identity"] == _task_authority(workspace)

    final_input = _write_yaml(
        tmp_path,
        "final.yaml",
        {
            "specification_id": "spec-stage5",
            "plan_identity": plan_identity,
            "candidate_identity": {"kind": "worktree", "sha256": candidate["sha256"]},
            "coverage": {"planned": 1, "accepted": 1, "missing": []},
            "accepted_results": [{"id": "accepted-stage5", "task_id": "task-stage5", "sha256": accepted_digest}],
            "accepted_reviews": [{"id": "review-stage5", "sha256": review_digest}],
            "test_outcomes": [{"id": "VAL-001", "result": "passed", "summary": "Focused pass."}],
            "unresolved_material_defects": [],
            "knowledge_disposition": {"action": "update", "reason": "Ready for owner follow-up."},
            "semantic_model_disposition": {"disposition": "not-needed", "rationale": "Test fixture"},
            "knowledge_return": {"status": "pending", "reference": None},
            "repository_finalization": {
                "repositories": [{
                    "repository_id": "source", "root": str(workspace),
                    "head": subprocess.run(
                        ["git", "-C", str(workspace), "rev-parse", "HEAD"], check=True,
                        capture_output=True, text=True,
                    ).stdout.strip(),
                }]
            },
            "verdict": "accept",
            "archive_ready": False,
            "reasons": ["All planned work has an accepted product review."],
        },
    )
    review_runtime.cmd_write_final_workflow_review(
        _args(
            workspace,
            id="final-stage5",
            plan_id="plan-stage5",
            content_file=str(final_input),
        )
    )

    accepted_repair = yaml.safe_load(accepted_input.read_text(encoding="utf-8"))
    accepted_repair["validation_outcomes"][0]["summary"] = "Focused current pass."
    accepted_repair_input = _write_yaml(tmp_path, "accepted-repaired.yaml", accepted_repair)
    review_runtime.cmd_write_accepted_task_result(
        _args(
            workspace,
            id="accepted-stage5",
            plan_id="plan-stage5",
            task_id="task-stage5",
            content_file=str(accepted_repair_input),
        )
    )
    current_accepted_digest = hashlib.sha256(accepted_path.read_bytes()).hexdigest()
    final_repair = yaml.safe_load(final_input.read_text(encoding="utf-8"))
    final_repair["accepted_results"][0]["sha256"] = current_accepted_digest
    final_repair["reasons"] = ["The current complete workflow is ready."]
    final_repair_input = _write_yaml(tmp_path, "final-repaired.yaml", final_repair)
    review_runtime.cmd_write_final_workflow_review(
        _args(
            workspace,
            id="final-stage5",
            plan_id="plan-stage5",
            content_file=str(final_repair_input),
        )
    )

    assert [row["id"] for row in review_runtime.list_implementation_reviews(_args(workspace))] == ["review-stage5"]
    assert review_runtime.list_implementation_reviews(_args(workspace))[0]["verdict"] == "repair"
    assert [row["id"] for row in review_runtime.list_accepted_task_results(_args(workspace))] == ["accepted-stage5"]
    assert [row["id"] for row in review_runtime.list_final_workflow_reviews(_args(workspace))] == ["final-stage5"]

    final_path = next(workspace.rglob("final-stage5.final-workflow-review.yaml"))
    final_before = final_path.read_bytes()
    changed_executor = _executor_semantics()
    changed_executor["summary"] = "Changed after controller acceptance."
    changed_executor_input = _write_yaml(tmp_path, "executor-changed.yaml", changed_executor)
    handoffs.cmd_write_executor_result(
        _args(
            workspace,
            id="result-stage5",
            plan_id="plan-stage5",
            task_id="task-stage5",
            content_file=str(changed_executor_input),
        )
    )
    with pytest.raises(SystemExit, match="executor reference is stale"):
        review_runtime.cmd_write_final_workflow_review(
            _args(
                workspace,
                id="final-stage5",
                plan_id="plan-stage5",
                content_file=str(final_repair_input),
            )
        )
    assert final_path.read_bytes() == final_before


def test_review_verdict_remains_agent_authored_and_supporting_state_is_not_required(
    workspace: Path, tmp_path: Path,
) -> None:
    plan_identity = _write_stage5_plan_tree(workspace)
    review_input = _write_yaml(
        tmp_path, "review.yaml",
        _review_semantics(
            _candidate(workspace), authority_identity=_task_authority(workspace), verdict="repair"
        ),
    )
    review_runtime.cmd_write_implementation_review(
        _args(
            workspace,
            id="review-omission",
            plan_id="plan-stage5",
            task_id="task-stage5",
            source_root=str(workspace),
            content_file=str(review_input),
        )
    )
    row = review_runtime.list_implementation_reviews(_args(workspace))[0]
    assert row["verdict"] == "repair"
    assert "receipt" not in row and "publication" not in row and "history" not in row


def test_implementation_review_updates_same_active_identity_after_full_rereview(
    workspace: Path, tmp_path: Path,
) -> None:
    plan_identity = _write_stage5_plan_tree(workspace)
    candidate = _candidate(workspace)
    repair_input = _write_yaml(
        tmp_path, "repair-review.yaml",
        _review_semantics(candidate, authority_identity=_task_authority(workspace), verdict="repair"),
    )
    args = _args(
        workspace,
        id="review-current",
        plan_id="plan-stage5",
        task_id="task-stage5",
        source_root=str(workspace),
        content_file=str(repair_input),
    )
    review_runtime.cmd_write_implementation_review(args)
    path = next(workspace.rglob("review-current.implementation-review.yaml"))
    created = yaml.safe_load(path.read_text(encoding="utf-8"))["date_created"]
    before = path.read_bytes()

    integrated = _review_semantics(candidate, authority_identity=plan_identity, verdict="accept")
    integrated["scope"] = "integrated"
    integrated_input = _write_yaml(tmp_path, "integrated-review.yaml", integrated)
    with pytest.raises(SystemExit, match="scope or task binding"):
        review_runtime.cmd_write_implementation_review(
            _args(
                workspace,
                id="review-current",
                plan_id="plan-stage5",
                source_root=str(workspace),
                content_file=str(integrated_input),
            )
        )
    assert path.read_bytes() == before

    with pytest.raises(SystemExit, match="Integrated.*task binding"):
        review_runtime.cmd_write_implementation_review(
            _args(
                workspace,
                id="review-integrated-invalid",
                plan_id="plan-stage5",
                task_id="task-stage5",
                source_root=str(workspace),
                content_file=str(integrated_input),
            )
        )
    assert not list(workspace.rglob("review-integrated-invalid.implementation-review.yaml"))

    accepted = _review_semantics(candidate, authority_identity=_task_authority(workspace), verdict="accept")
    accepted["reviewed_obligations"][0]["summary"] = (
        "The complete repaired candidate satisfies the obligation."
    )
    accept_input = _write_yaml(tmp_path, "accept-review.yaml", accepted)
    review_runtime.cmd_write_implementation_review(
        _args(
            workspace,
            id="review-current",
            plan_id="plan-stage5",
            task_id="task-stage5",
            source_root=str(workspace),
            content_file=str(accept_input),
        )
    )

    stored = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert stored["date_created"] == created
    assert stored["verdict"] == "accept"
    assert len(list(workspace.rglob("review-current.implementation-review.yaml"))) == 1


def test_review_writer_rejects_stale_task_authority_identity_before_mutation(
    workspace: Path, tmp_path: Path,
) -> None:
    _write_finalization_case(workspace)
    content = _write_yaml(
        tmp_path,
        "stale-plan-review.yaml",
        _review_semantics(_candidate(workspace)),
    )

    with pytest.raises(SystemExit, match="authority.*identity.*stale"):
        review_runtime.cmd_write_implementation_review(
            _args(
                workspace,
                id="review-stale-plan",
                plan_id="plan-stage5",
                task_id="task-stage5",
                source_root=str(workspace),
                content_file=str(content),
            )
        )

    assert not list(workspace.rglob("review-stale-plan.implementation-review.yaml"))


def test_task_review_authority_ignores_unrelated_task_content(
    workspace: Path, tmp_path: Path,
) -> None:
    _write_stage5_plan_tree(workspace)
    _write_peer_task(workspace, symbol="before")
    authority = _task_authority(workspace)

    _write_peer_task(workspace, symbol="after")

    content = _write_yaml(
        tmp_path,
        "unrelated-repair-review.yaml",
        _review_semantics(_candidate(workspace), authority_identity=authority),
    )
    review_runtime.cmd_write_implementation_review(
        _args(
            workspace,
            id="review-unrelated-repair",
            plan_id="plan-stage5",
            task_id="task-stage5",
            source_root=str(workspace),
            content_file=str(content),
        )
    )
    assert next(workspace.rglob("review-unrelated-repair.implementation-review.yaml"))


def test_task_review_authority_includes_dependency_closure(
    workspace: Path, tmp_path: Path,
) -> None:
    _write_stage5_plan_tree(workspace)
    _write_peer_task(workspace, symbol="before")
    _set_primary_dependencies(workspace, ["task-peer"])
    authority = _task_authority(workspace)

    _write_peer_task(workspace, symbol="after")

    content = _write_yaml(
        tmp_path,
        "stale-dependency-review.yaml",
        _review_semantics(_candidate(workspace), authority_identity=authority),
    )
    with pytest.raises(SystemExit, match="authority.*identity.*stale"):
        review_runtime.cmd_write_implementation_review(
            _args(
                workspace,
                id="review-stale-dependency",
                plan_id="plan-stage5",
                task_id="task-stage5",
                source_root=str(workspace),
                content_file=str(content),
            )
        )
    assert not list(workspace.rglob("review-stale-dependency.implementation-review.yaml"))


def test_task_review_authority_includes_dependency_specification_sources(
    workspace: Path,
) -> None:
    _write_stage5_plan_tree(workspace)
    _write_peer_task(workspace)
    _set_primary_dependencies(workspace, ["task-peer"])
    authority = _task_authority(workspace)
    record = read_artifact(
        CATALOG, "specification", {"workspace_root": workspace},
        identity="spec-stage5", state="active",
    )
    body = str(record["body"]).replace(
        "Implement peer behavior.", "Implement corrected peer behavior."
    )
    write_artifact(
        CATALOG, "specification", {"workspace_root": workspace},
        record["data"], state="active", body=body,
    )

    assert _task_authority(workspace) != authority


def test_finalization_identity_retains_archived_accepted_dependency(workspace: Path) -> None:
    _write_stage5_plan_tree(workspace)
    _write_peer_task(workspace)
    _set_primary_dependencies(workspace, ["task-peer"])
    accepted = {
        "artifact_type": "accepted-task-result", "schema_version": 1,
        "id": "accepted-peer", "plan_id": "plan-stage5", "task_id": "task-peer",
        "product_identity": {"kind": "worktree", "sha256": "1" * 64}, "product_sha256": "1" * 64,
        "executor_result": {"id": "result-peer", "sha256": "2" * 64}, "implementation_review": None,
        "validation_outcomes": [], "unresolved_material_defects": [],
        "knowledge_disposition": {"action": "none", "reason": "fixture"}, "knowledge_action": "none",
        "date_created": "2026-09-20", "last_updated": "2026-09-20",
    }
    anchors = {"workspace_root": workspace}
    write_artifact(CATALOG, "accepted-task-result", anchors, accepted, state="active", bindings={"plan": "plan-stage5", "task": "task-peer"})
    current = _task_authority(workspace)
    artifact_store.transition_artifact(CATALOG, "accepted-task-result", anchors, identity="accepted-peer", current_state="active", target_state="archived", bindings={"plan": "plan-stage5", "task": "task-peer"})
    artifact_store.transition_artifact(CATALOG, "task", anchors, identity="task-peer", current_state="active", target_state="archived", bindings={"plan": "plan-stage5", "phase": "phase-stage5"})
    assert review_identity.canonical_task_authority_identity(workspace, "plan-stage5", "task-stage5", finalization=True) == current
    with pytest.raises((SystemExit, FileNotFoundError)):
        _task_authority(workspace)


def test_task_review_authority_ignores_unreferenced_specification_content(
    workspace: Path,
) -> None:
    _write_stage5_plan_tree(workspace)
    authority = _task_authority(workspace)
    record = read_artifact(
        CATALOG, "specification", {"workspace_root": workspace},
        identity="spec-stage5", state="active",
    )
    write_artifact(
        CATALOG, "specification", {"workspace_root": workspace},
        record["data"], state="active",
        body=str(record["body"]) + "\n- **REQ-090:** Clarify unrelated behavior.\n",
    )

    assert _task_authority(workspace) == authority


def test_task_review_authority_includes_referenced_specification_content(
    workspace: Path,
) -> None:
    _write_stage5_plan_tree(workspace)
    authority = _task_authority(workspace)
    record = read_artifact(
        CATALOG, "specification", {"workspace_root": workspace},
        identity="spec-stage5", state="active",
    )
    body = str(record["body"]).replace(
        "Complete Stage 5 finalization.",
        "Complete Stage 5 finalization with corrected semantics.",
    )
    write_artifact(
        CATALOG, "specification", {"workspace_root": workspace},
        record["data"], state="active", body=body,
    )

    assert _task_authority(workspace) != authority


def test_task_review_authority_includes_global_specification_decision(
    workspace: Path,
) -> None:
    _write_stage5_plan_tree(workspace)
    authority = _task_authority(workspace)
    record = read_artifact(
        CATALOG, "specification", {"workspace_root": workspace},
        identity="spec-stage5", state="active",
    )
    body = str(record["body"]).replace(
        "Use the direct implementation-review authority model globally.",
        "Use the corrected implementation-review authority model globally.",
    )
    write_artifact(
        CATALOG, "specification", {"workspace_root": workspace},
        record["data"], state="active", body=body,
    )

    assert _task_authority(workspace) != authority


def test_task_review_authority_ignores_unrelated_phase_membership(
    workspace: Path,
) -> None:
    _write_stage5_plan_tree(workspace)
    authority = _task_authority(workspace)

    _write_peer_task(workspace)

    assert _task_authority(workspace) == authority


def test_task_review_authority_ignores_unrelated_root_allocations(
    workspace: Path,
) -> None:
    _write_stage5_plan_tree(workspace)
    _write_peer_task(workspace)
    authority = _task_authority(workspace)
    anchors = {"workspace_root": workspace}
    plan = dict(read_artifact(
        CATALOG, "root-plan", anchors, identity="plan-stage5", state="active",
        bindings={"source_spec": "spec-stage5"},
    )["data"])
    plan["authority"]["aliases"]["DEC-090"] = "Changed unrelated optional policy."
    plan["strategy"]["production_owners"]["peer"] = "task-peer"
    plan["dependency_graph"]["task-peer"] = ["task-stage5"]
    plan["source_coverage"].append({
        "source_id": "REQ-010", "obligation_kind": "requirement",
        "task_ids": ["task-peer"],
    })
    write_artifact(
        CATALOG, "root-plan", anchors, plan, state="active",
        bindings={"source_spec": "spec-stage5"},
    )

    assert _task_authority(workspace) == authority


def test_task_review_authority_includes_shared_ownership_records(
    workspace: Path,
) -> None:
    _write_stage5_plan_tree(workspace)
    _write_peer_task(workspace)
    authority = _task_authority(workspace)
    peer = dict(read_artifact(
        CATALOG, "task", {"workspace_root": workspace}, identity="task-peer",
        state="active", bindings={"plan": "plan-stage5", "phase": "phase-stage5"},
    )["data"])
    peer["target_files"] = ["src/current.py"]
    write_artifact(
        CATALOG, "task", {"workspace_root": workspace}, peer, state="active",
        bindings={"plan": "plan-stage5", "phase": "phase-stage5"},
    )

    assert _task_authority(workspace) != authority


@pytest.mark.parametrize("section", ["source_coverage", "validation_strategy"])
def test_task_authority_ignores_other_task_allocation_in_same_phase(
    workspace: Path, section: str,
) -> None:
    _write_stage5_plan_tree(workspace)
    _write_peer_task(workspace)
    anchors = {"workspace_root": workspace}
    plan = dict(read_artifact(
        CATALOG, "root-plan", anchors, identity="plan-stage5", state="active",
        bindings={"source_spec": "spec-stage5"},
    )["data"])
    allocation = {
        "source_id": "REQ-010", "task_ids": ["task-peer"],
        "phase_ids": ["phase-stage5"],
    }
    allocation.update(
        {"obligation_kind": "requirement"} if section == "source_coverage"
        else {"id": "VAL-001", "kind": "process"}
    )
    plan[section].append(allocation)
    write_artifact(CATALOG, "root-plan", anchors, plan, state="active",
                   bindings={"source_spec": "spec-stage5"})
    authority = _task_authority(workspace)

    allocation["source_id"] = "DEC-090"
    write_artifact(CATALOG, "root-plan", anchors, plan, state="active",
                   bindings={"source_spec": "spec-stage5"})

    assert _task_authority(workspace) == authority


@pytest.mark.parametrize("selector", ["task_ids", "phase_ids"])
def test_task_authority_includes_applicable_root_allocation(
    workspace: Path, selector: str,
) -> None:
    _write_stage5_plan_tree(workspace)
    anchors = {"workspace_root": workspace}
    plan = dict(read_artifact(
        CATALOG, "root-plan", anchors, identity="plan-stage5", state="active",
        bindings={"source_spec": "spec-stage5"},
    )["data"])
    plan["source_coverage"].append({
        "source_id": "REQ-010", "obligation_kind": "requirement",
        selector: ["task-stage5" if selector == "task_ids" else "phase-stage5"],
    })
    write_artifact(CATALOG, "root-plan", anchors, plan, state="active",
                   bindings={"source_spec": "spec-stage5"})
    authority = _task_authority(workspace)
    plan["source_coverage"][-1]["source_id"] = "DEC-090"
    write_artifact(CATALOG, "root-plan", anchors, plan, state="active",
                   bindings={"source_spec": "spec-stage5"})
    assert _task_authority(workspace) != authority


def test_task_authority_ignores_successor_added_to_shared_allocation(workspace: Path) -> None:
    _write_stage5_plan_tree(workspace)
    _write_peer_task(workspace)
    authority = _task_authority(workspace)
    anchors = {"workspace_root": workspace}
    plan = dict(read_artifact(
        CATALOG, "root-plan", anchors, identity="plan-stage5", state="active",
        bindings={"source_spec": "spec-stage5"},
    )["data"])
    plan["source_coverage"][0]["task_ids"].append("task-peer")
    write_artifact(CATALOG, "root-plan", anchors, plan, state="active",
                   bindings={"source_spec": "spec-stage5"})
    assert _task_authority(workspace) == authority


@pytest.mark.parametrize("allocated_task", ["task-stage5", "task-peer"])
def test_task_authority_phase_validation_uses_explicit_task_allocation(
    workspace: Path, allocated_task: str,
) -> None:
    _write_stage5_plan_tree(workspace)
    _write_peer_task(workspace)
    anchors = {"workspace_root": workspace}
    phase = dict(read_artifact(
        CATALOG, "phase", anchors, identity="phase-stage5", state="active",
        bindings={"plan": "plan-stage5"},
    )["data"])
    row = {"id": "VAL-001", "source_ids": ["REQ-009"],
           "task_ids": [allocated_task], "expected": "first"}
    phase["validation"].append(row)
    write_artifact(CATALOG, "phase", anchors, phase, state="active",
                   bindings={"plan": "plan-stage5"})
    authority = _task_authority(workspace)
    row["expected"] = "second"
    write_artifact(CATALOG, "phase", anchors, phase, state="active",
                   bindings={"plan": "plan-stage5"})
    assert (_task_authority(workspace) == authority) == (allocated_task == "task-peer")


def test_task_authority_projects_only_applicable_phase_validation_members(workspace: Path) -> None:
    _write_stage5_plan_tree(workspace)
    _write_peer_task(workspace)
    anchors = {"workspace_root": workspace}
    phase = dict(read_artifact(
        CATALOG, "phase", anchors, identity="phase-stage5", state="active",
        bindings={"plan": "plan-stage5"},
    )["data"])
    row = {"id": "VAL-001", "task_ids": ["task-stage5"]}
    phase["validation"].append(row)
    write_artifact(CATALOG, "phase", anchors, phase, state="active",
                   bindings={"plan": "plan-stage5"})
    authority = _task_authority(workspace)
    row["task_ids"].append("task-peer")
    write_artifact(CATALOG, "phase", anchors, phase, state="active",
                   bindings={"plan": "plan-stage5"})
    assert _task_authority(workspace) == authority


def test_task_authority_does_not_promote_peer_with_only_shared_source(workspace: Path) -> None:
    _write_stage5_plan_tree(workspace)
    authority = _task_authority(workspace)
    _write_peer_task(workspace)
    anchors = {"workspace_root": workspace}
    peer = dict(read_artifact(
        CATALOG, "task", anchors, identity="task-peer", state="active",
        bindings={"plan": "plan-stage5", "phase": "phase-stage5"},
    )["data"])
    peer["source_ids"].append("REQ-009")
    write_artifact(CATALOG, "task", anchors, peer, state="active",
                   bindings={"plan": "plan-stage5", "phase": "phase-stage5"})
    assert _task_authority(workspace) == authority


def test_task_review_authority_ignores_shared_interface_peer_specification_sources(
    workspace: Path,
) -> None:
    _write_stage5_plan_tree(workspace)
    _write_peer_task(workspace)
    anchors = {"workspace_root": workspace}
    primary = dict(read_artifact(
        CATALOG, "task", anchors, identity="task-stage5", state="active",
        bindings={"plan": "plan-stage5", "phase": "phase-stage5"},
    )["data"])
    peer = dict(read_artifact(
        CATALOG, "task", anchors, identity="task-peer", state="active",
        bindings={"plan": "plan-stage5", "phase": "phase-stage5"},
    )["data"])
    primary["interfaces"] = {
        "consumes": [], "produces": ["shared-api"], "external_targets": [],
    }
    peer["interfaces"] = {
        "consumes": ["shared-api"], "produces": [], "external_targets": [],
    }
    write_artifact(
        CATALOG, "task", anchors, primary, state="active",
        bindings={"plan": "plan-stage5", "phase": "phase-stage5"},
    )
    write_artifact(
        CATALOG, "task", anchors, peer, state="active",
        bindings={"plan": "plan-stage5", "phase": "phase-stage5"},
    )
    authority = _task_authority(workspace)
    specification = read_artifact(
        CATALOG, "specification", anchors, identity="spec-stage5", state="active",
    )
    body = str(specification["body"]).replace(
        "Implement peer behavior.", "Implement corrected peer behavior."
    )
    write_artifact(
        CATALOG, "specification", anchors, specification["data"],
        state="active", body=body,
    )

    assert _task_authority(workspace) == authority

    peer["interfaces"]["consumes"] = []
    write_artifact(CATALOG, "task", anchors, peer, state="active",
                   bindings={"plan": "plan-stage5", "phase": "phase-stage5"})
    assert _task_authority(workspace) != authority


def test_task_authority_projects_only_connected_peer_fields(workspace: Path) -> None:
    _write_stage5_plan_tree(workspace)
    _write_peer_task(workspace)
    anchors = {"workspace_root": workspace}
    peer = dict(read_artifact(
        CATALOG, "task", anchors, identity="task-peer", state="active",
        bindings={"plan": "plan-stage5", "phase": "phase-stage5"},
    )["data"])
    peer["target_files"] = ["src/current.py", "src/peer.py"]
    peer["source_ids"].append("REQ-009")
    write_artifact(CATALOG, "task", anchors, peer, state="active",
                   bindings={"plan": "plan-stage5", "phase": "phase-stage5"})
    authority = _task_authority(workspace)
    peer["target_files"].append("src/private.py")
    peer["source_ids"].append("DEC-090")
    peer["interfaces"]["produces"].append("private-api")
    write_artifact(CATALOG, "task", anchors, peer, state="active",
                   bindings={"plan": "plan-stage5", "phase": "phase-stage5"})
    assert _task_authority(workspace) == authority


def test_unrelated_successor_amendment_preserves_review_and_acceptance_bytes(workspace: Path) -> None:
    _write_finalization_case(workspace)
    _write_peer_task(workspace)
    anchors = {"workspace_root": workspace}
    authority = _task_authority(workspace)
    review = dict(read_artifact(
        CATALOG, "implementation-review", anchors, identity="review-stage5",
        state="active", bindings={"plan": "plan-stage5", "task": "task-stage5"},
    )["data"])
    review.update(schema_version=3, authority_identity=authority)
    review_record = write_artifact(CATALOG, "implementation-review", anchors, review,
                                  state="active", bindings={"plan": "plan-stage5", "task": "task-stage5"})
    accepted = dict(read_artifact(
        CATALOG, "accepted-task-result", anchors, identity="accepted-stage5",
        state="active", bindings={"plan": "plan-stage5", "task": "task-stage5"},
    )["data"])
    accepted.update(schema_version=3, authority_identity=authority,
                    implementation_review={"id": "review-stage5", "sha256": review_record["digest"]})
    accepted_record = write_artifact(CATALOG, "accepted-task-result", anchors, accepted,
                                    state="active", bindings={"plan": "plan-stage5", "task": "task-stage5"})
    before = {Path(record["path"]): Path(record["path"]).read_bytes()
              for record in (review_record, accepted_record)}
    plan = dict(read_artifact(
        CATALOG, "root-plan", anchors, identity="plan-stage5", state="active",
        bindings={"source_spec": "spec-stage5"},
    )["data"])
    plan["source_coverage"].append({
        "source_id": "REQ-010", "obligation_kind": "requirement",
        "task_ids": ["task-peer"], "phase_ids": ["phase-stage5"],
    })
    write_artifact(CATALOG, "root-plan", anchors, plan, state="active",
                   bindings={"source_spec": "spec-stage5"})

    review_runtime._validate_review_authority(
        _args(workspace, plan_id="plan-stage5", task_id="task-stage5"), review
    )
    assert _task_authority(workspace) == accepted["authority_identity"]
    assert all(path.read_bytes() == content for path, content in before.items())


def test_task_review_authority_includes_accepted_dependency_result(
    workspace: Path,
) -> None:
    _write_stage5_plan_tree(workspace)
    _write_peer_task(workspace)
    _set_primary_dependencies(workspace, ["task-peer"])
    authority = _task_authority(workspace)
    accepted = {
        "artifact_type": "accepted-task-result", "schema_version": 1,
        "id": "accepted-peer", "plan_id": "plan-stage5", "task_id": "task-peer",
        "product_identity": {"kind": "worktree", "sha256": "1" * 64},
        "product_sha256": "1" * 64,
        "executor_result": {"id": "result-peer", "sha256": "2" * 64},
        "implementation_review": None, "validation_outcomes": [],
        "unresolved_material_defects": [],
        "knowledge_disposition": {"action": "none", "reason": "No durable update."},
        "knowledge_action": "none", "date_created": "2026-09-20", "last_updated": "2026-09-20",
    }
    write_artifact(
        CATALOG, "accepted-task-result", {"workspace_root": workspace}, accepted,
        state="active", bindings={"plan": "plan-stage5", "task": "task-peer"},
    )

    assert _task_authority(workspace) != authority


def test_accepted_result_enforces_canonical_task_review_requirement_before_write(
    workspace: Path, tmp_path: Path,
) -> None:
    _write_finalization_case(workspace, review_required=True, review_reference="none")
    executor_path = next(workspace.rglob("result-stage5.executor-result.yaml"))
    candidate = _candidate(workspace)
    content = _write_yaml(
        tmp_path,
        "missing-required-review.yaml",
        {
            "product_identity": {"kind": "worktree", "sha256": candidate["sha256"]},
            "executor_result": {
                "id": "result-stage5",
                "sha256": hashlib.sha256(executor_path.read_bytes()).hexdigest(),
            },
            "implementation_review": None,
            "validation_outcomes": [],
            "unresolved_material_defects": [],
            "knowledge_disposition": {"action": "none", "reason": "No durable update."},
        },
    )

    with pytest.raises(SystemExit, match="requires an implementation review"):
        review_runtime.cmd_write_accepted_task_result(
            _args(
                workspace,
                id="accepted-missing-review",
                plan_id="plan-stage5",
                task_id="task-stage5",
                content_file=str(content),
            )
        )

    assert not list(workspace.rglob("accepted-missing-review.accepted-task-result.yaml"))


def test_final_review_writer_rejects_stale_plan_tree_identity_before_write(
    workspace: Path, tmp_path: Path,
) -> None:
    _write_finalization_case(workspace)
    stored = next(workspace.rglob("final-stage5.final-workflow-review.yaml"))
    semantic = yaml.safe_load(stored.read_text(encoding="utf-8"))
    for field in review_runtime.CURRENT_STRUCTURAL_FIELDS:
        semantic.pop(field, None)
    semantic.setdefault("semantic_model_disposition", {"disposition": "not-needed", "rationale": "Test fixture"})
    semantic["plan_identity"] = {"id": "plan-stage5", "sha256": "0" * 64}
    content = _write_yaml(tmp_path, "stale-final-review.yaml", semantic)

    with pytest.raises(SystemExit, match="plan.*identity.*stale"):
        review_runtime.cmd_write_final_workflow_review(
            _args(
                workspace,
                id="final-stale-plan",
                plan_id="plan-stage5",
                content_file=str(content),
            )
        )

    assert not list(workspace.rglob("final-stale-plan.final-workflow-review.yaml"))


@pytest.mark.parametrize("version", [2, 3])
def test_final_review_rejects_stale_current_accepted_task_authority(
    workspace: Path, version: int,
) -> None:
    _write_finalization_case(
        workspace, review_required=False, review_reference="none"
    )
    anchors = {"workspace_root": workspace}
    accepted_record = read_artifact(
        CATALOG, "accepted-task-result", anchors, identity="accepted-stage5",
        state="active", bindings={"plan": "plan-stage5", "task": "task-stage5"},
    )
    accepted = dict(accepted_record["data"])
    accepted["schema_version"] = version
    accepted["authority_identity"] = _task_authority(workspace)
    accepted_written = write_artifact(
        CATALOG, "accepted-task-result", anchors, accepted, state="active",
        bindings={"plan": "plan-stage5", "task": "task-stage5"},
    )

    task = dict(read_artifact(
        CATALOG, "task", anchors, identity="task-stage5", state="active",
        bindings={"plan": "plan-stage5", "phase": "phase-stage5"},
    )["data"])
    task["steps"] = [*task["steps"], "changed after acceptance"]
    write_artifact(
        CATALOG, "task", anchors, task, state="active",
        bindings={"plan": "plan-stage5", "phase": "phase-stage5"},
    )
    final = dict(read_artifact(
        CATALOG, "final-workflow-review", anchors, identity="final-stage5",
        state="active", bindings={"plan": "plan-stage5"},
    )["data"])
    final["plan_identity"] = review_identity.canonical_plan_tree_identity(
        workspace, "plan-stage5"
    )
    final["accepted_results"] = [{
        "id": "accepted-stage5", "task_id": "task-stage5",
        "sha256": accepted_written["digest"],
    }]

    with pytest.raises(SystemExit, match="Accepted task result authority is stale"):
        review_runtime.validate_final_workflow_chain(
            _args(workspace, plan_id="plan-stage5"), final
        )


@pytest.mark.parametrize("version", [2, 3])
def test_final_review_preserves_current_acceptance_after_unrelated_specification_change(
    workspace: Path, version: int,
) -> None:
    _write_finalization_case(
        workspace, review_required=False, review_reference="none"
    )
    anchors = {"workspace_root": workspace}
    accepted_record = read_artifact(
        CATALOG, "accepted-task-result", anchors, identity="accepted-stage5",
        state="active", bindings={"plan": "plan-stage5", "task": "task-stage5"},
    )
    accepted = dict(accepted_record["data"])
    accepted["schema_version"] = version
    accepted["authority_identity"] = _task_authority(workspace)
    accepted_written = write_artifact(
        CATALOG, "accepted-task-result", anchors, accepted, state="active",
        bindings={"plan": "plan-stage5", "task": "task-stage5"},
    )
    specification = read_artifact(
        CATALOG, "specification", anchors, identity="spec-stage5", state="active",
    )
    write_artifact(
        CATALOG, "specification", anchors, specification["data"], state="active",
        body=str(specification["body"]) + "\n- **REQ-090:** Unrelated behavior.\n",
    )
    final = dict(read_artifact(
        CATALOG, "final-workflow-review", anchors, identity="final-stage5",
        state="active", bindings={"plan": "plan-stage5"},
    )["data"])
    final["accepted_results"] = [{
        "id": "accepted-stage5", "task_id": "task-stage5",
        "sha256": accepted_written["digest"],
    }]

    assert _task_authority(workspace) == accepted["authority_identity"]
    final["plan_identity"] = review_identity.canonical_plan_tree_identity(workspace, "plan-stage5")

    review_runtime.validate_final_workflow_chain(
        _args(workspace, plan_id="plan-stage5"), final
    )


def _write_finalization_case(
    workspace: Path,
    *,
    review_required: bool = True,
    review_reference: str = "valid",
) -> None:
    anchors = {"workspace_root": workspace}
    today = "2026-09-20"
    plan_identity = _write_stage5_plan_tree(
        workspace, review_required=review_required
    )

    candidate = _candidate(workspace)
    review_written = None
    if review_reference == "valid":
        review = {
            **_review_semantics(candidate, authority_identity=_task_authority(workspace)), "artifact_type": "implementation-review", "schema_version": 3,
            "id": "review-stage5", "plan_id": "plan-stage5", "task_id": "task-stage5",
            "target_sha256": candidate["sha256"], "date_created": today, "last_updated": today,
        }
        review_written = write_artifact(CATALOG, "implementation-review", anchors, review, state="active", bindings={"plan": "plan-stage5", "task": "task-stage5"})
    executor = {
        **_executor_semantics(), "artifact_type": "executor-result", "schema_version": 2,
        "id": "result-stage5", "plan_id": "plan-stage5", "phase_id": "phase-stage5",
        "task_id": "task-stage5", "date_created": today, "last_updated": today,
    }
    executor_written = write_artifact(CATALOG, "executor-result", anchors, executor, state="active", bindings={"plan": "plan-stage5", "task": "task-stage5"})
    accepted = {
        "artifact_type": "accepted-task-result", "schema_version": 1, "id": "accepted-stage5",
        "plan_id": "plan-stage5", "task_id": "task-stage5",
        "product_identity": {"kind": "worktree", "sha256": candidate["sha256"]}, "product_sha256": candidate["sha256"],
        "executor_result": {"id": "result-stage5", "sha256": executor_written["digest"]},
        "implementation_review": (
            {"id": "review-stage5", "sha256": review_written["digest"]}
            if review_written is not None
            else ({"id": "review-missing", "sha256": "f" * 64} if review_reference == "invalid" else None)
        ),
        "validation_outcomes": [], "unresolved_material_defects": [],
        "knowledge_disposition": {"action": "none", "reason": "No durable update."}, "knowledge_action": "none",
        "date_created": today, "last_updated": today,
    }
    accepted_written = write_artifact(CATALOG, "accepted-task-result", anchors, accepted, state="active", bindings={"plan": "plan-stage5", "task": "task-stage5"})
    head = subprocess.run(["git", "-C", str(workspace), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    final = {
        "artifact_type": "final-workflow-review", "schema_version": 1, "id": "final-stage5", "plan_id": "plan-stage5",
        "specification_id": "spec-stage5", "plan_identity": plan_identity,
        "candidate_identity": {"kind": "worktree", "sha256": candidate["sha256"]}, "target_sha256": candidate["sha256"],
        "coverage": {"planned": 1, "accepted": 1, "missing": []},
        "accepted_results": [{"id": "accepted-stage5", "task_id": "task-stage5", "sha256": accepted_written["digest"]}],
        "accepted_reviews": (
            [{"id": "review-stage5", "sha256": review_written["digest"]}]
            if review_written is not None
            else ([{"id": "review-missing", "sha256": "f" * 64}] if review_reference == "invalid" else [])
        ),
        "test_outcomes": [], "unresolved_material_defects": [],
        "knowledge_disposition": {"action": "none", "reason": "No durable update."},
        "knowledge_return": {"status": "not-needed", "reference": None},
        "repository_finalization": {"repositories": [{"repository_id": "source", "root": str(workspace), "head": head}]},
        "verdict": "accept", "archive_ready": True, "reasons": ["Mechanically ready."],
        "date_created": today, "last_updated": today,
    }
    write_artifact(CATALOG, "final-workflow-review", anchors, final, state="active", bindings={"plan": "plan-stage5"})


def test_finalize_reviewed_plan_verifies_references_clean_git_and_archives(
    workspace: Path,
) -> None:
    _write_finalization_case(workspace)

    dirty = workspace / "untracked.txt"
    dirty.write_text("dirty\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="not exact and clean"):
        plans.cmd_finalize_reviewed_plan(_args(workspace, plan_id="plan-stage5", final_review_id="final-stage5"))
    dirty.unlink()
    plans.cmd_finalize_reviewed_plan(_args(workspace, plan_id="plan-stage5", final_review_id="final-stage5"))
    assert list((workspace / ".work-bundle/orchestration/plan/archived").rglob("*.plan.yaml"))
    assert list((workspace / ".work-bundle/orchestration/review/final/archived").rglob("*.final-workflow-review.yaml"))


def test_finalizer_preserves_specification_and_all_plan_evidence(workspace: Path) -> None:
    _write_finalization_case(workspace)
    anchors = {"workspace_root": workspace}
    original = read_artifact(CATALOG, "executor-result", anchors, identity="result-stage5",
                             state="active", bindings={"plan": "plan-stage5", "task": "task-stage5"})
    earlier = {**original["data"], "id": "result-earlier-attempt"}
    write_artifact(CATALOG, "executor-result", anchors, earlier, state="superseded",
                   bindings={"plan": "plan-stage5", "task": "task-stage5"})
    spec = read_artifact(CATALOG, "specification", anchors, identity="spec-stage5", state="active")
    foreign = {**spec["data"], "id": "spec-pending-other"}
    write_artifact(CATALOG, "specification", anchors, foreign, state="active", body=spec["body"])
    root = workspace / ".work-bundle/orchestration"
    before = {path.relative_to(root): path.read_bytes() for path in root.rglob("*")
              if path.is_file() and path.suffix != ".jsonl"}

    plans.cmd_finalize_reviewed_plan(_args(workspace, plan_id="plan-stage5", final_review_id="final-stage5"))

    for path, content in before.items():
        if path.name == "spec-pending-other.spec.md":
            target = root / path
        else:
            parts = list(path.parts)
            parts = ["archived" if part in {"active", "superseded"} else part for part in parts]
            target = root.joinpath(*parts)
        assert target.is_file(), f"Missing retained archive: {target}"
        assert target.read_bytes() == content
    assert not (root / "spec/active/spec-stage5.spec.md").exists()


def test_finalizer_keeps_spec_consumed_by_another_active_plan(workspace: Path) -> None:
    _write_finalization_case(workspace)
    anchors = {"workspace_root": workspace}
    plan = read_artifact(CATALOG, "root-plan", anchors, identity="plan-stage5", state="active",
                         bindings={"source_spec": "spec-stage5"})
    write_artifact(CATALOG, "root-plan", anchors, {**plan["data"], "id": "plan-pending"},
                   state="active", bindings={"source_spec": "spec-stage5"})
    plans.cmd_finalize_reviewed_plan(_args(workspace, plan_id="plan-stage5", final_review_id="final-stage5"))
    assert Path(plan["path"]).exists() is False
    assert (workspace / ".work-bundle/orchestration/spec/active/spec-stage5.spec.md").is_file()
    assert (workspace / ".work-bundle/orchestration/plan/active/plan-pending.plan.yaml").is_file()


@pytest.mark.parametrize("status", ["completed", "active"])
def test_full_finalizer_respects_light_consumer_disposition(workspace: Path, monkeypatch, status) -> None:
    _write_finalization_case(workspace)
    data = {"artifact_type": "task-plan", "schema_version": 3, "id": "task-plan-peer",
            "project": "test", "title": "Light peer", "source_spec_id": "spec-stage5", "status": status,
            "date_created": "2026-10-26", "last_updated": "2026-10-26",
            "goal": "Light peer bounded check",
            "methodology": {"method": "direct", "capabilities": []},
            "scope": {"read": ["src/"], "write": ["src/"], "effects": ["Fixture"]},
            "steps": [{"id": "step-1", "summary": "Execute light peer"}],
            "essential_checks": ["pytest -q"],
            "outcome": ({"summary": "Observed result", "validation_outcomes": [],
                         "controller_assessment": "Completed", "knowledge_disposition": "none"}
                        if status == "completed" else None)}
    light = write_artifact(plans.CATALOG_PATH, "task-plan", {"workspace_root": workspace}, data,
                           state="active", body=None, bindings={"source_spec": "spec-stage5"})
    original = Path(light["path"]).read_bytes()
    native = artifact_store.transition_artifact
    moved = []
    def transition(*args, **kwargs):
        moved.append(args[1])
        return native(*args, **kwargs)
    monkeypatch.setattr(plan_finalization, "transition_artifact", transition)
    plans.cmd_finalize_reviewed_plan(_args(workspace, plan_id="plan-stage5", final_review_id="final-stage5"))
    root = workspace / ".work-bundle/orchestration"
    assert (root / "plan/archived/plan-stage5.plan.yaml").is_file()
    if status == "active":
        assert Path(light["path"]).read_bytes() == original
        assert (root / "spec/active/spec-stage5.spec.md").is_file()
        assert "specification" not in moved and "task-plan" not in moved
    else:
        assert moved[-2:] == ["task-plan", "specification"]
        assert (root / "plan/archived/task-plan-peer.task-plan.yaml").read_bytes() == original
        assert (root / "spec/archived/spec-stage5.spec.md").is_file()


def test_specification_archive_refuses_active_plan_before_movement(workspace: Path) -> None:
    _write_finalization_case(workspace)
    root = workspace / ".work-bundle/orchestration"
    before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
    with pytest.raises(SystemExit, match="active plan consumes"):
        artifact_store.transition_artifact(CATALOG, "specification", {"workspace_root": workspace},
                                           identity="spec-stage5", current_state="active", target_state="archived")
    assert all(path.read_bytes() == content for path, content in before.items())
    plans.cmd_finalize_reviewed_plan(_args(workspace, plan_id="plan-stage5", final_review_id="final-stage5"))
    assert (root / "spec/archived/spec-stage5.spec.md").is_file()


def test_finalizer_archive_collision_preserves_all_active_bytes(workspace: Path) -> None:
    _write_finalization_case(workspace)
    root = workspace / ".work-bundle/orchestration"
    source = root / "spec/active/spec-stage5.spec.md"
    target = root / "spec/archived/spec-stage5.spec.md"
    target.parent.mkdir(parents=True)
    target.write_bytes(source.read_bytes())
    before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
    with pytest.raises(SystemExit):
        plans.cmd_finalize_reviewed_plan(_args(workspace, plan_id="plan-stage5", final_review_id="final-stage5"))
    assert all(path.read_bytes() == content for path, content in before.items())


def _supersede_for_archive(workspace: Path) -> None:
    plans.cmd_set_plan_status(_args(workspace, id='plan-stage5', status='superseded', kind=None))


def _archive_superseded(workspace: Path) -> None:
    args = dispatcher.build_parser().parse_args([
        'set-plan-status', '--workspace-root', str(workspace),
        '--id', 'plan-stage5', '--status', 'archived',
    ])
    plans.cmd_set_plan_status(args)


def test_superseded_archive_retains_incomplete_tree_and_all_evidence_before_spec(workspace: Path) -> None:
    _write_finalization_case(workspace)
    anchors = {'workspace_root': workspace}
    accepted = read_artifact(CATALOG, 'accepted-task-result', anchors, identity='accepted-stage5',
        state='active', bindings={'plan': 'plan-stage5', 'task': 'task-stage5'})
    # A retired attempt need not have accepted all tasks or produced final closure.
    final = read_artifact(CATALOG, 'final-workflow-review', anchors, identity='final-stage5',
        state='active', bindings={'plan': 'plan-stage5'})
    Path(final['path']).unlink()
    original = read_artifact(CATALOG, 'executor-result', anchors, identity='result-stage5',
        state='active', bindings={'plan': 'plan-stage5', 'task': 'task-stage5'})
    write_artifact(CATALOG, 'executor-result', anchors, {**original['data'], 'id': 'result-unaccepted'},
        state='superseded', bindings={'plan': 'plan-stage5', 'task': 'task-stage5'})
    _supersede_for_archive(workspace)
    root = workspace / '.work-bundle/orchestration'
    before = {path.relative_to(root): path.read_bytes() for path in root.rglob('*')
              if path.is_file() and path.suffix != '.jsonl'}
    with pytest.raises(SystemExit, match='active plan consumes'):
        artifact_store.transition_artifact(CATALOG, 'specification', anchors, identity='spec-stage5',
            current_state='active', target_state='archived')
    _archive_superseded(workspace)
    for path, content in before.items():
        target = root / path if path.name == 'spec-stage5.spec.md' else root.joinpath(
            *('archived' if part in {'active', 'superseded'} else part for part in path.parts))
        assert target.read_bytes() == content
    assert Path(str(accepted['path']).replace('/active/', '/archived/')).read_bytes() == before[
        Path(accepted['path']).relative_to(root)]
    assert not list((root / 'review/final').rglob('*.yaml'))
    _archive_superseded(workspace)  # Retention is idempotent, not new qualification.
    artifact_store.transition_artifact(CATALOG, 'specification', anchors, identity='spec-stage5',
        current_state='active', target_state='archived')
    assert (root / 'spec/archived/spec-stage5.spec.md').is_file()


@pytest.mark.parametrize('status', ['draft', 'verified'])
def test_plan_archive_refuses_nonterminal_plan_without_moving_records(workspace: Path, status: str) -> None:
    _write_finalization_case(workspace)
    if status == 'draft':
        plans.cmd_set_plan_status(_args(workspace, id='plan-stage5', status='draft', kind=None))
    root = workspace / '.work-bundle/orchestration'
    before = {path: path.read_bytes() for path in root.rglob('*') if path.is_file() and path.suffix != '.jsonl'}
    with pytest.raises(SystemExit, match='superseded'):
        _archive_superseded(workspace)
    assert all(path.read_bytes() == content for path, content in before.items())


def test_superseded_archive_collision_refuses_before_any_move(workspace: Path) -> None:
    _write_finalization_case(workspace)
    _supersede_for_archive(workspace)
    root = workspace / '.work-bundle/orchestration'
    source = root / 'review/implementation/active/plan-stage5/review-stage5.implementation-review.yaml'
    target = Path(str(source).replace('/active/', '/archived/'))
    target.parent.mkdir(parents=True)
    target.write_bytes(source.read_bytes())
    before = {path: path.read_bytes() for path in root.rglob('*') if path.is_file() and path.suffix != '.jsonl'}
    with pytest.raises(SystemExit):
        _archive_superseded(workspace)
    assert all(path.read_bytes() == content for path, content in before.items())


def test_superseded_archive_preserves_group_retention(workspace: Path) -> None:
    from test_orchestration_stage_lifecycle import _outline
    _write_finalization_case(workspace)
    _supersede_for_archive(workspace)
    write_artifact(artifact_store.CURRENT_CATALOG_PATH, 'outline-specification', {'workspace_root': workspace},
                   _outline(workspace), state='active', body=None)
    root = workspace / '.work-bundle/orchestration'
    before = {path: path.read_bytes() for path in root.rglob('*')
              if path.is_file() and path.suffix != '.jsonl'}
    with pytest.raises(SystemExit, match='outline'):
        _archive_superseded(workspace)
    assert all(path.read_bytes() == content for path, content in before.items())


def test_superseded_archive_refuses_foreign_repair_ownership(workspace: Path) -> None:
    from test_orchestration_stage_lifecycle import _binding
    _write_finalization_case(workspace)
    owner = _binding(workspace)
    repair = owner.record_failure('repairer', 'Current task repair')
    plans._persist_binding({'plan_id': 'plan-stage5', 'task_id': 'task-stage5',
                            'ownership': repair.to_dict()}, workspace)
    _supersede_for_archive(workspace)
    root = workspace / '.work-bundle/orchestration'
    before = {path: path.read_bytes() for path in root.rglob('*')
              if path.is_file() and path.suffix != '.jsonl'}
    with pytest.raises(SystemExit, match='cannot be safely released'):
        _archive_superseded(workspace)
    assert all(path.read_bytes() == content for path, content in before.items())


def test_superseded_archive_retries_remaining_members_after_partial_move(workspace: Path, monkeypatch) -> None:
    _write_finalization_case(workspace)
    _supersede_for_archive(workspace)
    root = workspace / '.work-bundle/orchestration'
    before = {path.relative_to(root): path.read_bytes() for path in root.rglob('*')
              if path.is_file() and path.suffix != '.jsonl'}
    original = artifact_store.transition_artifact
    calls = 0

    def fail_second(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError('Injected filesystem failure')
        return original(*args, **kwargs)

    monkeypatch.setattr(plan_finalization, 'transition_artifact', fail_second)
    with pytest.raises(SystemExit) as failure:
        _archive_superseded(workspace)
    assert json.loads(str(failure.value))['code'] == 'WB_FINALIZATION_PARTIAL_EFFECT'
    monkeypatch.setattr(plan_finalization, 'transition_artifact', original)
    _archive_superseded(workspace)
    for path, content in before.items():
        target = root / path if path.name == 'spec-stage5.spec.md' else root.joinpath(
            *('archived' if part == 'active' else part for part in path.parts))
        assert target.read_bytes() == content


def test_archived_finalizer_retry_does_not_requalify_later_source_or_spec(workspace: Path, capsys, monkeypatch) -> None:
    _write_finalization_case(workspace)
    anchors = {'workspace_root': workspace}
    plan = read_artifact(CATALOG, 'root-plan', anchors, identity='plan-stage5', state='active',
        bindings={'source_spec': 'spec-stage5'})
    write_artifact(CATALOG, 'root-plan', anchors, {**plan['data'], 'id': 'plan-pending'},
        state='active', bindings={'source_spec': 'spec-stage5'})
    args = _args(workspace, plan_id='plan-stage5', final_review_id='final-stage5')
    plans.cmd_finalize_reviewed_plan(args)
    root = workspace / '.work-bundle/orchestration'
    archived = {path: path.read_bytes() for path in root.rglob('*')
                if path.is_file() and 'archived' in path.parts and path.suffix != '.jsonl'}
    spec = read_artifact(CATALOG, 'specification', anchors, identity='spec-stage5', state='active')
    write_artifact(CATALOG, 'specification', anchors, spec['data'], state='active',
        body=spec['body'] + '\nLater independently governed requirements.\n')
    (workspace / 'src/current.py').write_text('later_source = True\n')
    spec_before = Path(spec['path']).read_bytes()
    plans.cmd_finalize_reviewed_plan(args)
    assert json.loads(capsys.readouterr().out.splitlines()[-1])['archived'] == 0
    assert Path(spec['path']).read_bytes() == spec_before
    assert all(path.read_bytes() == content for path, content in archived.items())
    with pytest.raises(SystemExit, match='active plan consumes'):
        artifact_store.transition_artifact(CATALOG, 'specification', anchors, identity='spec-stage5',
            current_state='active', target_state='archived')

    # A later owner may group the still-active spec; historical closure stays put.
    from test_orchestration_stage_lifecycle import _outline
    write_artifact(artifact_store.CURRENT_CATALOG_PATH, 'outline-specification', anchors, _outline(workspace),
                   state='active', body=None)
    import outlines
    monkeypatch.setattr(outlines, 'resolve_workspace_root', lambda _args: workspace)
    plans.cmd_finalize_reviewed_plan(args)
    assert json.loads(capsys.readouterr().out)['archived'] == 0
    assert Path(spec['path']).read_bytes() == spec_before
    assert all(path.read_bytes() == content for path, content in archived.items())


def test_archive_task_plan_moves_without_rewriting_and_refuses_collision(workspace: Path, monkeypatch) -> None:
    import task_plans
    monkeypatch.setattr(task_plans, "resolve_workspace_root", lambda _args: workspace)
    data = {"artifact_type": "task-plan", "schema_version": 3, "id": "task-plan-bounded",
            "project": "test", "title": "Settled work", "source_spec_id": None, "status": "stopped",
            "date_created": "2026-10-26", "last_updated": "2026-10-26",
            "goal": "Settled work",
            "methodology": {"method": "direct", "capabilities": []},
            "scope": {"read": ["src/"], "write": ["src/"], "effects": ["Fixture"]},
            "steps": [{"id": "step-1", "summary": "Observed result"}],
            "essential_checks": ["pytest -q"],
            "outcome": {"summary": "Observed result", "validation_outcomes": [],
                        "controller_assessment": "Stopped", "knowledge_disposition": "none"}}
    created = write_artifact(plans.CATALOG_PATH, "task-plan", {"workspace_root": workspace}, data,
                             state="active", body=None)
    source = Path(created["path"])
    content = source.read_bytes()
    args = dispatcher.build_parser().parse_args(["archive-task-plan", "--id", data["id"]])
    args.func(args)
    target = Path(str(source).replace("/active/", "/archived/"))
    assert not source.exists() and target.read_bytes() == content
    args.func(args)
    source.write_bytes(content + b"A different pending plan\n")
    with pytest.raises(SystemExit):
        args.func(args)
    assert source.read_bytes() == content + b"A different pending plan\n"
    assert target.read_bytes() == content


def test_finalizer_rejects_plan_tree_change_after_final_review(
    workspace: Path,
) -> None:
    _write_finalization_case(workspace)
    task_path = next(workspace.rglob("task-stage5.task.yaml"))
    task = yaml.safe_load(task_path.read_text(encoding="utf-8"))
    task["steps"].append("changed after review")
    write_artifact(
        CATALOG,
        "task",
        {"workspace_root": workspace},
        task,
        state="active",
        bindings={"plan": "plan-stage5", "phase": "phase-stage5"},
    )

    with pytest.raises(SystemExit, match="plan/specification identity is stale"):
        plans.cmd_finalize_reviewed_plan(
            _args(workspace, plan_id="plan-stage5", final_review_id="final-stage5")
        )

    assert list(
        (workspace / ".work-bundle/orchestration/plan/active").rglob("*.plan.yaml")
    )


def test_finalize_reviewed_plan_allows_null_review_when_task_does_not_require_it(
    workspace: Path,
) -> None:
    _write_finalization_case(
        workspace, review_required=False, review_reference="none"
    )

    plans.cmd_finalize_reviewed_plan(
        _args(workspace, plan_id="plan-stage5", final_review_id="final-stage5")
    )

    assert list(
        (workspace / ".work-bundle/orchestration/plan/archived").rglob("*.plan.yaml")
    )


def _plan_integrated_review_reference(
    workspace: Path, *, scope: str = "integrated", stale: str | None = None,
) -> dict[str, str]:
    anchors = {"workspace_root": workspace}
    candidate = _candidate(workspace)
    review = {
        **_review_semantics(
            candidate,
            authority_identity=review_identity.canonical_plan_tree_identity(
                workspace, "plan-stage5"
            ),
            verdict="repair",
        ),
        "artifact_type": "implementation-review", "schema_version": 3,
        "id": "review-integrated", "plan_id": "plan-stage5", "task_id": None,
        "scope": scope, "target_sha256": candidate["sha256"],
        "date_created": "2026-09-20", "last_updated": "2026-09-20",
    }
    if stale == "authority":
        review["authority_identity"] = {"id": "plan-stage5", "sha256": "0" * 64}
    elif stale == "candidate":
        review["target"]["sha256"] = "0" * 64
        review["target_sha256"] = "0" * 64
    stored = write_artifact(
        CATALOG, "implementation-review", anchors, review, state="active",
        bindings={"plan": "plan-stage5"},
    )
    return {"id": "review-integrated", "sha256": stored["digest"]}


def _final_input_with_integrated_review(
    workspace: Path, reference: dict[str, str] | None,
) -> Path:
    final = dict(read_artifact(
        CATALOG, "final-workflow-review", {"workspace_root": workspace},
        identity="final-stage5", state="active", bindings={"plan": "plan-stage5"},
    )["data"])
    for field in review_runtime.CURRENT_STRUCTURAL_FIELDS:
        final.pop(field, None)
    final.setdefault("semantic_model_disposition", {"disposition": "not-needed", "rationale": "Test fixture"})
    if reference is not None:
        final["accepted_reviews"] = [*final["accepted_reviews"], reference]
    return _write_yaml(workspace / ".work-bundle", "integrated-final.yaml", final)


@pytest.mark.parametrize("integrated_state", ["current", "missing", "authority", "candidate", "digest", "incoherent", "product", "specification"])
def test_final_convergence_preserves_historical_authority_with_current_integrated_advice(
    workspace: Path, integrated_state: str,
) -> None:
    _write_finalization_case(workspace)
    anchors = {"workspace_root": workspace}
    accepted = dict(read_artifact(
        CATALOG, "accepted-task-result", anchors, identity="accepted-stage5",
        state="active", bindings={"plan": "plan-stage5", "task": "task-stage5"},
    )["data"])
    accepted.update(schema_version=3, authority_identity=_task_authority(workspace))
    if integrated_state == "incoherent":
        accepted["authority_identity"]["sha256"] = "7" * 64
    elif integrated_state == "product":
        accepted["product_identity"]["sha256"] = "7" * 64
        accepted["product_sha256"] = "7" * 64
    stored = write_artifact(CATALOG, "accepted-task-result", anchors, accepted,
                           state="active", bindings={"plan": "plan-stage5", "task": "task-stage5"})
    review = read_artifact(CATALOG, "implementation-review", anchors, identity="review-stage5",
                          state="active", bindings={"plan": "plan-stage5"})
    before = {Path(record["path"]): Path(record["path"]).read_bytes()
              for record in (stored, review)}
    task = dict(read_artifact(CATALOG, "task", anchors, identity="task-stage5", state="active",
                             bindings={"plan": "plan-stage5", "phase": "phase-stage5"})["data"])
    task["steps"].append("Confirm current bounded behavior")
    write_artifact(CATALOG, "task", anchors, task, state="active",
                   bindings={"plan": "plan-stage5", "phase": "phase-stage5"})
    final = dict(read_artifact(CATALOG, "final-workflow-review", anchors, identity="final-stage5",
                              state="active", bindings={"plan": "plan-stage5"})["data"])
    final["plan_identity"] = review_identity.canonical_plan_tree_identity(workspace, "plan-stage5")
    final["accepted_results"][0]["sha256"] = stored["digest"]
    if integrated_state != "missing":
        reference = _plan_integrated_review_reference(
            workspace, stale=integrated_state if integrated_state in {"authority", "candidate"} else None,
        )
        if integrated_state == "digest":
            reference["sha256"] = "8" * 64
        final["accepted_reviews"].append(reference)
    if integrated_state == "specification":
        spec = read_artifact(CATALOG, "specification", anchors, identity="spec-stage5", state="active")
        write_artifact(CATALOG, "specification", anchors, spec["data"], state="active",
                       body=str(spec["body"]).replace("Complete Stage 5 finalization.", "Complete changed behavior."))
        final["plan_identity"] = review_identity.canonical_plan_tree_identity(workspace, "plan-stage5")
    args = _args(workspace, plan_id="plan-stage5")
    if integrated_state != "current":
        with pytest.raises(SystemExit, match="authority is stale|integrated.*(stale|current)|authority.*mismatch|product identity.*review target"):
            review_runtime.validate_final_workflow_chain(args, final)
        assert all(path.read_bytes() == content for path, content in before.items())
        return

    accepted_input = {key: value for key, value in accepted.items()
                      if key not in review_runtime.CURRENT_STRUCTURAL_FIELDS | review_runtime.ACCEPTED_STRUCTURAL_FIELDS}
    accepted_content = _write_yaml(workspace / ".work-bundle", "new-acceptance.yaml", accepted_input)
    with pytest.raises(SystemExit, match="implementation review authority is stale"):
        review_runtime.write_accepted_task_result(_args(
            workspace, id="accepted-new-acceptance", plan_id="plan-stage5",
            task_id="task-stage5", content_file=str(accepted_content),
        ))
    assert not Path(stored["path"]).with_name("accepted-new-acceptance.accepted-task-result.yaml").exists()
    for field in review_runtime.CURRENT_STRUCTURAL_FIELDS:
        final.pop(field, None)
    final.setdefault("semantic_model_disposition", {"disposition": "not-needed", "rationale": "Test fixture"})
    content = _write_yaml(workspace / ".work-bundle", "current-final.yaml", final)
    review_runtime.cmd_write_final_workflow_review(_args(
        workspace, id="final-stage5", plan_id="plan-stage5", content_file=str(content),
    ))
    assert all(path.read_bytes() == value for path, value in before.items())
    plans.cmd_finalize_reviewed_plan(_args(workspace, plan_id="plan-stage5", final_review_id="final-stage5"))
    for path, value in before.items():
        assert Path(str(path).replace("/active/", "/archived/")).read_bytes() == value


@pytest.mark.parametrize("task_review_required", [False, True])
def test_plan_bound_integrated_review_is_archived_with_task_review_optional(
    workspace: Path, task_review_required: bool,
) -> None:
    _write_finalization_case(
        workspace, review_required=task_review_required,
        review_reference="valid" if task_review_required else "none",
    )
    plan_identity = review_identity.canonical_plan_tree_identity(workspace, "plan-stage5")
    reference = _plan_integrated_review_reference(workspace)
    review_runtime.cmd_write_final_workflow_review(_args(
        workspace, id="final-stage5", plan_id="plan-stage5",
        content_file=str(_final_input_with_integrated_review(workspace, None)),
    ))
    final = read_artifact(
        review_runtime.CURRENT_CATALOG, "final-workflow-review", {"workspace_root": workspace},
        identity="final-stage5", state="active", bindings={"plan": "plan-stage5"},
    )["data"]
    assert reference in final["accepted_reviews"]
    assert review_identity.canonical_plan_tree_identity(workspace, "plan-stage5") == plan_identity

    plans.cmd_finalize_reviewed_plan(
        _args(workspace, plan_id="plan-stage5", final_review_id="final-stage5")
    )

    assert list((workspace / ".work-bundle/orchestration/review/implementation/archived"
                 / "plan-stage5").glob("review-integrated.implementation-review.yaml"))
    assert not list((workspace / ".work-bundle/orchestration/review/implementation/active"
                     / "plan-stage5").glob("review-integrated.implementation-review.yaml"))
    if task_review_required:
        assert list((workspace / ".work-bundle/orchestration/review/implementation/archived"
                     / "plan-stage5").glob("review-stage5.implementation-review.yaml"))


@pytest.mark.parametrize("scope,stale,error", [
    ("integrated", "authority", "integrated.*authority"),
    ("integrated", "candidate", "integrated.*candidate"),
    ("task", None, "integrated.*scope"),
])
def test_final_review_rejects_invalid_plan_integrated_reference_before_write(
    workspace: Path, scope: str, stale: str | None, error: str,
) -> None:
    _write_finalization_case(workspace, review_required=False, review_reference="none")
    final_path = next(workspace.rglob("final-stage5.final-workflow-review.yaml"))
    before = final_path.read_bytes()
    reference = _plan_integrated_review_reference(workspace, scope=scope, stale=stale)

    with pytest.raises(SystemExit, match=error):
        review_runtime.cmd_write_final_workflow_review(_args(
            workspace, id="final-stage5", plan_id="plan-stage5",
            content_file=str(_final_input_with_integrated_review(workspace, reference)),
        ))
    assert final_path.read_bytes() == before


@pytest.mark.parametrize("review_reference", ["none", "invalid"])
def test_finalize_reviewed_plan_rejects_missing_or_invalid_required_review(
    workspace: Path,
    review_reference: str,
) -> None:
    _write_finalization_case(
        workspace, review_required=True, review_reference=review_reference
    )

    with pytest.raises(SystemExit, match="implementation review|implementation-review"):
        plans.cmd_finalize_reviewed_plan(
            _args(workspace, plan_id="plan-stage5", final_review_id="final-stage5")
        )

    assert list(
        (workspace / ".work-bundle/orchestration/plan/active").rglob("*.plan.yaml")
    )


def _ownership(binding_id: str) -> dict[str, object]:
    return {
        "binding_id": binding_id,
        "target_kind": "local_project",
        "state": "active",
        "original_owner": "controller",
        "current_owner": "controller",
        "reason": "task execution",
        "repair_owner": None,
        "rereview_owner": None,
        "releasable": False,
        "history": [{
            "transition_id": f"transition-{binding_id}",
            "from": "active",
            "to": "active",
            "owner": "controller",
            "reason": "task execution",
            "timestamp": "2026-09-20T00:00:00Z",
        }],
    }


def test_finalizer_reports_later_binding_release_partial_effects(
    workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _write_finalization_case(workspace)
    bindings = [
        {"plan_id": "plan-stage5", "task_id": "task-a", "ownership": _ownership("binding-a")},
        {"plan_id": "plan-stage5", "task_id": "task-b", "ownership": _ownership("binding-b")},
    ]
    monkeypatch.setattr(plans, "_iter_task_bindings", lambda _root: bindings)
    monkeypatch.setattr(plans, "_persist_binding", lambda _binding, _root: None)
    monkeypatch.setattr(
        plan_finalization,
        "validate_execution_binding_ownership",
        lambda _root, ownership: ownership,
    )
    calls = 0

    class Released:
        def __init__(self, ownership: dict[str, object]) -> None:
            self.ownership = ownership

        def to_dict(self) -> dict[str, object]:
            return {**self.ownership, "state": "released", "releasable": True}

    def release(_store: object, binding_id: str, *, owner: str) -> Released:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise plans.CompletionProvenanceError("injected later binding failure")
        return Released(_ownership(binding_id))

    monkeypatch.setattr(plans, "release_completion_binding", release)

    with pytest.raises(SystemExit) as captured:
        plans.cmd_finalize_reviewed_plan(
            _args(workspace, plan_id="plan-stage5", final_review_id="final-stage5")
        )
    payload = json.loads(str(captured.value))
    assert payload["status"] == "partial"
    assert payload["code"] == "WB_FINALIZATION_PARTIAL_EFFECT"
    assert payload["completed_operations"][-1]["task_id"] == "task-a"
    assert payload["failed_operation"] == {
        "operation": "binding-release",
        "task_id": "task-b",
        "binding_id": "binding-b",
    }


def test_finalizer_reports_transition_partial_effects(
    workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _write_finalization_case(workspace)
    real_transition = artifact_store.transition_artifact
    calls = 0

    def transition(*args: object, **kwargs: object) -> dict[str, object]:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("injected later transition failure")
        return real_transition(*args, **kwargs)

    monkeypatch.setattr(plan_finalization, "transition_artifact", transition)

    with pytest.raises(SystemExit) as captured:
        plans.cmd_finalize_reviewed_plan(
            _args(workspace, plan_id="plan-stage5", final_review_id="final-stage5")
        )
    payload = json.loads(str(captured.value))
    assert payload["status"] == "partial"
    assert payload["completed_operations"][-1]["operation"] == "artifact-transition"
    assert payload["failed_operation"]["operation"] == "artifact-transition"
    assert payload["failed_operation"]["family"] == "accepted-task-result"


def test_finalizer_reports_index_rebuild_partial_effects(
    workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _write_finalization_case(workspace)
    real_transition = artifact_store.transition_artifact
    real_rebuild = plans.rebuild_index
    mutation_started = False

    def transition(*args: object, **kwargs: object) -> dict[str, object]:
        nonlocal mutation_started
        result = real_transition(*args, **kwargs)
        mutation_started = True
        return result

    def rebuild(*args: object, **kwargs: object) -> dict[str, object]:
        if mutation_started:
            raise RuntimeError("injected index rebuild failure")
        return real_rebuild(*args, **kwargs)

    monkeypatch.setattr(plan_finalization, "transition_artifact", transition)
    monkeypatch.setattr(plans, "rebuild_index", rebuild)

    with pytest.raises(SystemExit) as captured:
        plans.cmd_finalize_reviewed_plan(
            _args(workspace, plan_id="plan-stage5", final_review_id="final-stage5")
        )
    payload = json.loads(str(captured.value))
    assert payload["status"] == "partial"
    assert any(
        operation["operation"] == "artifact-transition"
        for operation in payload["completed_operations"]
    )
    assert payload["failed_operation"]["operation"] == "index-rebuild"


def test_commit_candidate_argument_identifies_commit_bytes_despite_worktree_changes(workspace: Path) -> None:
    commit = subprocess.run(
        ["git", "-C", str(workspace), "rev-parse", "HEAD"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    path = workspace / "src/current.py"
    committed_bytes = subprocess.run(
        ["git", "-C", str(workspace), "show", f"{commit}:src/current.py"],
        check=True, capture_output=True,
    ).stdout
    path.write_text("different worktree bytes\n")
    commit_target = execution_context.build_implementation_review_candidate(
        source_root=workspace, kind="commit", candidate_commit=commit,
        changed_paths=["src/current.py"],
    )
    assert commit_target["manifest"][0]["sha256"] == hashlib.sha256(committed_bytes).hexdigest()
    current_target = execution_context.build_implementation_review_candidate(
        source_root=workspace, kind="worktree", base_commit=commit,
        changed_paths=["src/current.py"],
    )
    assert current_target["sha256"] != commit_target["sha256"]
    path.unlink()
    assert execution_context.build_implementation_review_candidate(
        source_root=workspace, kind="commit", candidate_commit=commit,
        changed_paths=["src/current.py"],
    ) == commit_target
    deleted_target = execution_context.build_implementation_review_candidate(
        source_root=workspace, kind="worktree", base_commit=commit,
        changed_paths=["src/current.py"],
    )
    assert deleted_target["manifest"] == [{"path": "src/current.py", "state": "deleted"}]
    checked = review_runtime._candidate_validator().validate_current_candidate_and_independence(
        workspace, commit_target, reviewer_agent_id="reviewer-1", implementor_agent_id="worker-1",
    )
    assert checked["target"] == commit_target


@pytest.mark.parametrize("kind, inputs", [
    ("commit", {"base_commit": "a" * 40}),
    ("worktree", {"candidate_commit": "a" * 40}),
    ("commit", {"candidate_commit": "a" * 40, "base_commit": "b" * 40}),
    ("worktree", {"candidate_commit": "a" * 40, "base_commit": "b" * 40}),
    ("commit", {}), ("worktree", {}),
])
def test_candidate_rejects_missing_or_wrong_mode_commit_argument(workspace: Path, kind: str, inputs: dict[str, str]) -> None:
    with pytest.raises(SystemExit, match="requires only"):
        execution_context.build_implementation_review_candidate(
            source_root=workspace, kind=kind, changed_paths=["src/current.py"], **inputs,
        )


def test_commit_candidate_public_wrapper_preserves_persisted_target(workspace: Path, capsys: pytest.CaptureFixture[str]) -> None:
    commit = subprocess.run(["git", "-C", str(workspace), "rev-parse", "HEAD"],
                            check=True, capture_output=True, text=True).stdout.strip()
    (workspace / "src/current.py").write_text("different worktree bytes\n")
    args = dispatcher.build_parser().parse_args([
        "build-implementation-review-candidate", "--source-root", str(workspace),
        "--kind", "commit", "--candidate-commit", commit, "--changed-path", "src/current.py",
    ])
    args.func(args)
    target = json.loads(capsys.readouterr().out)
    assert set(target) == {"kind", "base_commit", "manifest", "sha256"}
    assert target["base_commit"] == commit
    committed = subprocess.run(["git", "-C", str(workspace), "show", f"{commit}:src/current.py"],
                               check=True, capture_output=True).stdout
    assert target["manifest"][0]["sha256"] == hashlib.sha256(committed).hexdigest()
    wrong = dispatcher.build_parser().parse_args([
        "build-implementation-review-candidate", "--source-root", str(workspace),
        "--kind", "commit", "--base-commit", commit,
    ])
    with pytest.raises(SystemExit, match="requires only candidate_commit"):
        wrong.func(wrong)
    assert capsys.readouterr().out == ""


def test_worktree_candidate_identity_is_exact_and_does_not_require_clean_head(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.email", "stage5@example.invalid"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.name", "Stage 5"], check=True)
    changed = tmp_path / "changed.py"
    changed.write_text("print('base')\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "changed.py"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-qm", "base"], check=True)
    base = subprocess.run(["git", "-C", str(tmp_path), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    changed.write_text("print('current')\n", encoding="utf-8")
    candidate = execution_context.build_implementation_review_candidate(
        source_root=tmp_path,
        kind="worktree",
        base_commit=base,
        changed_paths=["changed.py"],
    )
    expected_manifest = [
        {
            "path": "changed.py",
            "state": "present",
            "sha256": hashlib.sha256(changed.read_bytes()).hexdigest(),
        }
    ]
    assert candidate["manifest"] == expected_manifest
    assert candidate["sha256"] == hashlib.sha256(
        f"present {expected_manifest[0]['sha256']}  changed.py\n".encode()
    ).hexdigest()


def test_worktree_candidate_admits_deleted_base_path_with_explicit_state(
    workspace: Path,
) -> None:
    base = subprocess.run(
        ["git", "-C", str(workspace), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    deleted = workspace / "src/current.py"
    deleted.unlink()

    candidate = execution_context.build_implementation_review_candidate(
        source_root=workspace,
        kind="worktree",
        base_commit=base,
        changed_paths=["src/current.py"],
    )

    assert candidate["manifest"] == [{"path": "src/current.py", "state": "deleted"}]
    assert candidate["sha256"] == hashlib.sha256(
        b"deleted -  src/current.py\n"
    ).hexdigest()
    checked = review_runtime._candidate_validator().validate_current_candidate_and_independence(
        workspace,
        candidate,
        reviewer_agent_id="reviewer-1",
        implementor_agent_id="worker-1",
    )
    assert checked["target"] == candidate


def test_implementation_review_v3_schema_accepts_only_explicit_deletion_state(
    workspace: Path,
) -> None:
    base = subprocess.run(
        ["git", "-C", str(workspace), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    (workspace / "src/current.py").unlink()
    candidate = execution_context.build_implementation_review_candidate(
        source_root=workspace,
        kind="worktree",
        base_commit=base,
        changed_paths=["src/current.py"],
    )
    review = {
        **_review_semantics(candidate),
        "artifact_type": "implementation-review",
        "schema_version": 3,
        "id": "review-deletion",
        "plan_id": "plan-stage5",
        "task_id": "task-stage5",
        "target_sha256": candidate["sha256"],
        "date_created": "2026-09-20",
        "last_updated": "2026-09-20",
    }

    written = write_artifact(
        CATALOG,
        "implementation-review",
        {"workspace_root": workspace},
        review,
        state="active",
        bindings={"plan": "plan-stage5", "task": "task-stage5"},
    )
    assert written["schema"] == "implementation-review-v3"

    malformed = json.loads(json.dumps(review))
    malformed["id"] = "review-ambiguous-deletion"
    malformed["target"]["manifest"][0]["sha256"] = hashlib.sha256(b"").hexdigest()
    with pytest.raises(SystemExit, match="Artifact schema validation failed"):
        write_artifact(
            CATALOG,
            "implementation-review",
            {"workspace_root": workspace},
            malformed,
            state="active",
            bindings={"plan": "plan-stage5", "task": "task-stage5"},
        )


def test_current_catalog_reads_active_v2_review_without_rewriting_it(
    workspace: Path,
) -> None:
    candidate = _candidate(workspace)
    review = {
        **_review_semantics(candidate),
        "artifact_type": "implementation-review",
        "schema_version": 2,
        "id": "review-active-v2",
        "plan_id": "plan-stage5",
        "task_id": "task-stage5",
        "plan_identity": {"id": "plan-stage5", "sha256": "2" * 64},
        "target_sha256": candidate["sha256"],
        "date_created": "2026-09-20",
        "last_updated": "2026-09-20",
    }
    review.pop("authority_identity")

    write_artifact(
        CATALOG,
        "implementation-review",
        {"workspace_root": workspace},
        review,
        state="active",
        bindings={"plan": "plan-stage5", "task": "task-stage5"},
    )
    stored = read_artifact(
        CATALOG,
        "implementation-review",
        {"workspace_root": workspace},
        identity="review-active-v2",
        state="active",
        bindings={"plan": "plan-stage5", "task": "task-stage5"},
    )
    assert stored["data"]["schema_version"] == 2
    assert "authority_identity" not in stored["data"]


def test_worktree_candidate_rejects_path_absent_from_worktree_and_base(
    workspace: Path,
) -> None:
    base = subprocess.run(
        ["git", "-C", str(workspace), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    target = {
        "kind": "worktree",
        "base_commit": base,
        "manifest": [{"path": "never-existed.py", "state": "deleted"}],
        "sha256": hashlib.sha256(
            b"deleted -  never-existed.py\n"
        ).hexdigest(),
    }

    with pytest.raises(SystemExit, match="unavailable"):
        execution_context.build_implementation_review_candidate(
            source_root=workspace,
            kind="worktree",
            base_commit=base,
            changed_paths=["never-existed.py"],
        )
    validator = review_runtime._candidate_validator()
    with pytest.raises(validator.ReviewerWorkspaceError, match="TARGET_INVALID"):
        validator.validate_current_candidate_and_independence(
            workspace,
            target,
            reviewer_agent_id="reviewer-1",
            implementor_agent_id="worker-1",
        )


def test_worktree_candidate_admits_existing_empty_file_without_base_entry(
    workspace: Path,
) -> None:
    base = subprocess.run(
        ["git", "-C", str(workspace), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    empty = workspace / "empty.py"
    empty.write_bytes(b"")

    candidate = execution_context.build_implementation_review_candidate(
        source_root=workspace,
        kind="worktree",
        base_commit=base,
        changed_paths=["empty.py"],
    )

    assert candidate["manifest"] == [
        {
            "path": "empty.py",
            "state": "present",
            "sha256": hashlib.sha256(b"").hexdigest(),
        }
    ]
    checked = review_runtime._candidate_validator().validate_current_candidate_and_independence(
        workspace,
        candidate,
        reviewer_agent_id="reviewer-1",
        implementor_agent_id="worker-1",
    )
    assert checked["target"] == candidate


def test_worktree_candidate_distinguishes_deleted_path_from_empty_file(
    workspace: Path,
) -> None:
    base = subprocess.run(
        ["git", "-C", str(workspace), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    path = workspace / "src/current.py"
    path.unlink()
    deleted = execution_context.build_implementation_review_candidate(
        source_root=workspace,
        kind="worktree",
        base_commit=base,
        changed_paths=["src/current.py"],
    )

    path.write_bytes(b"")
    empty = execution_context.build_implementation_review_candidate(
        source_root=workspace,
        kind="worktree",
        base_commit=base,
        changed_paths=["src/current.py"],
    )

    assert deleted["manifest"] == [{"path": "src/current.py", "state": "deleted"}]
    assert empty["manifest"] == [
        {
            "path": "src/current.py",
            "state": "present",
            "sha256": hashlib.sha256(b"").hexdigest(),
        }
    ]
    assert deleted["sha256"] != empty["sha256"]


@pytest.mark.parametrize(
    ("manifest", "aggregate"),
    [
        (
            [{"path": "src/current.py", "state": "deleted"}],
            hashlib.sha256(b"deleted -  src/current.py\n").hexdigest(),
        ),
        (
            [
                {
                    "path": "src/current.py",
                    "state": "present",
                    "sha256": hashlib.sha256(b"").hexdigest(),
                }
            ],
            hashlib.sha256(
                f"present {hashlib.sha256(b'').hexdigest()}  src/current.py\n".encode()
            ).hexdigest(),
        ),
    ],
)
def test_worktree_candidate_rejects_manifest_state_that_disagrees_with_path(
    workspace: Path,
    manifest: list[dict[str, str]],
    aggregate: str,
) -> None:
    base = subprocess.run(
        ["git", "-C", str(workspace), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    target = {
        "kind": "worktree",
        "base_commit": base,
        "manifest": manifest,
        "sha256": aggregate,
    }
    if manifest[0]["state"] == "present":
        (workspace / "src/current.py").unlink()

    validator = review_runtime._candidate_validator()
    with pytest.raises(validator.ReviewerWorkspaceError, match="TARGET_INVALID"):
        validator.validate_current_candidate_and_independence(
            workspace,
            target,
            reviewer_agent_id="reviewer-1",
            implementor_agent_id="worker-1",
        )


def test_commit_candidate_uses_commit_bytes_and_review_recomputes_manifest(
    workspace: Path, tmp_path: Path,
) -> None:
    committed = subprocess.run(
        ["git", "-C", str(workspace), "show", "HEAD:src/current.py"],
        capture_output=True,
        check=True,
    ).stdout
    commit_candidate = _candidate(workspace, kind="commit")
    (workspace / "src/current.py").write_text("print('worktree')\n", encoding="utf-8")
    worktree_candidate = _candidate(workspace, kind="worktree")
    assert commit_candidate["manifest"][0]["sha256"] == hashlib.sha256(committed).hexdigest()
    assert commit_candidate["sha256"] != worktree_candidate["sha256"]

    plan_identity = _write_stage5_plan_tree(workspace)
    tampered = _review_semantics(worktree_candidate, authority_identity=_task_authority(workspace))
    tampered["target"]["manifest"][0]["sha256"] = "0" * 64
    review_input = _write_yaml(tmp_path, "tampered-review.yaml", tampered)
    with pytest.raises(SystemExit, match="DIGEST_MISMATCH"):
        review_runtime.write_implementation_review(
            _args(
                workspace, id="review-tampered", plan_id="plan-stage5",
                task_id="task-stage5", source_root=str(workspace),
                content_file=str(review_input),
            )
        )
    assert not list(workspace.rglob("review-tampered.implementation-review.yaml"))


def test_review_writer_derives_independence_from_concrete_identities(
    workspace: Path, tmp_path: Path,
) -> None:
    plan_identity = _write_stage5_plan_tree(workspace)
    semantics = _review_semantics(_candidate(workspace), authority_identity=_task_authority(workspace))
    semantics["reviewer"] = {"agent_id": "worker-1"}
    content = _write_yaml(tmp_path, "self-review.yaml", semantics)
    with pytest.raises(SystemExit, match="NOT_INDEPENDENT"):
        review_runtime.write_implementation_review(
            _args(
                workspace, id="review-self", plan_id="plan-stage5",
                task_id="task-stage5", source_root=str(workspace),
                content_file=str(content),
            )
        )


def test_dispatcher_registers_result_and_review_commands() -> None:
    current = {
        "write-executor-result",
        "list-executor-results",
        "transition-executor-result",
        "index-executor-results",
        "build-implementation-review-candidate",
        "write-implementation-review",
        "list-implementation-reviews",
        "write-accepted-task-result",
        "list-accepted-task-results",
        "write-final-workflow-review",
        "list-final-workflow-reviews",
        "finalize-reviewed-plan",
    }
    parser = dispatcher.build_parser()
    registered = {
        command for action in parser._actions
        if isinstance(action, argparse._SubParsersAction)
        for command in action.choices
    }
    assert current <= registered
    help_text = parser.format_help()
    assert "write-executor-result" in help_text


def test_final_review_context_is_resolved_once_and_not_retained(workspace, monkeypatch):
    _write_finalization_case(workspace, review_required=False, review_reference="none")
    stored = read_artifact(CATALOG, "final-workflow-review", {"workspace_root": workspace},
        identity="final-stage5", state="active", bindings={"plan": "plan-stage5"})["data"]
    semantic = {key: value for key, value in stored.items()
                if key not in review_runtime.CURRENT_STRUCTURAL_FIELDS}
    semantic.setdefault("semantic_model_disposition", {"disposition": "not-needed", "rationale": "Test fixture"})
    payload = _write_yaml(workspace / ".work-bundle", "final-input.yaml", semantic)
    calls = []
    def resolve(args):
        calls.append(args.workspace_root)
        return workspace
    monkeypatch.setattr(review_runtime, "resolve_workspace_root", resolve)
    args = _args(workspace, id="final-stage5", plan_id="plan-stage5", content_file=str(payload))
    review_runtime.write_final_workflow_review(args)
    assert len(calls) == 1
    def missing_context(args):
        raise SystemExit("workspace no longer admitted")
    monkeypatch.setattr(review_runtime, "resolve_workspace_root", missing_context)
    before = next(workspace.rglob("*.final-workflow-review.yaml")).read_bytes()
    with pytest.raises(SystemExit, match="workspace no longer admitted"):
        review_runtime.write_final_workflow_review(args)
    assert next(workspace.rglob("*.final-workflow-review.yaml")).read_bytes() == before


def test_finalizer_projects_each_family_once_after_moves(workspace, monkeypatch):
    _write_finalization_case(workspace, review_required=False, review_reference="none")
    for index in range(2):
        payload = _write_yaml(workspace / ".work-bundle", f"extra-{index}.yaml", _executor_semantics())
        handoffs.cmd_write_executor_result(_args(workspace, id=f"result-extra-{index}",
            plan_id="plan-stage5", task_id="task-stage5", content_file=str(payload)))
    before = {path.name: path.read_bytes() for path in
              (workspace / ".work-bundle/orchestration").rglob("*") if path.is_file() and not path.name.endswith(".jsonl")}
    rebuilt = []
    original = plans.rebuild_index
    def rebuild(catalog, family, anchors):
        if not any("active" in path.relative_to(workspace).parts for path in
                   (workspace / ".work-bundle/orchestration").rglob("*.executor-result.yaml")):
            rebuilt.append((catalog.resolve(), family))
        return original(catalog, family, anchors)
    monkeypatch.setattr(plans, "rebuild_index", rebuild)
    plans.cmd_finalize_reviewed_plan(_args(workspace, plan_id="plan-stage5", final_review_id="final-stage5"))
    assert len(rebuilt) == len(set(rebuilt))
    assert [family for _catalog, family in rebuilt].count("executor-result") == 1
    after = {path.name: path.read_bytes() for path in
             (workspace / ".work-bundle/orchestration").rglob("*") if path.is_file() and not path.name.endswith(".jsonl")}
    assert before == after


def test_finalizer_reuses_only_its_current_workspace_context(workspace, monkeypatch):
    _write_finalization_case(workspace, review_required=False, review_reference="none")
    calls = []
    def resolve(args):
        calls.append(args.workspace_root)
        return workspace
    def redundant_context(args):
        pytest.fail("Finalization resolved the review context again")
    monkeypatch.setattr(plans, "resolve_workspace_root", resolve)
    monkeypatch.setattr(review_runtime, "resolve_workspace_root", redundant_context)
    args = _args(workspace, plan_id="plan-stage5", final_review_id="final-stage5")
    plans.cmd_finalize_reviewed_plan(args)
    assert len(calls) == 1
    def missing_context(args):
        raise SystemExit("workspace no longer admitted")
    monkeypatch.setattr(plans, "resolve_workspace_root", missing_context)
    with pytest.raises(SystemExit, match="workspace no longer admitted"):
        plans.cmd_finalize_reviewed_plan(args)


def test_deduplicated_projection_failure_retries_without_rewriting_acceptance(workspace, monkeypatch):
    _write_finalization_case(workspace, review_required=False, review_reference="none")
    accepted = next(workspace.rglob("*.accepted-task-result.yaml"))
    before = accepted.read_bytes()
    rebuild = plans.rebuild_index
    failed = False
    def fail_once(catalog, family, anchors):
        nonlocal failed
        if family == "executor-result" and not failed:
            failed = True
            raise OSError("injected projection failure after moves")
        return rebuild(catalog, family, anchors)
    monkeypatch.setattr(plans, "rebuild_index", fail_once)
    args = _args(workspace, plan_id="plan-stage5", final_review_id="final-stage5")
    with pytest.raises(SystemExit) as error:
        plans.cmd_finalize_reviewed_plan(args)
    assert json.loads(str(error.value))["failed_operation"]["operation"] == "index-rebuild"
    plans.cmd_finalize_reviewed_plan(args)
    archived = next(workspace.rglob("*.accepted-task-result.yaml"))
    assert "archived" in archived.relative_to(workspace).parts
    assert archived.read_bytes() == before


def test_transition_review_and_acceptance_supersede_refuse_archive_and_unblock_dependents(
    workspace: Path, capsys,
) -> None:
    _write_finalization_case(workspace)
    _write_peer_task(workspace)
    peer_rec = read_artifact(
        CATALOG, "task", {"workspace_root": workspace},
        identity="task-peer", state="active", bindings={"plan": "plan-stage5", "phase": "phase-stage5"},
    )
    peer_data = dict(peer_rec["data"])
    peer_data["depends_on"] = ["task-stage5"]
    write_artifact(
        CATALOG, "task", {"workspace_root": workspace},
        peer_data, state="active", bindings={"plan": "plan-stage5", "phase": "phase-stage5"},
    )
    cand = _candidate(workspace)
    # Create a stale second active review and second active accepted result.
    rev2 = review_runtime.write_implementation_review(_args(
        workspace, id="review-second", plan_id="plan-stage5", task_id="task-stage5",
        source_root=str(workspace),
        content_file=str(_write_yaml(
            workspace / ".work-bundle", "rev2.yaml",
            _review_semantics(cand, authority_identity=_task_authority(workspace)),
        )),
    ))
    exec_rec = read_artifact(
        CATALOG, "executor-result", {"workspace_root": workspace},
        identity="result-stage5", state="active", bindings={"plan": "plan-stage5", "task": "task-stage5"},
    )
    acc2 = review_runtime.write_accepted_task_result(_args(
        workspace, id="accepted-second", plan_id="plan-stage5", task_id="task-stage5",
        content_file=str(_write_yaml(
            workspace / ".work-bundle", "acc2.yaml",
            {
                "product_identity": {"kind": cand["kind"], "sha256": cand["sha256"]},
                "executor_result": {"id": "result-stage5", "sha256": exec_rec["digest"]},
                "implementation_review": {"id": "review-second", "sha256": rev2["digest"]},
                "knowledge_disposition": {"action": "none", "reason": "Follow-up"},
                "validation_outcomes": [{"id": "V1", "result": "passed", "summary": "Ok"}],
                "unresolved_material_defects": [],
            },
        )),
    ))
    # Multiple active accepted dependency results block both live and finalization scans while both remain active.
    with pytest.raises(SystemExit, match="at most one active accepted dependency result"):
        review_identity.canonical_task_authority_identity(workspace, "plan-stage5", "task-peer")
    with pytest.raises(SystemExit, match="at most one active accepted dependency result"):
        review_identity.task_authority_identity_is_current(
            workspace, "plan-stage5", "task-peer",
            {"id": "task-peer", "sha256": "0" * 64},
            finalization=True,
            accepted_results=[{"id": "accepted-second", "task_id": "task-stage5", "sha256": acc2["digest"]}],
        )

    # Direct archival through transition commands is refused.
    for cmd_argv in (
        ["--workspace-root", str(workspace), "transition-implementation-review", "--id", "review-stage5", "--plan-id", "plan-stage5", "--current-state", "active", "--target-state", "archived"],
        ["--workspace-root", str(workspace), "transition-accepted-task-result", "--id", "accepted-stage5", "--plan-id", "plan-stage5", "--task-id", "task-stage5", "--current-state", "active", "--target-state", "archived"],
    ):
        parsed = dispatcher.build_parser().parse_args(cmd_argv)
        with pytest.raises(SystemExit, match="Direct archival"):
            parsed.func(parsed)

    # Empty or mismatched --task-id on task review transition is rejected.
    for bad_task in ("", "task-peer"):
        bad_args = dispatcher.build_parser().parse_args([
            "--workspace-root", str(workspace), "transition-implementation-review",
            "--id", "review-stage5", "--plan-id", "plan-stage5",
            "--task-id", bad_task, "--current-state", "active", "--target-state", "superseded",
        ])
        with pytest.raises(SystemExit):
            bad_args.func(bad_args)

    # Superseding via CLI (omitting optional --task-id on review transition, supplying required --task-id on acceptance).
    for cmd_argv in (
        ["--workspace-root", str(workspace), "transition-accepted-task-result", "--id", "accepted-stage5", "--plan-id", "plan-stage5", "--task-id", "task-stage5", "--current-state", "active", "--target-state", "superseded"],
        ["--workspace-root", str(workspace), "transition-implementation-review", "--id", "review-stage5", "--plan-id", "plan-stage5", "--current-state", "active", "--target-state", "superseded"],
    ):
        parsed = dispatcher.build_parser().parse_args(cmd_argv)
        parsed.func(parsed)
        capsys.readouterr()

    # Superseded review cannot be transitioned again to superseded.
    re_sup = dispatcher.build_parser().parse_args([
        "--workspace-root", str(workspace), "transition-implementation-review",
        "--id", "review-stage5", "--plan-id", "plan-stage5",
        "--current-state", "superseded", "--target-state", "superseded",
    ])
    with pytest.raises(SystemExit):
        re_sup.func(re_sup)

    # Dependent task authority unblocks cleanly with one active accepted result remaining.
    peer_auth = review_identity.canonical_task_authority_identity(workspace, "plan-stage5", "task-peer")
    assert peer_auth["id"] == "task-peer"
    assert review_identity.task_authority_identity_is_current(
        workspace, "plan-stage5", "task-peer", peer_auth,
        finalization=True,
        accepted_results=[{"id": "accepted-second", "task_id": "task-stage5", "sha256": acc2["digest"]}],
    )

    sup_rev = read_artifact(
        review_runtime.CURRENT_CATALOG, "implementation-review", {"workspace_root": workspace},
        identity="review-stage5", state="superseded", bindings={"plan": "plan-stage5"},
    )
    # Superseded review/accepted refs cannot be reused by active writers.
    with pytest.raises(SystemExit, match="not active"):
        review_runtime.write_accepted_task_result(_args(
            workspace, id="accepted-reuse-sup", plan_id="plan-stage5", task_id="task-stage5",
            content_file=str(_write_yaml(
                workspace / ".work-bundle", "acc-sup.yaml",
                {
                    "product_identity": {"kind": cand["kind"], "sha256": cand["sha256"]},
                    "executor_result": {"id": "result-stage5", "sha256": exec_rec["digest"]},
                    "implementation_review": {"id": "review-stage5", "sha256": sup_rev["digest"]},
                    "knowledge_disposition": {"action": "none", "reason": "No"},
                    "validation_outcomes": [{"id": "V1", "result": "passed", "summary": "Ok"}],
                    "unresolved_material_defects": [],
                },
            )),
        ))

    # Integrated review without task_id transitions cleanly too.
    _plan_integrated_review_reference(workspace)
    integ_args = dispatcher.build_parser().parse_args([
        "--workspace-root", str(workspace), "transition-implementation-review",
        "--id", "review-integrated", "--plan-id", "plan-stage5",
        "--current-state", "active", "--target-state", "superseded",
    ])
    integ_args.func(integ_args)
    capsys.readouterr()
    assert (workspace / ".work-bundle/orchestration/review/implementation/superseded/plan-stage5/review-integrated.implementation-review.yaml").is_file()


def test_validate_final_workflow_chain_rejects_superseded_refs(
    workspace: Path, capsys,
) -> None:
    _write_finalization_case(workspace)
    cand = _candidate(workspace)
    rev2 = review_runtime.write_implementation_review(_args(
        workspace, id="review-second", plan_id="plan-stage5", task_id="task-stage5",
        source_root=str(workspace),
        content_file=str(_write_yaml(
            workspace / ".work-bundle", "rev2.yaml",
            _review_semantics(cand, authority_identity=_task_authority(workspace)),
        )),
    ))
    exec_rec = read_artifact(
        CATALOG, "executor-result", {"workspace_root": workspace},
        identity="result-stage5", state="active", bindings={"plan": "plan-stage5", "task": "task-stage5"},
    )
    acc2 = review_runtime.write_accepted_task_result(_args(
        workspace, id="accepted-second", plan_id="plan-stage5", task_id="task-stage5",
        content_file=str(_write_yaml(
            workspace / ".work-bundle", "acc2.yaml",
            {
                "product_identity": {"kind": cand["kind"], "sha256": cand["sha256"]},
                "executor_result": {"id": "result-stage5", "sha256": exec_rec["digest"]},
                "implementation_review": {"id": "review-second", "sha256": rev2["digest"]},
                "knowledge_disposition": {"action": "none", "reason": "Replacement"},
                "validation_outcomes": [{"id": "V1", "result": "passed", "summary": "Ok"}],
                "unresolved_material_defects": [],
            },
        )),
    ))
    integ_ref = _plan_integrated_review_reference(workspace)
    base_final = dict(read_artifact(
        CATALOG, "final-workflow-review", {"workspace_root": workspace},
        identity="final-stage5", state="active", bindings={"plan": "plan-stage5"},
    )["data"])
    acc1 = read_artifact(
        CATALOG, "accepted-task-result", {"workspace_root": workspace},
        identity="accepted-stage5", state="active", bindings={"plan": "plan-stage5", "task": "task-stage5"},
    )

    for cmd_argv in (
        ["--workspace-root", str(workspace), "transition-implementation-review", "--id", "review-stage5", "--plan-id", "plan-stage5", "--current-state", "active", "--target-state", "superseded"],
    ):
        parsed = dispatcher.build_parser().parse_args(cmd_argv)
        parsed.func(parsed)
        capsys.readouterr()

    sup_rev = read_artifact(
        review_runtime.CURRENT_CATALOG, "implementation-review", {"workspace_root": workspace},
        identity="review-stage5", state="superseded", bindings={"plan": "plan-stage5"},
    )
    stale_rev_final = {
        **base_final,
        "accepted_results": [{"id": "accepted-stage5", "task_id": "task-stage5", "sha256": acc1["digest"]}],
        "accepted_reviews": [{"id": "review-stage5", "sha256": sup_rev["digest"]}],
    }
    for finalization_flag in (False, True):
        with pytest.raises(SystemExit, match="Accepted task result implementation review is not current"):
            review_runtime.validate_final_workflow_chain(
                _args(workspace, plan_id="plan-stage5"), stale_rev_final, finalization=finalization_flag,
            )

    for cmd_argv in (
        ["--workspace-root", str(workspace), "transition-accepted-task-result", "--id", "accepted-stage5", "--plan-id", "plan-stage5", "--task-id", "task-stage5", "--current-state", "active", "--target-state", "superseded"],
        ["--workspace-root", str(workspace), "transition-implementation-review", "--id", "review-integrated", "--plan-id", "plan-stage5", "--current-state", "active", "--target-state", "superseded"],
    ):
        parsed = dispatcher.build_parser().parse_args(cmd_argv)
        parsed.func(parsed)
        capsys.readouterr()

    sup_acc = read_artifact(
        review_runtime.CURRENT_CATALOG, "accepted-task-result", {"workspace_root": workspace},
        identity="accepted-stage5", state="superseded", bindings={"plan": "plan-stage5", "task": "task-stage5"},
    )
    stale_acc_final = {
        **base_final,
        "accepted_results": [{"id": "accepted-stage5", "task_id": "task-stage5", "sha256": sup_acc["digest"]}],
        "accepted_reviews": [{"id": "review-second", "sha256": rev2["digest"]}],
    }
    for finalization_flag in (False, True):
        with pytest.raises(SystemExit, match="Final workflow review accepted result is not current"):
            review_runtime.validate_final_workflow_chain(
                _args(workspace, plan_id="plan-stage5"), stale_acc_final, finalization=finalization_flag,
            )

    stale_integ_final = {
        **base_final,
        "accepted_results": [{"id": "accepted-second", "task_id": "task-stage5", "sha256": acc2["digest"]}],
        "accepted_reviews": [{"id": "review-second", "sha256": rev2["digest"]}, integ_ref],
    }
    for finalization_flag in (False, True):
        with pytest.raises(SystemExit, match="integrated review reference is not current"):
            review_runtime.validate_final_workflow_chain(
                _args(workspace, plan_id="plan-stage5"), stale_integ_final, finalization=finalization_flag,
            )


def test_execution_status_reviews_by_task_prefers_active_over_archived(workspace: Path) -> None:
    import execution_status
    _write_yaml(workspace / ".work-bundle", "project.yaml", {
        "metadata_version": 4,
        "authority": "canonical",
        "workspace": {"id": "wb-test-status", "slug": "test", "mode": "multi-repository"},
        "control_plane": {
            "schema_version": 1,
            "repository": {"remote": "https://example.invalid/cp.git"},
            "sync_policy": {"mode": "manual"},
        },
        "source_repositories": [{
            "id": "main",
            "role": "source",
            "default_branch": "main",
            "locator": {"type": "manual", "value": "."},
            "remote": {"canonical": "https://example.invalid/main.git"},
            "workspace_binding": {"type": "member", "name": "main"},
            "materialization": {"required": True},
            "operation_policy": "inherit",
        }],
    })
    _write_stage5_plan_tree(workspace)
    cand = _candidate(workspace)
    # Create an active accept review and an archived repair review with lexicographically higher id/same date; active accept must win.
    write_artifact(
        review_runtime.CURRENT_CATALOG, "implementation-review", {"workspace_root": workspace},
        {
            **_review_semantics(cand, authority_identity=_task_authority(workspace), verdict="accept"),
            "artifact_type": "implementation-review", "schema_version": 4,
            "id": "review-stage5", "plan_id": "plan-stage5", "task_id": "task-stage5",
            "date_created": "2026-09-20", "last_updated": "2026-09-20",
        },
        state="active", bindings={"plan": "plan-stage5"},
    )
    archived_repair = {
        **_review_semantics(cand, authority_identity=_task_authority(workspace), verdict="repair"),
        "artifact_type": "implementation-review", "schema_version": 4,
        "id": "review-zzz-old", "plan_id": "plan-stage5", "task_id": "task-stage5",
        "date_created": "2026-09-20", "last_updated": "2026-09-20",
    }
    write_artifact(
        review_runtime.CURRENT_CATALOG, "implementation-review", {"workspace_root": workspace},
        archived_repair, state="archived", bindings={"plan": "plan-stage5"},
    )
    status_doc = execution_status.collect_plan_execution_status(workspace, plan_id="plan-stage5")
    assert status_doc["plans"][0]["stage_counts"]["blocked"] == 0


def test_commit_mode_file_deletion_candidate_and_review_validation(
    workspace: Path, tmp_path: Path,
) -> None:
    root_commit = subprocess.run(
        ["git", "-C", str(workspace), "rev-parse", "HEAD"], check=True, capture_output=True, text=True,
    ).stdout.strip()
    (workspace / "src/obsolete.py").write_text("to be removed\n")
    subprocess.run(["git", "-C", str(workspace), "add", "src/obsolete.py"], check=True)
    subprocess.run(["git", "-C", str(workspace), "commit", "-qm", "add obsolete"], check=True)
    subprocess.run(["git", "-C", str(workspace), "rm", "-q", "src/obsolete.py"], check=True)
    subprocess.run(["git", "-C", str(workspace), "commit", "-qm", "delete obsolete"], check=True)
    del_commit = subprocess.run(
        ["git", "-C", str(workspace), "rev-parse", "HEAD"], check=True, capture_output=True, text=True,
    ).stdout.strip()

    cand = execution_context.build_implementation_review_candidate(
        source_root=workspace, kind="commit", candidate_commit=del_commit,
        changed_paths=["src/obsolete.py", "src/current.py"],
    )
    by_path = {item["path"]: item for item in cand["manifest"]}
    assert by_path["src/obsolete.py"] == {"path": "src/obsolete.py", "state": "deleted"}
    assert by_path["src/current.py"]["state"] == "present"

    _write_stage5_plan_tree(workspace)
    reviewed = review_runtime.write_implementation_review(_args(
        workspace, id="review-commit-del", plan_id="plan-stage5", task_id="task-stage5",
        source_root=str(workspace),
        content_file=str(_write_yaml(
            tmp_path, "commit-del.yaml",
            _review_semantics(cand, authority_identity=_task_authority(workspace)),
        )),
    ))
    assert reviewed["write_effect"] == "applied"

    # Rejects still-present file claiming state=deleted, missing-in-parent path, and root commit deletion.
    tampered_present = json.loads(json.dumps(cand))
    for item in tampered_present["manifest"]:
        if item["path"] == "src/current.py":
            item.clear()
            item.update({"path": "src/current.py", "state": "deleted"})
    manifest_bytes = "".join(
        f"present {i['sha256']}  {i['path']}\n" if i["state"] == "present" else f"deleted -  {i['path']}\n"
        for i in tampered_present["manifest"]
    ).encode("utf-8")
    tampered_present["sha256"] = hashlib.sha256(manifest_bytes).hexdigest()
    with pytest.raises(SystemExit, match="WB_REVIEW_CURRENT_TARGET_INVALID"):
        review_runtime.write_implementation_review(_args(
            workspace, id="review-commit-bad1", plan_id="plan-stage5", task_id="task-stage5",
            source_root=str(workspace),
            content_file=str(_write_yaml(
                tmp_path, "commit-bad1.yaml",
                _review_semantics(tampered_present, authority_identity=_task_authority(workspace)),
            )),
        ))

    with pytest.raises(SystemExit, match="unavailable"):
        execution_context.build_implementation_review_candidate(
            source_root=workspace, kind="commit", candidate_commit=del_commit,
            changed_paths=["src/never_existed.py"],
        )
    with pytest.raises(SystemExit, match="unavailable"):
        execution_context.build_implementation_review_candidate(
            source_root=workspace, kind="commit", candidate_commit=root_commit,
            changed_paths=["src/obsolete.py"],
        )


def test_stage5_and_standalone_finalization_require_qualified_plan_and_spec(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    _write_finalization_case(workspace)
    anchors = {"workspace_root": workspace}
    cand = _candidate(workspace)

    # Counting resolve_workspace_root calls during valid write_final_workflow_review (CON-201).
    orig_resolve = review_runtime.resolve_workspace_root
    calls = 0

    def counting_resolve(args_ns):
        nonlocal calls
        calls += 1
        return orig_resolve(args_ns)

    monkeypatch.setattr(review_runtime, "resolve_workspace_root", counting_resolve)
    monkeypatch.setattr(handoffs, "resolve_workspace_root", lambda _args: workspace)
    monkeypatch.setattr(plans, "resolve_workspace_root", lambda _args: workspace)
    monkeypatch.setattr(plans, "rel", lambda path, _args: str(path))

    final_rec = read_artifact(
        CATALOG, "final-workflow-review", anchors,
        identity="final-stage5", state="active", bindings={"plan": "plan-stage5"},
    )
    final_sem = {k: v for k, v in final_rec["data"].items() if k not in review_runtime.CURRENT_STRUCTURAL_FIELDS}
    final_sem.setdefault("semantic_model_disposition", {"disposition": "not-needed", "rationale": "Test fixture"})
    final_file = _write_yaml(workspace / ".work-bundle", "fin-valid.yaml", final_sem)
    review_runtime.write_final_workflow_review(_args(workspace, id="final-stage5", plan_id="plan-stage5", content_file=str(final_file)))
    assert calls == 1

    # Prepare payload files for all 4 Stage 5 writer entry points.
    res_rec = read_artifact(CATALOG, "executor-result", anchors, identity="result-stage5", state="active", bindings={"plan": "plan-stage5", "task": "task-stage5"})
    res_file = _write_yaml(workspace / ".work-bundle", "res-qual.yaml", {
        k: v for k, v in res_rec["data"].items()
        if k not in handoffs.STRUCTURAL_FIELDS
    })
    rev_rec = read_artifact(CATALOG, "implementation-review", anchors, identity="review-stage5", state="active", bindings={"plan": "plan-stage5"})
    rev_file = _write_yaml(workspace / ".work-bundle", "rev-qual.yaml", _review_semantics(cand, authority_identity=_task_authority(workspace)))
    acc_rec = read_artifact(CATALOG, "accepted-task-result", anchors, identity="accepted-stage5", state="active", bindings={"plan": "plan-stage5", "task": "task-stage5"})
    acc_file = _write_yaml(workspace / ".work-bundle", "acc-qual.yaml", {
        "product_identity": {"kind": cand["kind"], "sha256": cand["sha256"]},
        "executor_result": {"id": "result-stage5", "sha256": res_rec["digest"]},
        "implementation_review": {"id": "review-stage5", "sha256": rev_rec["digest"]},
        "knowledge_disposition": {"action": "none", "reason": "Qual check"},
        "validation_outcomes": [{"id": "V1", "result": "passed", "summary": "Ok"}],
        "unresolved_material_defects": [],
    })

    for target_kind in ("root-plan", "specification"):
        _write_finalization_case(workspace)
        if target_kind == "root-plan":
            rec = read_artifact(CATALOG, "root-plan", anchors, identity="plan-stage5", state="active", bindings={"source_spec": "spec-stage5"})
            data = dict(rec["data"])
            data["status"] = "draft"
            write_artifact(CATALOG, "root-plan", anchors, data, state="active", bindings={"source_spec": "spec-stage5"})
        else:
            rec = read_artifact(CATALOG, "specification", anchors, identity="spec-stage5", state="active")
            data = dict(rec["data"])
            data["status"] = "draft"
            write_artifact(CATALOG, "specification", anchors, data, state="active", body=str(rec["body"]))

        with pytest.raises(SystemExit, match="verified"):
            handoffs.write_executor_result(_args(workspace, id="result-draft", plan_id="plan-stage5", task_id="task-stage5", phase_id=None, content_file=str(res_file)))
        with pytest.raises(SystemExit, match="verified"):
            review_runtime.write_implementation_review(_args(workspace, id="review-draft", plan_id="plan-stage5", task_id="task-stage5", source_root=str(workspace), content_file=str(rev_file)))
        with pytest.raises(SystemExit, match="verified"):
            review_runtime.write_accepted_task_result(_args(workspace, id="accepted-draft", plan_id="plan-stage5", task_id="task-stage5", content_file=str(acc_file)))
        with pytest.raises(SystemExit, match="verified"):
            review_runtime.write_final_workflow_review(_args(workspace, id="final-draft", plan_id="plan-stage5", content_file=str(final_file)))
        with pytest.raises(SystemExit, match="verified"):
            plans.cmd_finalize_reviewed_plan(_args(workspace, plan_id="plan-stage5", final_review_id="final-stage5"))
        capsys.readouterr()


def test_l2_plan_tree_runtime_keeps_bookkeeping_and_historical_plan_identity_valid(
    workspace: Path, tmp_path: Path,
) -> None:
    _write_finalization_case(workspace)
    anchors = {"workspace_root": workspace}
    accepted_rec = read_artifact(
        CATALOG, "accepted-task-result", anchors, identity="accepted-stage5",
        state="active", bindings={"plan": "plan-stage5", "task": "task-stage5"},
    )
    accepted_v3 = {
        **accepted_rec["data"],
        "schema_version": 3,
        "authority_identity": _task_authority(workspace),
    }
    accepted_v3_rec = write_artifact(
        CATALOG, "accepted-task-result", anchors, accepted_v3,
        state="active", bindings={"plan": "plan-stage5", "task": "task-stage5"},
    )
    current_narrowed, prior_full_tree = review_identity.canonical_plan_tree_identities(
        workspace, "plan-stage5"
    )
    assert current_narrowed != prior_full_tree

    # Historical full-tree integrated review is discovered and accepted alongside a current narrowed final review.
    candidate = _candidate(workspace)
    hist_integrated = {
        **_review_semantics(candidate, authority_identity=prior_full_tree, verdict="repair"),
        "artifact_type": "implementation-review", "schema_version": 4,
        "id": "review-integrated-hist", "plan_id": "plan-stage5", "task_id": None,
        "scope": "integrated", "date_created": "2026-09-20", "last_updated": "2026-09-20",
    }
    hist_integrated_rec = write_artifact(
        review_runtime.CURRENT_CATALOG, "implementation-review", anchors, hist_integrated,
        state="active", bindings={"plan": "plan-stage5"},
    )
    final_base = dict(read_artifact(
        CATALOG, "final-workflow-review", anchors,
        identity="final-stage5", state="active", bindings={"plan": "plan-stage5"},
    )["data"])
    final_base["accepted_results"] = [
        {"id": "accepted-stage5", "task_id": "task-stage5", "sha256": accepted_v3_rec["digest"]}
    ]
    final_narrowed = {
        **final_base,
        "plan_identity": current_narrowed,
        "accepted_reviews": [
            *final_base["accepted_reviews"],
            {"id": "review-integrated-hist", "sha256": hist_integrated_rec["digest"]},
        ],
    }
    discovered = review_runtime._current_plan_integrated_review_refs(
        _args(workspace, plan_id="plan-stage5"), final_narrowed, anchors=anchors,
    )
    assert {"id": "review-integrated-hist", "sha256": hist_integrated_rec["digest"]} in discovered
    review_runtime.validate_final_workflow_chain(
        _args(workspace, plan_id="plan-stage5"), final_narrowed, anchors=anchors,
    )
    review_runtime.validate_final_workflow_chain(
        _args(workspace, plan_id="plan-stage5"),
        {**final_narrowed, "plan_identity": prior_full_tree},
        finalization=True,
        anchors=anchors,
    )

    # Current narrowed integrated + final reviews survive closure bookkeeping, editorial, and unrelated shared-spec edits.
    narrowed_integrated = {
        **hist_integrated,
        "id": "review-integrated-narrowed",
        "authority_identity": current_narrowed,
    }
    narrowed_integrated_rec = write_artifact(
        review_runtime.CURRENT_CATALOG, "implementation-review", anchors, narrowed_integrated,
        state="active", bindings={"plan": "plan-stage5"},
    )
    plan_rec = read_artifact(
        CATALOG, "root-plan", anchors, identity="plan-stage5", state="active",
        bindings={"source_spec": "spec-stage5"},
    )
    edited_plan = dict(plan_rec["data"])
    edited_plan["goal"] = "Reworded editorial plan goal"
    edited_plan["risks"] = [{"risk": "bookkeeping note"}]
    edited_plan["knowledge_base_update"] = {"action": "update", "reason": "Closure bookkeeping."}
    write_artifact(
        CATALOG, "root-plan", anchors, edited_plan, state="active",
        bindings={"source_spec": "spec-stage5"},
    )
    spec_rec = read_artifact(CATALOG, "specification", anchors, identity="spec-stage5", state="active")
    write_artifact(
        CATALOG, "specification", anchors, spec_rec["data"], state="active",
        body=str(spec_rec["body"]) + "\n- **REQ-099:** Unrelated shared-spec obligation.\n",
    )

    final_after_bookkeeping = {
        **final_base,
        "plan_identity": current_narrowed,
        "accepted_reviews": [
            *final_base["accepted_reviews"],
            {"id": "review-integrated-narrowed", "sha256": narrowed_integrated_rec["digest"]},
        ],
    }
    discovered_after = review_runtime._current_plan_integrated_review_refs(
        _args(workspace, plan_id="plan-stage5"), final_after_bookkeeping, anchors=anchors,
    )
    assert {"id": "review-integrated-narrowed", "sha256": narrowed_integrated_rec["digest"]} in discovered_after
    assert {"id": "review-integrated-hist", "sha256": hist_integrated_rec["digest"]} not in discovered_after
    review_runtime.validate_final_workflow_chain(
        _args(workspace, plan_id="plan-stage5"), final_after_bookkeeping, anchors=anchors,
    )

    # Mutating an allocated obligation still invalidates both final and integrated authority.
    spec_after = read_artifact(CATALOG, "specification", anchors, identity="spec-stage5", state="active")
    write_artifact(
        CATALOG, "specification", anchors, spec_after["data"], state="active",
        body=str(spec_after["body"]).replace(
            "Complete Stage 5 finalization.",
            "Complete Stage 5 finalization with changed contract.",
        ),
    )
    assert review_runtime._current_plan_integrated_review_refs(
        _args(workspace, plan_id="plan-stage5"), final_after_bookkeeping, anchors=anchors,
    ) == []
    with pytest.raises(SystemExit, match="plan/specification identity is stale"):
        review_runtime.validate_final_workflow_chain(
            _args(workspace, plan_id="plan-stage5"), final_after_bookkeeping, anchors=anchors,
        )
    final_updated_plan_id = {
        **final_after_bookkeeping,
        "plan_identity": review_identity.canonical_plan_tree_identity(workspace, "plan-stage5"),
    }
    with pytest.raises(SystemExit, match="integrated review authority is stale"):
        review_runtime.validate_final_workflow_chain(
            _args(workspace, plan_id="plan-stage5"), final_updated_plan_id, anchors=anchors,
        )


def test_l7_write_accepted_task_result_accepts_historical_projection_and_preserves_chain_consistency(
    workspace: Path, tmp_path: Path,
) -> None:
    _write_stage5_plan_tree(workspace)
    anchors = {"workspace_root": workspace}
    current_id, historical_id, *_ = review_identity._task_authority_identities(
        workspace, "plan-stage5", "task-stage5"
    )
    assert current_id != historical_id

    exec_input = _write_yaml(tmp_path, "exec-l7.yaml", _executor_semantics())
    exec_rec = handoffs.write_executor_result(
        _args(
            workspace, id="result-stage5", plan_id="plan-stage5",
            task_id="task-stage5", content_file=str(exec_input),
        )
    )
    candidate = _candidate(workspace)
    hist_review = {
        **_review_semantics(candidate, authority_identity=historical_id, verdict="accept"),
        "artifact_type": "implementation-review", "schema_version": 4,
        "id": "review-stage5", "plan_id": "plan-stage5", "task_id": "task-stage5",
        "date_created": "2026-09-20", "last_updated": "2026-09-20",
    }
    review_rec = write_artifact(
        review_runtime.CURRENT_CATALOG, "implementation-review", anchors, hist_review,
        state="active", bindings={"plan": "plan-stage5", "task": "task-stage5"},
    )
    accepted_input = _write_yaml(
        tmp_path,
        "accepted-l7.yaml",
        {
            "product_identity": {"kind": "worktree", "sha256": candidate["sha256"]},
            "executor_result": {"id": "result-stage5", "sha256": exec_rec["digest"]},
            "implementation_review": {"id": "review-stage5", "sha256": review_rec["digest"]},
            "validation_outcomes": [{"id": "VAL-001", "result": "passed", "summary": "Focused pass."}],
            "unresolved_material_defects": [],
            "knowledge_disposition": {"action": "none", "reason": "No durable update."},
        },
    )
    written_acc = review_runtime.write_accepted_task_result(
        _args(
            workspace, id="accepted-stage5", plan_id="plan-stage5",
            task_id="task-stage5", content_file=str(accepted_input),
        )
    )
    stored_acc = read_artifact(
        review_runtime.CURRENT_CATALOG, "accepted-task-result", anchors,
        identity="accepted-stage5", state="active",
        bindings={"plan": "plan-stage5", "task": "task-stage5"},
    )["data"]
    assert stored_acc["authority_identity"] == historical_id

    head = subprocess.run(
        ["git", "-C", str(workspace), "rev-parse", "HEAD"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    final_data = {
        "specification_id": "spec-stage5",
        "plan_identity": review_identity.canonical_plan_tree_identity(workspace, "plan-stage5"),
        "candidate_identity": {"kind": "worktree", "sha256": candidate["sha256"]},
        "coverage": {"planned": 1, "accepted": 1, "missing": []},
        "accepted_results": [
            {"id": "accepted-stage5", "task_id": "task-stage5", "sha256": written_acc["digest"]}
        ],
        "accepted_reviews": [{"id": "review-stage5", "sha256": review_rec["digest"]}],
        "test_outcomes": [{"id": "VAL-001", "result": "passed", "summary": "Focused pass."}],
        "unresolved_material_defects": [],
        "knowledge_disposition": {"action": "none", "reason": "No durable update."},
        "semantic_model_disposition": {"disposition": "not-needed", "rationale": "Test fixture"},
        "knowledge_return": {"status": "not-needed", "reference": None},
        "repository_finalization": {"repositories": [{"repository_id": "source", "root": str(workspace), "head": head}]},
        "verdict": "accept",
        "archive_ready": True,
        "reasons": ["Historical projection acceptance remains consistent."],
    }
    review_runtime.validate_final_workflow_chain(
        _args(workspace, plan_id="plan-stage5"), final_data, anchors=anchors,
    )

    # Genuine semantic mutation after review still rejects write_accepted_task_result.
    task_rec = read_artifact(
        CATALOG, "task", anchors, identity="task-stage5", state="active",
        bindings={"plan": "plan-stage5", "phase": "phase-stage5"},
    )
    mutated_task = dict(task_rec["data"])
    mutated_task["steps"] = [*mutated_task["steps"], "mutated after historical review"]
    write_artifact(
        CATALOG, "task", anchors, mutated_task, state="active",
        bindings={"plan": "plan-stage5", "phase": "phase-stage5"},
    )
    with pytest.raises(SystemExit, match="implementation review authority is stale"):
        review_runtime.write_accepted_task_result(
            _args(
                workspace, id="accepted-stage5-stale", plan_id="plan-stage5",
                task_id="task-stage5", content_file=str(accepted_input),
            )
        )


