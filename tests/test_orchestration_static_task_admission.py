from __future__ import annotations

import json
import sys
from pathlib import Path

import jsonschema
import pytest
import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]
ORCHESTRATION = REPO_ROOT / "scripts" / "orchestration"
sys.path.insert(0, str(ORCHESTRATION))

import execution_context  # noqa: E402
import plans  # noqa: E402
from artifact_store import read_artifact, write_artifact  # noqa: E402
from test_orchestration_plans import CATALOG, _args, _write_yaml, _create_tree, workspace  # noqa: E402

BRIEF_V2_SCHEMA = json.loads(
    (REPO_ROOT / "references/assets/orchestration/contract/compiled-task-brief-v2.schema.json").read_text(encoding="utf-8")
)


def _assert_valid_v2(brief: dict) -> None:
    jsonschema.Draft202012Validator(BRIEF_V2_SCHEMA).validate(
        {"task_brief": execution_context._plain_brief_for_validation(brief)}
    )


@pytest.fixture(autouse=True)
def canonical_compiler_root(workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(execution_context, "resolve_workspace_root", lambda _args: workspace)


def _bind_v4_members(workspace: Path, monkeypatch: pytest.MonkeyPatch, names: list[str]) -> None:
    core = execution_context._loaded_core

    metadata = {
        "metadata_version": 4, "authority": "canonical",
        "workspace": {"id": "wb-test", "slug": "test", "mode": "multi-repository"},
        "control_plane": {"schema_version": 1, "repository": {"remote": ""}, "sync_policy": {"mode": "manual"}},
        "source_repositories": [
            {"id": name, "role": "source", "remote": {"canonical": f"https://example.com/{name}.git"},
             "default_branch": "main", "workspace_binding": {"type": "member", "name": name},
             "materialization": {"required": True}, "operation_policy": "inherit"}
            for name in names
        ],
    }
    (workspace / ".work-bundle/project.yaml").write_text(yaml.safe_dump(metadata), encoding="utf-8")
    bindings = {}
    for name in names:
        member = workspace / name
        member.mkdir()
        bindings[name] = {
            "project_root": str(member), "checkout_kind": "managed-worktree",
            "git_common_dir": str(workspace / ".work-bundle/git" / f"{name}.git"),
            "observed_at": "2026-09-23T00:00:00Z", "observed_branch": "main",
            "observed_head": "0" * 40,
        }
    registry = {"device_bindings": {"wb-test": {
        "slug": "test", "workspace_root": str(workspace), "repositories": bindings,
    }}}
    monkeypatch.setattr(core._infrastructure, "load_project_registry", lambda **_kwargs: registry)
    monkeypatch.setattr(execution_context, "resolve_workspace_root", core.resolve_workspace_root)


def _clone_task(
    task: dict[str, object], *, task_id: str, phase_id: str, order: int,
    validation_id: str, depends_on: list[str],
) -> dict[str, object]:
    cloned = yaml.safe_load(yaml.safe_dump(task))
    cloned.update(
        id=task_id, phase_id=phase_id, name=task_id, order=order,
        depends_on=depends_on, target_files=[f"scripts/{task_id}.py"],
    )
    cloned["validation"][0]["id"] = validation_id
    cloned["evidence_capability"]["invariants"][0].update(
        task_id=task_id, oracle=validation_id, evidence_ids=[validation_id]
    )
    return cloned


def _store_multiphase_tree(
    workspace: Path, tmp_path: Path,
) -> tuple[Path, dict[str, Path]]:
    plan_path, phase_path, task_path = _create_tree(workspace, tmp_path)
    anchors = {"workspace_root": workspace}
    plan = yaml.safe_load(plan_path.read_text())
    plan["phase_index"] = [
        {"id": "phase-stage4", "order": 1},
        {"id": "phase-consumer", "order": 2},
    ]
    write_artifact(CATALOG, "root-plan", anchors, plan, state="active",
                   bindings={"source_spec": "spec-stage4"})
    first = yaml.safe_load(task_path.read_text())
    consumer = _clone_task(
        first, task_id="task-consumer", phase_id="phase-consumer", order=1,
        validation_id="VAL-CONSUMER", depends_on=["task-stage4"],
    )
    phase = yaml.safe_load(phase_path.read_text())
    phase.update(
        id="phase-consumer", name="Consume the accepted contract", order=2,
        depends_on=["phase-stage4"], task_index=[{"id": "task-consumer", "order": 1}],
        validation=[{"id": "VAL-CONSUMER", "kind": "process"}],
    )
    stored = write_artifact(CATALOG, "phase", anchors, phase, state="active",
                            bindings={"plan": "plan-stage4"})
    task = write_artifact(CATALOG, "task", anchors, consumer, state="active",
                         bindings={"plan": "plan-stage4", "phase": "phase-consumer"})
    return plan_path, {"first_phase": phase_path, "consumer_phase": Path(stored["path"]),
                       "first": task_path, "consumer": Path(task["path"])}


@pytest.mark.parametrize("members", [["repo-main"], ["repo-main", "repo-other"]])
def test_v4_static_admission_and_candidate_keep_each_member_scope(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, members: list[str],
) -> None:
    plan, phase, task = _create_tree(workspace, tmp_path)
    _bind_v4_members(workspace, monkeypatch, members)
    first = yaml.safe_load(task.read_text())
    first["source_files"] = ["repo-main/scripts/read.py"]
    first["target_files"] = ["repo-main/scripts/write.py"]
    first["validation"][0]["process"]["repository_id"] = "repo-main"
    write_artifact(CATALOG, "task", {"workspace_root": workspace}, first, state="active",
                   bindings={"plan": "plan-stage4", "phase": "phase-stage4"})
    if len(members) > 1:
        phase_data = yaml.safe_load(phase.read_text())
        phase_data["task_index"].append({"id": "task-other", "order": 2})
        write_artifact(CATALOG, "phase", {"workspace_root": workspace}, phase_data,
                       state="active", bindings={"plan": "plan-stage4"})
        other = dict(first)
        other.update(id="task-other", name="Other member", order=2,
                     source_files=["repo-main/scripts/shared.py"],
                     target_files=["repo-other/scripts/write.py"])
        other["evidence_capability"] = yaml.safe_load(yaml.safe_dump(first["evidence_capability"]))
        other["evidence_capability"]["invariants"][0]["task_id"] = "task-other"
        other["validation"] = yaml.safe_load(yaml.safe_dump(first["validation"]))
        other["validation"][0]["process"]["repository_id"] = "repo-other"
        write_artifact(CATALOG, "task", {"workspace_root": workspace}, other, state="active",
                       bindings={"plan": "plan-stage4", "phase": "phase-stage4"})

    admitted = execution_context.static_plan_task_admission(workspace, plan)
    for item in admitted:
        _assert_valid_v2(item)
    scopes = {item["task_id"]: item["files"] for item in admitted}
    assert scopes["task-stage4"] == {
        "path_base": "workspace_root",
        "read": ["repo-main/scripts/read.py"], "write": ["repo-main/scripts/write.py"], "forbidden": [],
    }
    if len(members) > 1:
        assert scopes["task-other"] == {
            "path_base": "workspace_root",
            "read": ["repo-main/scripts/shared.py"], "write": ["repo-other/scripts/write.py"], "forbidden": [],
        }
    candidate = dict(first, target_files=["repo-main/scripts/amended.py"])
    _, compiled = execution_context.compile_task_candidate(workspace, task, candidate)
    assert list(compiled.keys()) == ["task_brief"]
    _assert_valid_v2(compiled["task_brief"])
    assert compiled["task_brief"]["files"]["write"] == ["repo-main/scripts/amended.py"]
    assert yaml.safe_load(task.read_text())["target_files"] == ["repo-main/scripts/write.py"]


def test_static_plan_admission_compiles_canonical_yaml_task(
    workspace: Path, tmp_path: Path,
) -> None:
    plan, _phase, task = _create_tree(workspace, tmp_path)

    admitted = execution_context.static_plan_task_admission(workspace, plan)

    assert [item["task_id"] for item in admitted] == ["task-stage4"]
    assert admitted[0]["source_ids"] == ["REQ-001A", "AC-001"]
    assert task.suffixes == [".task", ".yaml"]
    assert not (workspace / ".work-bundle/runtime").exists()


@pytest.mark.parametrize("repository_ids", [[], ["repo-other"]])
def test_native_task_repository_labels_survive_plan_verification(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    repository_ids: list[str],
) -> None:
    plan, _phase, task = _create_tree(workspace, tmp_path)
    _bind_v4_members(workspace, monkeypatch, ["repo-main", "repo-other"])
    semantic = {
        key: value for key, value in yaml.safe_load(task.read_text()).items()
        if key not in plans.TASK_STRUCTURAL_INPUT_FIELDS
    }
    semantic.update(repository_ids=repository_ids,
                    source_files=["repo-main/scripts/read.py"],
                    target_files=["repo-main/scripts/write.py"])
    semantic["validation"][0]["process"]["repository_id"] = "repo-main"
    content = _write_yaml(tmp_path / "task-with-repositories.yaml", semantic)
    plans.cmd_write_task(_args(workspace, id=None, plan_id="plan-stage4",
        phase_id="phase-stage4", task_id="task-stage4", title="Stage 4 task",
        content_file=str(content), status="planned"))
    before = task.read_bytes()
    brief = execution_context.compile_task_authority(workspace, task)

    plans.cmd_set_plan_status(_args(workspace, status="verified"))

    assert yaml.safe_load(plan.read_text())["status"] == "verified"
    assert task.read_bytes() == before
    assert yaml.safe_load(before)["repository_ids"] == repository_ids
    assert brief["files"]["write"] == ["repo-main/scripts/write.py"]


def test_static_task_fields_still_reject_unsupported_extensions(
    workspace: Path, tmp_path: Path,
) -> None:
    _plan, _phase, task = _create_tree(workspace, tmp_path)
    candidate = yaml.safe_load(task.read_text())
    candidate["unsupported_extension"] = []
    with pytest.raises(SystemExit, match="unsupported static contract fields unsupported_extension"):
        execution_context._assert_static_task_fields(candidate, task)


def test_compiler_uses_task_source_obligations_not_specification_body_syntax(
    workspace: Path, tmp_path: Path,
) -> None:
    plan, _phase, task_path = _create_tree(workspace, tmp_path)
    task_data = yaml.safe_load(task_path.read_text(encoding="utf-8"))
    task_data.pop("source_node_ids", None)
    task_path.write_text(yaml.safe_dump(task_data, sort_keys=False), encoding="utf-8")
    yaml_spec = workspace / ".work-bundle/orchestration/spec/active/spec-stage4.spec.yaml"
    spec_data = yaml.safe_load(yaml_spec.read_text(encoding="utf-8"))
    yaml_spec.unlink()
    legacy_md = workspace / ".work-bundle/orchestration/spec/active/spec-stage4.spec.md"
    legacy_front = {
        "artifact_type": "specification",
        "schema_version": 1,
        "id": spec_data["id"],
        "title": spec_data["title"],
        "project": spec_data["project"],
        "status": spec_data["status"],
        "date_created": spec_data["date_created"],
        "last_updated": spec_data["last_updated"],
        "purpose": spec_data["purpose"],
        "component": spec_data["component"],
        "version": spec_data["version"],
        "source_knowledge": spec_data["source_knowledge"],
        "related_handoffs": spec_data["related_handoffs"],
        "tags": spec_data["tags"],
        "execution_workspace": spec_data["execution_workspace"],
    }
    legacy_md.write_text(
        "---\n" + yaml.safe_dump(legacy_front, sort_keys=False) + "---\n"
        "# Prose only\n\nThe body deliberately contains no source-ID headings, bullets, or tables.\n",
        encoding="utf-8",
    )

    admitted = execution_context.static_plan_task_admission(workspace, plan)
    _assert_valid_v2(admitted[0])
    assert admitted[0]["schema_version"] == 2
    assert admitted[0]["phase_id"] == "phase-stage4"
    assert "requirements" not in admitted[0]
    assert "semantic_authority" not in admitted[0]
    assert [
        (item["id"], item["kind"], item["text"])
        for item in admitted[0]["obligations"]
    ] == [
        ("REQ-001A", "requirement", "Preserve exact specification authority in the compiled task."),
        ("AC-001", "requirement", "The canonical YAML task compiles from structured plan authority."),
    ]


@pytest.mark.parametrize("literal", ["REQ-001A", "REQ-999", "EXC-001"])
def test_compiler_preserves_process_and_observation_literals(
    workspace: Path, tmp_path: Path, literal: str,
) -> None:
    _plan, _phase, task_path = _create_tree(workspace, tmp_path)
    task = yaml.safe_load(task_path.read_text())
    process = task["validation"][0]["process"]
    process.update(argv=[literal, "--input", literal], working_directory=literal)
    task["validation"][0].update(
        expected=literal, acceptable_results=[literal], proves=["REQ-001A", "AC-001"]
    )
    task["validation"].append({"kind": "inspection", "mechanism": literal})

    _, compiled = execution_context.compile_task_candidate(workspace, task_path, task)

    validation = compiled["task_brief"]["validation"]
    assert json.dumps(validation[0]["process"], sort_keys=True) == json.dumps(process, sort_keys=True)
    assert validation[0]["expected"] == literal
    assert validation[0]["acceptable_results"] == [literal]
    assert validation[1]["mechanism"] == literal
    assert validation[0]["proves"] == [
        "REQ-001A: Preserve exact specification authority in the compiled task.",
        "AC-001: The canonical YAML task compiles from structured plan authority.",
    ]
    assert not (workspace / ".work-bundle/runtime").exists()


@pytest.mark.parametrize("external_targets", [[], [{
    "target_id": "fixture-service", "permitted_actions": ["readiness", "run"],
    "purpose": "Verify the declared fixture service.",
}]])
def test_compiler_carries_complete_task_instructions_and_external_authority(
    workspace: Path, tmp_path: Path, external_targets: list[dict[str, object]],
) -> None:
    _plan, _phase, task_path = _create_tree(workspace, tmp_path)
    task = yaml.safe_load(task_path.read_text())
    task["steps"] = ["Inspect the exact candidate.", "REQ-001A"]
    task["completion_criteria"] = ["Return the bounded observations.", "AC-001"]
    task["interfaces"]["external_targets"] = external_targets
    before = task_path.read_bytes()

    _, compiled = execution_context.compile_task_candidate(workspace, task_path, task)

    brief = compiled["task_brief"]
    assert brief["steps"] == task["steps"]
    assert brief["completion_criteria"] == task["completion_criteria"]
    assert brief["interfaces"]["external_targets"] == external_targets
    assert brief["interfaces"]["consumes"] == task["interfaces"]["consumes"]
    assert brief["interfaces"]["produces"] == task["interfaces"]["produces"]
    assert task_path.read_bytes() == before
    assert not (workspace / ".work-bundle/runtime").exists()


def test_static_plan_admission_rejects_unknown_dependency(
    workspace: Path, tmp_path: Path,
) -> None:
    plan, _phase, task = _create_tree(workspace, tmp_path)
    data = yaml.safe_load(task.read_text())
    data["depends_on"] = ["task-missing"]
    write_artifact(
        CATALOG, "task", {"workspace_root": workspace}, data, state="active",
        bindings={"plan": "plan-stage4", "phase": "phase-stage4"},
    )

    with pytest.raises(SystemExit, match="static-admission-blocked.*task-missing"):
        execution_context.static_plan_task_admission(workspace, plan)


def test_static_plan_admission_ignores_obsolete_markdown_candidate(
    workspace: Path, tmp_path: Path,
) -> None:
    plan, _phase, _task = _create_tree(workspace, tmp_path)
    legacy = plan.parent / "plan-stage4/phase-stage4/task-shadow.md"
    legacy.write_text("---\nid: task-shadow\nplan_id: plan-stage4\nphase_id: phase-stage4\n---\n")

    admitted = execution_context.static_plan_task_admission(workspace, plan)

    assert [item["task_id"] for item in admitted] == ["task-stage4"]


def test_task_index_is_derived_and_rebuilt_before_compilation(
    workspace: Path, tmp_path: Path,
) -> None:
    plan, _phase, _task = _create_tree(workspace, tmp_path)
    index = workspace / ".work-bundle/orchestration/plan/task-index.jsonl"
    row = json.loads(index.read_text())
    row["phase_id"] = "phase-wrong"
    index.write_text(json.dumps(row) + "\n")

    admitted = execution_context.static_plan_task_admission(workspace, plan)

    assert admitted[0]["task_id"] == "task-stage4"


def test_static_plan_admission_rejects_scope_escape(
    workspace: Path, tmp_path: Path,
) -> None:
    plan, _phase, task = _create_tree(workspace, tmp_path)
    data = yaml.safe_load(task.read_text())
    data["target_files"] = ["../outside.py"]
    write_artifact(
        CATALOG, "task", {"workspace_root": workspace}, data, state="active",
        bindings={"plan": "plan-stage4", "phase": "phase-stage4"},
    )

    with pytest.raises(SystemExit, match="static-admission-blocked.*write scope"):
        execution_context.static_plan_task_admission(workspace, plan)


def test_static_plan_admission_rejects_task_dependency_cycle(
    workspace: Path, tmp_path: Path,
) -> None:
    plan, phase, task = _create_tree(workspace, tmp_path)
    phase_data = yaml.safe_load(phase.read_text())
    phase_data["task_index"] = [
        {"id": "task-stage4", "order": 1},
        {"id": "task-stage4-next", "order": 2},
    ]
    write_artifact(
        CATALOG, "phase", {"workspace_root": workspace}, phase_data, state="active",
        bindings={"plan": "plan-stage4"},
    )
    first = yaml.safe_load(task.read_text())
    first["depends_on"] = ["task-stage4-next"]
    write_artifact(
        CATALOG, "task", {"workspace_root": workspace}, first, state="active",
        bindings={"plan": "plan-stage4", "phase": "phase-stage4"},
    )
    second = yaml.safe_load(task.read_text())
    second.update({"id": "task-stage4-next", "name": "Next task", "order": 2})
    second["depends_on"] = ["task-stage4"]
    second["evidence_capability"]["invariants"][0]["task_id"] = "task-stage4-next"
    write_artifact(
        CATALOG, "task", {"workspace_root": workspace}, second, state="active",
        bindings={"plan": "plan-stage4", "phase": "phase-stage4"},
    )

    with pytest.raises(SystemExit, match="static-admission-blocked: dependency cycle"):
        execution_context.static_plan_task_admission(workspace, plan)


def test_new_verified_plan_refuses_missing_canonical_graph_before_write(
    workspace: Path, tmp_path: Path,
) -> None:
    from test_orchestration_plans import _plan_semantics

    content = _write_yaml(tmp_path / "new-plan.yaml", _plan_semantics())
    store = workspace / ".work-bundle/orchestration"
    before = {path: path.read_bytes() for path in store.rglob("*") if path.is_file()}
    with pytest.raises(SystemExit, match="draft.*qualif"):
        plans.cmd_write_plan(_args(workspace, content_file=str(content), status="verified"))
    assert {path: path.read_bytes() for path in store.rglob("*") if path.is_file()} == before


def test_static_plan_admission_accepts_sequential_phases(workspace: Path, tmp_path: Path) -> None:
    plan, paths = _store_multiphase_tree(workspace, tmp_path)
    admitted = execution_context.static_plan_task_admission(workspace, plan)
    assert {task["task_id"] for task in admitted} == {"task-stage4", "task-consumer"}
    assert yaml.safe_load(paths["consumer"].read_text())["depends_on"] == ["task-stage4"]


@pytest.mark.parametrize("dependencies,error", [
    (["phase-consumer"], "phase dependency cycle"),
    (["phase-missing"], "impossible dependency"),
])
def test_static_plan_admission_rejects_invalid_phase_dependencies(
    workspace: Path, tmp_path: Path, dependencies: list[str], error: str,
) -> None:
    plan, paths = _store_multiphase_tree(workspace, tmp_path)
    phase = yaml.safe_load(paths["first_phase"].read_text())
    phase["depends_on"] = dependencies
    write_artifact(CATALOG, "phase", {"workspace_root": workspace}, phase,
                   state="active", bindings={"plan": "plan-stage4"})
    with pytest.raises(SystemExit, match=error):
        execution_context.static_plan_task_admission(workspace, plan)


def test_phase_writer_rejects_cycle_before_mutation(workspace: Path, tmp_path: Path) -> None:
    _plan, paths = _store_multiphase_tree(workspace, tmp_path)
    path = paths["first_phase"]
    before = path.read_bytes()
    data = yaml.safe_load(before)
    for field in plans.PHASE_STRUCTURAL_INPUT_FIELDS:
        data.pop(field, None)
    data["depends_on"] = ["phase-consumer"]
    content = _write_yaml(tmp_path / "phase-input.yaml", data)
    with pytest.raises(SystemExit, match="phase dependency cycle"):
        plans.cmd_write_phase(_args(workspace, plan_id="plan-stage4", phase_id="phase-stage4",
                                    title="Contract boundary", status="planned", content_file=str(content)))
    assert path.read_bytes() == before


def test_task_process_validation_binds_declared_repository(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    plan, _phase, path = _create_tree(workspace, tmp_path)
    _bind_v4_members(workspace, monkeypatch, ["repo-main"])
    task = yaml.safe_load(path.read_text())
    task.update(source_files=["repo-main/scripts/read.py"], target_files=["repo-main/scripts/write.py"])
    task["validation"][0]["process"]["repository_id"] = "repo-missing"
    write_artifact(CATALOG, "task", {"workspace_root": workspace}, task, state="active",
                   bindings={"plan": "plan-stage4", "phase": "phase-stage4"})
    with pytest.raises(SystemExit, match="process references an unknown repository"):
        execution_context.static_plan_task_admission(workspace, plan)


def test_static_admission_validates_portable_remote_targets_without_local_bindings(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    plan, _phase, path = _create_tree(workspace, tmp_path)
    _bind_v4_members(workspace, monkeypatch, ["repo-main"])
    monkeypatch.setenv("WB_CONFIG_ROOT", str(tmp_path / "unbound-config"))

    metadata_path = workspace / ".work-bundle/project.yaml"
    meta = yaml.safe_load(metadata_path.read_text(encoding="utf-8"))
    meta["source_repositories"][0]["remote_execution"] = {
        "schema_version": 1,
        "mode": "required",
        "default_environment": "linux-amd64",
        "environments": {"linux-amd64": {"os_family": "linux"}},
    }
    metadata_path.write_text(yaml.safe_dump(meta), encoding="utf-8")

    task = yaml.safe_load(path.read_text(encoding="utf-8"))
    task.update(source_files=["repo-main/scripts/read.py"], target_files=["repo-main/scripts/write.py"])
    task["validation"][0]["process"]["repository_id"] = "repo-main"
    task["interfaces"]["external_targets"] = [
        {"target_id": "remote.repo-main.linux-amd64", "permitted_actions": ["run"], "purpose": "Run Linux check"}
    ]
    write_artifact(CATALOG, "task", {"workspace_root": workspace}, task, state="active",
                   bindings={"plan": "plan-stage4", "phase": "phase-stage4"})

    admitted = execution_context.static_plan_task_admission(workspace, plan)
    assert len(admitted) == 1
    assert admitted[0]["interfaces"]["external_targets"][0]["target_id"] == "remote.repo-main.linux-amd64"
    assert "remote_execution" not in admitted[0]

    task["interfaces"]["external_targets"] = [
        {"target_id": "remote.repo-main.nonexistent", "permitted_actions": ["run"], "purpose": "Bad env"}
    ]
    write_artifact(CATALOG, "task", {"workspace_root": workspace}, task, state="active",
                   bindings={"plan": "plan-stage4", "phase": "phase-stage4"})
    with pytest.raises(SystemExit, match="static-admission-blocked.*undeclared environment"):
        execution_context.static_plan_task_admission(workspace, plan)
