from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
ORCH_ROOT = REPO_ROOT / "scripts" / "orchestration"
sys.path.insert(0, str(ORCH_ROOT))

from artifact_inputs import _resolve_spec_paths
from artifact_store import CURRENT_CATALOG_PATH, family_policy, load_catalog, read_artifact, serialize_artifact, select_artifact_policy, canonical_artifact_path
import specs
import execution_context
import yaml


LEGACY_CATALOG_V2 = REPO_ROOT / "references/assets/orchestration/contract/legacy/artifact-family-catalog-v2.yaml"
CATALOG = CURRENT_CATALOG_PATH


def _args(root: Path, content: Path | None = None, **overrides: object) -> argparse.Namespace:
    values: dict[str, object] = {
        "workspace_root": str(root),
        "project_root": None,
        "id": "spec-20990101-001a",
        "title": "Canonical specification",
        "purpose": "Prove the current specification family",
        "component": "orchestration",
        "version": "1.0",
        "content_file": str(content) if content else "",
        "status": "draft",
        "filename": None,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / ".work-bundle/orchestration/spec/active").mkdir(parents=True)
    (tmp_path / ".work-bundle/orchestration/spec/archived").mkdir(parents=True)
    monkeypatch.setattr(specs, "resolve_workspace_root", lambda _args: tmp_path)
    monkeypatch.setattr(specs, "resolve_working_workspace", lambda _root: None)
    monkeypatch.setattr(specs, "orchestration_root", lambda _args: tmp_path / ".work-bundle/orchestration")
    monkeypatch.setattr(specs, "init_dirs", lambda _args: None)
    monkeypatch.setattr(
        specs,
        "rel",
        lambda path, _args: Path(path).resolve().relative_to(tmp_path.resolve()).as_posix(),
    )
    return tmp_path


def _content(path: Path, *, extra: dict[str, object] | None = None, obligations: list[dict[str, object]] | None = None) -> None:
    payload: dict[str, object] = {
        "project": "demo",
        "source_knowledge": [],
        "related_handoffs": [],
        "tags": ["orchestration"],
        "execution_workspace": {
            "isolation": "existing",
            "profile": "default",
            "cleanup": "manual",
        },
        "initial_user_purpose": "Preserve the suffixed requirement.",
        "requirement_breakdown": ["Preserve suffixed requirement"],
        "truth_basis": {
            "purpose": "Prove the current specification family",
            "as_is_evidence": ["Canonical specification writer uses YAML"],
            "decision_authority": ["none-relevant"],
            "expected_delta": ["Store canonical YAML specification"],
            "conflict_status": "clear",
        },
        "scope": {"read": ["scripts/"], "write": ["scripts/"], "effects": ["Fixture"]},
        "obligations": obligations if obligations is not None else [
            {"id": "REQ-001A", "kind": "requirement", "text": "Preserve the suffixed requirement."},
        ],
        "business_flow": {
            "source_basis": {
                "kind": "authored", "availability": "unavailable",
                "repository_ids": [], "summary": "Fixture basis.",
            },
            "nodes": [{"id": "bf-1", "title": "Entry", "summary": "Entry node", "repository_ids": []}],
        },
        "implementation_flow": {
            "nodes": [{"id": "if-1", "title": "Impl", "summary": "Impl node", "repository_ids": [], "business_target_ids": ["bf-1"]}],
        },
        "knowledge_disposition": {"disposition": "not-needed", "rationale": "Fixture only."},
        "semantic_model_disposition": {"disposition": "not-needed", "rationale": "Fixture only."},
    }
    if extra:
        payload.update(extra)
    path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")


def test_catalog_v2_registers_canonical_specification_family() -> None:
    policy = family_policy(load_catalog(LEGACY_CATALOG_V2), "specification")
    assert policy["schema"]["id"] == "specification-v1"
    assert policy["locator"]["template"] == (
        ".work-bundle/orchestration/spec/{state}/{id}.spec.md"
    )
    assert policy["index"]["path"] == ".work-bundle/orchestration/spec/index.jsonl"


