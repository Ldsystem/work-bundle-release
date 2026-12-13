from __future__ import annotations

import hashlib
import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts/orchestration"))
import bounded_closure as bounded  # noqa: E402


def _workspace(tmp_path: Path, *, control: dict[str, object] | None) -> Path:
    wb = tmp_path / ".work-bundle"
    wb.mkdir(parents=True)
    metadata: dict[str, object] = {
        "metadata_version": 4,
        "workspace": {"id": "ws-1"},
    }
    if control is not None:
        metadata["orchestration_control"] = control
    (wb / "project.yaml").write_text(
        yaml.safe_dump(metadata, sort_keys=False), encoding="utf-8"
    )
    return tmp_path


def _control() -> dict[str, object]:
    return {
        "schema_version": 1,
        "blockers": [{
            "id": "BLOCK-1",
            "status": "active",
            "origin_plan": "old-flow",
            "specification": ".work-bundle/orchestration/spec/active/block.md",
        }],
        "implementation_exemptions": [{
            "flow_id": "allowed-flow",
            "blocker_id": "BLOCK-1",
            "status": "active",
        }],
    }


def _write_blocker_evidence(root: Path) -> Path:
    spec = root / ".work-bundle/orchestration/spec/active/block.md"
    spec.parent.mkdir(parents=True)
    spec.write_text("# unresolved\n", encoding="utf-8")
    return spec


def test_active_blocker_denies_other_flow_and_names_evidence(tmp_path: Path) -> None:
    root = _workspace(tmp_path, control=_control())
    spec = _write_blocker_evidence(root)

    with pytest.raises(bounded.BoundedClosureError) as captured:
        bounded.require_orchestration_admission(
            root, operation="ordinary_new", flow_id="other-flow"
        )

    assert captured.value.code == "WB_ORCHESTRATION_ADMISSION_BLOCKED"
    detail = captured.value.detail or ""
    assert all(value in detail for value in (
        str(root / ".work-bundle/project.yaml"),
        "BLOCK-1",
        str(spec),
        "orch-bounded-closure",
    ))
    assert bounded.require_orchestration_admission(
        root, operation="ordinary_new", flow_id="allowed-flow"
    )["status"] == "admitted"
    assert bounded.require_orchestration_admission(
        root, operation="read_only", flow_id=None
    )["status"] == "admitted"


def test_absent_control_is_allowed_but_malformed_or_missing_evidence_fails_closed(
    tmp_path: Path,
) -> None:
    absent = _workspace(tmp_path / "absent", control=None)
    assert bounded.require_orchestration_admission(
        absent, operation="ordinary_new", flow_id="new"
    )["status"] == "admitted"

    malformed = _workspace(
        tmp_path / "malformed",
        control={"schema_version": 1, "blockers": {}},
    )
    with pytest.raises(bounded.BoundedClosureError, match="WB_POST_EXECUTION_POLICY_INVALID"):
        bounded.require_orchestration_admission(
            malformed, operation="ordinary_new", flow_id="new"
        )

    missing = _workspace(tmp_path / "missing", control=_control())
    with pytest.raises(
        bounded.BoundedClosureError,
        match="WB_ORCHESTRATION_BLOCKER_EVIDENCE_INVALID",
    ):
        bounded.require_orchestration_admission(
            missing, operation="ordinary_new", flow_id="other"
        )


def test_blocker_evidence_symlink_is_rejected_before_resolution(tmp_path: Path) -> None:
    root = _workspace(tmp_path / "workspace", control=_control())
    real = root / ".work-bundle/orchestration/spec/active/real.md"
    real.parent.mkdir(parents=True)
    real.write_text("# unresolved\n", encoding="utf-8")
    link = real.with_name("block.md")
    try:
        link.symlink_to(real)
    except OSError as error:
        pytest.skip(f"symlink creation unavailable: {error}")

    with pytest.raises(
        bounded.BoundedClosureError,
        match="WB_ORCHESTRATION_BLOCKER_EVIDENCE_INVALID",
    ):
        bounded.require_orchestration_admission(
            root, operation="ordinary_new", flow_id="other"
        )


