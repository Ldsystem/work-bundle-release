"""Disposable authored history through its actual SQLite producer/consumer."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
import random
import string
import time
import zlib

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/orchestration"))
import sprint_history as history
from test_orchestration_planning import workspace, cli, configured_cli, input_file, agenda
import planning


@pytest.fixture(autouse=True)
def fixture_config(monkeypatch, tmp_path):
    # No test policy read consults the user's actual global configuration.
    monkeypatch.setenv("WB_CONFIG_ROOT", str(tmp_path / "absent-config"))


def entry(text="Literal **Markdown**\n\nNo diagnosis.", **changes):
    return {"kind": "comment", "text": text, "target": {"type": "activity", "key": "build"}, **changes}


def test_absent_read_and_preview_are_inert(tmp_path):
    root = workspace(tmp_path / "w", "wb-a")
    path = root / ".work-bundle/runtime/sprint/history.sqlite3"
    assert history.list_entries(root)["entries"] == []
    assert history.clear_history(root, workspace=True)["matched"] == 0
    assert not path.parent.exists()


def test_roundtrip_pagination_and_selected_cleanup(tmp_path):
    root = workspace(tmp_path / "w", "wb-a")
    entries = [history.append_entry(root, entry(str(i), kind=kind))["entry"]
               for i, kind in enumerate(("comment", "summary", "progress"))]
    result = history.list_entries(root, limit=2)
    assert result["entries"] == entries[:2]
    assert result["total"] == 3 and result["count"] == 2
    assert history.list_entries(root, limit=2, cursor=result["next_cursor"])["entries"] == entries[2:]
    assert history.clear_history(root, target={"type": "activity", "key": "build"})["matched"] == 3
    assert history.list_entries(root)["total"] == 3
    assert history.clear_history(root, target={"type": "activity", "key": "build"}, apply=True)["removed"] == 3
    assert history.list_entries(root)["entries"] == []


@pytest.mark.parametrize("change", [{"text": "é" * 8193}, {"text": " "}, {"id": "invented"},
    {"target": {"type": "activity", "key": "x" * 257}}, {"observed_at": "2026-10-23T10:00:00"},
    {"author": {"role": "system"}}, {"display_status": "x" * 65}])
def test_invalid_payload_never_creates_store(tmp_path, change):
    root = workspace(tmp_path / "w", "wb-a")
    with pytest.raises(SystemExit):
        history.append_entry(root, entry(**change))
    assert not (root / ".work-bundle/runtime/sprint").exists()


def test_pruning_compression_and_reclaim(tmp_path, monkeypatch):
    root = workspace(tmp_path / "w", "wb-a")
    monkeypatch.setattr(history, "MAX_ENTRIES", 3)
    values = [entry("é" * 8000 + str(i)) for i in range(5)]
    for value in values:
        result = history.append_entry(root, value)
    read = history.list_entries(root)
    assert [item["text"] for item in read["entries"]] == [item["text"] for item in values[-3:]]
    assert read["retention"]["pruned_entries"] == 2 and read["partial_history"]
    path = root / ".work-bundle/runtime/sprint/history.sqlite3"
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA auto_vacuum").fetchone()[0] == 1
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
        packed = db.execute("SELECT payload FROM entries LIMIT 1").fetchone()[0]
        assert len(packed) < len(zlib.decompress(packed))
    # A separate scaled byte ceiling independently exercises payload retention.
    monkeypatch.setattr(history, "MAX_ENTRIES", 100)
    monkeypatch.setattr(history, "MAX_COMPRESSED_BYTES", len(packed) * 2 + 1)
    result = history.append_entry(root, entry("last"))
    assert result["retention"]["compressed_bytes"] <= history.MAX_COMPRESSED_BYTES
    before = path.stat().st_size
    clear = history.clear_history(root, workspace=True, apply=True)
    assert clear["removed"] > 0 and clear["partial_history"]
    assert path.stat().st_size <= before
    assert not Path(str(path) + "-journal").exists()


def test_defaults_complete_payload_limit_and_bounded_decompression(tmp_path):
    assert (history.MAX_ENTRIES, history.MAX_COMPRESSED_BYTES, history.MAX_DATABASE_BYTES) == (10000, 32*1024*1024, 64*1024*1024)
    root = workspace(tmp_path / "w", "wb-a")
    # JSON escaping can exceed the whole-entry bound even below the text bound.
    with pytest.raises(SystemExit, match="byte limit"):
        history.append_entry(root, entry("\x00" * 6000))
    assert not (root / ".work-bundle/runtime/sprint").exists()
    history.append_entry(root, entry())
    path = root / ".work-bundle/runtime/sprint/history.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("UPDATE entries SET payload=?", (zlib.compress(b" " * (history.ENTRY_BYTES * 100)),))
    before = path.read_bytes()
    with pytest.raises(SystemExit, match="compressed"):
        history.list_entries(root)
    assert path.read_bytes() == before


def test_stored_timestamp_requires_complete_utc_shape(tmp_path):
    root = workspace(tmp_path / "w", "wb-a")
    stored = history.append_entry(root, entry())["entry"]
    stored["recorded_at"] = "2026-10-23T12:00Z"
    with pytest.raises(SystemExit):
        history._decode(zlib.compress(history._json(stored).encode()), "wb-a")


def test_cursors_bind_generation_workspace_and_filter(tmp_path):
    root = workspace(tmp_path / "w", "wb-a")
    for _ in range(3):
        history.append_entry(root, entry())
    cursor = history.list_entries(root, limit=1)["next_cursor"]
    with pytest.raises(SystemExit, match="cursor"):
        history.list_entries(root, cursor=cursor, target={"type": "workspace"})
    history.append_entry(root, entry())
    with pytest.raises(SystemExit, match="cursor"):
        history.list_entries(root, cursor=cursor)
    for value in ("!", "x" * 513):
        with pytest.raises(SystemExit, match="cursor"):
            history.list_entries(root, cursor=value)
    with pytest.raises(SystemExit):
        history.list_entries(root, limit=501)


@pytest.mark.parametrize("failure", ["unknown", "corrupt", "foreign"])
def test_unknown_corrupt_foreign_preserve_retained_bytes(tmp_path, failure):
    root = workspace(tmp_path / "w", "wb-a")
    history.append_entry(root, entry())
    path = root / ".work-bundle/runtime/sprint/history.sqlite3"
    if failure == "corrupt":
        path.write_bytes(b"not a sqlite database")
    else:
        with sqlite3.connect(path) as db:
            if failure == "unknown":
                db.execute("PRAGMA user_version=2")
            else:
                db.execute("UPDATE metadata SET workspace_id='wb-other'")
    before = path.read_bytes()
    for operation in (lambda: history.list_entries(root), lambda: history.append_entry(root, entry("new")),
                      lambda: history.clear_history(root, workspace=True, apply=True)):
        with pytest.raises(SystemExit):
            operation()
        assert path.read_bytes() == before


def test_lock_and_full_store_fail_locally_without_losing_history(tmp_path, monkeypatch):
    root = workspace(tmp_path / "w", "wb-a")
    first = history.append_entry(root, entry())["entry"]
    path = root / ".work-bundle/runtime/sprint/history.sqlite3"
    monkeypatch.setattr(history, "LOCK_SECONDS", .05)
    with sqlite3.connect(path) as blocker:
        blocker.execute("BEGIN EXCLUSIVE")
        start = time.monotonic()
        with pytest.raises(SystemExit):
            history.append_entry(root, entry("locked"))
        assert time.monotonic() - start < 2
    assert history.list_entries(root)["entries"] == [first]
    # Small real SQLite ceiling forces SQLITE_FULL without a huge fixture.
    monkeypatch.setattr(history, "MAX_DATABASE_BYTES", path.stat().st_size + 16384)
    previous = history.list_entries(root)["entries"]
    random_text = "".join(random.Random(4).choices(string.ascii_letters + string.digits, k=16000))
    for index in range(10):
        try:
            history.append_entry(root, entry(random_text + str(index)))
        except SystemExit:
            assert history.list_entries(root)["entries"] == previous
            break
        previous = history.list_entries(root)["entries"]
    else:
        pytest.fail("Scaled SQLite page ceiling never reached")
    assert path.stat().st_size <= history.MAX_DATABASE_BYTES


@pytest.mark.parametrize("failure", ["initialize", "commit"])
def test_first_write_failure_leaves_absent_store_retryable(tmp_path, monkeypatch, failure):
    root = workspace(tmp_path / "w", "wb-a")
    path = root / ".work-bundle/runtime/sprint/history.sqlite3"
    original_initialize, original_connect = history._initialize, sqlite3.connect
    with monkeypatch.context() as patched:
        if failure == "initialize":
            def fail_initialize(con, workspace_root):
                original_initialize(con, workspace_root)
                raise sqlite3.OperationalError("injected initialization failure")
            patched.setattr(history, "_initialize", fail_initialize)
        else:
            class FailingCommit(sqlite3.Connection):
                def commit(self):
                    raise sqlite3.OperationalError("injected commit failure")
            patched.setattr(history.sqlite3, "connect", lambda *args, **kwargs:
                            original_connect(*args, factory=FailingCommit, **kwargs))
        with pytest.raises(SystemExit):
            history.append_entry(root, entry("not committed"))
    assert not path.exists()
    assert list(path.parent.glob(".history-*")) == []
    assert history.list_entries(root)["entries"] == []
    saved = history.append_entry(root, entry("retry"))["entry"]
    assert history.list_entries(root)["entries"] == [saved]
    if failure == "commit":
        before = path.read_bytes()
        with monkeypatch.context() as patched:
            patched.setattr(history.sqlite3, "connect", lambda *args, **kwargs:
                            original_connect(*args, factory=FailingCommit, **kwargs))
            with pytest.raises(SystemExit):
                history.append_entry(root, entry("second commit failed"))
        assert path.read_bytes() == before
        assert history.list_entries(root)["entries"] == [saved]


def test_first_publication_never_replaces_competing_store(tmp_path, monkeypatch):
    root = workspace(tmp_path / "w", "wb-a")
    path = root / ".work-bundle/runtime/sprint/history.sqlite3"
    unknown = tmp_path / "unknown.sqlite3"
    with sqlite3.connect(unknown) as con:
        con.execute("PRAGMA user_version=99")
    retained = unknown.read_bytes()
    original_link = history.os.link
    def competing_publish(source, destination):
        Path(destination).write_bytes(retained)
        return original_link(source, destination)
    monkeypatch.setattr(history.os, "link", competing_publish)
    with pytest.raises(SystemExit):
        history.append_entry(root, entry())
    assert path.read_bytes() == retained
    assert list(path.parent.glob(".history-*")) == []


def test_concurrent_writers_keep_unique_ordered_entries(tmp_path):
    root = workspace(tmp_path / "w", "wb-a")
    history.append_entry(root, entry("seed"))
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda i: history.append_entry(root, entry(str(i))), range(8)))
    result = history.list_entries(root)
    assert result["total"] == 9 and len({item["id"] for item in result["entries"]}) == 9


def test_target_reference_grouping_and_later_missing_are_observations(tmp_path):
    root = workspace(tmp_path / "w", "wb-a")
    a = planning.write_record(root, "agenda", agenda(), identity="agenda-one")
    s = planning.write_record(root, "sprint", {"title": "Sprint", "goal": "Group", "status": "active", "members": []}, identity="sprint-one")
    canonical = {Path(a["path"]): Path(a["path"]).read_bytes(), Path(s["path"]): Path(s["path"]).read_bytes()}
    value = entry(target={"type": "artifact", "reference": {"type": "agenda", "id": "agenda-one"}}, sprint_id="sprint-one",
                  references=[{"type": "sprint", "id": "sprint-one"}], author={"role": "agent", "label": "worker"},
                  observed_at="2026-10-23T12:00:00+08:00", display_status="investigating")
    history.append_entry(root, value)
    assert history.list_entries(root, sprint_id="sprint-one")["total"] == 1
    for change in ({"sprint_id": "sprint-missing"}, {"target": {"type": "artifact", "reference": {"type": "agenda", "id": "agenda-missing"}}},
                   {"references": [{"type": "agenda", "id": "agenda-one", "bindings": {"plan": "plan-other"}}]}):
        with pytest.raises(SystemExit, match="reference"):
            history.append_entry(root, {**value, **change})
    assert all(path.read_bytes() == content for path, content in canonical.items())
    Path(a["path"]).unlink()
    read = history.list_entries(root)
    assert read["entries"][0]["target"] == value["target"]
    assert any(ref["status"] == "missing" for ref in read["reference_observations"][0]["references"])
    history.clear_history(root, sprint_id="sprint-one", apply=True)
    assert Path(s["path"]).read_bytes() == canonical[Path(s["path"])]


def test_page_reuses_current_references_and_workspace_identity_only_within_request(tmp_path, monkeypatch):
    root = workspace(tmp_path / "w", "wb-a")
    config = root / ".fixture-home/.work-bundle"
    linked = planning.write_record(root, "agenda", agenda(), identity="agenda-linked")
    sprint = planning.write_record(root, "sprint", {"title": "Group", "goal": "Observe", "status": "closed", "members": []},
                                   identity="sprint-one", config_root=config)
    value = entry(target={"type": "workspace"}, sprint_id="sprint-one", references=[{"type": "agenda", "id": "agenda-linked"}])
    for _ in range(5):
        history.append_entry(root, value, config_root=config)
    observe, identity = history._observe, planning.workspace_identity
    calls, identity_calls = [], []
    def counted_observe(workspace_root, reference):
        calls.append((reference["type"], reference["id"]))
        return observe(workspace_root, reference)
    def counted_identity(workspace_root):
        identity_calls.append(workspace_root)
        return identity(workspace_root)
    monkeypatch.setattr(history, "_observe", counted_observe)
    monkeypatch.setattr(planning, "workspace_identity", counted_identity)
    first = history.list_entries(root, config_root=config)
    assert first["count"] == 5 and first["total"] == 5
    assert calls == [("agenda", "agenda-linked"), ("sprint", "sprint-one")]
    assert len(identity_calls) == 4  # Request, store, and two distinct canonical references.
    planning.archive_record(root, "sprint", "sprint-one", sprint["digest"])
    calls.clear()
    archived = history.list_entries(root, config_root=config)
    assert len(calls) == 2
    assert all(row["references"][1]["resolved"]["state"] == "archived" for row in archived["reference_observations"])
    Path(linked["path"]).unlink()
    calls.clear()
    missing = history.list_entries(root, config_root=config)
    assert len(calls) == 2
    assert all(row["references"][0]["status"] == "missing" for row in missing["reference_observations"])
    for _ in range(2):
        with pytest.raises(SystemExit, match="reference"):
            history.append_entry(root, value, config_root=config)
    assert calls.count(("agenda", "agenda-linked")) == 3  # Every later write validates again.


def test_reference_reuse_keys_include_exact_namespace_not_activity_label(tmp_path, monkeypatch):
    calls = []
    def observe(_root, reference):
        calls.append(reference)
        return {"type": reference["type"], "id": reference["id"], "status": "resolved",
                "bindings": dict(reference["bindings"]), "resolved": {"state": "active"}}
    monkeypatch.setattr(history, "_observe", observe)
    first = {"type": "task", "id": "task-shared", "bindings": {"plan": "plan-a", "phase": "phase-a"}}
    reordered = {**first, "bindings": {"phase": "phase-a", "plan": "plan-a"}}
    other = {**first, "bindings": {"plan": "plan-b", "phase": "phase-b"}}
    cache = {}
    one = history._observations(tmp_path, entry(target={"type": "activity", "key": "work", "label": "First"}, references=[first]), reference_cache=cache)
    one[0]["resolved"]["state"] = "changed by caller"
    two = history._observations(tmp_path, entry(target={"type": "activity", "key": "work", "label": "Renamed"}, references=[reordered]), reference_cache=cache)
    three = history._observations(tmp_path, entry(references=[other]), reference_cache=cache)
    assert calls == [first, other]
    assert two[0]["resolved"]["state"] == "active"
    assert three[0]["bindings"] == other["bindings"]


def test_cleanup_requires_exact_selection_and_symlink_refuses(tmp_path):
    root = workspace(tmp_path / "w", "wb-a")
    for params in ({}, {"workspace": True, "sprint_id": "sprint-one"}, {"target": {"type": "workspace", "command": "bad"}}):
        with pytest.raises(SystemExit):
            history.clear_history(root, **params)
    (root / ".work-bundle/runtime").mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (root / ".work-bundle/runtime/sprint").symlink_to(elsewhere, target_is_directory=True)
    with pytest.raises(SystemExit, match="symlink"):
        history.append_entry(root, entry())
    assert list(elsewhere.iterdir()) == []


def test_exact_plan_phase_task_and_outline_stage_without_freshness_effect(tmp_path):
    from test_orchestration_stage5_current_path import _write_stage5_plan_tree, _task_authority
    from test_orchestration_outlines import outline
    import artifact_store
    root = workspace(tmp_path / "w", "wb-a")
    config = root / ".fixture-home/.work-bundle"
    _write_stage5_plan_tree(root)
    active_outline = outline(schema_version=4)
    active_outline["stages"][0]["execution_path"] = "full"
    artifact_store.write_artifact(planning.CATALOG, "outline-specification", {"workspace_root": root},
                                  active_outline, state="active", body=None)
    before = {path: path.read_bytes() for path in (root / ".work-bundle/orchestration").rglob("*") if path.is_file()}
    identity = _task_authority(root)
    references = [{"type": "root-plan", "id": "plan-stage5"},
                  {"type": "phase", "id": "phase-stage5", "bindings": {"plan": "plan-stage5"}},
                  {"type": "task", "id": "task-stage5", "bindings": {"plan": "plan-stage5", "phase": "phase-stage5"}}]
    stage = {"type": "stage", "outline": {"type": "outline-specification", "id": "outline-program"}, "stage_id": "stage-first"}
    configured_cli(root, config, "append-sprint-entry", "--content-file", input_file(tmp_path, entry(target=stage, references=references)))
    for ref in references:
        configured_cli(root, config, "append-sprint-entry", "--content-file", input_file(tmp_path, entry(target={"type": "artifact", "reference": ref})))
    invalid_targets = [
        {**stage, "stage_id": "stage-other"},
        {"type": "artifact", "reference": {**references[0], "bindings": {"source_spec": "spec-stage5"}}},
        {"type": "artifact", "reference": {**references[-1], "bindings": {"plan": "plan-stage5"}}},
        {"type": "artifact", "reference": {**references[-1], "bindings": {"plan": "plan-other", "phase": "phase-stage5"}}},
    ]
    for target in invalid_targets:
        refused = configured_cli(root, config, "append-sprint-entry", "--content-file", input_file(tmp_path, entry(target=target)), ok=False)
        assert "reference" in refused.stderr and "Traceback" not in refused.stderr
    assert history.list_entries(root, target=stage)["total"] == 1
    assert _task_authority(root) == identity
    assert all(path.read_bytes() == content for path, content in before.items())
    closed = outline(schema_version=4, completion={"state": "stopped", "summary": "Stage scope stopped"})
    closed["stages"][0].update(disposition="omitted", specification_id=None, execution_path=None, reason="Not selected")
    artifact_store.write_artifact(planning.CATALOG, "outline-specification", {"workspace_root": root},
                                  closed, state="active", body=None)
    moved = artifact_store.transition_artifact(planning.CATALOG, "outline-specification", {"workspace_root": root},
                                               identity="outline-program", current_state="active", target_state="archived", group_archive_id="outline-program")
    read = configured_cli(root, config, "list-sprint-entries")
    outline_reference = next(ref for ref in read["reference_observations"][0]["references"] if ref["type"] == "outline-specification")
    assert outline_reference["status"] == "resolved" and outline_reference["resolved"]["state"] == "archived"
    assert outline_reference["bindings"] == {}
    Path(moved["path"]).unlink()
    missing = configured_cli(root, config, "list-sprint-entries")
    assert any(ref["status"] == "missing" for ref in missing["reference_observations"][0]["references"])
    history.clear_history(root, workspace=True, apply=True)


def test_public_native_history_producer_consumer_and_cleanup(tmp_path):
    root = workspace(tmp_path / "w", "wb-a")
    assert cli(root, "list-sprint-entries")["entries"] == []
    assert not (root / ".work-bundle/runtime/sprint").exists()
    supplied = entry("Public **literal** payload.", observed_at="2026-10-23T12:00:00Z")
    produced = cli(root, "append-sprint-entry", "--content-file", input_file(tmp_path, supplied))
    assert produced["entry"]["text"] == supplied["text"]
    assert cli(root, "list-sprint-entries")["entries"] == [produced["entry"]]
    assert cli(root, "clear-sprint-history", "--workspace", "--dry-run")["matched"] == 1
    assert cli(root, "list-sprint-entries")["total"] == 1
    assert cli(root, "clear-sprint-history", "--workspace", "--apply")["removed"] == 1
    assert cli(root, "list-sprint-entries")["entries"] == []


def test_nonlocator_binding_derivation_uses_checked_canonical_location(tmp_path, monkeypatch):
    from test_orchestration_stage5_current_path import _write_stage5_plan_tree
    root = workspace(tmp_path / "w", "wb-a")
    _write_stage5_plan_tree(root)
    current = planning.located(root, "root-plan", "plan-stage5")
    assert current["validated_bindings"]["source_spec"] == "spec-stage5"
    with pytest.raises(SystemExit, match="binding mismatch"):
        planning.located(root, "root-plan", "plan-stage5", bindings={"source_spec": "spec-other"})
    path = Path(current["path"])
    outside = tmp_path / "outside.plan.yaml"
    path.rename(outside)
    path.symlink_to(outside)
    def unguarded_read(_path):
        pytest.fail("Derivation must not parse a symlinked candidate")
    monkeypatch.setattr(planning, "read_yaml_mapping", unguarded_read)
    with pytest.raises(SystemExit, match="locator"):
        planning.located(root, "root-plan", "plan-stage5")


def test_public_history_uses_explicit_config_for_policy_and_retained_operations(tmp_path):
    root = workspace(tmp_path / "w", "wb-config-history")
    config = root / ".fixture-home/.work-bundle"
    assert configured_cli(root, config, "list-sprint-entries")["entries"] == []
    assert not (root / ".work-bundle/runtime/sprint").exists()
    produced = configured_cli(root, config, "append-sprint-entry", "--content-file", input_file(tmp_path, entry()))
    bootstrap = config / "bootstrap.yaml"
    import yaml
    settings = yaml.safe_load(bootstrap.read_text())
    settings["sprint"] = {"schema_version": 1, "enabled": False}
    bootstrap.write_text(yaml.safe_dump(settings))
    path = root / ".work-bundle/runtime/sprint/history.sqlite3"
    before = path.read_bytes()
    refused = configured_cli(root, config, "append-sprint-entry", "--content-file", input_file(tmp_path, entry("refused")), ok=False)
    assert "WB_SPRINT_UNAVAILABLE" in refused.stderr
    retained = configured_cli(root, config, "list-sprint-entries", prefix=True)
    assert retained["entries"] == [produced["entry"]] and retained["effective_policy"]["enabled"] is False
    assert path.read_bytes() == before
    preview = configured_cli(root, config, "clear-sprint-history", "--workspace")
    assert preview["matched"] == 1 and preview["effective_policy"]["enabled"] is False
    assert configured_cli(root, config, "clear-sprint-history", "--workspace", "--apply")["removed"] == 1
