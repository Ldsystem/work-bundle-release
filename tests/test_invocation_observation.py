from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import stat
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
import invocation_observation as observation


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def database(root):
    return root / "usage/invocations.sqlite3"


def rows(root):
    with sqlite3.connect(database(root)) as connection:
        connection.row_factory = sqlite3.Row
        return [dict(row) for row in connection.execute("SELECT * FROM invocation ORDER BY id")]


def dispatch(code=0):
    observation.report_command("doctor")
    return code


@pytest.fixture
def enabled(monkeypatch, tmp_path):
    monkeypatch.setenv("WORK_BUNDLE_INVOCATION_LOG", "1")
    monkeypatch.setenv("WB_CONFIG_ROOT", str(tmp_path))
    return tmp_path


def test_success_creates_private_v2_schema(enabled):
    assert observation.invoke_observed("orch", dispatch) == 0
    row = rows(enabled)[0]
    assert (row["surface"], row["command"], row["state"], row["exit_code"]) == ("orch", "doctor", "completed", 0)
    assert isinstance(row["duration_ms"], int) and row["duration_ms"] >= 0
    assert row["failure_diagnostic_json"] is None
    with sqlite3.connect(database(enabled)) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (2,)
        assert connection.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        assert [column[1] for column in connection.execute("PRAGMA table_info(invocation)")] == [
            "id", "started_at_utc", "surface", "command", "state", "exit_code", "duration_ms",
            "workspace_root", "parameters_json", "failure_diagnostic_json",
        ]
        indexes = {item[1] for item in connection.execute("PRAGMA index_list(invocation)")}
        assert {"invocation_surface_command_started", "invocation_state"} <= indexes
    if os.name != "nt":
        assert stat.S_IMODE(database(enabled).parent.stat().st_mode) == 0o700
        assert stat.S_IMODE(database(enabled).stat().st_mode) == 0o600


@pytest.mark.parametrize("code,state,stored", [(None, "completed", 0), (0, "completed", 0), (2, "failed", 2), ("unsafe text", "failed", 1)])
def test_system_exit_identity_and_native_code(enabled, code, state, stored):
    original = SystemExit(code)
    def fail():
        observation.report_command("doctor")
        raise original
    with pytest.raises(SystemExit) as caught:
        observation.invoke_observed("wb", fail)
    assert caught.value is original
    row = rows(enabled)[0]
    assert (row["state"], row["exit_code"], row["failure_diagnostic_json"]) == (state, stored, None)


@pytest.mark.parametrize("error", [RuntimeError("unsafe message"), KeyboardInterrupt()])
def test_base_exception_identity_preserved(enabled, error):
    def fail():
        raise error
    with pytest.raises(BaseException) as caught:
        observation.invoke_observed("ks", fail)
    assert caught.value is error
    assert (rows(enabled)[0]["state"], rows(enabled)[0]["exit_code"]) == ("failed", 1)


def test_native_parser_redacts_unclassified_content_and_keeps_safe_effective_values(enabled):
    secret = "synthetic-secret-canary"
    parser = observation.ObservedArgumentParser()
    parser.add_argument("--innocent")
    parser.add_argument("--content-file")
    parser.add_argument("--count", type=int, default=3)
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--mode", choices=["draft", "active"], default="draft")
    parser.add_argument("--id", action="append", observation_safe=True, default=[])
    parser.add_argument("--force-redact", type=int, observation_safe=False)
    def run():
        args = parser.parse_args(["--innocent", secret, "--content-file", secret, "--id", "one", "--id", "two", "--force-redact", "42"])
        assert args.innocent == secret
        return 0
    assert observation.invoke_observed("orch", run) == 0
    parameters = json.loads(rows(enabled)[0]["parameters_json"])
    assert parameters == {
        "version": 1,
        "values": {"innocent": "<redacted>", "content_file": "<redacted>", "count": 3,
                   "verbose": False, "mode": "draft", "id": ["one", "two"], "force_redact": "<redacted>"},
        "redacted": ["innocent", "content_file", "force_redact"], "truncated": False,
    }
    for path in database(enabled).parent.iterdir():
        assert secret.encode() not in path.read_bytes()


def test_parameter_bounds_defaults_empty_and_serialization_failure(enabled, monkeypatch):
    parser = observation.ObservedArgumentParser()
    def run():
        parser.parse_args([])
        return 0
    observation.invoke_observed("orch", run)
    assert json.loads(rows(enabled)[0]["parameters_json"])["values"] == {}
    def large():
        observation.report_parameters({"id": ["汉" * 9000], "count": 4, "opaque": object()}, safe_names={"id"})
        return 0
    observation.invoke_observed("orch", large)
    encoded = rows(enabled)[1]["parameters_json"]
    assert len(encoded.encode()) <= 16 * 1024
    payload = json.loads(encoded)
    assert payload["truncated"] and payload["values"] == {"count": 4, "opaque": "<redacted>"}
    monkeypatch.setattr(observation, "_parameters", lambda *_: (_ for _ in ()).throw(ValueError("secret")))
    assert observation.invoke_observed("orch", run) == 0
    assert rows(enabled)[2]["parameters_json"] is None