def test_blocker_reference_cannot_erase_link_component_with_parent_traversal(
    tmp_path: Path,
) -> None:
    control = _control()
    control["blockers"][0]["specification"] = (
        "detour/../.work-bundle/orchestration/spec/active/block.md"
    )
    root = _workspace(tmp_path / "workspace", control=control)
    _write_blocker_evidence(root)
    detour = root / "detour"
    try:
        detour.symlink_to(root / ".work-bundle", target_is_directory=True)
    except OSError as error:
        pytest.skip(f"symlink creation unavailable: {error}")

    with pytest.raises(
        bounded.BoundedClosureError,
        match="WB_ORCHESTRATION_BLOCKER_EVIDENCE_INVALID",
    ):
        bounded.require_orchestration_admission(
            root, operation="ordinary_new", flow_id="other"
        )


def test_workspace_symlink_is_rejected_before_resolution(tmp_path: Path) -> None:
    root = _workspace(tmp_path / "workspace", control=None)
    alias = tmp_path / "workspace-alias"
    try:
        alias.symlink_to(root, target_is_directory=True)
    except OSError as error:
        pytest.skip(f"symlink creation unavailable: {error}")

    with pytest.raises(
        bounded.BoundedClosureError,
        match="WB_POST_EXECUTION_WORKSPACE_INVALID",
    ):
        bounded.require_orchestration_admission(
            alias, operation="ordinary_new", flow_id="new"
        )


@pytest.mark.skipif(os.name != "nt", reason="native Windows junction behavior")
def test_blocker_evidence_junction_is_rejected_before_resolution(tmp_path: Path) -> None:
    root = _workspace(tmp_path / "workspace", control=_control())
    target = root / ".work-bundle/real-active"
    target.mkdir(parents=True)
    (target / "block.md").write_text("# unresolved\n", encoding="utf-8")
    active = root / ".work-bundle/orchestration/spec/active"
    active.parent.mkdir(parents=True)
    subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(active), str(target)],
        check=True,
        capture_output=True,
        text=True,
    )

    with pytest.raises(
        bounded.BoundedClosureError,
        match="WB_ORCHESTRATION_BLOCKER_EVIDENCE_INVALID",
    ):
        bounded.require_orchestration_admission(
            root, operation="ordinary_new", flow_id="other"
        )


