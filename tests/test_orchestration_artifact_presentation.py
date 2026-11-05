from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
import yaml

from test_orchestration_artifact_foundation import isolated_workspace_context  # noqa: F401
from test_orchestration_task_plans import BODY, invoke, payload, specification
from test_orchestration_plans import _plan_semantics, _phase_semantics, _task_semantics
from artifact_store import ArtifactError, read_artifact, transition_artifact, write_artifact
from review_identity import canonical_yaml_plan_value

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "references/assets/orchestration/contract/artifact-family-catalog-v14.yaml"


def test_lightweight_links_survive_native_repair_and_archive(tmp_path, capsys):
    links = [{"type": "task", "id": "task-example", "bindings": {"plan": "plan-one", "phase": "phase-one"}}]
    products = [{"repository_id": "source", "path": "src/example.ts"},
                {"repository_id": "source", "path": "README.md", "commit": "a" * 40}]
    source = payload(tmp_path / "input.md", repository_ids=["source"], related_artifacts=links, products=products)
    invoke(tmp_path, "write-task-plan", "--id", "task-plan-one", "--title", "Real light work",
           "--content-file", str(source))
    result = json.loads(capsys.readouterr().out)
    path = Path(result["path"])
    assert result["schema"] == "task-plan-v2"
    invoke(tmp_path, "read-task-plan", "--id", "task-plan-one")
    record = json.loads(capsys.readouterr().out)
    assert record["data"]["related_artifacts"] == links
    assert record["data"]["products"] == products
    outcome = dict(summary="Changed the product", validation_outcomes=["Focused check passed"],
                   controller_assessment="Accepted", knowledge_disposition="none")
    payload(source, outcome=outcome)  # Normal repair omits, rather than silently drops, navigation metadata.
    invoke(tmp_path, "write-task-plan", "--id", "task-plan-one", "--title", "Real light work",
           "--status", "completed", "--content-file", str(source))
    capsys.readouterr()
    before = path.read_bytes()
    transition_artifact(CATALOG, "task-plan", {"workspace_root": tmp_path},
                        identity="task-plan-one", current_state="active", target_state="archived")
    archived = read_artifact(CATALOG, "task-plan", {"workspace_root": tmp_path},
                             identity="task-plan-one", state="archived")
    assert Path(archived["path"]).read_bytes() == before
    assert archived["data"]["products"] == products
    assert archived["body"] == BODY


@pytest.mark.parametrize("metadata", [
    {"repository_ids": ["not-registered"]}, {"repository_ids": ["source", "source"]},
    {"products": [{"repository_id": "not-registered", "path": "file.ts"}]},
    *({"products": [{"repository_id": "source", "path": path}]} for path in
      ("../escape", "/absolute", "src/../escape", "src\\file", "C:/drive", "src/*.ts", "src/./file")),
    {"products": [{"repository_id": "source", "path": "file", "commit": "short"}]},
    {"related_artifacts": [{"type": "task", "id": "task-one", "path": "/arbitrary"}]},
    {"related_artifacts": [{"type": "task", "id": "task-one"}]},
    {"related_artifacts": [{"type": "specification", "id": "task-one"}]},
    {"related_artifacts": [{"type": "specification", "id": "spec-one", "bindings": {"plan": "plan-one"}}]},
])
def test_invalid_metadata_refuses_before_overwriting_native_plan(tmp_path, capsys, metadata):
    source = payload(tmp_path / "input.md")
    options = ("write-task-plan", "--id", "task-plan-one", "--title", "Kept", "--content-file", str(source))
    invoke(tmp_path, *options)
    path = Path(json.loads(capsys.readouterr().out)["path"])
    before = path.read_bytes()
    payload(source, **metadata)
    with pytest.raises((ArtifactError, SystemExit)):
        invoke(tmp_path, *options)
    assert path.read_bytes() == before


def test_missing_metadata_is_unknown_and_explicit_empty_clears(tmp_path, capsys):
    source = payload(tmp_path / "input.md")
    options = ("write-task-plan", "--id", "task-plan-one", "--title", "Kept", "--content-file", str(source))
    invoke(tmp_path, *options)
    capsys.readouterr()
    assert "repository_ids" not in read_artifact(CATALOG, "task-plan", {"workspace_root": tmp_path},
                                                  identity="task-plan-one", state="active")["data"]
    payload(source, repository_ids=["source"])
    invoke(tmp_path, *options)
    capsys.readouterr()
    payload(source, repository_ids=[])
    invoke(tmp_path, *options)
    capsys.readouterr()
    assert read_artifact(CATALOG, "task-plan", {"workspace_root": tmp_path},
                         identity="task-plan-one", state="active")["data"]["repository_ids"] == []


