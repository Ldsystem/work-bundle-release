#!/usr/bin/env python3
"""Install WorkBundle from its readable source tree."""

from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import dataclass
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shlex
import subprocess
import sys
import tempfile
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.platform_runtime import (  # noqa: E402
    PathKind,
    atomic_replace_bytes,
    classify_path,
    contains_link_like_component,
)


MARKER = "work-bundle-session-start"
HOOK_SCRIPT_NAME = "work-bundle-session-start.py"
PERSPECTIVE_REGISTRY_REMOTE = ""
PERSPECTIVE_REGISTRY_REF = "main"
REGISTRY_GIT_TIMEOUT = 30


class InstallError(RuntimeError):
    pass


@dataclass(frozen=True)
class DirectoryEffect:
    path: Path
    action: str


@dataclass(frozen=True)
class FileEffect:
    path: Path
    content: bytes
    action: str


@dataclass(frozen=True)
class SkillEffect:
    command: tuple[str, ...]
    preview: tuple[dict[str, Any], ...]


@dataclass(frozen=True)
class PerspectiveRegistryEffect:
    path: Path
    action: str
    required: bool = False
    remote: str = PERSPECTIVE_REGISTRY_REMOTE
    reference: str = PERSPECTIVE_REGISTRY_REF


Effect = DirectoryEffect | FileEffect | SkillEffect | PerspectiveRegistryEffect


@dataclass(frozen=True)
class EffectPlan:
    effects: tuple[Effect, ...]
    notices: tuple[str, ...] = ()


class Summary:
    def __init__(self) -> None:
        self.created: list[str] = []
        self.updated: list[str] = []
        self.skipped: list[str] = []
        self.failed: list[str] = []

    def record(self, action: str, path: str | Path) -> None:
        getattr(self, action).append(str(path))

    def print(self) -> None:
        for name in ("created", "updated", "skipped", "failed"):
            values = getattr(self, name)
            print(f"{name}:")
            if values:
                for value in values:
                    print(f"  {value}")
            else:
                print("  none")


def _require_python() -> None:
    if sys.version_info < (3, 13):
        raise InstallError("WorkBundle installation requires Python 3.13 or newer")


def _require_readable_file(path: Path, label: str) -> bytes:
    try:
        content = path.read_bytes()
    except OSError as error:
        raise InstallError(f"missing or unreadable {label}: {path}: {error}") from error
    if classify_path(path) is not PathKind.ORDINARY:
        raise InstallError(f"unsafe {label}: expected an ordinary file: {path}")
    return content


def _lexical_absolute(path: Path) -> Path:
    if ".." in path.parts:
        raise InstallError(f"refusing destination with unresolved parent traversal: {path}")
    return Path(os.path.abspath(path))


def _validate_destination(path: Path, *, allow_file: bool) -> tuple[Path, PathKind]:
    lexical = _lexical_absolute(path)
    anchor = Path(lexical.anchor)
    if contains_link_like_component(lexical.parent, anchor=anchor):
        raise InstallError(f"refusing destination beneath link-like parent: {path}")
    current = anchor
    for component in lexical.parent.relative_to(anchor).parts:
        current /= component
        if classify_path(current) is PathKind.ORDINARY and not current.is_dir():
            raise InstallError(f"refusing destination beneath non-directory parent: {current}")

    kind = classify_path(lexical)
    if kind in {PathKind.SYMLINK, PathKind.JUNCTION, PathKind.REPARSE}:
        raise InstallError(f"refusing link-like destination: {path}")
    if kind is PathKind.ORDINARY:
        if allow_file and lexical.is_file():
            return lexical, kind
        if not allow_file and lexical.is_dir():
            return lexical, kind
        expected = "file" if allow_file else "directory"
        raise InstallError(f"refusing destination that is not an ordinary {expected}: {path}")

    return lexical, kind


def _directory_effect(path: Path) -> DirectoryEffect:
    lexical, kind = _validate_destination(path, allow_file=False)
    return DirectoryEffect(path=lexical, action="skipped" if kind is PathKind.ORDINARY else "created")


def _file_effect(path: Path, content: bytes, *, force: bool) -> FileEffect:
    lexical, kind = _validate_destination(path, allow_file=True)
    if kind is PathKind.MISSING:
        action = "created"
    elif force:
        action = "updated"
    else:
        action = "skipped"
    return FileEffect(path=lexical, content=content, action=action)