def test_write_read_index_qualify_archive_and_suffix_round_trip(
    workspace: Path, tmp_path: Path,
) -> None:
    content = tmp_path / "content.yaml"
    _content(content)
    args = _args(workspace, content)

    specs.cmd_write_spec(args)
    active = workspace / ".work-bundle/orchestration/spec/active/spec-20990101-001a.spec.yaml"
    assert active.is_file()
    stored = read_artifact(
        CATALOG,
        "specification",
        {"workspace_root": workspace},
        identity="spec-20990101-001a",
        state="active",
    )
    assert stored["data"]["status"] == "draft"
    assert any(item["id"] == "REQ-001A" for item in stored["data"]["obligations"])
    rows = specs.index_specs(args)
    assert rows == [
        {
            "type": "spec",
            "id": "spec-20990101-001a",
            "title": "Canonical specification",
            "status": "draft",
            "path": ".work-bundle/orchestration/spec/active/spec-20990101-001a.spec.yaml",
            "purpose": "Prove the current specification family",
            "component": "orchestration",
            "created_at": stored["data"]["date_created"],
            "updated_at": stored["data"]["last_updated"],
        }
    ]

    specs.cmd_set_spec_status(_args(workspace, id=args.id, status="verified"))
    assert specs.index_specs(args)[0]["status"] == "verified"
    specs.cmd_set_spec_status(_args(workspace, id=args.id, status="archived"))
    assert not active.exists()
    assert (workspace / ".work-bundle/orchestration/spec/archived/spec-20990101-001a.spec.yaml").is_file()


def test_legacy_markdown_is_ignored_and_only_canonical_identity_lookup_is_supported(
    workspace: Path, tmp_path: Path,
) -> None:
    legacy = workspace / ".work-bundle/orchestration/spec/active/spec-legacy.md"
    legacy.write_text("---\nid: [broken\n---\n", encoding="utf-8")
    content = tmp_path / "content.yaml"
    _content(content)
    args = _args(workspace, content)
    specs.cmd_write_spec(args)

    assert [row["id"] for row in specs.index_specs(args)] == ["spec-20990101-001a"]
    assert _resolve_spec_paths(
        workspace, {}, {"source_spec_id": "spec-20990101-001a"}
    ) == [workspace / ".work-bundle/orchestration/spec/active/spec-20990101-001a.spec.yaml"]
    with pytest.raises(SystemExit, match="Legacy source_spec aliases are unsupported"):
        _resolve_spec_paths(workspace, {}, {"source_spec": "spec-20990101-001a"})
    with pytest.raises(SystemExit, match="paths are unsupported"):
        _resolve_spec_paths(
            workspace,
            {},
            {
                "source_spec_id": (
                    ".work-bundle/orchestration/spec/active/"
                    "spec-20990101-001a.spec.yaml"
                )
            },
        )
    with pytest.raises(SystemExit, match="canonical location"):
        _resolve_spec_paths(workspace, {}, {"source_spec_id": "spec-legacy"})


def test_structural_override_update_and_filename_override_fail_before_mutation(
    workspace: Path, tmp_path: Path,
) -> None:
    content = tmp_path / "content.yaml"
    _content(content, extra={"id": "spec-evil"})
    args = _args(workspace, content)
    with pytest.raises(SystemExit, match="structural field override"):
        specs.cmd_write_spec(args)
    assert not list((workspace / ".work-bundle/orchestration/spec/active").glob("*.spec.yaml"))

    _content(content)
    with pytest.raises(SystemExit, match="filename override"):
        specs.cmd_write_spec(_args(workspace, content, filename="custom.yaml"))
    specs.cmd_write_spec(args)
    active = workspace / ".work-bundle/orchestration/spec/active/spec-20990101-001a.spec.yaml"
    created = read_artifact(
        CATALOG, "specification", {"workspace_root": workspace},
        identity="spec-20990101-001a", state="active",
    )["data"]["date_created"]

    specs.cmd_set_spec_status(_args(workspace, id=args.id, status="verified"))
    _content(
        content,
        obligations=[
            {"id": "REQ-001A", "kind": "requirement", "text": "Preserve the suffixed requirement."},
            {"id": "REQ-002", "kind": "requirement", "text": "Cover the omitted behavior."},
        ],
    )
    specs.cmd_write_spec(args)

    stored = read_artifact(
        CATALOG, "specification", {"workspace_root": workspace},
        identity="spec-20990101-001a", state="active",
    )
    assert stored["data"]["status"] == "draft"
    assert stored["data"]["date_created"] == created
    assert any(item["id"] == "REQ-002" for item in stored["data"]["obligations"])
    assert [path.name for path in active.parent.glob("*.spec.yaml")] == [active.name]