@pytest.mark.parametrize("diagnostic_kind", ["presentation", "exception", "system_exit"])
def test_safe_failure_boundary_preserves_original_behavior(enabled, diagnostic_kind):
    original = SystemExit(2) if diagnostic_kind == "system_exit" else RuntimeError("unsafe original")
    if diagnostic_kind != "presentation":
        original.invocation_diagnostic = observation.SafeDiagnostic(code="SAFE_CODE", message="Static literal failure")
    def run():
        if diagnostic_kind == "presentation":
            observation.report_failure(code="SAFE_CODE", message="Static literal failure", code_safe=True, message_safe=True)
        raise original
    with pytest.raises(type(original)) as caught:
        observation.invoke_observed("orch", run)
    assert caught.value is original
    assert json.loads(rows(enabled)[0]["failure_diagnostic_json"]) == {"version": 1, "code": "SAFE_CODE", "message": "Static literal failure"}


def test_failure_last_safe_report_survives_numeric_exit_and_success_is_null(enabled):
    def run():
        observation.report_failure(code="FIRST", code_safe=True)
        observation.report_failure(code="SECOND", code_safe=True)
        observation.report_failure(code="unsafe", message="synthetic-secret")
        raise SystemExit(1)
    with pytest.raises(SystemExit):
        observation.invoke_observed("orch", run)
    assert json.loads(rows(enabled)[0]["failure_diagnostic_json"])["code"] == "SECOND"
    def success():
        observation.report_failure(code="IGNORED_ON_SUCCESS", code_safe=True)
        return 0
    observation.invoke_observed("orch", success)
    assert rows(enabled)[1]["failure_diagnostic_json"] is None
    observation.invoke_observed("orch", lambda: 3)
    assert rows(enabled)[2]["failure_diagnostic_json"] is None


def test_diagnostic_bounds_unsafe_message_and_sanitizer_failure(enabled, monkeypatch, capsys):
    secret = "private-synthetic-error-canary"
    def run():
        observation.report_failure(code="X" * 5000, message="汉" * 3000, code_safe=True, message_safe=True)
        observation.report_failure(message=secret)
        raise RuntimeError(secret)
    with pytest.raises(RuntimeError):
        observation.invoke_observed("orch", run)
    encoded = rows(enabled)[0]["failure_diagnostic_json"]
    assert len(encoded.encode()) <= 2048
    assert json.loads(encoded)["code"] is None
    assert json.loads(encoded)["message"].startswith("汉")
    monkeypatch.setattr(observation, "_diagnostic", lambda *_: (_ for _ in ()).throw(ValueError(secret)))
    assert observation.invoke_observed("orch", lambda: observation.report_failure(message=secret, message_safe=True) or 2) == 2
    assert rows(enabled)[1]["failure_diagnostic_json"] is None
    assert capsys.readouterr() == ("", "")
    for path in database(enabled).parent.iterdir():
        assert secret.encode() not in path.read_bytes()


def test_disabled_skips_capture_and_context_work(monkeypatch, tmp_path):
    monkeypatch.setenv("WORK_BUNDLE_INVOCATION_LOG", "0")
    monkeypatch.setenv("WB_CONFIG_ROOT", str(tmp_path))
    def run():
        assert not observation.observation_active()
        observation.report_parameters(object())
        observation.report_failure(code="safe", code_safe=True)
        return 7
    assert observation.invoke_observed("wb", run) == 7
    assert not (tmp_path / "usage").exists()


def test_disabled_exception_capture_skips_custom_properties(monkeypatch, tmp_path):
    monkeypatch.setenv("WORK_BUNDLE_INVOCATION_LOG", "0")
    monkeypatch.setenv("WB_CONFIG_ROOT", str(tmp_path))
    calls = []
    class OriginalError(RuntimeError):
        @property
        def invocation_diagnostic(self):
            calls.append(1)
            raise RuntimeError("must not inspect")
    original = OriginalError("original")
    def fail():
        raise original
    with pytest.raises(OriginalError) as caught:
        observation.invoke_observed("orch", fail)
    assert caught.value is original and not calls
    assert not (tmp_path / "usage").exists()