def test_restore_exception_merges_backup_blocker_without_erasing_newer_control(
    tmp_path: Path,
) -> None:
    original = _control()
    original.pop("implementation_exemptions")
    backup = tmp_path / "before.yaml"
    backup.write_text(
        yaml.safe_dump(
            {"metadata_version": 4, "orchestration_control": original},
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    digest = hashlib.sha256(backup.read_bytes()).hexdigest()
    current = _control()
    current["newer_field"] = {"preserve": True}
    current["blockers"] = [{
        "id": "OTHER",
        "status": "active",
        "specification": "other.md",
    }]
    root = _workspace(tmp_path / "workspace", control=current)

    bounded.restore_implementation_exception(
        root,
        backup_path=backup,
        backup_sha256=digest,
        flow_id="allowed-flow",
        blocker_id="BLOCK-1",
    )

    restored = yaml.safe_load(
        (root / ".work-bundle/project.yaml").read_text(encoding="utf-8")
    )["orchestration_control"]
    assert restored["newer_field"] == {"preserve": True}
    assert {item["id"] for item in restored["blockers"]} == {"OTHER", "BLOCK-1"}
    assert restored.get("implementation_exemptions", []) == []


def test_empty_and_none_flow_id_never_match_exemptions(tmp_path: Path) -> None:
    control = _control()
    control["implementation_exemptions"] = [
        {"flow_id": None, "blocker_id": "BLOCK-1", "status": "active"},
        {"flow_id": "", "blocker_id": "BLOCK-1", "status": "active"},
        {"flow_id": "   ", "blocker_id": "BLOCK-1", "status": "active"},
    ]
    root = tmp_path / "ws"
    (root / ".work-bundle").mkdir(parents=True)
    (root / ".work-bundle/project.yaml").write_text(
        yaml.safe_dump({
            "metadata_version": 4,
            "authority": "canonical",
            "workspace": {"id": "wb-ws-1", "slug": "ws", "mode": "multi-repository"},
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
            "orchestration_control": control,
        }, sort_keys=False),
        encoding="utf-8",
    )
    _write_blocker_evidence(root)

    for flow in (None, "", "   "):
        with pytest.raises(
            bounded.BoundedClosureError,
            match="WB_ORCHESTRATION_ADMISSION_BLOCKED",
        ):
            bounded.require_orchestration_admission(
                root, operation="ordinary_new", flow_id=flow
            )


def test_resolve_working_workspace_external_member_without_id_segment_and_symlink_safety(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = tmp_path / "cfg"
    (cfg / "registry").mkdir(parents=True)
    ws = _workspace(tmp_path / "control-plane-ws", control=None)
    ext_repo = tmp_path / "attached-member-repo"
    (ext_repo / "sub").mkdir(parents=True)
    target_file = ext_repo / "sub/file.py"
    target_file.write_text("# member source\n", encoding="utf-8")

    (cfg / "bootstrap.yaml").write_text(
        yaml.safe_dump({"project_registry": str(cfg / "registry/projects.yaml")}),
        encoding="utf-8",
    )
    (cfg / "registry/projects.yaml").write_text(
        yaml.safe_dump({
            "device_bindings": {
                "wb-999-missing-segment": {
                    "workspace_root": str(ws),
                    "repositories": [{"id": "ext", "project_root": str(ext_repo)}],
                }
            }
        }),
        encoding="utf-8",
    )
    monkeypatch.setenv("WB_CONFIG_ROOT", str(cfg))

    assert bounded.resolve_working_workspace(target_file) == ws.resolve()

    outside = tmp_path / "outside"
    outside.mkdir()
    outside_file = outside / "secret.py"
    outside_file.write_text("# secret\n", encoding="utf-8")
    file_link = ext_repo / "file-link.py"
    sub_link = ext_repo / "link-sub"
    try:
        sub_link.symlink_to(outside, target_is_directory=True)
        file_link.symlink_to(outside_file)
    except OSError as error:
        pytest.skip(f"symlink creation unavailable: {error}")

    assert bounded.resolve_working_workspace(sub_link) is None
    assert bounded.resolve_working_workspace(file_link) is None

    # Unresolved OS symlink ancestor paths (e.g., macOS /var/folders/... while registry stores /private/var/folders/...) resolve cleanly.
    import tempfile
    with tempfile.TemporaryDirectory(prefix="wb-ext-") as td:
        td_ext_unresolved = Path(td) / "ext-member" / "nested"
        td_ext_unresolved.mkdir(parents=True)
        td_file = td_ext_unresolved / "app.py"
        td_file.write_text("# app\n", encoding="utf-8")
        (cfg / "registry/projects.yaml").write_text(
            yaml.safe_dump({
                "device_bindings": {
                    "wb-999-missing-segment": {
                        "workspace_root": str(ws),
                        "repositories": [{"id": "ext", "project_root": str((Path(td) / "ext-member").resolve())}],
                    }
                }
            }),
            encoding="utf-8",
        )
        assert bounded.resolve_working_workspace(td_file) == ws.resolve()

    # Link-like configured project_root or workspace_root must also be rejected.
    link_repo = tmp_path / "link-repo"
    link_repo.symlink_to(ext_repo, target_is_directory=True)
    (cfg / "registry/projects.yaml").write_text(
        yaml.safe_dump({
            "device_bindings": {
                "wb-999-missing-segment": {
                    "workspace_root": str(ws),
                    "repositories": [{"id": "ext", "project_root": str(link_repo)}],
                }
            }
        }),
        encoding="utf-8",
    )
    assert bounded.resolve_working_workspace(link_repo / "sub") is None


def test_restore_exception_preserves_existing_blocker_id(tmp_path: Path) -> None:
    original = _control()
    original.pop("implementation_exemptions")
    backup = tmp_path / "before.yaml"
    backup.write_text(
        yaml.safe_dump(
            {"metadata_version": 4, "orchestration_control": original},
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    digest = hashlib.sha256(backup.read_bytes()).hexdigest()
    current = _control()
    current["blockers"] = [{
        "id": "BLOCK-1",
        "status": "active",
        "origin_plan": "updated-flow",
        "specification": ".work-bundle/orchestration/spec/active/newer.md",
    }]
    root = _workspace(tmp_path / "workspace", control=current)

    bounded.restore_implementation_exception(
        root,
        backup_path=backup,
        backup_sha256=digest,
        flow_id="allowed-flow",
        blocker_id="BLOCK-1",
    )

    restored = yaml.safe_load(
        (root / ".work-bundle/project.yaml").read_text(encoding="utf-8")
    )["orchestration_control"]
    assert len(restored["blockers"]) == 1
    assert restored["blockers"][0]["origin_plan"] == "updated-flow"
    assert restored["blockers"][0]["specification"] == ".work-bundle/orchestration/spec/active/newer.md"
    assert restored.get("implementation_exemptions", []) == []


def test_specs_task_plans_and_plans_admission_gates_and_auto_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    import dispatcher
    import plans
    import specs
    import task_plans
    from core import now_date

    today = now_date().replace("-", "")
    auto_spec = f"spec-{today}-001"
    control = _control()
    control["implementation_exemptions"] = [
        {"flow_id": None, "blocker_id": "BLOCK-1", "status": "active"},
        {"flow_id": auto_spec, "blocker_id": "BLOCK-1", "status": "active"},
        {"flow_id": "task-plan-exempt", "blocker_id": "BLOCK-1", "status": "active"},
        {"flow_id": "plan-exempt", "blocker_id": "BLOCK-1", "status": "active"},
    ]
    root = tmp_path / "ws"
    (root / ".work-bundle").mkdir(parents=True)
    (root / ".work-bundle/project.yaml").write_text(
        yaml.safe_dump({
            "metadata_version": 4,
            "authority": "canonical",
            "workspace": {"id": "wb-ws-1", "slug": "ws", "mode": "multi-repository"},
            "control_plane": {
                "schema_version": 1,
                "repository": {"remote": "https://example.invalid/cp.git"},
                "sync_policy": {"mode": "manual"},
            },
            "source_repositories": [{
                "id": "work-bundle-main",
                "role": "source",
                "default_branch": "main",
                "locator": {"type": "manual", "value": "."},
                "remote": {"canonical": "https://example.invalid/main.git"},
                "workspace_binding": {"type": "member", "name": "work-bundle-main"},
                "materialization": {"required": True},
                "operation_policy": "inherit",
            }],
            "orchestration_control": control,
        }, sort_keys=False),
        encoding="utf-8",
    )
    _write_blocker_evidence(root)
    for rel_dir in (
        ".work-bundle/orchestration/spec/active",
        ".work-bundle/orchestration/spec/archived",
        ".work-bundle/orchestration/plan/active",
        ".work-bundle/orchestration/plan/archived",
    ):
        (root / rel_dir).mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr("core.resolve_workspace_root", lambda _args, r=root: r)
    for module in (specs, task_plans, plans):
        monkeypatch.setattr(module, "resolve_workspace_root", lambda _args, r=root: r)
        if hasattr(module, "orchestration_root"):
            monkeypatch.setattr(module, "orchestration_root", lambda _args, r=root: r / ".work-bundle/orchestration")
        if hasattr(module, "init_dirs"):
            monkeypatch.setattr(module, "init_dirs", lambda _args: None)
        if hasattr(module, "rel"):
            monkeypatch.setattr(module, "rel", lambda path, _args, r=root: Path(path).resolve().relative_to(r.resolve()).as_posix())

    spec_yaml = tmp_path / "spec.yaml"
    spec_yaml.write_text(
        yaml.safe_dump({
            "project": "demo", "source_knowledge": [], "related_handoffs": [], "tags": ["orchestration"],
            "execution_workspace": {"isolation": "existing", "profile": "default", "cleanup": "manual"},
            "initial_user_purpose": "Admission check.",
            "requirement_breakdown": ["Admission rule", "Plan check"],
            "truth_basis": {
                "purpose": "Admission.", "as_is_evidence": ["Current check."],
                "decision_authority": ["none-relevant"], "expected_delta": ["Tested."], "conflict_status": "clear",
            },
            "scope": {"read": ["scripts/"], "write": ["scripts/"], "effects": ["Fixture"]},
            "obligations": [
                {"id": "REQ-001A", "kind": "requirement", "text": "Admission rule."},
                {"id": "AC-001", "kind": "acceptance", "text": "Plan check."},
            ],
            "business_flow": {
                "source_basis": {"kind": "authored", "availability": "unavailable", "repository_ids": [], "summary": "Fixture"},
                "nodes": [{"id": "bf-admit", "title": "Admit", "summary": "Admit", "repository_ids": []}],
            },
            "implementation_flow": {
                "nodes": [{"id": "if-admit", "title": "Impl", "summary": "Impl", "repository_ids": [], "business_target_ids": ["bf-admit"]}],
            },
            "knowledge_disposition": {"disposition": "not-needed", "rationale": "Fixture"},
            "semantic_model_disposition": {"disposition": "not-needed", "rationale": "Fixture"},
        }, sort_keys=False),
        encoding="utf-8",
    )
    tp_yaml = tmp_path / "tp.yaml"
    tp_yaml.write_text(
        yaml.safe_dump({
            "outcome": None,
            "goal": "Retain.",
            "methodology": {"method": "direct", "capabilities": []},
            "scope": {"read": [], "write": ["x"], "effects": ["Fixture"]},
            "steps": [{"id": "step-1", "summary": "Check."}],
            "essential_checks": ["pytest -q"],
        }, sort_keys=False),
        encoding="utf-8",
    )
    plan_yaml = tmp_path / "plan.yaml"
    plan_yaml.write_text(
        yaml.safe_dump({
            "source_coverage": [{
                "source_id": "REQ-001A", "obligation_kind": "requirement",
                "phase_ids": ["phase-exempt"], "task_ids": ["task-exempt"], "validation_ids": ["VAL-001"],
            }],
            "authority": {"decision_authority": ["none-relevant"]},
            "strategy": {"summary": "Admission test slice."},
            "phase_index": [{"id": "phase-exempt", "order": 1}],
            "dependency_graph": {"edges": []},
            "risks": [],
            "validation_strategy": [{"id": "VAL-001", "kind": "process"}],
            "completion_criteria": ["Admitted cleanly."],
            "knowledge_base_update": {"action": "update"},
            "semantic_loop": {"result": "converged"},
            "execution_workspace": {"isolation": "existing", "profile": "default", "cleanup": "manual"},
        }),
        encoding="utf-8",
    )
    phase_yaml = tmp_path / "phase.yaml"
    phase_yaml.write_text(
        yaml.safe_dump({
            "order": 1, "source_ids": ["REQ-001A", "AC-001"], "depends_on": [],
            "task_index": [{"id": "task-exempt", "order": 1}], "barriers": [],
            "validation": [{"id": "VAL-001", "kind": "process"}],
            "completion_criteria": ["Admitted cleanly."],
            "allocated_rules": [], "allocated_skills": ["dev-test-driven-development"],
        }),
        encoding="utf-8",
    )

    parser = dispatcher.build_parser()
    # Auto-ID derived before admission allows exempted spec-...-001 and blocks subsequent auto-ID spec-...-002.
    args = parser.parse_args([
        "--workspace-root", str(root), "write-spec",
        "--title", "Auto Exempt", "--purpose", "P", "--component", "orch",
        "--status", "verified", "--content-file", str(spec_yaml),
    ])
    args.func(args)
    capsys.readouterr()
    assert (root / f".work-bundle/orchestration/spec/active/{auto_spec}.spec.yaml").is_file()

    task_yaml = tmp_path / "task.yaml"
    task_yaml.write_text(
        yaml.safe_dump({
            "order": 1, "task_type": "implementation", "source_ids": ["REQ-001A", "AC-001"],
            "source_node_ids": ["if-admit"],
            "source_obligations": [
                {"source_id": "REQ-001A", "semantic": "Admission rule."},
                {"source_id": "AC-001", "semantic": "Plan check."},
            ],
            "truth_basis": {
                "purpose": "Admission.", "as_is_evidence": ["Current check."],
                "decision_authority": ["none-relevant"], "expected_delta": ["Tested."], "conflict_status": "clear",
            },
            "depends_on": [], "source_files": ["work-bundle-main/scripts/orchestration/plans.py"],
            "target_files": ["work-bundle-main/scripts/orchestration/plans.py"], "target_symbols": ["_require_plan_admission"],
            "interfaces": {"consumes": ["REQ-001A"], "produces": [], "external_targets": []},
            "steps": ["Gate task write."],
            "validation": [{
                "id": "VAL-001", "kind": "process",
                "process": {"argv": ["python3", "-m", "pytest", "-q"], "repository_id": "work-bundle-main", "working_directory": ".", "timeout_seconds": 300},
                "proves": ["AC-001"], "expected": "passed", "invariant_ids": ["INV-001"],
                "capability_reason": "Admission check.",
            }],
            "evidence_capability": {
                "result": "mapped", "reason": "Admission check.",
                "invariants": [{
                    "id": "INV-001", "source_ids": ["AC-001"], "invariant": "Admitted task writes.",
                    "boundary": "component", "oracle": "VAL-001", "capability_reason": "Checked.",
                    "freshness": "current_task_batch", "task_id": "task-exempt",
                    "evidence_ids": ["VAL-001"], "closure_result": "pending",
                }],
            },
            "completion_criteria": ["Task writes pass when exempted."],
            "methodology": {"primary": "tdd", "required_skills": ["dev-test-driven-development"]},
            "executor_profile": {"capability": "judgment", "context_mode": "compiled-brief", "review_capability": "judgment"},
            "acceptance_review": {"required": False, "reviewer_independent": False, "verdict": "pending", "reviewed_head": "", "findings": []},
            "allocated_rules": [], "allocated_skills": ["dev-test-driven-development"], "handoff_contract": "executor-result-v2",
        }),
        encoding="utf-8",
    )

    for argv in (
        ["--workspace-root", str(root), "write-spec", "--title", "Blocked", "--purpose", "P", "--component", "orch", "--content-file", str(spec_yaml)],
        ["--workspace-root", str(root), "write-task-plan", "--title", "Blocked TP", "--content-file", str(tp_yaml)],
        ["--workspace-root", str(root), "write-plan", "--title", "Blocked", "--purpose", "P", "--component", "orch", "--source-spec-id", auto_spec, "--content-file", str(plan_yaml)],
        ["--workspace-root", str(root), "write-phase", "--plan-id", "plan-blocked", "--phase-id", "phase-1", "--title", "P", "--content-file", str(phase_yaml)],
        ["--workspace-root", str(root), "write-task", "--plan-id", "plan-blocked", "--phase-id", "phase-1", "--task-id", "task-1", "--title", "T", "--content-file", str(phase_yaml)],
        ["--workspace-root", str(root), "amend-task", "--plan-id", "plan-blocked", "--phase-id", "phase-1", "--task-id", "task-1", "--title", "T", "--content-file", str(phase_yaml)],
    ):
        blocked = parser.parse_args(argv)
        with pytest.raises(bounded.BoundedClosureError, match="WB_ORCHESTRATION_ADMISSION_BLOCKED"):
            blocked.func(blocked)

    for argv in (
        ["--workspace-root", str(root), "write-task-plan", "--id", "task-plan-exempt", "--title", "Exempt TP", "--content-file", str(tp_yaml)],
        ["--workspace-root", str(root), "write-plan", "--id", "plan-exempt", "--title", "Exempt", "--purpose", "P", "--component", "orch", "--source-spec-id", auto_spec, "--content-file", str(plan_yaml)],
        ["--workspace-root", str(root), "write-phase", "--plan-id", "plan-exempt", "--phase-id", "phase-exempt", "--title", "P1", "--content-file", str(phase_yaml)],
        ["--workspace-root", str(root), "write-task", "--plan-id", "plan-exempt", "--phase-id", "phase-exempt", "--task-id", "task-exempt", "--title", "T1", "--content-file", str(task_yaml)],
        ["--workspace-root", str(root), "amend-task", "--plan-id", "plan-exempt", "--phase-id", "phase-exempt", "--task-id", "task-exempt", "--title", "T1 Amended", "--content-file", str(task_yaml)],
    ):
        allowed = parser.parse_args(argv)
        allowed.func(allowed)
        capsys.readouterr()
    assert (root / ".work-bundle/orchestration/plan/active/task-plan-exempt.task-plan.yaml").is_file()
    assert (root / ".work-bundle/orchestration/plan/active/plan-exempt.plan.yaml").is_file()
    assert (root / ".work-bundle/orchestration/plan/active/plan-exempt/phase-exempt.phase.yaml").is_file()
    assert (root / ".work-bundle/orchestration/plan/active/plan-exempt/phase-exempt/task-exempt.task.yaml").is_file()
