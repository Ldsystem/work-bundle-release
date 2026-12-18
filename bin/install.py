#!/usr/bin/env python3
"""Install WorkBundle from its readable source tree."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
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


def _run_skill_preview(
    home: Path,
    *,
    force: bool,
    skills_root: str | None = None,
    mode: str = "link",
) -> SkillEffect:
    skill_script = ROOT / "bin" / "work-bundle-skill"
    _require_readable_file(skill_script, "skill installer")
    command = [sys.executable, str(skill_script)]
    if skills_root is not None:
        command.extend(["--skills-root", skills_root])
    else:
        command.extend(["--home", str(home)])
    command.extend(["--mode", mode, "enable-all"])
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


def _resolve_perspective_registry_remote(args) -> str:
    explicit = getattr(args, "perspective_registry_remote", None)
    if explicit:
        return str(explicit).strip()
    env_remote = os.environ.get("WB_PERSPECTIVE_REGISTRY_REMOTE", "").strip()
    if env_remote:
        return env_remote
    return PERSPECTIVE_REGISTRY_REMOTE.strip()


def _plan_perspective_registry(args, config_root: Path) -> tuple[PerspectiveRegistryEffect | None, str | None]:
    if args.perspectives == "bundled":
        if args.refresh_perspectives:
            raise InstallError("--refresh-perspectives requires the registry source")
        return None, "perspective source: bundled (registry network access omitted)"
    required = args.perspectives == "registry" or args.refresh_perspectives
    remote = _resolve_perspective_registry_remote(args)
    if not remote:
        message = (
            "perspective registry remote is not configured; "
            "pass --perspective-registry-remote or set WB_PERSPECTIVE_REGISTRY_REMOTE"
        )
        if required:
            raise InstallError(message)
        return None, "perspective source: bundled (no registry remote configured; bundled default remains available)"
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
            _checkout_registry(path, remote=remote,
                               reference=PERSPECTIVE_REGISTRY_REF, refresh=args.refresh_perspectives)
        except InstallError:
            if required:
                raise
            return None, "perspective registry unavailable: existing checkout preserved; bundled default remains available"
        if not args.refresh_perspectives:
            action = "skipped"
    return PerspectiveRegistryEffect(path, action, required, remote), None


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


def build_effect_plan(args: argparse.Namespace) -> EffectPlan:
    _require_python()
    home = Path.home()
    effects: list[Effect] = []
    notices: list[str] = []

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
    skills_roots = list(getattr(args, "skills_roots", None) or [])
    skill_mode = getattr(args, "skill_mode", "link")
    if skills_roots:
        seen_roots: set[Path] = set()
        for target_root in skills_roots:
            expanded = Path(target_root).expanduser()
            if not expanded.is_absolute():
                raise InstallError(f"skills root must be absolute: {target_root}")
            lexical = _lexical_absolute(expanded)
            if lexical in seen_roots:
                raise InstallError(f"duplicate skills root: {target_root}")
            seen_roots.add(lexical)
            effects.append(_run_skill_preview(home, force=args.force, skills_root=target_root, mode=skill_mode))
    else:
        effects.append(_run_skill_preview(home, force=args.force, mode=skill_mode))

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
            rendered_bootstrap = _bootstrap_content(
                _require_readable_file(template_root / "bootstrap.yaml", "bootstrap template"), discovery=paths
            ).decode("utf-8")
            try:
                existing_bootstrap = api.parse_yaml_mapping(
                    (config_root / "bootstrap.yaml").read_text(encoding="utf-8"),
                    source=str(config_root / "bootstrap.yaml"),
                )
            except (api.InfrastructureError, OSError, UnicodeError) as error:
                code = getattr(error, "code", "WB_INFRASTRUCTURE_READ_FAILED")
                raise InstallError(f"invalid existing bootstrap configuration ({code})") from None
            if "knowledge" in existing_bootstrap or "sprint" in existing_bootstrap:
                import infrastructure as infra
                import yaml
                if "knowledge" in existing_bootstrap:
                    rendered_bootstrap = infra.knowledge_policy_module().remove_top_level_block(
                        rendered_bootstrap, "knowledge"
                    )
                    if rendered_bootstrap and not rendered_bootstrap.endswith("\n"):
                        rendered_bootstrap += "\n"
                    rendered_bootstrap += yaml.safe_dump(
                        {"knowledge": existing_bootstrap["knowledge"]}, sort_keys=False
                    )
                if "sprint" in existing_bootstrap:
                    if rendered_bootstrap and not rendered_bootstrap.endswith("\n"):
                        rendered_bootstrap += "\n"
                    rendered_bootstrap += yaml.safe_dump(
                        {"sprint": existing_bootstrap["sprint"]}, sort_keys=False
                    )
            effects[2] = _file_effect(config_root / "bootstrap.yaml", rendered_bootstrap.encode("utf-8"), force=True)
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
        description="Install WorkBundle configuration and agent skills.",
    )
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--skills-root",
        action="append",
        dest="skills_roots",
        default=[],
        help="explicit absolute skills destination directory (repeatable; defaults to ~/.agents/skills)",
    )
    parser.add_argument(
        "--skill-mode",
        choices=("link", "copy"),
        default="link",
        help="install skills as directory links/junctions (default) or regular file copies",
    )
    parser.add_argument("--perspectives", choices=("registry", "bundled"),
                        help="default: use configured registry if set, otherwise bundled; bundled omits network; explicit registry requires success")
    parser.add_argument("--perspective-registry-remote", default=None,
                        help="optional Git remote URL for an external perspective catalog registry (or set WB_PERSPECTIVE_REGISTRY_REMOTE)")
    parser.add_argument("--refresh-perspectives", action="store_true",
                        help="explicitly fast-forward the clean configured registry (bounded Git; requires runtime validation dependencies)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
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