def _hook_command(hook_script: Path) -> str:
    arguments = [sys.executable, str(hook_script)]
    return subprocess.list2cmdline(arguments) if os.name == "nt" else shlex.join(arguments)


def _command_token_name(token: str) -> str:
    stripped = token.strip('"\'')
    return PureWindowsPath(stripped).name if "\\" in stripped else Path(stripped).name


def _is_legacy_hook_command(command: object) -> bool:
    if not isinstance(command, str):
        return False
    try:
        tokens = shlex.split(command, posix=os.name != "nt")
    except ValueError:
        return False
    if len(tokens) == 1:
        return _command_token_name(tokens[0]) == HOOK_SCRIPT_NAME
    if len(tokens) != 2 or _command_token_name(tokens[1]) != HOOK_SCRIPT_NAME:
        return False
    interpreter = _command_token_name(tokens[0]).lower()
    return bool(re.fullmatch(r"(?:python(?:3(?:\.\d+)?)?|py)(?:\.exe)?", interpreter))


def _is_owned(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    return (
        value.get("id") == MARKER
        or value.get("name") == MARKER
        or _is_legacy_hook_command(value.get("command"))
    )


def _owned_locations(session_hooks: list[Any]) -> list[tuple[int, int | None]]:
    locations: list[tuple[int, int | None]] = []
    for outer_index, outer in enumerate(session_hooks):
        if _is_owned(outer):
            locations.append((outer_index, None))
        elif isinstance(outer, dict) and isinstance(outer.get("hooks"), list):
            for inner_index, hook in enumerate(outer["hooks"]):
                if _is_owned(hook):
                    locations.append((outer_index, inner_index))
    return locations


def _deduplicate_owned(session_hooks: list[Any], keep: tuple[int, int | None]) -> None:
    for outer_index in range(len(session_hooks) - 1, -1, -1):
        outer = session_hooks[outer_index]
        if _is_owned(outer):
            if (outer_index, None) != keep:
                del session_hooks[outer_index]
            continue
        if not isinstance(outer, dict) or not isinstance(outer.get("hooks"), list):
            continue
        hooks = outer["hooks"]
        for inner_index in range(len(hooks) - 1, -1, -1):
            if _is_owned(hooks[inner_index]) and (outer_index, inner_index) != keep:
                del hooks[inner_index]


def _merge_hook(data: dict[str, Any], *, agent: str, command: str) -> dict[str, Any]:
    merged = deepcopy(data)
    hooks = merged.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise InstallError("expected object at hooks")
    session_hooks = hooks.setdefault("SessionStart", [])
    if not isinstance(session_hooks, list):
        raise InstallError("expected array at hooks.SessionStart")

    codex_hook = {
        "id": MARKER,
        "type": "command",
        "command": command,
        "statusMessage": "Syncing WorkBundle rules",
    }
    codex_entry = {"matcher": "startup|resume", "hooks": [codex_hook]}
    claude_hook = {"type": "command", "command": command, "name": MARKER}
    locations = _owned_locations(session_hooks)
    if not locations:
        session_hooks.append(codex_entry if agent == "codex" else {"hooks": [claude_hook]})
        return merged

    outer_index, inner_index = locations[0]
    if agent == "codex":
        if inner_index is None:
            session_hooks[outer_index] = codex_entry
            keep = (outer_index, 0)
        else:
            matcher_entry = session_hooks[outer_index]
            matcher_entry["matcher"] = "startup|resume"
            matcher_entry["hooks"][inner_index] = codex_hook
            keep = (outer_index, inner_index)
    else:
        if inner_index is None:
            session_hooks[outer_index] = {"hooks": [claude_hook]}
            keep = (outer_index, 0)
        else:
            session_hooks[outer_index]["hooks"][inner_index] = claude_hook
            keep = (outer_index, inner_index)
    _deduplicate_owned(session_hooks, keep)
    return merged


def _load_json_object(path: Path) -> tuple[Path, dict[str, Any]]:
    lexical, kind = _validate_destination(path, allow_file=True)
    if kind is PathKind.MISSING:
        return lexical, {}
    try:
        value = json.loads(lexical.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise InstallError(f"invalid JSON in {lexical}: {error}") from error
    except OSError as error:
        raise InstallError(f"cannot read hook configuration {lexical}: {error}") from error
    if not isinstance(value, dict):
        raise InstallError(f"expected JSON object in {lexical}")
    return lexical, value


def _hook_effect(path: Path, *, agent: str, command: str, force: bool) -> FileEffect:
    lexical, current = _load_json_object(path)
    merged = _merge_hook(current, agent=agent, command=command)
    content = (json.dumps(merged, indent=2, sort_keys=True) + "\n").encode("utf-8")
    effect = _file_effect(lexical, content, force=True)
    if current == merged and not force:
        return FileEffect(path=lexical, content=content, action="skipped")
    return effect


def _config_path(agent: str, scope: str, *, home: Path, project_root: Path) -> Path:
    if agent == "codex":
        return (home if scope == "user" else project_root) / ".codex" / "hooks.json"
    if agent == "claude":
        return (home if scope == "user" else project_root) / ".claude" / "settings.json"
    raise InstallError(f"unsupported hook agent: {agent}")


def _plan_hook(
    *,
    agent: str,
    scope: str,
    home: Path,
    project_root: Path,
    config: Path | None,
    force: bool,
) -> tuple[FileEffect, str | None]:
    hook_script = ROOT / "bin" / "work-bundle-session-start.py"
    _require_readable_file(hook_script, "hook script")
    path = config or _config_path(agent, scope, home=home, project_root=project_root)
    effect = _hook_effect(path, agent=agent, command=_hook_command(hook_script), force=force)
    notice = "Codex may require /hooks review or trust before command hooks run." if agent == "codex" else None
    return effect, notice


def _run_skill_preview(home: Path, *, force: bool) -> SkillEffect:
    skill_script = ROOT / "bin" / "work-bundle-skill"
    _require_readable_file(skill_script, "skill installer")
    command = [sys.executable, str(skill_script), "--home", str(home), "enable-all"]
    if force:
        command.append("--force")
    preview_command = [*command, "--dry-run"]
    result = subprocess.run(preview_command, check=False, capture_output=True, text=True)
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "unknown skill preflight failure"
        raise InstallError(f"skill activation preflight failed: {detail}")
    try:
        payload = json.loads(result.stdout)
        actions = payload["actions"]
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        raise InstallError("skill activation preflight returned invalid output") from error
    if not isinstance(actions, list) or not all(isinstance(item, dict) for item in actions):
        raise InstallError("skill activation preflight returned invalid actions")
    return SkillEffect(command=tuple(command), preview=tuple(actions))


def _bootstrap_content(template: bytes, *, discovery: dict[str, Path] | None = None) -> bytes:
    root = json.dumps(str(ROOT), ensure_ascii=False).encode("utf-8")
    content = template.replace(b"__WORK_BUNDLE_ROOT__", root).replace(
        b"${PLACEHOLDER} --> replace by install script", root
    )
    if discovery:
        for field, default in (("perspective_registry", "registry"), ("perspective_overrides", "override")):
            content = content.replace(
                json.dumps(f"$work_bundle_config_root/perspective/{default}").encode(),
                json.dumps(str(discovery[field]), ensure_ascii=False).encode())
    return content


def _perspective_api():
    # Keep hook registration and source-archive installation stdlib-only. Catalog
    # work uses the same maintained YAML/schema owner as the installed runtime.
    sys.path.insert(0, str(ROOT / "scripts/work-bundle"))
    import perspectives
    return perspectives


def _registry_git(*arguments: str, cwd: Path | None = None) -> str:
    env = os.environ.copy()
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never")
    command = ["git", "-c", f"core.hooksPath={os.devnull}", "-c", "core.fsmonitor=false",
               "-c", "protocol.ext.allow=never", *arguments]
    try:
        result = subprocess.run(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=REGISTRY_GIT_TIMEOUT,
                                check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise InstallError(f"registry Git unavailable ({type(error).__name__})") from None
    if result.returncode:
        # Git output can include credential-bearing URLs or server diagnostics.
        raise InstallError(f"registry Git operation failed (exit {result.returncode})")
    return result.stdout.strip()


def _validate_registry(path: Path) -> None:
    api = _perspective_api()
    try:
        index = api._registry(path, toolkit_root=ROOT)
        for entry in index["catalogs"]:
            api._registry_catalog(path, entry, toolkit_root=ROOT)
    except api.InfrastructureError as error:
        raise InstallError(f"registry catalog validation failed ({error.code})") from None


def _checkout_registry(path: Path, *, remote: str, reference: str, refresh: bool) -> None:
    _validate_destination(path, allow_file=False)
    _validate_destination(path / ".git", allow_file=False)
    if Path(_registry_git("rev-parse", "--show-toplevel", cwd=path)).resolve() != path.resolve():
        raise InstallError("registry destination is not its own Git checkout")
    if _registry_git("remote", "get-url", "origin", cwd=path) != remote:
        raise InstallError("registry checkout origin differs from the approved repository")
    if _registry_git("symbolic-ref", "--quiet", "--short", "HEAD", cwd=path) != reference:
        raise InstallError("registry checkout branch differs from the approved reference")
    if refresh and _registry_git("status", "--porcelain", "--untracked-files=all", cwd=path):
        raise InstallError("refusing to refresh a dirty registry checkout")
    _validate_registry(path)


def _plan_perspective_registry(args, config_root: Path) -> tuple[PerspectiveRegistryEffect | None, str | None]:
    if args.perspectives == "bundled":
        if args.refresh_perspectives:
            raise InstallError("--refresh-perspectives requires the registry source")
        return None, "perspective source: bundled (registry network access omitted)"
    required = args.perspectives == "registry" or args.refresh_perspectives
    try:
        api = _perspective_api()
    except (ImportError, ModuleNotFoundError):
        message = "perspective registry unavailable: maintained validation dependencies absent; bundled default remains separately available"
        if required:
            raise InstallError(message) from None
        return None, message
    try:
        path = api.resolve_discovery_paths(config_root=config_root, toolkit_root=ROOT)["perspective_registry"]
    except api.InfrastructureError as error:
        raise InstallError(f"invalid perspective discovery configuration ({error.code})") from None
    path, kind = _validate_destination(path, allow_file=False)
    action = "updated" if args.refresh_perspectives and kind is PathKind.ORDINARY else "created"
    if kind is PathKind.ORDINARY:
        try:
            _checkout_registry(path, remote=PERSPECTIVE_REGISTRY_REMOTE,
                               reference=PERSPECTIVE_REGISTRY_REF, refresh=args.refresh_perspectives)
        except InstallError:
            if required:
                raise
            return None, "perspective registry unavailable: existing checkout preserved; bundled default remains available"
        if not args.refresh_perspectives:
            action = "skipped"
    return PerspectiveRegistryEffect(path, action, required, PERSPECTIVE_REGISTRY_REMOTE), None


def _apply_perspective_registry(effect: PerspectiveRegistryEffect, summary: Summary) -> None:
    _validate_destination(effect.path, allow_file=False)
    # Temporary clone stays in the destination's filesystem; only a completely
    # validated candidate can be promoted. It never shares workspace authority.
    try:
        if effect.action == "skipped":
            _checkout_registry(effect.path, remote=effect.remote, reference=effect.reference, refresh=False)
            summary.record("skipped", effect.path)
            return
        with tempfile.TemporaryDirectory(prefix=".registry-", dir=effect.path.parent) as temporary:
            candidate = Path(temporary) / "checkout"
            _registry_git("clone", "--single-branch", "--branch", effect.reference,
                          "--", effect.remote, str(candidate))
            _validate_registry(candidate)
            if effect.action == "created":
                if classify_path(effect.path) is not PathKind.MISSING:
                    raise InstallError("registry destination appeared after preflight; preserved")
                candidate.rename(effect.path)
            else:
                _checkout_registry(effect.path, remote=effect.remote, reference=effect.reference, refresh=True)
                current = _registry_git("rev-parse", "HEAD", cwd=effect.path)
                proposed = _registry_git("rev-parse", "HEAD", cwd=candidate)
                _registry_git("fetch", "--no-tags", "--", str(candidate), effect.reference, cwd=effect.path)
                # Check ancestry before the sole authoritative content mutation.
                _registry_git("merge-base", "--is-ancestor", current, proposed, cwd=effect.path)
                _registry_git("merge", "--ff-only", "--no-edit", proposed, cwd=effect.path)
            summary.record(effect.action, effect.path)
    except (InstallError, OSError, subprocess.TimeoutExpired) as error:
        reason = str(error)[:256] if isinstance(error, InstallError) else type(error).__name__
        message = (f"perspective registry unavailable ({reason}); "
                   "bundled default remains separately available")
        if effect.required:
            summary.record("failed", effect.path)
            detail = " Refresh may have fetched Git objects; no reset or rollback was attempted." if effect.action == "updated" else ""
            raise InstallError(message + detail) from None
        summary.record("skipped", effect.path)
        print(message)


def _selected_hooks() -> list[tuple[str, str]]:
    selections: list[tuple[str, str]] = []
    while True:
        agent = input("Select hook adapter: [1] codex [2] claude [q] quit: ").strip().lower()
        if agent in {"q", "quit", "exit"}:
            return selections
        if agent in {"1", "codex"}:
            agent = "codex"
        elif agent in {"2", "claude"}:
            agent = "claude"
        else:
            print("invalid adapter")
            continue
        scope = input("Select config scope: [1] user [2] project [q] cancel: ").strip().lower()
        if scope in {"q", "quit", "exit"}:
            continue
        if scope in {"1", "user"}:
            scope = "user"
        elif scope in {"2", "project"}:
            scope = "project"
        else:
            print("invalid scope")
            continue
        selections.append((agent, scope))


def build_effect_plan(args: argparse.Namespace) -> EffectPlan:
    _require_python()
    home = Path.home()
    project_root = _lexical_absolute(Path(getattr(args, "project_root", None) or Path.cwd()).expanduser())
    effects: list[Effect] = []
    notices: list[str] = []

    if args.command == "register-hook":
        effect, notice = _plan_hook(
            agent=args.agent,
            scope=args.scope,
            home=home,
            project_root=project_root,
            config=Path(args.config).expanduser() if args.config else None,
            force=args.force,
        )
        effects.append(effect)
        if notice:
            notices.append(notice)
        return EffectPlan(tuple(effects), tuple(notices))

    config_root = home / ".work-bundle"
    registry_root = config_root / "registry"
    template_root = ROOT / "references" / "assets" / "template"
    bootstrap = _bootstrap_content(_require_readable_file(template_root / "bootstrap.yaml", "bootstrap template"))
    projects = _require_readable_file(template_root / "projects.yaml", "project registry template")
    skills = _require_readable_file(template_root / "skill-registry.yaml", "skill registry template")

    effects.extend((_directory_effect(config_root), _directory_effect(registry_root)))
    effects.extend(
        (
            _file_effect(config_root / "bootstrap.yaml", bootstrap, force=args.force),
            _file_effect(registry_root / "projects.yaml", projects, force=args.force),
            _file_effect(registry_root / "skill-registry.yaml", skills, force=args.force),
        )
    )
    effects.append(_run_skill_preview(home, force=args.force))

    hook_targets: list[tuple[str, str]] = []
    if args.hooks == "select":
        hook_targets = _selected_hooks()
    elif args.hooks == "auto":
        candidates = [
            ("codex", "user", home / ".codex"),
            ("codex", "project", project_root / ".codex"),
            ("claude", "user", home / ".claude"),
            ("claude", "project", project_root / ".claude"),
        ]
        hook_targets = [(agent, scope) for agent, scope, root in candidates if root.is_dir()]
        if not hook_targets:
            notices.append("no Codex or Claude config roots found for hook auto mode")

    for agent, scope in hook_targets:
        effect, notice = _plan_hook(
            agent=agent,
            scope=scope,
            home=home,
            project_root=project_root,
            config=None,
            force=args.force,
        )
        effects.append(effect)
        if notice:
            notices.append(notice)
    registry_effect, notice = _plan_perspective_registry(args, config_root)
    if registry_effect is not None:
        effects.append(_directory_effect(registry_effect.path.parent))
        effects.append(registry_effect)
    if notice:
        notices.append(notice)
    if args.force and (config_root / "bootstrap.yaml").exists():
        try:
            api = _perspective_api()
        except (ImportError, ModuleNotFoundError):
            # Without the maintained parser, do not overwrite unknown existing
            # discovery configuration just to refresh this installer pointer.
            effects[2] = FileEffect(config_root / "bootstrap.yaml", bootstrap, "skipped")
            notices.append("bootstrap preserved: discovery validation dependencies absent")
        else:
            try:
                paths = api.resolve_discovery_paths(config_root=config_root, toolkit_root=ROOT)
            except api.InfrastructureError as error:
                raise InstallError(f"invalid perspective discovery configuration ({error.code})") from None
            effects[2] = _file_effect(config_root / "bootstrap.yaml", _bootstrap_content(
                _require_readable_file(template_root / "bootstrap.yaml", "bootstrap template"), discovery=paths), force=True)
    return EffectPlan(tuple(effects), tuple(notices))


def _record_skill_actions(summary: Summary, actions: tuple[dict[str, Any], ...]) -> None:
    for item in actions:
        action = str(item.get("action", ""))
        path = str(item.get("link", item.get("name", "skill")))
        if action.startswith("create "):
            summary.record("created", path)
        elif action.startswith("replace "):
            summary.record("updated", path)
        else:
            summary.record("skipped", path)


def apply_effect_plan(plan: EffectPlan, *, dry_run: bool, summary: Summary) -> None:
    for effect in plan.effects:
        if isinstance(effect, DirectoryEffect):
            if effect.action == "created" and not dry_run:
                effect.path.mkdir(parents=True, exist_ok=False)
            summary.record(effect.action, effect.path)
        elif isinstance(effect, FileEffect):
            if effect.action != "skipped" and not dry_run:
                atomic_replace_bytes(effect.path, effect.content)
            summary.record(effect.action, effect.path)
            if dry_run and effect.action != "skipped":
                print(f"would update {effect.path}")
        elif isinstance(effect, PerspectiveRegistryEffect):
            if dry_run:
                summary.record(effect.action, effect.path)
                print(f"would {effect.action} perspective registry: {effect.path}")
            else:
                _apply_perspective_registry(effect, summary)
        else:
            if not dry_run:
                result = subprocess.run(effect.command, check=False, capture_output=True, text=True)
                if result.returncode != 0:
                    summary.record("failed", effect.command[1])
                    detail = result.stderr.strip() or result.stdout.strip() or "unknown skill activation failure"
                    raise InstallError(f"skill activation failed after prior effects: {detail}")
            _record_skill_actions(summary, effect.preview)
    for notice in plan.notices:
        print(notice)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="install.py",
        description="Install WorkBundle. Supported hook adapters: codex, claude",
    )
    parser.set_defaults(command="install")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--hooks", choices=("auto", "select"))
    parser.add_argument("--perspectives", choices=("registry", "bundled"),
                        help="default: attempt approved registry; bundled omits network; explicit registry requires success")
    parser.add_argument("--refresh-perspectives", action="store_true",
                        help="explicitly fast-forward the clean approved registry (bounded Git; requires runtime validation dependencies)")
    subparsers = parser.add_subparsers(dest="command")
    register = subparsers.add_parser("register-hook")
    register.add_argument("--agent", required=True)
    register.add_argument("--scope", required=True)
    register.add_argument("--project-root")
    register.add_argument("--config")
    register.add_argument("--force", action="store_true")
    register.add_argument("--dry-run", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "register-hook" and args.agent not in {"codex", "claude"}:
        print(f"unsupported hook agent: {args.agent}", file=sys.stderr)
        return 2
    if args.command == "register-hook" and args.scope not in {"user", "project"}:
        print(f"unsupported hook scope: {args.scope}", file=sys.stderr)
        return 2
    summary = Summary()
    try:
        plan = build_effect_plan(args)
        apply_effect_plan(plan, dry_run=args.dry_run, summary=summary)
    except InstallError as error:
        print(str(error), file=sys.stderr)
        if summary.created or summary.updated or summary.skipped or summary.failed:
            summary.print()
        return 1
    except OSError as error:
        summary.record("failed", getattr(error, "filename", None) or "install")
        print(f"installation failed after partial effects: {error}", file=sys.stderr)
        summary.print()
        return 1
    summary.print()
    return 1 if summary.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