@pytest.mark.parametrize("root_kind", ["blocked", "unexpandable"])
def test_store_failure_is_silent_and_dispatches_once(monkeypatch, tmp_path, capsys, root_kind):
    root = tmp_path / "file"
    root.write_text("occupied")
    monkeypatch.setenv("WB_CONFIG_ROOT", str(root) if root_kind == "blocked" else "~missing-workbundle-test-user/config")
    monkeypatch.setenv("WORK_BUNDLE_INVOCATION_LOG", "1")
    calls = []
    assert observation.invoke_observed("wb", lambda: calls.append(1) or 7) == 7
    assert calls == [1] and capsys.readouterr() == ("", "")


def make_v1(root):
    database(root).parent.mkdir(parents=True)
    with sqlite3.connect(database(root)) as connection:
        connection.execute("""CREATE TABLE invocation (
            id INTEGER PRIMARY KEY, started_at_utc TEXT NOT NULL, surface TEXT NOT NULL,
            command TEXT NOT NULL, state TEXT NOT NULL, exit_code INTEGER, duration_ms INTEGER)""")
        for state in ["completed", "failed", "started", "__unknown__"]:
            connection.execute("INSERT INTO invocation VALUES (?, 'old', 'orch', 'legacy', ?, NULL, NULL)", (len(connection.execute("SELECT * FROM invocation").fetchall()) + 1, state))
        connection.execute("CREATE TABLE unrelated (value TEXT)")
        connection.execute("INSERT INTO unrelated VALUES ('preserve')")
        connection.execute("PRAGMA user_version=1")


def test_recognized_v1_reset_once_preserves_new_rows_and_unrelated_objects(enabled):
    make_v1(enabled)
    with sqlite3.connect(database(enabled)) as reader:
        reader.execute("PRAGMA journal_mode=WAL")
        reader.execute("BEGIN")
        assert reader.execute("SELECT COUNT(*) FROM invocation").fetchone() == (4,)
        observation.invoke_observed("orch", dispatch)
        assert reader.execute("SELECT COUNT(*) FROM invocation").fetchone() == (4,)
    observation.invoke_observed("orch", dispatch)
    assert [row["command"] for row in rows(enabled)] == ["doctor", "doctor"]
    with sqlite3.connect(database(enabled)) as connection:
        assert connection.execute("SELECT * FROM unrelated").fetchall() == [("preserve",)]
        assert connection.execute("PRAGMA user_version").fetchone() == (2,)


def test_concurrent_v1_openers_do_not_repeat_reset(enabled):
    make_v1(enabled)
    barrier = Barrier(2)
    def run():
        barrier.wait()
        return observation.invoke_observed("orch", dispatch)
    with ThreadPoolExecutor(max_workers=2) as executor:
        assert list(executor.map(lambda _: run(), range(2))) == [0, 0]
    with sqlite3.connect(database(enabled)) as connection:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
    retained = rows(enabled)
    if version == 2:
        assert len(retained) <= 2
        assert all(row["started_at_utc"] != "old" for row in retained)
    else:
        assert version == 1 and len(retained) == 4
        assert all(row["started_at_utc"] == "old" for row in retained)
    # Short lock contention may drop evidence, but never fail the commands or
    # erase v2 observations. The uncontended next call establishes progress.
    observation.invoke_observed("orch", dispatch)
    current = rows(enabled)
    assert current[-1]["command"] == "doctor"
    assert all(row["started_at_utc"] != "old" for row in current)
    if version == 2:
        assert current[:-1] == retained
    with sqlite3.connect(database(enabled)) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (2,)
        assert connection.execute("SELECT * FROM unrelated").fetchall() == [("preserve",)]


def test_readonly_v1_file_does_not_reset(enabled):
    if os.name == "nt" or os.getuid() == 0:
        pytest.skip("POSIX read-only file fixture")
    make_v1(enabled)
    with sqlite3.connect(database(enabled)) as connection:
        connection.execute("PRAGMA journal_mode=WAL")
    database(enabled).chmod(0o400)
    try:
        assert observation.invoke_observed("orch", lambda: 7) == 7
        with sqlite3.connect(database(enabled)) as connection:
            assert connection.execute("PRAGMA user_version").fetchone() == (1,)
            assert connection.execute("SELECT COUNT(*) FROM invocation").fetchone() == (4,)
    finally:
        database(enabled).chmod(0o600)


def test_unfamiliar_same_column_schema_is_not_reset(enabled):
    database(enabled).parent.mkdir(parents=True)
    with sqlite3.connect(database(enabled)) as connection:
        connection.execute("""CREATE TABLE invocation (
            id INTEGER PRIMARY KEY, started_at_utc TEXT NOT NULL, surface TEXT NOT NULL,
            command TEXT NOT NULL, state TEXT NOT NULL, exit_code INTEGER,
            duration_ms INTEGER CHECK(duration_ms >= 0))""")
        connection.execute("INSERT INTO invocation VALUES (1, 'old', 'orch', 'legacy', 'completed', 0, 1)")
        connection.execute("PRAGMA user_version=1")
    assert observation.invoke_observed("orch", dispatch) == 0
    assert [row["command"] for row in rows(enabled)] == ["legacy"]