def test_specification_update_rejects_non_draft_and_archived_identity(
    workspace: Path, tmp_path: Path,
) -> None:
    content = tmp_path / "content.yaml"
    _content(content)
    args = _args(workspace, content)
    specs.cmd_write_spec(args)

    with pytest.raises(SystemExit, match="updates must return.*draft"):
        specs.cmd_write_spec(_args(workspace, content, status="verified"))

    specs.cmd_set_spec_status(_args(workspace, id=args.id, status="superseded"))
    with pytest.raises(SystemExit, match="Superseded"):
        specs.cmd_write_spec(args)
    with pytest.raises(SystemExit, match="Invalid specification qualification transition"):
        specs.cmd_set_spec_status(_args(workspace, id=args.id, status="draft"))

    specs.cmd_set_spec_status(_args(workspace, id=args.id, status="archived"))
    archived = workspace / ".work-bundle/orchestration/spec/archived" / f"{args.id}.spec.yaml"
    archived_bytes = archived.read_bytes()
    with pytest.raises(SystemExit, match=r"target\.identity-conflict"):
        specs.cmd_write_spec(args)
    assert archived.read_bytes() == archived_bytes
    assert not (workspace / ".work-bundle/orchestration/spec/active" / archived.name).exists()


def test_shared_front_matter_mutation_remains_available_to_plan_consumers(
    tmp_path: Path,
) -> None:
    path = tmp_path / "plan.md"
    path.write_text(
        "---\nid: plan-001\nstatus: Planned\nupdated_at: 2020-01-01\n---\nBody\n",
        encoding="utf-8",
    )
    specs.replace_front_matter_value(path, "status", "In progress")
    data, body = specs.parse_markdown_artifact(path.read_text(encoding="utf-8"), source=str(path))
    assert data["status"] == "In progress"
    assert data["updated_at"] != "2020-01-01"
    assert body == "Body\n"


