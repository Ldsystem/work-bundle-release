"""Installed instruction resources and one composed custom-catalog workflow.

These checks observe declared resource resolution and native command behavior;
they do not establish semantic skill quality or controller acceptance.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest
import yaml

from test_control_plane_v4 import config_root, run_wb, make_remote
from test_perspective_knowledge import modules, custom_note, custom_question, LEAF
from test_perspective_catalogs import laboratory
from test_knowledge_transactions import snapshot, write_existing

ROOT = Path(__file__).resolve().parents[1]
SKILLS = sorted([*(ROOT / "skills").glob("ks-*/SKILL.md"),
                 ROOT / "skills/orch-manage-planning/SKILL.md"])


@pytest.mark.parametrize("source", SKILLS, ids=lambda path: path.parent.name)
def test_installed_skill_shared_resources_resolve_without_siblings(tmp_path, source):
    """Copy only SKILL.md, as a global installation may lack repo siblings."""
    installed = tmp_path / "global-skills" / source.parent.name / "SKILL.md"
    installed.parent.mkdir(parents=True)
    shutil.copy2(source, installed)
    config = config_root(tmp_path / "device")
    bootstrap = yaml.safe_load((config / "bootstrap.yaml").read_text())
    toolkit = Path(bootstrap["work_bundle_root"])
    text = installed.read_text()
    assert "bootstrap.yaml" in text and "work_bundle_root" in text
    declared = re.findall(r"`\$work_bundle_root/(references/[^`]+)`", text)
    workflow = ("orchestration" if source.parent.name == "orch-manage-planning"
                else "keep-summarizing")
    assert f"references/assets/{workflow}/workflow.md" in declared
    for relative in declared:
        assert (toolkit / relative).is_file(), (source, relative)
    assert not (installed.parent / "references").exists()
    assert not (installed.parent / "../../references").resolve().exists()
    assert "../../references/" not in text


@pytest.mark.parametrize("mode,path,expected", [
    ("node", LEAF, [LEAF]),
    ("children", "investigation", [LEAF]),
    ("subtree", "investigation", ["investigation", LEAF]),
])
def test_native_workspace_queries_return_only_requested_nodes(tmp_path, mode, path, expected):
    config = config_root(tmp_path)
    workspace = tmp_path / "workspace"
    from test_infrastructure_metadata import portable_metadata
    metadata = portable_metadata()
    metadata["perspective_catalog"] = {
        "schema_version": 1, "id": "laboratory-research", "path": ".work-bundle/perspective/catalog.yaml",
        "imported_from": {"source": "override", "id": "laboratory-research", "version": "1"},
    }
    for relative, data in ((".work-bundle/project.yaml", metadata), (".work-bundle/perspective/catalog.yaml", laboratory())):
        target = workspace / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(yaml.safe_dump(data))
    result = run_wb(config, "perspective-query", "--workspace-root", str(workspace), "--mode", mode,
                    "--path", path, "--limit", "1", "--offset", "0")
    assert result.returncode == 0, result.stdout + result.stderr
    data = json.loads(result.stdout)
    paths = [node["path"] for node in data["nodes"]]
    assert paths == expected[:1]
    assert data["total"] == len(expected)
    if data["next_offset"] is not None:
        page = run_wb(config, "perspective-query", "--workspace-root", str(workspace), "--mode", mode,
                      "--path", path, "--limit", "1", "--offset", str(data["next_offset"]))
        assert page.returncode == 0, page.stdout + page.stderr
        assert paths + [node["path"] for node in json.loads(page.stdout)["nodes"]] == expected


def test_custom_catalog_note_question_doctor_query_and_offline_attach_seam(tmp_path, modules, monkeypatch, capsys):
    config = config_root(tmp_path / "origin")
    # The older generic fixture begins with an unversioned registry. This seam
    # supplies valid current input before native producers/consumers run.
    (config / "registry/projects.yaml").write_text(
        "registry_schema_version: 1\nprojects: []\ndevice_bindings: {}\n"
    )
    override = config / "perspective/override/laboratory-research/catalog.yaml"
    override.parent.mkdir(parents=True)
    override.write_text(yaml.safe_dump(laboratory()))
    remote, checkout, _ = make_remote(tmp_path / "source-fixture", "source")
    workspace = tmp_path / "workspace"
    initialized = run_wb(config, "init-workspace", str(workspace), "--slug", "fixture",
                         "--repository", f"source-main={remote}", "--perspective-source", "override",
                         "--perspective-id", "laboratory-research", "--apply")
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    checkout.rename(workspace / "source-main")
    attached = run_wb(config, "attach-workspace", str(workspace), "--materialize", "none", "--apply")
    assert attached.returncode == 0, attached.stdout + attached.stderr
    knowledge = workspace / ".work-bundle/knowledge"
    monkeypatch.setenv("HOME", str(config.parent))
    monkeypatch.setenv("USERPROFILE", str(config.parent))
    monkeypatch.setenv("WB_WORK_BUNDLE_ROOT", str(ROOT))
    parser = modules["dispatcher"].build_parser()
    monkeypatch.setattr(modules["project"], "upsert_registry_project", lambda *_args, **_kwargs: None)
    initialize = parser.parse_args(["init", "--project", "fixture", "--workspace-root", str(workspace)])
    initialize.func(initialize)
    capsys.readouterr()
    tx = modules["transactions"]
    note, question = custom_note(), custom_question()
    question["record"]["source_note_ids"] = [note["record"]["id"]]
    assert tx.mutate_record(knowledge, "fixture", note)["projection_status"] == "rebuilt"
    # An unconverted legacy record is fixture input, not a supported new writer.
    write_existing(knowledge, question)
    modules["indexes"].build_open_question_index(knowledge, "fixture")
    # Real note/FTS/question projections run. Isolate vector backend availability
    # and installed-link/device checks already covered by their owning suites.
    for name in ("vector-index-status.json", "vector-index.jsonl"):
        (knowledge / "indexes" / name).write_text("{}\n")
    monkeypatch.setattr(modules["doctor"], "skill_root", lambda: tmp_path)
    monkeypatch.setattr(modules["doctor"], "_anchor_context", lambda **_: None)
    doctor = parser.parse_args(["doctor", "--project", "fixture", "--workspace-root", str(workspace)])
    before = snapshot(knowledge)
    doctor.func(doctor)
    assert capsys.readouterr().out.strip() == "ok"
    assert snapshot(knowledge) == before
    query = parser.parse_args(["query", "--project", "fixture", "--workspace-root", str(workspace),
                               "--query", "structurally", "--include-background"])
    query.func(query)
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert any(row.get("id") == note["record"]["id"] for row in rows)
    offline = config_root(tmp_path / "offline-device")
    assert not (offline / "perspective/registry").exists()
    override.unlink()
    catalog_bytes = (workspace / ".work-bundle/perspective/catalog.yaml").read_bytes()
    attached = run_wb(offline, "attach-workspace", str(workspace), "--materialize", "none", "--apply")
    assert attached.returncode == 0, attached.stdout + attached.stderr
    assert (workspace / ".work-bundle/perspective/catalog.yaml").read_bytes() == catalog_bytes
    selected = run_wb(offline, "perspective-query", "--workspace-root", str(workspace), "--mode", "node", "--path", LEAF)
    assert selected.returncode == 0, selected.stdout + selected.stderr
    assert json.loads(selected.stdout)["nodes"][0]["path"] == LEAF
    assert snapshot(knowledge) == before