def test_v1_locked_reset_is_bounded_and_rolls_back(enabled):
    make_v1(enabled)
    with sqlite3.connect(database(enabled)) as blocker:
        blocker.execute("PRAGMA journal_mode=WAL")
        blocker.execute("BEGIN IMMEDIATE")
        started = time.monotonic()
        assert observation.invoke_observed("orch", lambda: 7) == 7
        assert time.monotonic() - started < 1
        assert blocker.execute("SELECT COUNT(*) FROM invocation").fetchone() == (4,)
        assert blocker.execute("PRAGMA user_version").fetchone() == (1,)


@pytest.mark.parametrize("kind", ["unknown-version", "unknown-columns", "trigger", "rollback"])
def test_unrecognized_or_failed_reset_preserves_store(enabled, kind):
    make_v1(enabled)
    with sqlite3.connect(database(enabled)) as connection:
        if kind == "unknown-version":
            connection.execute("PRAGMA user_version=19")
        elif kind == "unknown-columns":
            connection.execute("ALTER TABLE invocation ADD COLUMN surprise TEXT")
        elif kind == "trigger":
            connection.execute("CREATE TRIGGER unrelated_observer AFTER DELETE ON invocation BEGIN DELETE FROM unrelated; END")
        else:
            # The new column's conflicting unrelated index forces ALTER failure.
            connection.execute("CREATE INDEX workspace_root ON unrelated(value)")
            connection.execute("CREATE VIEW invocation_surface_command_started AS SELECT value FROM unrelated")
    assert observation.invoke_observed("orch", lambda: 4) == 4
    with sqlite3.connect(database(enabled)) as connection:
        if kind == "rollback":
            # Index creation conflicts after delete/alter, so the whole reset rolls back.
            assert connection.execute("PRAGMA user_version").fetchone() == (1,)
        assert connection.execute("SELECT COUNT(*) FROM invocation").fetchone() == (4,)
        assert connection.execute("SELECT * FROM unrelated").fetchall() == [("preserve",)]


def test_started_row_when_finish_fails_is_lower_bound_evidence(enabled, monkeypatch):
    monkeypatch.setattr(observation, "_finish", lambda *args, **kwargs: None)
    observation.invoke_observed("orch", dispatch)
    assert rows(enabled)[0]["state"] == "started"
    assert rows(enabled)[0]["exit_code"] is None


@pytest.mark.parametrize("filename,surface", [("wb.py", "wb"), ("ks.py", "ks"), ("orch.py", "orch"), ("remote.py", "remote")])
def test_wrappers_observe_only_after_runtime_readiness(enabled, monkeypatch, filename, surface):
    module = load_module(surface + "_invocation_wrapper_test", SCRIPTS / filename)
    calls = []
    dispatcher = SimpleNamespace(main=lambda: calls.append(1) or dispatch())
    monkeypatch.setattr(module, "_load_dispatcher", lambda: dispatcher)
    monkeypatch.setattr(module, "_ensure_managed_runtime", lambda: (False, "not ready"))
    assert module.main() in {1, 2}
    assert not (enabled / "usage").exists()
    monkeypatch.setattr(module, "_ensure_managed_runtime", lambda: (True, None))
    assert module.main() == 0
    assert calls == [1]
    assert len(rows(enabled)) == 1 and rows(enabled)[0]["surface"] == surface


def test_native_argparse_class_is_not_globally_replaced():
    assert argparse_class() is not observation.ObservedArgumentParser


@pytest.mark.parametrize("argv,command,exit_code", [
    (["--unsupported"], "__unknown__", 2),
    ([], "__no_command__", 2),
    (["--unsupported", "--help"], "__no_command__", 0),
    (["state", "--unsupported"], "state", 2),
])
def test_native_option_selection_distinguishes_absence_and_help(enabled, argv, command, exit_code):
    parser = observation.ObservedArgumentParser()
    parser.add_subparsers(dest="command", required=True).add_parser("state")
    with pytest.raises(SystemExit) as caught:
        observation.invoke_observed("ks", lambda: parser.parse_args(argv))
    assert caught.value.code == exit_code
    assert rows(enabled)[0]["command"] == command


def argparse_class():
    import argparse
    return argparse.ArgumentParser


def test_whitespace_wb_config_root_falls_back_to_home_config(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("WB_CONFIG_ROOT", "   ")
    monkeypatch.setenv("WORK_BUNDLE_INVOCATION_LOG", "1")
    assert observation.invoke_observed("remote", dispatch) == 0
    assert (tmp_path / ".work-bundle/usage/invocations.sqlite3").is_file()
