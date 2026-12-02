"""Private, best-effort invocation evidence, never execution authority.

Native parsers, context owners and error presenters feed one public session.
Strings default to redacted. SQLite v2 adds nullable workspace, parameters JSON
v1 (16 KiB) and failure JSON v1 (2 KiB) to the original seven fields. Recognized
v1 rows are discarded once. WORK_BUNDLE_INVOCATION_LOG=0 skips all capture.
Started rows are lower-bound unfinished evidence, not proof of a crash.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sqlite3
import sys
import time
from collections.abc import Callable, Collection, Mapping
from contextlib import closing
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from typing import TypeVar

DISABLE_ENV = "WORK_BUNDLE_INVOCATION_LOG"
CONFIG_ROOT_ENV = "WB_CONFIG_ROOT"
NO_COMMAND = "__no_command__"
UNKNOWN_COMMAND = "__unknown__"
SCHEMA_VERSION = 2
PARAMETER_LIMIT = 16 * 1024
DIAGNOSTIC_LIMIT = 2 * 1024
_T = TypeVar("_T")
_COLUMNS_V1 = (
    ("id", "INTEGER", 0, 1), ("started_at_utc", "TEXT", 1, 0),
    ("surface", "TEXT", 1, 0), ("command", "TEXT", 1, 0),
    ("state", "TEXT", 1, 0), ("exit_code", "INTEGER", 0, 0),
    ("duration_ms", "INTEGER", 0, 0),
)
_COLUMNS_V2 = _COLUMNS_V1 + tuple(
    (name, "TEXT", 0, 0)
    for name in ("workspace_root", "parameters_json", "failure_diagnostic_json")
)

def _json(payload: object) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)

def _safe_value(value: object, approved: bool) -> tuple[object, bool]:
    if value is None or type(value) is bool:
        return value, True
    if type(value) is int and -(2**63) <= value < 2**63:
        return value, True
    if type(value) is float and math.isfinite(value):
        return value, True
    if isinstance(value, str) and approved:
        return value, True
    if isinstance(value, Path) and approved:
        return str(value), True
    if isinstance(value, (list, tuple)):
        projected = [_safe_value(item, approved) for item in value]
        if all(safe for _, safe in projected):
            return [item for item, _ in projected], True
    return "<redacted>", False

def _parameters(values: Mapping[str, object], safe_names: Collection[str]) -> str:
    payload = {"version": 1, "values": {}, "redacted": [], "truncated": False}
    for name, value in values.items():
        if not isinstance(name, str):
            raise TypeError("parameter names must be parser-owned strings")
        safe_value, safe = _safe_value(value, name in safe_names)
        payload["values"][name] = safe_value
        if not safe:
            payload["redacted"].append(name)
        if len(_json(payload).encode("utf-8")) > PARAMETER_LIMIT:
            del payload["values"][name]
            if not safe:
                payload["redacted"].pop()
            payload["truncated"] = True
    return _json(payload)

def _diagnostic(code: object, message: object) -> str | None:
    code = code if isinstance(code, str) and code else None
    message = message if isinstance(message, str) and message else None
    if code and len(_json({"version": 1, "code": code, "message": None}).encode("utf-8")) > DIAGNOSTIC_LIMIT:
        code = None
    if message:
        low, high = 0, min(len(message), DIAGNOSTIC_LIMIT)
        while low < high:
            mid = (low + high + 1) // 2
            payload = {"version": 1, "code": code, "message": message[:mid]}
            if len(_json(payload).encode("utf-8")) <= DIAGNOSTIC_LIMIT:
                low = mid
            else:
                high = mid - 1
        message = message[:low] or None
    return _json({"version": 1, "code": code, "message": message}) if code or message else None

class SafeDiagnostic:
    """An error owner's explicit approval of an existing code/literal message.

    May be attached as exception.invocation_diagnostic. Arbitrary exception
    text and textual SystemExit are never automatically converted to this type.
    """
    def __init__(self, *, code: str | None = None, message: str | None = None):
        self.code = code
        self.message = message

class _Session:
    def __init__(self, token: tuple[Path, int]):
        self.token = token
        self.command = UNKNOWN_COMMAND
        self.workspace_root: str | None = None
        self.parameters_json: str | None = None
        self.failure_diagnostic_json: str | None = None

_current: ContextVar[_Session | None] = ContextVar("work_bundle_invocation", default=None)
_parser_capture: ContextVar[bool] = ContextVar("work_bundle_parser_capture", default=False)


class _ParserCaptured(BaseException):
    def __init__(self, parser: argparse.ArgumentParser):
        self.parser = parser


def capture_parser_from(invoke: Callable[[], object]) -> argparse.ArgumentParser | None:
    """Invoke a handler up to its first ObservedArgumentParser.parse_known_args without side effects."""
    session_token = _current.set(None)
    capture_token = _parser_capture.set(True)
    try:
        invoke()
    except _ParserCaptured as caught:
        return caught.parser
    finally:
        _parser_capture.reset(capture_token)
        _current.reset(session_token)
    return None

def observation_active() -> bool:
    return _current.get() is not None

def report_command(command: str) -> None:
    """Report a native selected spelling or unresolved/no-command sentinel."""
    session = _current.get()
    if session is not None and isinstance(command, str):
        session.command = command

def report_workspace(workspace_root: Path | str | None) -> None:
    """Report owner-resolved context; null on failed/ambiguous resolution."""
    session = _current.get()
    if session is not None:
        try:
            session.workspace_root = str(workspace_root) if workspace_root is not None else None
        except Exception:
            session.workspace_root = None

def report_parameters(values: Mapping[str, object], *, safe_names: Collection[str] = ()) -> None:
    """Effective parser arguments; newly unclassified strings always redact."""
    session = _current.get()
    if session is not None:
        try:
            session.parameters_json = _parameters(values, safe_names)
        except Exception:
            session.parameters_json = None

def report_failure(*, code: str | None = None, message: str | None = None,
                   code_safe: bool = False, message_safe: bool = False) -> None:
    """Existing error-presentation facts, safe only by owner declaration."""
    session = _current.get()
    if session is not None:
        try:
            diagnostic = _diagnostic(code if code_safe else None, message if message_safe else None)
            if diagnostic is not None:
                session.failure_diagnostic_json = diagnostic
        except Exception:
            pass

class _ObservedSubparsers(argparse._SubParsersAction):
    def __call__(self, parser, namespace, values, option_string=None):
        # argparse has validated the spelling against this native action's choices.
        if values and values[0] in self._name_parser_map:
            parser._selected_command = values[0]
            report_command(values[0])
        return super().__call__(parser, namespace, values, option_string)

class ObservedArgumentParser(argparse.ArgumentParser):
    """Native parser adapter; observation_safe=True approves operational strings.

    False forces redaction even for typed values. Default bool/numbers and finite
    choices are safe. Never reparses argv or patches global argparse behavior.
    """
    _selected_command: str | None = None

    def add_argument(self, *args, observation_safe: bool | None = None, **kwargs):
        action = super().add_argument(*args, **kwargs)
        action.observation_safe = observation_safe
        return action

    def add_subparsers(self, **kwargs):
        kwargs.setdefault("action", _ObservedSubparsers)
        return super().add_subparsers(**kwargs)

    def _check_value(self, action, value):
        if isinstance(action, _ObservedSubparsers) and value not in action.choices:
            report_command(UNKNOWN_COMMAND)
        return super()._check_value(action, value)

    def _parse_optional(self, arg_string):
        result = super()._parse_optional(arg_string)
        session = _current.get()
        if (session is not None and session.command == NO_COMMAND
                and result is not None and all(option[0] is None for option in result)):
            report_command(UNKNOWN_COMMAND)
        return result

    def exit(self, status=0, message=None):
        session = _current.get()
        if status == 0 and session is not None and session.command == UNKNOWN_COMMAND:
            report_command(NO_COMMAND)
        return super().exit(status, message)

    def error(self, message):
        session = _current.get()
        subparsers = [a for a in self._actions if isinstance(a, _ObservedSubparsers)]
        absent = any(message == f"the following arguments are required: {a.dest}" for a in subparsers)
        if session is not None and session.command == NO_COMMAND and not absent:
            # Native required-subparser absence differs from invalid selection.
            report_command(UNKNOWN_COMMAND)
        selected = getattr(self, "_selected_command", None)
        is_unknown = bool(subparsers) and not absent and selected is None and (
            "invalid choice:" in message or message.startswith("unrecognized arguments:")
        )
        stderr_hint: str | None = None
        try:
            import script_guide
            code, safe_msg, stderr_hint = script_guide.diagnose_parser_error(
                self,
                message,
                session_command=selected,
                command_absent=absent,
                unknown_command=is_unknown,
            )
            report_failure(code=code, message=safe_msg, code_safe=True, message_safe=True)
        except Exception:
            # Parser messages can echo arbitrary input; never retain raw text.
            fallback_code = "CLI_COMMAND_REQUIRED" if absent else "CLI_UNKNOWN_COMMAND" if is_unknown else "CLI_ARGUMENT_ERROR"
            report_failure(code=fallback_code, code_safe=True)
        if stderr_hint:
            self.print_usage(sys.stderr)
            self.exit(2, f"{self.prog}: error: {message}\n{stderr_hint}\n")
        return super().error(message)

    def parse_known_args(self, args=None, namespace=None):
        if _parser_capture.get():
            raise _ParserCaptured(self)
        self._selected_command = None
        session = _current.get()
        if session is not None and session.command == UNKNOWN_COMMAND:
            report_command(NO_COMMAND)
        result, remainder = super().parse_known_args(args, namespace)
        if observation_active():
            try:
                values, safe_names = {}, set()
                for action in self._actions:
                    if action.dest in {argparse.SUPPRESS, "help", "command"} or not hasattr(result, action.dest):
                        continue
                    value = getattr(result, action.dest)
                    approval = getattr(action, "observation_safe", None)
                    if approval is False:
                        value = "<redacted>"
                    elif approval is True or (isinstance(action.choices, (list, tuple, set, frozenset, range)) and all(
                        isinstance(choice, (str, int, float, bool)) for choice in action.choices
                    ) and all(item in action.choices for item in (value if isinstance(value, (list, tuple)) else [value]))):
                        safe_names.add(action.dest)
                    values[action.dest] = value
                session = _current.get()
                if any(isinstance(a, _ObservedSubparsers) for a in self._actions) and session.parameters_json:
                    child = json.loads(session.parameters_json)
                    # Child parsers also carry inherited globals; root supplies only
                    # globals not overwritten by effective child values.
                    for name, value in values.items():
                        if name not in child["values"]:
                            child["values"][name] = value
                            if name not in safe_names:
                                child["redacted"].append(name)
                    report_parameters(child["values"], safe_names=set(child["values"]) - set(child["redacted"]))
                    if child["truncated"] and session.parameters_json is not None:
                        bounded = json.loads(session.parameters_json)
                        bounded["truncated"] = True
                        session.parameters_json = _json(bounded)
                else:
                    report_parameters(values, safe_names=safe_names)
            except Exception:
                _current.get().parameters_json = None
        return result, remainder

def _database_path() -> Path:
    configured = os.environ.get(CONFIG_ROOT_ENV, "").strip()
    if configured:
        expanded = Path(configured).expanduser()
        if str(expanded).startswith("~"):
            raise RuntimeError("unexpandable config root")
        root = expanded.resolve()
    else:
        root = (Path.home() / ".work-bundle").resolve()
    return root / "usage" / "invocations.sqlite3"

def _protect(path: Path, mode: int) -> None:
    try:
        path.chmod(mode)
    except OSError:
        pass

def _columns(connection: sqlite3.Connection) -> tuple:
    return tuple((row[1], row[2], row[3], row[5]) for row in connection.execute("PRAGMA table_info(invocation)"))

def _recognized_table(connection: sqlite3.Connection, columns: tuple) -> bool:
    definition = connection.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='invocation'").fetchone()
    if definition is None:
        return False
    actual = "".join(definition[0].lower().split()).replace("createtableifnotexists", "createtable", 1)
    expected = "createtableinvocation(" + ",".join(
        name.lower() + kind.lower() + ("primarykey" if primary else "notnull" if required else "")
        for name, kind, required, primary in columns
    ) + ")"
    return actual == expected

def _connect(database: Path) -> sqlite3.Connection:
    database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _protect(database.parent, 0o700)
    connection = sqlite3.connect(database, timeout=0.05)
    try:
        connection.execute("PRAGMA busy_timeout = 50")
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("BEGIN IMMEDIATE")
        version = int(connection.execute("PRAGMA user_version").fetchone()[0])
        columns = _columns(connection)
        # Unknown triggers can transform inserts/reset into unrelated effects.
        if connection.execute("SELECT 1 FROM sqlite_master WHERE type='trigger' AND tbl_name='invocation'").fetchone():
            raise sqlite3.DatabaseError("unrecognized invocation schema")
        if version == 1 and columns == _COLUMNS_V1 and _recognized_table(connection, _COLUMNS_V1):
            # Retain unrelated objects. No rows are migrated, archived or backfilled.
            connection.execute("DELETE FROM invocation")
            for name, _, _, _ in _COLUMNS_V2[len(_COLUMNS_V1):]:
                connection.execute(f"ALTER TABLE invocation ADD COLUMN {name} TEXT")
        elif not (version == 0 and not columns) and not (
            version == SCHEMA_VERSION and columns == _COLUMNS_V2 and _recognized_table(connection, _COLUMNS_V2)
        ):
            raise sqlite3.DatabaseError("unrecognized invocation schema")
        connection.execute("""CREATE TABLE IF NOT EXISTS invocation (
            id INTEGER PRIMARY KEY, started_at_utc TEXT NOT NULL,
            surface TEXT NOT NULL, command TEXT NOT NULL, state TEXT NOT NULL,
            exit_code INTEGER, duration_ms INTEGER, workspace_root TEXT,
            parameters_json TEXT, failure_diagnostic_json TEXT)""")
        connection.execute("""CREATE INDEX IF NOT EXISTS invocation_surface_command_started
                              ON invocation(surface, command, started_at_utc)""")
        connection.execute("CREATE INDEX IF NOT EXISTS invocation_state ON invocation(state)")
        connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        connection.commit()
    except BaseException:
        connection.rollback()
        connection.close()
        raise
    _protect(database, 0o600)
    for suffix in ("-wal", "-shm"):
        sidecar = Path(f"{database}{suffix}")
        if sidecar.exists():
            _protect(sidecar, 0o600)
    return connection

def _begin(surface: str) -> tuple[Path, int] | None:
    try:
        database = _database_path()
        with closing(_connect(database)) as connection:
            with connection:
                cursor = connection.execute("""INSERT INTO invocation(started_at_utc, surface, command, state)
                    VALUES (?, ?, ?, ?)""", (datetime.now(UTC).isoformat(), surface, UNKNOWN_COMMAND, "started"))
                return database, int(cursor.lastrowid)
    except Exception:
        return None

def _finish(session: _Session | None, *, exit_code: int, started: float) -> None:
    if session is None:
        return
    try:
        database, row_id = session.token
        duration_ms = max(0, round((time.monotonic() - started) * 1000))
        with closing(_connect(database)) as connection:
            with connection:
                connection.execute("""UPDATE invocation SET command=?, state=?, exit_code=?, duration_ms=?,
                    workspace_root=?, parameters_json=?, failure_diagnostic_json=? WHERE id=?""", (
                    session.command, "completed" if exit_code == 0 else "failed", exit_code, duration_ms,
                    session.workspace_root, session.parameters_json,
                    session.failure_diagnostic_json if exit_code else None, row_id))
    except Exception:
        pass

def _exception_diagnostic(exc: BaseException) -> None:
    if not observation_active():
        return
    try:
        diagnostic = getattr(exc, "invocation_diagnostic", None)
        if isinstance(diagnostic, SafeDiagnostic):
            report_failure(code=diagnostic.code, message=diagnostic.message, code_safe=True, message_safe=True)
    except Exception:
        pass

def invoke_observed(surface: str, dispatch: Callable[[], _T]) -> _T:
    """Run final public dispatch once; native owners feed the same session."""
    started = time.monotonic()
    token = _begin(surface) if os.environ.get(DISABLE_ENV) != "0" else None
    session = _Session(token) if token is not None else None
    binding = _current.set(session)
    try:
        try:
            result = dispatch()
        except SystemExit as exc:
            _exception_diagnostic(exc)
            code = 0 if exc.code is None else exc.code if isinstance(exc.code, int) else 1
            _finish(session, exit_code=code, started=started)
            raise
        except BaseException as exc:
            _exception_diagnostic(exc)
            _finish(session, exit_code=1, started=started)
            raise
        _finish(session, exit_code=result if isinstance(result, int) else 0, started=started)
        return result
    finally:
        _current.reset(binding)