def test_archive_reports_partial_effect_when_index_rebuild_fails(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    content = tmp_path / "content.yaml"
    _content(content)
    args = _args(workspace, content)
    specs.cmd_write_spec(args)
    specs.cmd_set_spec_status(_args(workspace, id=args.id, status="superseded"))
    original = specs.rebuild_index
    calls = 0

    def fail_after_move(*values: object, **options: object) -> object:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise SystemExit("injected index failure")
        return original(*values, **options)

    monkeypatch.setattr(specs, "rebuild_index", fail_after_move)
    with pytest.raises(SystemExit, match="moved but index rebuild failed.*partial effect"):
        specs.cmd_set_spec_status(_args(workspace, id=args.id, status="archived"))
    assert (workspace / ".work-bundle/orchestration/spec/archived/spec-20990101-001a.spec.yaml").is_file()


def test_current_public_entrypoint_writes_canonical_family(tmp_path: Path) -> None:
    workspace_id = "wb-stage3-entrypoint"
    control = tmp_path / ".work-bundle"
    control.mkdir()
    (control / "project.yaml").write_text(
        "metadata_version: 4\nauthority: canonical\n"
        f"workspace: {{id: {workspace_id}, slug: demo, mode: multi-repository}}\n"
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
        f"  {workspace_id}:\n    slug: demo\n    workspace_root: {tmp_path}\n"
        f"    control_plane_path: {control}\n    control_plane_remote: ''\n"
        "    observed_control_plane_head: ''\n    repositories:\n      source:\n"
        f"        project_root: {tmp_path / 'source'}\n        checkout_kind: manual\n"
        "        observed_branch: ''\n        observed_head: ''\n        observed_at: '2026-09-19T00:00:00Z'\n        git_common_dir: ''\n",
        encoding="utf-8",
    )
    content = tmp_path / "content.yaml"
    _content(content)
    result = subprocess.run(
        [
            sys.executable, str(REPO_ROOT / "scripts/orch.py"), "write-spec",
            "--workspace-root", str(tmp_path), "--id", "spec-20990101-002b",
            "--title", "Entrypoint", "--purpose", "Public command",
            "--component", "orchestration", "--content-file", str(content),
        ],
        cwd=REPO_ROOT,
        env={**os.environ, "HOME": str(home), "USERPROFILE": str(home)},
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert (control / "orchestration/spec/active/spec-20990101-002b.spec.yaml").is_file()
    for status, expected_code in (("archived", 1), ("verified", 0), ("archived", 0), ("superseded", 0)):
        changed = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts/orch.py"), "set-spec-status",
             "--workspace-root", str(tmp_path), "--id", "spec-20990101-002b", "--status", status],
            cwd=REPO_ROOT, env={**os.environ, "HOME": str(home), "USERPROFILE": str(home)},
            text=True, capture_output=True, check=False,
        )
        assert changed.returncode == expected_code, changed.stdout + changed.stderr
        if expected_code:
            assert "draft" in changed.stderr and "superseded" in changed.stderr
    stored = read_artifact(CATALOG, "specification", {"workspace_root": tmp_path},
                           identity="spec-20990101-002b", state="archived")
    assert stored["data"]["status"] == "superseded"
    doctor = subprocess.run(
        [
            sys.executable, str(REPO_ROOT / "scripts/orch.py"), "doctor",
            "--workspace-root", str(tmp_path),
        ],
        cwd=REPO_ROOT,
        env={**os.environ, "HOME": str(home), "USERPROFILE": str(home)},
        text=True,
        capture_output=True,
        check=False,
    )
    doctor_output = doctor.stdout + doctor.stderr
    assert "invalid current specification family" not in doctor_output
    assert "spec index identity lacks one canonical artifact" not in doctor_output
    assert "spec index does not match canonical current family" not in doctor_output
    assert "index path escapes orchestration root" not in doctor_output


def test_direct_draft_archive_requires_disposition_before_any_effect(workspace: Path, tmp_path: Path) -> None:
    content = tmp_path / "content.yaml"
    _content(content)
    args = _args(workspace, content)
    specs.cmd_write_spec(args)
    active = workspace / f".work-bundle/orchestration/spec/active/{args.id}.spec.yaml"
    index = workspace / ".work-bundle/orchestration/spec/index.jsonl"
    before, index_before = active.read_bytes(), index.read_bytes()
    with pytest.raises(SystemExit, match="draft.*superseded"):
        specs.cmd_set_spec_status(_args(workspace, id=args.id, status="archived"))
    assert active.read_bytes() == before and index.read_bytes() == index_before
    assert not (active.parent.parent / "archived" / active.name).exists()


