"""Behavioral contract tests for Stage 1 core orchestration changes (catalog v17)."""
from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.util
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
ORCH_DIR = SCRIPTS_DIR / "orchestration"
WB_DIR = SCRIPTS_DIR / "work-bundle"
for _path in (SCRIPTS_DIR, ORCH_DIR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))
if str(WB_DIR) not in sys.path:
    sys.path.append(str(WB_DIR))


def _load_module_exact(alias: str, path: Path):
    spec = importlib.util.spec_from_file_location(alias, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[alias] = module
    spec.loader.exec_module(module)
    return module


import artifact_store  # noqa: E402
from artifact_store import (  # noqa: E402
    ArtifactError,
    CURRENT_CATALOG_PATH,
    extract_index_field,
    load_active_catalog_manifest,
    read_artifact,
    rebuild_index,
    transition_artifact,
    write_artifact,
)
import completion_provenance as cp  # noqa: E402
import execution_bindings  # noqa: E402
import execution_context  # noqa: E402
import flow_migration  # noqa: E402
import outlines  # noqa: E402
import plan_finalization  # noqa: E402
import planning  # noqa: E402
import plans  # noqa: E402
import repository_preflight  # noqa: E402
import scaffolds  # noqa: E402
import semantic_models  # noqa: E402
import specs  # noqa: E402
import task_ownership  # noqa: E402
import task_plans  # noqa: E402

orch_doctor = _load_module_exact("orch_stage1_doctor", ORCH_DIR / "doctor.py")
execution_workspace = _load_module_exact("wb_stage1_execution_workspace", WB_DIR / "execution_workspace.py")


CONTRACT_DIR = REPO_ROOT / "references/assets/orchestration/contract"
LEGACY_CATALOG_V16 = CONTRACT_DIR / "legacy/artifact-family-catalog-v16.yaml"
LEGACY_CATALOG_V12 = CONTRACT_DIR / "legacy/artifact-family-catalog-v12.yaml"
_FLOW_EXAMPLE = yaml.safe_load((CONTRACT_DIR / "semantic-flow-example.yaml").read_text(encoding="utf-8"))


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True)
    return proc.stdout.strip()


def _init_git_repo(path: Path, filename: str = "app.py", content: str = "x = 1\n") -> str:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.email", "stage1@example.test")
    _git(path, "config", "user.name", "Stage1 Test")
    (path / filename).write_text(content, encoding="utf-8")
    _git(path, "add", filename)
    _git(path, "commit", "-qm", "init")
    return _git(path, "rev-parse", "HEAD")


def _write_v4_workspace(
    root: Path,
    cfg: Path,
    *,
    workspace_id: str = "wb-stage1-test",
    slug: str = "demo",
    repo_ids: tuple[str, ...] = ("orders", "fulfillment", "repo-main"),
    repo_roots: dict[str, Path] | None = None,
) -> None:
    wb_dir = root / ".work-bundle"
    wb_dir.mkdir(parents=True, exist_ok=True)
    source_repositories = []
    repo_entries: dict[str, object] = {}
    for repo_id in repo_ids:
        repo_dir = (repo_roots or {}).get(repo_id) or (root / repo_id)
        repo_dir.mkdir(parents=True, exist_ok=True)
        source_repositories.append({
            "id": repo_id,
            "role": "source",
            "remote": {"canonical": f"https://example.invalid/{repo_id}.git"},
            "default_branch": "main",
            "workspace_binding": {"type": "member", "name": repo_id},
            "materialization": {"required": True},
            "operation_policy": "inherit",
        })
        repo_entries[repo_id] = {
            "project_root": str(repo_dir.resolve()),
            "checkout_kind": "managed-worktree",
            "git_common_dir": str((repo_dir / ".git").resolve()),
            "observed_at": "2026-12-13T00:00:00Z",
            "observed_branch": "main",
            "observed_head": "0" * 40,
        }
    (wb_dir / "project.yaml").write_text(
        yaml.safe_dump({
            "metadata_version": 4,
            "authority": "canonical",
            "workspace": {"id": workspace_id, "slug": slug, "mode": "multi-repository"},
            "control_plane": {"schema_version": 1, "repository": {"remote": ""}, "sync_policy": {"mode": "manual"}},
            "source_repositories": source_repositories,
        }, sort_keys=False),
        encoding="utf-8",
    )
    cfg.mkdir(parents=True, exist_ok=True)
    registry_path = cfg / "projects.yaml"
    (cfg / "bootstrap.yaml").write_text(
        yaml.safe_dump({
            "bootstrap_version": "v1",
            "authority": "canonical",
            "work_bundle_root": str(REPO_ROOT),
            "project_registry": str(registry_path),
            "skill_registry": str(cfg / "skill-registry.yaml"),
        }, sort_keys=False),
        encoding="utf-8",
    )
    registry_path.write_text(
        yaml.safe_dump({
            "registry_schema_version": 1,
            "projects": [],
            "device_bindings": {
                workspace_id: {
                    "slug": slug,
                    "workspace_root": str(root.resolve()),
                    "repositories": repo_entries,
                }
            },
        }, sort_keys=False),
        encoding="utf-8",
    )


def _args(root: Path, **overrides: object) -> argparse.Namespace:
    base: dict[str, object] = {
        "workspace_root": str(root),
        "project_root": None,
        "config_root": None,
        "json_output": False,
    }
    base.update(overrides)
    return argparse.Namespace(**base)