def test_retained_removed_repository_label_does_not_admit_new_product(tmp_path, capsys):
    source = payload(tmp_path / "input.md", repository_ids=["source"])
    invoke(tmp_path, "write-task-plan", "--id", "task-plan-one", "--title", "Kept",
           "--content-file", str(source))
    path = Path(json.loads(capsys.readouterr().out)["path"])
    record = read_artifact(CATALOG, "task-plan", {"workspace_root": tmp_path},
                           identity="task-plan-one", state="active")
    metadata = tmp_path / ".work-bundle/project.yaml"
    workspace = yaml.safe_load(metadata.read_text())
    workspace["source_repositories"][0]["id"] = "replacement"
    metadata.write_text(yaml.safe_dump(workspace))
    write_artifact(CATALOG, "task-plan", {"workspace_root": tmp_path}, record["data"],
                   state="active", body=record["body"])
    before = path.read_bytes()
    data = {**record["data"], "products": [{"repository_id": "source", "path": "new-file.ts"}]}
    with pytest.raises(ArtifactError, match="not a declared source member"):
        write_artifact(CATALOG, "task-plan", {"workspace_root": tmp_path}, data,
                       state="active", body=record["body"])
    assert path.read_bytes() == before


def records():
    dates = {"date_created": "2026-11-05", "last_updated": "2026-11-05"}
    yield "root-plan", {**_plan_semantics(), **dates, "artifact_type": "root-plan", "schema_version": 1,
        "id": "plan-stage4", "source_spec_id": "spec-known", "status": "draft", "goal": "Bounded",
        "purpose": "Purpose", "component": "Test", "version": "1"}, {"source_spec": "spec-known"}
    yield "phase", {**_phase_semantics(), **dates, "artifact_type": "phase", "schema_version": 1,
        "id": "phase-stage4", "plan_id": "plan-stage4", "name": "Phase", "status": "planned"}, {"plan": "plan-stage4"}
    yield "task", {**_task_semantics(), **dates, "artifact_type": "task", "schema_version": 3,
        "id": "task-stage4", "plan_id": "plan-stage4", "phase_id": "phase-stage4", "name": "Task",
        "status": "planned"}, {"plan": "plan-stage4", "phase": "phase-stage4"}


@pytest.mark.parametrize("family,data,bindings", list(records()))
def test_full_family_metadata_is_descriptive_and_prewrite_validated(tmp_path, family, data, bindings):
    specification(tmp_path)
    data = copy.deepcopy(data)
    before = canonical_yaml_plan_value(data)
    data["repository_ids"] = ["source"]
    assert canonical_yaml_plan_value(data) == before
    result = write_artifact(CATALOG, family, {"workspace_root": tmp_path}, data,
                            state="active", bindings=bindings)
    path = Path(result["path"])
    prior = path.read_bytes()
    data["repository_ids"] = ["unknown"]
    with pytest.raises(ArtifactError, match="not a declared source member"):
        write_artifact(CATALOG, family, {"workspace_root": tmp_path}, data, state="active", bindings=bindings)
    assert path.read_bytes() == prior
    changed = {**data, "repository_ids": ["source"], "name": "Changed meaning"}
    assert canonical_yaml_plan_value(changed) != before


def test_specification_writer_preserves_metadata_and_legacy_read(tmp_path, capsys):
    specification(tmp_path)
    legacy = read_artifact(CATALOG, "specification", {"workspace_root": tmp_path},
                           identity="spec-known", state="active")
    assert "repository_ids" not in legacy["data"]
    source = tmp_path / "spec-input.md"
    semantic = {key: legacy["data"][key] for key in
                ("project", "source_knowledge", "related_handoffs", "tags", "execution_workspace")}
    semantic["repository_ids"] = ["source"]
    source.write_text("---\n" + yaml.safe_dump(semantic) + "---\n# Known scope\n")
    options = ("write-spec", "--id", "spec-known", "--title", "Known scope", "--purpose", "Bounded scope",
               "--component", "test", "--version", "1", "--status", "draft", "--content-file", str(source))
    invoke(tmp_path, *options)
    capsys.readouterr()
    del semantic["repository_ids"]
    source.write_text("---\n" + yaml.safe_dump(semantic) + "---\n# Known scope\n")
    invoke(tmp_path, *options)
    capsys.readouterr()
    assert read_artifact(CATALOG, "specification", {"workspace_root": tmp_path},
                         identity="spec-known", state="active")["data"]["repository_ids"] == ["source"]