@pytest.mark.parametrize("status", ["draft", "verified"])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_archived_spec_explicit_supersession_preserves_body_and_fields(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: str, newline: str,
) -> None:
    # Seed a retained historical Markdown archive read-variant to verify archive-only .md supersession.
    args = _args(workspace)
    legacy_data = {
        "artifact_type": "specification", "schema_version": 1, "id": args.id,
        "title": "Canonical specification", "status": status,
        "date_created": "2099-01-01", "last_updated": "2099-01-01",
        "purpose": "Prove archive-only Markdown supersession",
        "component": "orchestration", "version": "1.0", "project": "demo",
        "source_knowledge": [], "related_handoffs": [], "tags": ["orchestration"],
        "execution_workspace": {"isolation": "existing", "profile": "default", "cleanup": "manual"},
    }
    legacy_body = "# Historical content\n\n```yaml\nstatus: draft\n```\nUnicode: é 中文\n\n\n"
    legacy_policy = select_artifact_policy(
        family_policy(load_catalog(CATALOG), "specification"),
        legacy_data,
        catalog_path=CATALOG,
    )
    archived = canonical_artifact_path(legacy_policy, {"workspace_root": workspace}, identity=args.id, state="archived")
    archived.parent.mkdir(parents=True, exist_ok=True)
    raw = serialize_artifact(legacy_policy, legacy_data, legacy_body).replace(b"\n", newline.encode())
    archived.write_bytes(raw)
    active = workspace / f".work-bundle/orchestration/spec/active/{args.id}.spec.md"
    old = read_artifact(CATALOG, "specification", {"workspace_root": workspace}, identity=args.id, state="archived")
    separator = b"\n---" + newline.encode()
    body_before = archived.read_bytes().split(separator, 1)[1]
    monkeypatch.setattr(specs, "now_date", lambda: "2099-02-03")
    specs.cmd_set_spec_status(_args(workspace, id=args.id, status="superseded"))
    current = read_artifact(CATALOG, "specification", {"workspace_root": workspace}, identity=args.id, state="archived")
    expected = {**old["data"], "status": "superseded", "last_updated": "2099-02-03"}
    assert current["data"] == expected
    assert archived.read_bytes().split(b"\n---\n", 1)[1] == body_before
    assert not active.exists()
    assert specs.index_specs(args)[0]["status"] == "superseded"
    before_retry = archived.read_bytes()
    monkeypatch.setattr(specs, "now_date", lambda: "2099-03-04")
    specs.cmd_set_spec_status(_args(workspace, id=args.id, status="superseded"))
    assert archived.read_bytes() == before_retry


@pytest.mark.parametrize("status", ["draft", "verified"])
def test_archived_spec_cannot_be_requalified(workspace: Path, tmp_path: Path, status: str) -> None:
    content = tmp_path / "content.yaml"
    _content(content)
    args = _args(workspace, content)
    specs.cmd_write_spec(args)
    result = specs.transition_artifact(CATALOG, "specification", {"workspace_root": workspace},
                                     identity=args.id, current_state="active", target_state="archived")
    archived = Path(result["path"])
    before = archived.read_bytes()
    with pytest.raises(SystemExit, match="Archived specification"):
        specs.cmd_set_spec_status(_args(workspace, id=args.id, status=status))
    assert archived.read_bytes() == before
    assert not (workspace / f".work-bundle/orchestration/spec/active/{args.id}.spec.yaml").exists()


def test_archived_supersession_reports_index_failure_and_retry_without_rewrite(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    content = tmp_path / "content.yaml"
    _content(content)
    args = _args(workspace, content)
    specs.cmd_write_spec(args)
    result = specs.transition_artifact(CATALOG, "specification", {"workspace_root": workspace},
                                     identity=args.id, current_state="active", target_state="archived")
    archived = Path(result["path"])
    original_rebuild = specs.rebuild_index
    def fail_index(*a, **k):
        raise SystemExit("index unavailable")
    monkeypatch.setattr(specs, "rebuild_index", fail_index)
    with pytest.raises(SystemExit, match="updated.*index rebuild failed.*partial effect"):
        specs.cmd_set_spec_status(_args(workspace, id=args.id, status="superseded"))
    assert read_artifact(CATALOG, "specification", {"workspace_root": workspace}, identity=args.id, state="archived")["data"]["status"] == "superseded"
    before_retry = archived.read_bytes()
    monkeypatch.setattr(specs, "rebuild_index", original_rebuild)
    specs.cmd_set_spec_status(_args(workspace, id=args.id, status="superseded"))
    assert archived.read_bytes() == before_retry
    assert specs.index_specs(args)[0]["status"] == "superseded"


def test_spec_listing_resolves_workspace_once_per_call(workspace, tmp_path, monkeypatch):
    content = tmp_path / "content.yaml"
    _content(content)
    specs.cmd_write_spec(_args(workspace, content))
    specs.cmd_write_spec(_args(workspace, content, id="spec-20990101-002"))
    calls = []
    def resolve(args):
        calls.append(args.workspace_root)
        return workspace
    monkeypatch.setattr(specs, "resolve_workspace_root", resolve)
    first = specs.index_specs(_args(workspace))
    assert len(first) == 2
    assert len(calls) == 1
    assert specs.index_specs(_args(workspace)) == first
    assert len(calls) == 2