def _write_yaml(directory: Path, name: str, payload: object) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(yaml.safe_dump(payload, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return path


def _snapshot_tree(root: Path) -> dict[str, tuple[bytes, int]]:
    return {
        path.relative_to(root).as_posix(): (path.read_bytes(), path.stat().st_mtime_ns)
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _spec_semantic(*, with_semantic_disposition: bool = True) -> dict[str, object]:
    raw = copy.deepcopy(_FLOW_EXAMPLE["specification"])
    for key in specs.STRUCTURAL_INPUT_FIELDS:
        raw.pop(key, None)
    raw.pop("project", None)
    if with_semantic_disposition:
        raw["semantic_model_disposition"] = {"disposition": "not-needed", "rationale": "No semantic model delta required."}
    else:
        raw.pop("semantic_model_disposition", None)
    return raw


def _full_spec_record(spec_id: str, *, schema_version: int = 3, with_semantic_disposition: bool = True) -> dict[str, object]:
    data = {
        "artifact_type": "specification",
        "schema_version": schema_version,
        "id": spec_id,
        "project": "demo",
        "title": f"Spec {spec_id}",
        "purpose": "Verify canonical Stage 1 contract.",
        "component": "demo",
        "version": "v1",
        "status": "draft",
        "date_created": "2026-12-13",
        "last_updated": "2026-12-13",
        **_spec_semantic(with_semantic_disposition=with_semantic_disposition),
    }
    return data


def _task_plan_semantic() -> dict[str, object]:
    return {
        "goal": "Execute bounded lightweight work.",
        "methodology": {"method": "direct", "capabilities": []},
        "scope": {"read": ["src/"], "write": ["src/"], "effects": ["Local test fixture update."]},
        "steps": [{"id": "step-1", "summary": "Apply bounded change."}],
        "essential_checks": ["pytest -q"],
        "outcome": None,
    }


def _outline_semantic(
    *,
    stage_id: str = "stage-light",
    spec_id: str | None = None,
    task_plan_id: str | None = "task-plan-light",
    execution_path: str | None = "lightweight",
    disposition: str = "selected",
) -> dict[str, object]:
    stage: dict[str, object] = {
        "id": stage_id,
        "title": "Lightweight stage",
        "intended_outcome": "Deliver directly via task plan.",
        "source_ids": ["OUT-001"],
        "disposition": disposition,
        "specification_id": spec_id,
        "task_plan_id": task_plan_id,
        "execution_path": execution_path,
        "closure": None,
        "reason": None,
    }
    return {
        "project": "demo",
        "source_knowledge": [],
        "outcomes": [{"id": "OUT-001", "statement": "Deliver Stage 1 lightweight execution."}],
        "boundaries": [{"id": "CON-001", "statement": "Keep read-only legacy compatibility."}],
        "stages": [stage],
        "completion": {"state": "open", "summary": None},
    }


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "workspace"
    cfg = tmp_path / "wb-config"
    _write_v4_workspace(root, cfg)
    monkeypatch.setenv("WB_CONFIG_ROOT", str(cfg))
    return root


# ---------------------------------------------------------------------------
# 1. active-catalog.json + orch.py catalog-info
# ---------------------------------------------------------------------------

def test_active_catalog_manifest_and_catalog_info_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    manifest = load_active_catalog_manifest()
    assert manifest["schema_version"] == 1
    assert manifest["catalog_id"] == "artifact-family-catalog-v17"
    assert (REPO_ROOT / manifest["active_catalog_path"]).resolve() == CURRENT_CATALOG_PATH.resolve()

    bad_path_manifest = tmp_path / "bad-path.json"
    bad_path_manifest.write_text(json.dumps({
        "schema_version": 1,
        "catalog_id": "artifact-family-catalog-v17",
        "active_catalog_path": "../../outside.yaml",
    }), encoding="utf-8")
    with pytest.raises(ArtifactError, match="canonical relative path"):
        load_active_catalog_manifest(bad_path_manifest)

    bad_ver_manifest = tmp_path / "bad-ver.json"
    bad_ver_manifest.write_text(json.dumps({
        "schema_version": 99,
        "catalog_id": "artifact-family-catalog-v17",
        "active_catalog_path": manifest["active_catalog_path"],
    }), encoding="utf-8")
    with pytest.raises(ArtifactError) as exc_info:
        load_active_catalog_manifest(bad_ver_manifest)
    assert exc_info.value.diagnostic["code"] == "catalog.manifest"

    orch_doctor.cmd_catalog_info(argparse.Namespace())
    emitted = json.loads(capsys.readouterr().out)
    assert emitted["catalog_id"] == "artifact-family-catalog-v17"
    assert emitted["active_catalog_path"] == manifest["active_catalog_path"]
    assert emitted["manifest_schema_version"] == 1
    by_name = {item["name"]: item for item in emitted["families"]}
    assert by_name["specification"]["schema_id"] == "specification-v4"
    assert set(by_name["specification"]["read_variant_schemas"]) == {"specification-v3", "specification-v2"}
    assert by_name["outline-specification"]["schema_id"] == "outline-specification-v4"
    assert by_name["task-plan"]["schema_id"] == "task-plan-v4"
    assert by_name["phase"]["schema_id"] == "phase-v4"
    assert by_name["task"]["schema_id"] == "task-v6"
    assert by_name["implementation-review"]["schema_id"] == "implementation-review-v4"
    assert by_name["accepted-task-result"]["schema_id"] == "accepted-task-result-v4"
    assert by_name["final-workflow-review"]["schema_id"] == "final-workflow-review-v3"


# ---------------------------------------------------------------------------
# 2. Write/read validation split + full diagnostics + _stored_candidates + Markdown write rejection
# ---------------------------------------------------------------------------

def test_write_read_validation_split_full_diagnostics_and_markdown_rejection(workspace: Path) -> None:
    anchors = {"workspace_root": workspace}

    # Primary write validation rejects legacy schema_version + missing semantic_model_disposition with full alternatives.
    bad_spec = _full_spec_record("spec-bad", schema_version=2, with_semantic_disposition=False)
    with pytest.raises(ArtifactError) as write_exc:
        write_artifact(CURRENT_CATALOG_PATH, "specification", anchors, bad_spec, state="active")
    primary_diag = write_exc.value.diagnostic
    all_diags = [primary_diag, *primary_diag.get("alternatives", [])]
    reported_paths = {diag["instance_path"] for diag in all_diags}
    assert primary_diag["schema"] == "specification-v4"
    assert "/schema_version" in reported_paths
    assert "/semantic_model_disposition" in reported_paths
    assert primary_diag["alternative_count"] >= 1

    # YAML families refuse non-empty Markdown body on write.
    good_spec = _full_spec_record("spec-good", schema_version=3, with_semantic_disposition=True)
    with pytest.raises(ArtifactError, match="does not accept a semantic body"):
        write_artifact(CURRENT_CATALOG_PATH, "specification", anchors, good_spec, state="active", body="# prose\n")

    # _stored_candidates narrows by schema_version+representation so malformed v4 reports specification-v4 error,
    # never a misleading legacy specification-v2/v3 diagnostic.
    broken_v4_path = workspace / ".work-bundle/orchestration/spec/active/spec-broken-v4.spec.yaml"
    broken_v4_path.parent.mkdir(parents=True, exist_ok=True)
    broken_v4 = _full_spec_record("spec-broken-v4", schema_version=3, with_semantic_disposition=False)
    broken_v4_path.write_text(yaml.safe_dump(broken_v4, sort_keys=False), encoding="utf-8")
    with pytest.raises(ArtifactError) as read_exc:
        read_artifact(CURRENT_CATALOG_PATH, "specification", anchors, identity="spec-broken-v4", state="active")
    assert read_exc.value.diagnostic["schema"] == "specification-v4"
    assert read_exc.value.diagnostic["expected"] == "semantic_model_disposition"

    # Valid legacy v3 YAML (without semantic_model_disposition) remains readable without disk mutation.
    legacy_v3 = _full_spec_record("spec-legacy-v3", schema_version=2, with_semantic_disposition=False)
    written_v3 = write_artifact(LEGACY_CATALOG_V16, "specification", anchors, legacy_v3, state="active")
    v3_bytes = Path(written_v3["path"]).read_bytes()
    read_v3 = read_artifact(CURRENT_CATALOG_PATH, "specification", anchors, identity="spec-legacy-v3", state="active")
    assert read_v3["schema"] == "specification-v3"
    assert Path(written_v3["path"]).read_bytes() == v3_bytes

    # Writers reject Markdown front-matter inputs with artifact.markdown-retired.
    md_file = workspace / "legacy-input.md"
    md_file.write_text("---\ntitle: Legacy\n---\n\n# Body\n", encoding="utf-8")
    with pytest.raises(ArtifactError) as spec_md_exc:
        specs.cmd_write_spec(_args(
            workspace, id="spec-md-reject", title="MD", purpose="Reject", component="demo",
            version="v1", status="draft", content_file=str(md_file),
        ))
    assert spec_md_exc.value.diagnostic["code"] == "artifact.markdown-retired"

    with pytest.raises(ArtifactError) as outline_md_exc:
        outlines.cmd_write_outline(_args(
            workspace, id="outline-md-reject", title="MD", purpose="Reject", status="draft",
            content_file=str(md_file),
        ))
    assert outline_md_exc.value.diagnostic["code"] == "artifact.markdown-retired"

    with pytest.raises(ArtifactError) as tp_md_exc:
        task_plans.cmd_write_task_plan(_args(
            workspace, id="task-plan-md-reject", title="MD", status="draft",
            source_spec_id=None, content_file=str(md_file),
        ))
    assert tp_md_exc.value.diagnostic["code"] == "artifact.markdown-retired"


# ---------------------------------------------------------------------------
# 3. Active pre-v17 YAML promotion + archive-only .md superseded + .outline.md conversion
# ---------------------------------------------------------------------------

def test_prev17_yaml_promotion_archived_md_superseded_and_outline_md_conversion(workspace: Path) -> None:
    anchors = {"workspace_root": workspace}

    # Pre-v17 active specification-v3 (sv=2 YAML with semantic_model_disposition) promotes to sv=3 on status change.
    spec_v3 = _full_spec_record("spec-promote", schema_version=2, with_semantic_disposition=True)
    write_artifact(LEGACY_CATALOG_V16, "specification", anchors, spec_v3, state="active")
    specs.cmd_set_spec_status(_args(workspace, id="spec-promote", status="verified"))
    promoted_spec = read_artifact(CURRENT_CATALOG_PATH, "specification", anchors, identity="spec-promote", state="active")
    assert promoted_spec["schema"] == "specification-v4"
    assert promoted_spec["data"]["schema_version"] == 3
    assert promoted_spec["data"]["status"] == "verified"

    # Pre-v17 active outline-specification-v3 (sv=3 YAML) promotes to sv=4 on status change.
    outline_v3 = {
        "artifact_type": "outline-specification",
        "schema_version": 3,
        "id": "outline-promote",
        "project": "demo",
        "title": "Promote Outline",
        "purpose": "Verify v3->v4 promotion",
        "status": "draft",
        "date_created": "2026-12-10",
        "last_updated": "2026-12-10",
        "source_knowledge": [],
        "outcomes": [{"id": "OUT-001", "statement": "Promote cleanly."}],
        "boundaries": [],
        "stages": [{
            "id": "stage-1", "title": "Stage 1", "intended_outcome": "Deliver",
            "source_ids": ["OUT-001"], "disposition": "selected", "specification_id": "spec-promote",
            "execution_path": "full", "closure": None, "reason": None,
        }],
        "completion": {"state": "open", "summary": None},
    }
    write_artifact(LEGACY_CATALOG_V16, "outline-specification", anchors, outline_v3, state="active")
    outlines.cmd_set_outline_status(_args(workspace, id="outline-promote", status="verified", completion_state=None, completion_summary=None))
    promoted_outline = read_artifact(CURRENT_CATALOG_PATH, "outline-specification", anchors, identity="outline-promote", state="active")
    assert promoted_outline["schema"] == "outline-specification-v4"
    assert promoted_outline["data"]["schema_version"] == 4
    assert promoted_outline["data"]["status"] == "verified"

    # Pre-v17 active task-plan-v3 (sv=2 YAML) archives cleanly via archive-task-plan preserving bytes.
    tp_v3 = copy.deepcopy(_FLOW_EXAMPLE["light_plan"])
    tp_v3.update(
        id="task-plan-prev17",
        project="demo",
        source_spec_id=None,
        status="completed",
        steps=[{"id": "step-1", "summary": "Done."}],
        outcome={"summary": "Completed.", "validation_outcomes": [], "controller_assessment": "OK.", "knowledge_disposition": "none"},
    )
    tp_written = write_artifact(LEGACY_CATALOG_V16, "task-plan", anchors, tp_v3, state="active")
    tp_bytes = Path(tp_written["path"]).read_bytes()
    task_plans.cmd_archive_task_plan(_args(workspace, id="task-plan-prev17"))
    archived_tp = workspace / ".work-bundle/orchestration/plan/archived/task-plan-prev17.task-plan.yaml"
    assert archived_tp.read_bytes() == tp_bytes

    # Active legacy .spec.md refuses in-place status mutation; archived .spec.md permits superseded preserving exact body.
    legacy_md_data = {
        "artifact_type": "specification", "schema_version": 1, "id": "spec-legacy-md",
        "title": "Legacy MD", "project": "demo", "purpose": "Verify archive-only superseded",
        "component": "demo", "version": "v1", "status": "verified",
        "source_knowledge": [], "related_handoffs": [], "tags": [],
        "execution_workspace": {"isolation": "existing", "profile": "default", "cleanup": "manual"},
        "date_created": "2026-10-01", "last_updated": "2026-10-01",
    }
    raw_body = "# Legacy Body\r\n\r\nKeep trailing spaces   \r\n"
    written_md = write_artifact(LEGACY_CATALOG_V12, "specification", anchors, legacy_md_data, state="active", body=raw_body)
    # Seed raw CRLF + trailing spaces directly on disk to verify archive-only superseded preserves exact body bytes.
    md_path = Path(written_md["path"])
    front_block = md_path.read_bytes().split(b"\n---\n", 1)[0]
    md_path.write_bytes(front_block + b"\n---\n" + raw_body.encode("utf-8"))
    with pytest.raises(ArtifactError) as md_mut_exc:
        specs.cmd_set_spec_status(_args(workspace, id="spec-legacy-md", status="superseded"))
    assert md_mut_exc.value.diagnostic["code"] == "artifact.markdown-retired"

    specs.cmd_set_spec_status(_args(workspace, id="spec-legacy-md", status="archived"))
    with pytest.raises(SystemExit, match="superseded"):
        specs.cmd_set_spec_status(_args(workspace, id="spec-legacy-md", status="verified"))
    specs.cmd_set_spec_status(_args(workspace, id="spec-legacy-md", status="superseded"))
    archived_md = workspace / ".work-bundle/orchestration/spec/archived/spec-legacy-md.spec.md"
    raw_after = archived_md.read_bytes()
    assert b"status: superseded" in raw_after
    assert raw_after.endswith(raw_body.encode("utf-8"))

    # Active .outline.md converts cleanly to canonical outline-specification-v4 YAML via convert-flow-artifacts.
    legacy_outline = {
        "artifact_type": "outline-specification", "schema_version": 2, "id": "outline-md-convert",
        "project": "demo", "title": "Legacy MD Outline", "purpose": "Convert to YAML v4",
        "status": "draft", "date_created": "2026-10-01", "last_updated": "2026-10-01",
        "source_knowledge": [],
        "outcomes": [{"id": "OUT-001", "statement": "Convert cleanly."}],
        "boundaries": [],
        "stages": [{
            "id": "stage-conv", "title": "Converted", "intended_outcome": "Move to YAML",
            "source_ids": ["OUT-001"], "disposition": "proposed", "specification_id": None,
            "execution_path": None, "closure": None, "reason": None,
        }],
        "completion": {"state": "open", "summary": None},
    }
    md_outline_written = write_artifact(
        LEGACY_CATALOG_V12, "outline-specification", anchors, legacy_outline, state="active", body="# Legacy outline\n"
    )
    md_outline_path = Path(md_outline_written["path"])
    source_sha = hashlib.sha256(md_outline_path.read_bytes()).hexdigest()
    req = {"items": [{"family": "outline-specification", "id": "outline-md-convert", "source_sha256": source_sha, "semantic": {}}]}
    dry = flow_migration.convert_selected(workspace, req, apply=False)
    assert dry["items"][0]["status"] == "ready"
    applied = flow_migration.convert_selected(workspace, req, apply=True)
    assert applied["items"][0]["status"] == "converted"
    assert not md_outline_path.exists()
    converted = read_artifact(CURRENT_CATALOG_PATH, "outline-specification", anchors, identity="outline-md-convert", state="active")
    assert converted["schema"] == "outline-specification-v4"
    assert converted["representation"] == "yaml"


# ---------------------------------------------------------------------------
# 4. outline-specification-v4 stage.task_plan_id end-to-end + guards
# ---------------------------------------------------------------------------

def test_outline_v4_stage_task_plan_id_guards_and_end_to_end_lifecycle(workspace: Path, capsys: pytest.CaptureFixture[str]) -> None:
    anchors = {"workspace_root": workspace}

    # Guard 1: full stage cannot declare task_plan_id.
    full_with_tp = _outline_semantic(spec_id="spec-full", task_plan_id="task-plan-bad", execution_path="full", disposition="proposed")
    with pytest.raises(ArtifactError):
        outlines.cmd_write_outline(_args(
            workspace, id="outline-bad-full", title="Bad", purpose="Full+TP", status="draft",
            content_file=str(_write_yaml(workspace, "bad-full.yaml", full_with_tp)),
        ))

    # Guard 2: duplicate task_plan_id within the same outline is rejected.
    dup_intra = _outline_semantic(stage_id="stage-a", task_plan_id="task-plan-dup", disposition="proposed")
    dup_intra["stages"].append({**dup_intra["stages"][0], "id": "stage-b"})  # type: ignore[union-attr]
    with pytest.raises(ArtifactError) as dup_exc:
        outlines.cmd_write_outline(_args(
            workspace, id="outline-dup", title="Dup", purpose="Dup TP", status="draft",
            content_file=str(_write_yaml(workspace, "dup-intra.yaml", dup_intra)),
        ))
    assert dup_exc.value.diagnostic["code"] == "outline.association-duplicate"

    # Guard 3 & 4: intra-outline and cross-outline spec vs task_plan contradiction guards.
    specs.cmd_write_spec(_args(
        workspace, id="spec-owned", title="Owned Spec", purpose="Owned by stage-spec", component="demo",
        version="v1", status="verified", content_file=str(_write_yaml(workspace, "spec-owned.yaml", _spec_semantic())),
    ))
    task_plans.cmd_write_task_plan(_args(
        workspace, id="task-plan-bound-to-spec", title="Spec TP", status="draft",
        source_spec_id="spec-owned", content_file=str(_write_yaml(workspace, "tp-spec.yaml", _task_plan_semantic())),
    ))
    intra_contradiction = _outline_semantic(stage_id="stage-tp", spec_id=None, task_plan_id="task-plan-bound-to-spec")
    intra_contradiction["stages"].append({  # type: ignore[union-attr]
        "id": "stage-spec", "title": "Spec stage", "intended_outcome": "Owns spec-owned",
        "source_ids": ["OUT-001"], "disposition": "selected", "specification_id": "spec-owned",
        "task_plan_id": None, "execution_path": "full", "closure": None, "reason": None,
    })
    with pytest.raises(ArtifactError) as intra_exc:
        outlines.cmd_write_outline(_args(
            workspace, id="outline-intra-conflict", title="Conflict", purpose="Intra conflict", status="draft",
            content_file=str(_write_yaml(workspace, "intra-conflict.yaml", intra_contradiction)),
        ))
    assert intra_exc.value.diagnostic["code"] == "outline.association-mismatch"

    # Cross-outline contradiction: outline-owner claims spec-owned; outline-foreign cannot claim task-plan-bound-to-spec.
    owner_outline = _outline_semantic(stage_id="stage-owner", spec_id="spec-owned", task_plan_id=None, execution_path="full")
    outlines.cmd_write_outline(_args(
        workspace, id="outline-owner", title="Owner", purpose="Owns spec-owned", status="draft",
        content_file=str(_write_yaml(workspace, "owner.yaml", owner_outline)),
    ))
    cross_contradiction = _outline_semantic(stage_id="stage-foreign", spec_id=None, task_plan_id="task-plan-bound-to-spec")
    with pytest.raises(ArtifactError) as cross_exc:
        outlines.cmd_write_outline(_args(
            workspace, id="outline-cross-conflict", title="Cross", purpose="Cross conflict", status="draft",
            content_file=str(_write_yaml(workspace, "cross-conflict.yaml", cross_contradiction)),
        ))
    assert cross_exc.value.diagnostic["code"] == "outline.association-mismatch"

    # End-to-end lightweight stage.task_plan_id workflow:
    # write-outline (proposed) -> scaffold task-plan --outline-id --stage-id -> write-task-plan
    # -> select & verify outline -> settle-lightweight-stage -> close -> finalize-outline.
    light_outline = _outline_semantic(stage_id="stage-light", spec_id=None, task_plan_id="task-plan-light", disposition="proposed")
    outlines.cmd_write_outline(_args(
        workspace, id="outline-light", title="Light Program", purpose="Direct task-plan stage", status="draft",
        content_file=str(_write_yaml(workspace, "outline-light.yaml", light_outline)),
    ))

    # Cross-outline duplicate task_plan_id is rejected.
    with pytest.raises(ArtifactError) as cross_dup:
        outlines.cmd_write_outline(_args(
            workspace, id="outline-light-dup", title="Dup", purpose="Cross dup TP", status="draft",
            content_file=str(_write_yaml(workspace, "outline-light-dup.yaml", light_outline)),
        ))
    assert cross_dup.value.diagnostic["code"] == "outline.association-duplicate"

    # Scaffold hydrates outline_stage context and infers id == task-plan-light.
    scaffold = scaffolds.build_scaffold(_args(
        workspace, family="task-plan", id=None, title="Direct Light Task Plan", status="draft",
        source_spec_id=None, outline_id="outline-light", stage_id="stage-light",
    ))
    assert scaffold["invocation_inputs"]["id"] == "task-plan-light"
    assert scaffold["resolved_context"]["outline_stage"]["task_plan_id"] == "task-plan-light"
    assert scaffold["resolved_context"]["outline_stage"]["specification_id"] is None

    # Write slim canonical task-plan-v4 directly linked to the outline stage (no specification_id).
    task_plans.cmd_write_task_plan(_args(
        workspace, id="task-plan-light", title="Direct Light Task Plan", status="completed",
        source_spec_id=None,
        content_file=str(_write_yaml(workspace, "tp-light.yaml", {
            **_task_plan_semantic(),
            "outcome": {"summary": "Completed directly.", "validation_outcomes": [],
                        "controller_assessment": "Verified.", "knowledge_disposition": "none"},
        })),
    ))
    stored_tp = read_artifact(CURRENT_CATALOG_PATH, "task-plan", anchors, identity="task-plan-light", state="active")
    assert stored_tp["schema"] == "task-plan-v4"
    assert stored_tp["data"]["source_spec_id"] is None

    # Select stage, qualify outline, settle lightweight stage, close, and finalize-outline.
    selected_light = _outline_semantic(stage_id="stage-light", spec_id=None, task_plan_id="task-plan-light", disposition="selected")
    outlines.cmd_write_outline(_args(
        workspace, id="outline-light", title="Light Program", purpose="Direct task-plan stage", status="draft",
        content_file=str(_write_yaml(workspace, "outline-light-selected.yaml", selected_light)),
    ))
    outlines.cmd_set_outline_status(_args(workspace, id="outline-light", status="verified", completion_state=None, completion_summary=None))

    settlement_file = _write_yaml(workspace, "settle.yaml", {
        "outcome": "accepted",
        "reason": None,
        "closure": {
            "summary": "Delivered lightweight stage directly via task-plan-light.",
            "delivery": {
                "reference": "task-plan-light",
                "instructions": "Verify directly.",
                "observable_result": "Passed checks.",
                "limitations": [],
            },
            "validation_outcomes": [{"id": "VAL-L1", "result": "passed", "summary": "Checks passed."}],
            "knowledge_disposition": {"action": "none", "reason": "No note delta."},
        },
    })
    capsys.readouterr()
    outlines.cmd_settle_lightweight_stage(_args(
        workspace, outline_id="outline-light", stage_id="stage-light", content_file=str(settlement_file),
    ))
    settled = json.loads(capsys.readouterr().out)
    assert settled["status"] == "settled-retained"

    settled_outline = read_artifact(CURRENT_CATALOG_PATH, "outline-specification", anchors, identity="outline-light", state="active")["data"]
    closed_semantic = {k: v for k, v in settled_outline.items() if k not in outlines.STRUCTURAL_INPUT_FIELDS}
    closed_semantic["completion"] = {"state": "completed", "summary": "All stages delivered."}
    outlines.cmd_write_outline(_args(
        workspace, id="outline-light", title="Light Program", purpose="Direct task-plan stage", status="draft",
        content_file=str(_write_yaml(workspace, "outline-light-closed.yaml", closed_semantic)),
    ))
    outlines.cmd_set_outline_status(_args(workspace, id="outline-light", status="verified", completion_state=None, completion_summary=None))
    capsys.readouterr()
    outlines.cmd_finalize_outline(_args(workspace, id="outline-light"))
    finalized = json.loads(capsys.readouterr().out)
    assert finalized["status"] == "archived"
    assert (workspace / ".work-bundle/orchestration/outline/archived/outline-light.outline.yaml").is_file()
    assert (workspace / ".work-bundle/orchestration/plan/archived/task-plan-light.task-plan.yaml").is_file()


# ---------------------------------------------------------------------------
# 5. repository-preflight non-blocking semantic_models
# ---------------------------------------------------------------------------

def test_repository_preflight_reports_non_blocking_semantic_model_states(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = tmp_path / "ws"
    cfg = tmp_path / "cfg"
    repo = ws / "app-repo"
    head_1 = _init_git_repo(repo)
    _write_v4_workspace(ws, cfg, workspace_id="wb-preflight-test", slug="preflight", repo_ids=("app-repo",), repo_roots={"app-repo": repo})
    monkeypatch.setenv("WB_CONFIG_ROOT", str(cfg))
    targets = [{"path": str(repo.resolve()), "source": "workspace-member", "metadata": {"id": "app-repo", "role": "source"}}]

    # 1. missing -> preflight still passed (non-blocking)
    res_missing = repository_preflight.repository_preflight(targets, workspace_root=ws)["repository_preflight"]
    assert res_missing["status"] == "passed"
    assert res_missing["semantic_models"]["status"] == "missing"

    # 2. current when basis.repository_revisions matches HEAD
    model_semantic = {
        "title": "App Model",
        "summary": "Current app architecture.",
        "nodes": [{
            "id": "repo-app", "kind": "repository", "title": "App", "summary": "Runs app.",
            "repository_ids": ["app-repo"],
        }],
        "basis": {
            "kind": "implementation",
            "availability": "available",
            "repository_ids": ["app-repo"],
            "repository_revisions": {"app-repo": head_1},
            "summary": "Observed repo HEAD.",
        },
    }
    semantic_models.cmd_write_semantic_model(_args(
        ws, id="model-app", content_file=str(_write_yaml(ws, "model-current.yaml", model_semantic)),
    ))
    res_current = repository_preflight.repository_preflight(targets, workspace_root=ws)["repository_preflight"]
    assert res_current["status"] == "passed"
    assert res_current["semantic_models"]["status"] == "current"

    # 3. drifted when repo HEAD advances (still non-blocking status == passed!)
    (repo / "app.py").write_text("x = 2\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "advance")
    res_drifted = repository_preflight.repository_preflight(targets, workspace_root=ws)["repository_preflight"]
    assert res_drifted["status"] == "passed"
    assert res_drifted["semantic_models"]["status"] == "drifted"
    assert res_drifted["semantic_models"]["models"][0]["drifted_repositories"][0]["repository_id"] == "app-repo"

    # 4. revisions_unrecorded when model omits basis.repository_revisions
    model_unrecorded = {k: v for k, v in model_semantic.items() if k != "basis"}
    semantic_models.cmd_write_semantic_model(_args(
        ws, id="model-app", content_file=str(_write_yaml(ws, "model-unrecorded.yaml", model_unrecorded)),
    ))
    res_unrecorded = repository_preflight.repository_preflight(targets, workspace_root=ws)["repository_preflight"]
    assert res_unrecorded["status"] == "passed"
    assert res_unrecorded["semantic_models"]["models"][0]["revisions_unrecorded"] is True


# ---------------------------------------------------------------------------
# 6. Strictly read-only workspace orch.py doctor [--json]
# ---------------------------------------------------------------------------

def test_doctor_static_only_and_strictly_read_only_workspace_checks(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    # Static-only outside any workspace prints plain "ok" and JSON static-only mode.
    outside = tmp_path / "outside-dir"
    outside.mkdir()
    monkeypatch.chdir(outside)
    orch_doctor.cmd_doctor(argparse.Namespace(workspace_root=None, project_root=None, config_root=None, json_output=False))
    assert capsys.readouterr().out.strip() == "ok"

    orch_doctor.cmd_doctor(argparse.Namespace(workspace_root=None, project_root=None, config_root=None, json_output=True))
    static_report = json.loads(capsys.readouterr().out)
    assert static_report["status"] == "ok"
    assert static_report["mode"] == "static-only"
    assert static_report["workspace_checks"] is None

    # Clean workspace -> status == "ok", zero disk mutations.
    specs.cmd_write_spec(_args(
        workspace, id="spec-clean", title="Clean", purpose="Doctor clean check", component="demo",
        version="v1", status="verified", content_file=str(_write_yaml(workspace, "clean.yaml", _spec_semantic())),
    ))
    before_clean = _snapshot_tree(workspace / ".work-bundle")
    capsys.readouterr()
    orch_doctor.cmd_doctor(_args(workspace, json_output=True))
    clean_report = json.loads(capsys.readouterr().out)
    assert clean_report["status"] == "ok"
    assert clean_report["mode"] == "workspace"
    assert _snapshot_tree(workspace / ".work-bundle") == before_clean

    # Seed all 5 workspace findings simultaneously and verify doctor reports all 5 with zero disk mutations.
    bad_spec_path = workspace / ".work-bundle/orchestration/spec/active/spec-bad-doc.spec.yaml"
    bad_spec_path.write_text("artifact_type: specification\nschema_version: 3\nid: spec-bad-doc\n", encoding="utf-8")
    (workspace / ".work-bundle/orchestration/spec/index.jsonl").unlink()
    write_artifact(CURRENT_CATALOG_PATH, "task-plan", {"workspace_root": workspace}, {
        "artifact_type": "task-plan", "schema_version": 3, "id": "task-plan-dangling",
        "project": "demo", "title": "Dangling", "source_spec_id": "spec-missing-ref",
        "status": "draft", "date_created": "2026-12-13", "last_updated": "2026-12-13",
        **_task_plan_semantic(),
    }, state="active", bindings={"source_spec": "spec-missing-ref"})
    empty_dir = workspace / ".work-bundle/orchestration/plan/active/plan-empty-dir"
    empty_dir.mkdir(parents=True)
    write_artifact(CURRENT_CATALOG_PATH, "agenda", {"workspace_root": workspace}, {
        "artifact_type": "agenda", "schema_version": 1, "id": "agenda-terminal",
        "workspace_id": "wb-stage1-test", "date_created": "2026-12-13", "last_updated": "2026-12-13",
        "title": "Done agenda", "kind": "todo", "status": "resolved",
        "description": "Resolved but not archived.", "tags": [], "links": [],
        "resolution": {"summary": "Done.", "closed_at": "2026-12-13"},
    }, state="active")

    before_dirty = _snapshot_tree(workspace / ".work-bundle")
    capsys.readouterr()
    with pytest.raises(SystemExit) as exc:
        orch_doctor.cmd_doctor(_args(workspace, json_output=True))
    assert exc.value.code == 1
    dirty_report = json.loads(capsys.readouterr().out)
    assert dirty_report["status"] == "issues-found"
    checks = dirty_report["workspace_checks"]
    assert any(d.get("family") == "specification" for d in checks["active_schema_diagnostics"])
    assert any(p.get("family") == "specification" and p.get("code") == "index.missing" for p in checks["index_parity"])
    assert any(u.get("target_id") == "spec-missing-ref" for u in checks["graph_unresolved"])
    assert ".work-bundle/orchestration/plan/active/plan-empty-dir" in checks["empty_active_dirs"]
    assert any(a["id"] == "agenda-terminal" and a["status"] == "resolved" for a in checks["terminal_active_agendas"])
    assert empty_dir.is_dir()
    assert _snapshot_tree(workspace / ".work-bundle") == before_dirty


# ---------------------------------------------------------------------------
# 7. stdin ('-') streaming across writers
# ---------------------------------------------------------------------------

def test_stdin_dash_streaming_across_orchestration_writers(
    workspace: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    anchors = {"workspace_root": workspace}

    monkeypatch.setattr(sys, "stdin", io.StringIO(yaml.safe_dump(_spec_semantic(), sort_keys=False)))
    specs.cmd_write_spec(_args(
        workspace, id="spec-stdin", title="Stdin Spec", purpose="Verify stdin", component="demo",
        version="v1", status="verified", content_file="-",
    ))
    assert read_artifact(CURRENT_CATALOG_PATH, "specification", anchors, identity="spec-stdin", state="active")["schema"] == "specification-v4"

    monkeypatch.setattr(sys, "stdin", io.StringIO(yaml.safe_dump(_task_plan_semantic(), sort_keys=False)))
    task_plans.cmd_write_task_plan(_args(
        workspace, id="task-plan-stdin", title="Stdin TP", status="draft", source_spec_id="spec-stdin", content_file="-",
    ))
    assert read_artifact(
        CURRENT_CATALOG_PATH, "task-plan", anchors, identity="task-plan-stdin", state="active",
        bindings={"source_spec": "spec-stdin"},
    )["schema"] == "task-plan-v4"

    outline_payload = _outline_semantic(stage_id="stage-stdin", spec_id=None, task_plan_id="task-plan-stdin-only", disposition="proposed")
    monkeypatch.setattr(sys, "stdin", io.StringIO(yaml.safe_dump(outline_payload, sort_keys=False)))
    outlines.cmd_write_outline(_args(
        workspace, id="outline-stdin", title="Stdin Outline", purpose="Verify stdin", status="draft", content_file="-",
    ))
    assert read_artifact(CURRENT_CATALOG_PATH, "outline-specification", anchors, identity="outline-stdin", state="active")["schema"] == "outline-specification-v4"

    spec_req_id = _spec_semantic()["obligations"][0]["id"]  # type: ignore[index]
    plan_payload = {
        "source_coverage": [{
            "source_id": spec_req_id,
            "obligation_kind": "requirement",
            "phase_ids": ["phase-stdin"],
            "task_ids": ["task-stdin"],
            "validation_ids": ["VAL-001"],
        }],
        "authority": {"decision_authority": ["none-relevant"]},
        "strategy": {"summary": "Single phase via stdin."},
        "phase_index": [{"id": "phase-stdin", "order": 1}],
        "dependency_graph": {"edges": []},
        "risks": [],
        "validation_strategy": [{"id": "VAL-001", "kind": "process"}],
        "completion_criteria": ["Plan written."],
        "knowledge_base_update": {"action": "none"},
        "semantic_loop": {"result": "converged"},
        "execution_workspace": {"isolation": "existing", "profile": "default", "cleanup": "manual"},
    }
    monkeypatch.setattr(sys, "stdin", io.StringIO(yaml.safe_dump(plan_payload, sort_keys=False)))
    plans.cmd_write_plan(_args(
        workspace, id="plan-stdin", title="Stdin Plan", purpose="Verify stdin",
        component="demo", version="v1", source_spec_id="spec-stdin", status="draft", content_file="-",
    ))
    assert read_artifact(
        CURRENT_CATALOG_PATH, "root-plan", anchors, identity="plan-stdin", state="active",
        bindings={"source_spec": "spec-stdin"},
    )["schema"] == "plan-v2"


# ---------------------------------------------------------------------------
# 8. Empty-dir pruning under active/ + release-checked staging pruning
# ---------------------------------------------------------------------------

def test_empty_dir_pruning_and_release_checked_staging_pruning(workspace: Path) -> None:
    anchors = {"workspace_root": workspace}

    # Transitioning a phase from active -> archived removes emptied active/<plan>/ while keeping active/ root intact.
    phase_data = {
        "artifact_type": "phase", "schema_version": 3, "id": "phase-prune", "plan_id": "plan-prune",
        "name": "Prune phase", "status": "planned", "order": 1,
        "date_created": "2026-12-13", "last_updated": "2026-12-13",
        "source_ids": ["REQ-001"], "depends_on": [], "task_index": [], "barriers": [],
        "validation": [{"id": "VAL-001", "summary": "Run tests."}], "completion_criteria": ["Done"],
        "allocated_rules": [], "allocated_skills": [],
    }
    written_phase = write_artifact(
        CURRENT_CATALOG_PATH, "phase", anchors, phase_data, state="active", bindings={"plan": "plan-prune"}
    )
    active_plan_dir = Path(written_phase["path"]).parent
    active_state_root = active_plan_dir.parent
    assert active_plan_dir.is_dir()

    transition_artifact(
        CURRENT_CATALOG_PATH, "phase", anchors, identity="phase-prune",
        current_state="active", target_state="archived", bindings={"plan": "plan-prune"},
    )
    assert not active_plan_dir.exists()
    assert active_state_root.is_dir()

    # Release-checked staging pruning: refuses while binding is active, prunes once released.
    store = cp.ManagedProvenanceStore(workspace / ".work-bundle/runtime/completion-provenance")
    owner = cp.FailureOwnershipV1.create(store, "binding:plan-prune:task-prune", "local_project", "task-prune")
    execution_context._persist_binding({
        "plan_id": "plan-prune", "task_id": "task-prune", "workspace_id": "wb-stage1-test",
        "execution_id": "exec-prune", "repository_id": "repo-main",
        "runtime_root": str(workspace / "rt"), "execution_path": str(workspace / "rt/x"),
        "state_path": str(workspace / "rt/state.json"), "git_identity": {},
        "ownership": owner.to_dict(),
    }, workspace)
    plan_staging = workspace / ".work-bundle/runtime/execution/plan-prune"
    assert plan_staging.is_dir()
    assert plan_finalization.prune_released_plan_staging(workspace, "plan-prune") is False
    assert plan_staging.is_dir()

    released = cp.release_completion_binding(store, owner.binding_id, owner="task-prune")
    execution_context._persist_binding({
        "plan_id": "plan-prune", "task_id": "task-prune", "workspace_id": "wb-stage1-test",
        "execution_id": "exec-prune", "repository_id": "repo-main",
        "runtime_root": str(workspace / "rt"), "execution_path": str(workspace / "rt/x"),
        "state_path": str(workspace / "rt/state.json"), "git_identity": {},
        "ownership": released.to_dict(),
    }, workspace)
    assert plan_finalization.prune_released_plan_staging(workspace, "plan-prune") is True
    assert not plan_staging.exists()


# ---------------------------------------------------------------------------
# 9. Repo-less final-workflow-review-v3 + typed phase.barriers + alias-free writes & extract_index_field
# ---------------------------------------------------------------------------

def test_repoless_final_review_typed_barriers_alias_free_and_index_projection(workspace: Path) -> None:
    anchors = {"workspace_root": workspace}

    # Typed phase.barriers: valid typed fields accepted; unknown barrier key rejected by phase-v4.
    valid_phase = {
        "artifact_type": "phase", "schema_version": 3, "id": "phase-bar", "plan_id": "plan-bar",
        "name": "Typed Barriers", "status": "planned", "order": 1,
        "date_created": "2026-12-13", "last_updated": "2026-12-13",
        "source_ids": ["REQ-001"], "depends_on": [],
        "task_index": [{"id": "task-a", "order": 1}, {"id": "task-b", "order": 2}],
        "barriers": [{
            "id": "bar-1",
            "participants": ["task-a"],
            "convergence_owner": "task-b",
            "releases_tasks": ["task-b"],
            "condition": "Wait for contract freeze",
            "summary": "Synchronize contract producer and consumer.",
        }],
        "validation": [{"id": "VAL-001", "summary": "Run tests."}], "completion_criteria": ["Done"],
        "allocated_rules": [], "allocated_skills": [],
    }
    written = write_artifact(CURRENT_CATALOG_PATH, "phase", anchors, valid_phase, state="active", bindings={"plan": "plan-bar"})
    assert written["schema"] == "phase-v4"

    invalid_phase = {**valid_phase, "id": "phase-bar-bad", "barriers": [{"id": "bar-bad", "freeform_unknown": True}]}
    with pytest.raises(ArtifactError) as bar_exc:
        write_artifact(CURRENT_CATALOG_PATH, "phase", anchors, invalid_phase, state="active", bindings={"plan": "plan-bar"})
    assert bar_exc.value.diagnostic["code"] == "schema.additionalProperties"

    # Repo-less final-workflow-review-v3 (repositories: []) validates in schema and passes baseline check when no active repo bindings exist,
    # and blocks when an active source repo binding exists.
    final_repoless = {
        "artifact_type": "final-workflow-review", "schema_version": 3, "id": "final-repoless",
        "plan_id": "plan-bar", "specification_id": "spec-bar",
        "plan_identity": {"id": "plan-bar", "sha256": "1" * 64},
        "candidate_identity": {"kind": "worktree", "sha256": "2" * 64},
        "coverage": {"planned": 1, "accepted": 1, "missing": []},
        "accepted_results": [{"task_id": "task-a", "id": "accepted-a", "sha256": "3" * 64}],
        "accepted_reviews": [],
        "test_outcomes": [{"id": "VAL-001", "result": "passed", "summary": "Passed."}],
        "unresolved_material_defects": [],
        "knowledge_disposition": {"action": "none", "reason": "No note delta."},
        "semantic_model_disposition": {"disposition": "not-needed", "rationale": "No model delta."},
        "knowledge_return": {"status": "not-needed", "reference": None},
        "repository_finalization": {"repositories": []},
        "verdict": "accept", "archive_ready": True, "reasons": ["Verified repo-less workspace plan."],
        "stage_binding": None, "stage_outcome": None, "delivery": None,
        "date_created": "2026-12-13", "last_updated": "2026-12-13",
    }
    written_final = write_artifact(
        CURRENT_CATALOG_PATH, "final-workflow-review", anchors, final_repoless, state="active", bindings={"plan": "plan-bar"}
    )
    assert written_final["schema"] == "final-workflow-review-v3"
    stored_final = yaml.safe_load(Path(written_final["path"]).read_text(encoding="utf-8"))
    assert "target_sha256" not in stored_final
    plan_finalization._validate_finalization_baselines(workspace, "plan-bar", final_repoless, {})

    store = cp.ManagedProvenanceStore(workspace / ".work-bundle/runtime/completion-provenance")
    active_owner = cp.FailureOwnershipV1.create(store, "binding:plan-bar:task-a", "git_backed", "task-a")
    execution_context._persist_binding({
        "plan_id": "plan-bar", "task_id": "task-a", "workspace_id": "wb-stage1-test",
        "execution_id": "exec-bar", "repository_id": "repo-main",
        "runtime_root": str(workspace / "rt"), "execution_path": str(workspace / "rt/a"),
        "state_path": str(workspace / "rt/a.json"), "git_identity": {},
        "ownership": active_owner.to_dict(),
    }, workspace)
    with pytest.raises(SystemExit, match="concrete repository baselines"):
        plan_finalization._validate_finalization_baselines(workspace, "plan-bar", final_repoless, {})

    # Alias-free nested writes & legacy flat read fallback + extract_index_field.
    accepted_v4 = {
        "artifact_type": "accepted-task-result", "schema_version": 4, "id": "accepted-v4",
        "plan_id": "plan-bar", "task_id": "task-a",
        "authority_identity": {"id": "task-a", "sha256": "4" * 64},
        "product_identity": {"kind": "commit", "sha256": "a" * 64},
        "executor_result": {"id": "result-a", "sha256": "5" * 64},
        "implementation_review": None, "validation_outcomes": [],
        "unresolved_material_defects": [],
        "knowledge_disposition": {"action": "update", "reason": "Captured fact."},
        "date_created": "2026-12-13", "last_updated": "2026-12-13",
    }
    write_artifact(CURRENT_CATALOG_PATH, "accepted-task-result", anchors, accepted_v4,
                   state="active", bindings={"plan": "plan-bar", "task": "task-a"})
    accepted_v3 = {
        **accepted_v4, "schema_version": 3, "id": "accepted-v3-legacy", "task_id": "task-b",
        "product_sha256": "b" * 64, "product_identity": {"kind": "commit", "sha256": "b" * 64},
        "knowledge_action": "none", "knowledge_disposition": {"action": "none", "reason": "Legacy."},
    }
    write_artifact(LEGACY_CATALOG_V16, "accepted-task-result", anchors, accepted_v3,
                   state="active", bindings={"plan": "plan-bar", "task": "task-b"})
    read_legacy = read_artifact(CURRENT_CATALOG_PATH, "accepted-task-result", anchors,
                                identity="accepted-v3-legacy", state="active",
                                bindings={"plan": "plan-bar", "task": "task-b"})
    assert read_legacy["schema"] == "accepted-task-result-v3"

    assert extract_index_field(accepted_v4, "product_sha256") == "a" * 64
    assert extract_index_field(accepted_v4, "knowledge_action") == "update"
    assert extract_index_field(accepted_v4, "product_identity.sha256") == "a" * 64
    assert extract_index_field(final_repoless, "target_sha256") == "2" * 64
    assert extract_index_field({"target": {"sha256": "c" * 64}}, "target_sha256") == "c" * 64
    assert extract_index_field({"product_sha256": "d" * 64}, "product_sha256") == "d" * 64

    rebuild_index(CURRENT_CATALOG_PATH, "accepted-task-result", anchors)
    idx_rows = [
        json.loads(line)
        for line in (workspace / ".work-bundle/orchestration/result/accepted/accepted-task-result-index.jsonl").read_text().splitlines()
        if line.strip()
    ]
    row_v4 = next(row for row in idx_rows if row["id"] == "accepted-v4")
    assert row_v4["product_sha256"] == "a" * 64
    assert row_v4["knowledge_action"] == "update"


# ---------------------------------------------------------------------------
# 10. FailureOwnershipV1.force_retire + orch.py force-retire-task-binding + gated --discard-dirty
# ---------------------------------------------------------------------------

def test_force_retire_ownership_cli_and_gated_discard_dirty(workspace: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    store = cp.ManagedProvenanceStore(workspace / ".work-bundle/runtime/completion-provenance")

    # FailureOwnershipV1.force_retire works from active and repair_owned, and is idempotent on released.
    o_active = cp.FailureOwnershipV1.create(store, "binding:plan-r:task-active", "git_backed", "task-active")
    r_active = cp.force_retire_completion_binding(store, o_active.binding_id, controller_owner="ctrl", reason="worker crashed")
    assert r_active.state == "released"
    assert r_active.releasable is True
    assert r_active.history[-1]["reason"] == "force-retire: worker crashed"
    assert cp.force_retire_completion_binding(store, o_active.binding_id, controller_owner="ctrl", reason="repeat").to_dict() == r_active.to_dict()

    o_repair = cp.FailureOwnershipV1.create(store, "binding:plan-r:task-repair", "git_backed", "task-repair")
    cp.retain_binding_owner(store, o_repair.binding_id, repair_owner="repair-1", reason="failed check")
    r_repair = cp.force_retire_completion_binding(store, o_repair.binding_id, controller_owner="ctrl", reason="abandoned repair")
    assert r_repair.state == "released"
    assert r_repair.repair_owner is None

    # orch.py force-retire-task-binding gates on --controller-authorized and non-empty --reason, then syncs both stores.
    o_cli = cp.FailureOwnershipV1.create(store, "binding:plan-r:task-cli", "git_backed", "task-cli")
    execution_context._persist_binding({
        "plan_id": "plan-r", "task_id": "task-cli", "workspace_id": "wb-stage1-test",
        "execution_id": "exec-cli", "repository_id": "repo-main",
        "runtime_root": str(tmp_path / "rt"), "execution_path": str(tmp_path / "rt/x"),
        "state_path": str(tmp_path / "rt/x.json"), "git_identity": {},
        "ownership": o_cli.to_dict(),
    }, workspace)
    with pytest.raises(SystemExit, match="controller authorization"):
        execution_bindings.cmd_force_retire_task_binding(_args(
            workspace, plan_id="plan-r", task_id="task-cli",
            controller_authorized=False, reason="crashed", controller_owner="controller",
        ))
    with pytest.raises(SystemExit, match="non-empty reason"):
        execution_bindings.cmd_force_retire_task_binding(_args(
            workspace, plan_id="plan-r", task_id="task-cli",
            controller_authorized=True, reason="   ", controller_owner="controller",
        ))
    capsys.readouterr()
    execution_bindings.cmd_force_retire_task_binding(_args(
        workspace, plan_id="plan-r", task_id="task-cli",
        controller_authorized=True, reason="worker lost", controller_owner="controller",
    ))
    retired_out = json.loads(capsys.readouterr().out)
    assert retired_out["status"] == "force-retired"
    assert retired_out["ownership"]["state"] == "released"
    synced_binding = json.loads(Path(retired_out["binding_path"]).read_text(encoding="utf-8"))
    assert synced_binding["ownership"]["state"] == "released"
    assert cp._load_failure_ownership(store, o_cli.binding_id).state == "released"

    # Gated execution-workspace-cleanup-owned --discard-dirty:
    source_repo = tmp_path / "source-repo"
    _init_git_repo(source_repo)
    runtime_root = tmp_path / "exec-runtime"
    prepared = execution_workspace.prepare_worktree(
        source_repo, workspace_id="wb-stage1-test", execution_id="exec-dirty",
        repository_id="repo-main", branch="work/dirty-test", created_for="task-dirty",
        runtime_root=runtime_root, workspace_root=workspace,
    )
    wt_path = Path(str(prepared["execution_workspace_state"]["path"]))
    (wt_path / "untracked.txt").write_text("leftover\n", encoding="utf-8")

    # Active (non-terminal) worktree refuses cleanup even with --discard-dirty.
    with pytest.raises(execution_workspace.ExecutionWorkspaceError) as refuse_active:
        execution_workspace.cleanup_owned(runtime_root, "wb-stage1-test", "exec-dirty", "repo-main", discard_dirty=True)
    assert refuse_active.value.code == "WB_EXECUTION_WORKSPACE_NOT_TERMINAL"
    assert wt_path.exists()

    # Non-discarded terminal worktree ('retired') still refuses --discard-dirty on dirty files.
    execution_workspace.mark_terminal(
        runtime_root, "wb-stage1-test", "exec-dirty", "repo-main",
        lifecycle_status="retired", evidence="retired check",
    )
    with pytest.raises(execution_workspace.ExecutionWorkspaceError) as refuse_completed:
        execution_workspace.cleanup_owned(runtime_root, "wb-stage1-test", "exec-dirty", "repo-main", discard_dirty=True)
    assert refuse_completed.value.code in {"WB_EXECUTION_WORKSPACE_DIRTY", "WB_EXECUTION_DISCARD_DIRTY_REQUIRES_DISCARDED"}
    assert wt_path.exists()

    # Only after mark-terminal --status discarded does --discard-dirty clean the dirty worktree while retaining branch.
    execution_workspace.mark_terminal(
        runtime_root, "wb-stage1-test", "exec-dirty", "repo-main",
        lifecycle_status="discarded", evidence="controller force-retired crashed worker",
    )
    cleaned = execution_workspace.cleanup_owned(
        runtime_root, "wb-stage1-test", "exec-dirty", "repo-main", discard_dirty=True
    )
    assert cleaned["status"] == "cleaned"
    assert cleaned["discarded_dirty"] is True
    assert cleaned["branch_retained"] == "work/dirty-test"
    assert not wt_path.exists()


# ---------------------------------------------------------------------------
# 11. Pluggable task_ownership.py external executor mechanism
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("mechanism", ["host-native", "custom-runner", "acme:swarm-v2", "vendor-x:agent-9"])
def test_task_ownership_accepts_pluggable_external_executor_mechanisms(mechanism: str) -> None:
    receipt = task_ownership.normalize_subagent_provenance({
        "delegated": True,
        "owner_kind": "subagent",
        "agent_id": "worker-1",
        "run_id": "run-1",
        "mechanism": mechanism,
    })
    assert receipt["mechanism"] == mechanism


@pytest.mark.parametrize("bad_mechanism", ["", "   ", "UpperCase", "a:b:c", "bad space", "-leading", "1digit", 42])
def test_task_ownership_rejects_malformed_executor_mechanisms(bad_mechanism: object) -> None:
    with pytest.raises(task_ownership.OwnershipBlocker) as exc:
        task_ownership.normalize_subagent_provenance({
            "delegated": True,
            "owner_kind": "subagent",
            "agent_id": "worker-1",
            "run_id": "run-1",
            "mechanism": bad_mechanism,
        })
    assert exc.value.code == "workspace-blocked"
