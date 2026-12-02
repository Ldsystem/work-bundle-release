"""Core models, schema validators, and locked atomic storage for WorkBundle remote execution."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
from typing import Any, Iterator, Mapping

import jsonschema
import yaml

sys.modules.setdefault("wb_remote_models", sys.modules[__name__])

_REMOTE_DIR = Path(__file__).resolve().parent
_SCRIPTS_DIR = _REMOTE_DIR.parent
REPO_ROOT = _SCRIPTS_DIR.parent
REMOTE_SCHEMAS_DIR = REPO_ROOT / "references" / "assets" / "remote" / "contract"
INFRA_SCHEMAS_DIR = REPO_ROOT / "references" / "assets" / "infrastructure" / "contract"

VALID_OS_FAMILIES = ("linux", "windows")
VALID_SYNC_MODES = ("auto", "tar", "rsync")
VALID_REMOTE_MODES = ("required", "preferred")
IDENTIFIER_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]*$")
ENV_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
WORKSPACE_ID_RE = re.compile(r"^wb-[A-Za-z0-9][A-Za-z0-9._-]*$")
SAFE_REL_PATH_RE = re.compile(r"^(?!/|\\|~|[A-Za-z]:)(?!.*(?:^|[/\\])\.\.(?:[/\\]|$)).+$")


def _load_module_by_path(canonical_name: str, path: Path, *, bare_alias: str | None = None) -> Any:
    target_path = path.resolve()
    existing = sys.modules.get(canonical_name)
    if existing is not None:
        existing_file = getattr(existing, "__file__", None)
        if existing_file and Path(existing_file).resolve() == target_path:
            return existing
    if bare_alias is not None:
        bare = sys.modules.get(bare_alias)
        if bare is not None:
            bare_file = getattr(bare, "__file__", None)
            if bare_file and Path(bare_file).resolve() == target_path:
                sys.modules[canonical_name] = bare
                return bare
    spec = importlib.util.spec_from_file_location(canonical_name, target_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to load module {canonical_name} from {target_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[canonical_name] = module
    if bare_alias is not None and bare_alias not in sys.modules:
        sys.modules[bare_alias] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(canonical_name, None)
        if bare_alias is not None and sys.modules.get(bare_alias) is module:
            sys.modules.pop(bare_alias, None)
        raise
    return module


def load_remote_module(name: str) -> Any:
    """Load a sibling module inside scripts/remote/ without colliding with other script families."""
    return _load_module_by_path(f"wb_remote_{name}", _REMOTE_DIR / f"{name}.py", bare_alias=name)


def load_platform_runtime() -> Any:
    """Load scripts/platform_runtime.py safely."""
    return _load_module_by_path("platform_runtime", _SCRIPTS_DIR / "platform_runtime.py", bare_alias="platform_runtime")


def load_infrastructure_module() -> Any:
    """Load scripts/work-bundle/infrastructure.py without colliding across CLI families."""
    return _load_module_by_path(
        "wb_remote_infrastructure_ref",
        _SCRIPTS_DIR / "work-bundle" / "infrastructure.py",
        bare_alias="infrastructure",
    )


def load_invocation_observation() -> Any:
    """Load scripts/invocation_observation.py safely."""
    return _load_module_by_path(
        "invocation_observation",
        _SCRIPTS_DIR / "invocation_observation.py",
        bare_alias="invocation_observation",
    )


_platform_runtime = load_platform_runtime()
_infrastructure = load_infrastructure_module()
_UniqueKeyLoader = _infrastructure._UniqueKeyLoader
_invocation_observation = load_invocation_observation()


class SshRemoteError(Exception):
    """Structured error raised across WorkBundle SSH remote execution modules."""

    def __init__(
        self,
        code: str,
        message: str,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)
        self.details: dict[str, Any] = dict(details) if details else {}
        self.invocation_diagnostic = _invocation_observation.SafeDiagnostic(code=self.code)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "details": dict(self.details),
        }


def utc_now_rfc3339() -> str:
    """Return current UTC timestamp formatted as RFC 3339."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _validate_identifier(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not IDENTIFIER_RE.match(value):
        raise SshRemoteError(
            "INVALID_IDENTIFIER",
            f"{field_name} must match ^[a-zA-Z0-9][a-zA-Z0-9._-]*$, got {value!r}",
            {"field": field_name, "value": value},
        )
    return value


def validate_env_key(value: str, field_name: str = "environment") -> str:
    """Validate an environment key strictly matching ^[a-z0-9][a-z0-9_-]*$."""
    if not isinstance(value, str) or not ENV_KEY_RE.match(value):
        raise SshRemoteError(
            "INVALID_ENVIRONMENT_KEY",
            f"{field_name} must match ^[a-z0-9][a-z0-9_-]*$, got {value!r}",
            {"field": field_name, "value": value},
        )
    return value


def validate_workspace_id(value: str) -> str:
    """Validate a canonical WorkBundle workspace ID."""
    if not isinstance(value, str) or not WORKSPACE_ID_RE.match(value):
        raise SshRemoteError(
            "INVALID_WORKSPACE_ID",
            f"workspace_id must match ^wb-[A-Za-z0-9][A-Za-z0-9._-]*$, got {value!r}",
            {"workspace_id": value},
        )
    return value


def sanitize_relative_slug(raw: str | None, *, fallback: str = "mirror") -> str:
    """Produce a strictly relative, traversal-free POSIX slug for safe display and status output."""
    text = (raw or "").strip().replace("\\", "/")
    parts = [
        re.sub(r"[^a-zA-Z0-9._-]+", "-", seg).strip("-")
        for seg in text.split("/")
        if seg and seg not in (".", "..") and not re.match(r"^[A-Za-z]:$", seg)
    ]
    cleaned_parts = [p for p in parts if p and p not in (".", "..") and not p.startswith("~")]
    if not cleaned_parts:
        return fallback
    slug = "/".join(cleaned_parts)
    if not SAFE_REL_PATH_RE.match(slug):
        return fallback
    return slug


def compute_mirror_slug(
    *,
    repository_id: str | None = None,
    environment: str | None = None,
    execution_id: str | None = None,
    fallback_name: str = "mirror",
) -> str:
    """Compute a strictly relative display slug for a bound or execution mirror."""
    segments: list[str] = []
    if repository_id:
        segments.append(repository_id)
    if environment:
        segments.append(environment)
    if execution_id:
        segments.extend(["exec", execution_id])
    if not segments:
        segments.append(fallback_name)
    return sanitize_relative_slug("/".join(segments), fallback="mirror")


def compute_conn_id(
    config_root: str | Path,
    machine_id: str,
    ssh_alias: str,
    control_path: str,
) -> str:
    """Return an opaque, deterministic hashed ControlMaster connection ID (cm-<16-hex>)."""
    material = f"{Path(config_root).resolve()}|{machine_id}|{ssh_alias}|{control_path}".encode("utf-8")
    return "cm-" + hashlib.sha256(material).hexdigest()[:16]


@dataclass(frozen=True)
class MachineSpec:
    """Registered SSH target machine definition and cached capability probe."""

    machine_id: str
    ssh_alias: str
    os_family: str
    arch: str
    default_shell: str
    default_mirror_root: str
    description: str = ""
    probe: dict[str, Any] = field(default_factory=dict)
    created_at: str | None = None
    updated_at: str | None = None

    def __post_init__(self) -> None:
        _validate_identifier(self.machine_id, "machine_id")
        if (
            not isinstance(self.ssh_alias, str)
            or not self.ssh_alias
            or self.ssh_alias.startswith("-")
            or any(c.isspace() for c in self.ssh_alias)
        ):
            raise SshRemoteError(
                "INVALID_SSH_ALIAS",
                f"ssh_alias must be a non-empty token without whitespace or leading '-', got {self.ssh_alias!r}",
                {"ssh_alias": self.ssh_alias},
            )
        if self.os_family not in VALID_OS_FAMILIES:
            raise SshRemoteError(
                "INVALID_OS_FAMILY",
                f"os_family must be one of {VALID_OS_FAMILIES}, got {self.os_family!r}",
                {"os_family": self.os_family},
            )
        for attr in ("arch", "default_shell", "default_mirror_root"):
            val = getattr(self, attr)
            if not isinstance(val, str) or not val.strip():
                raise SshRemoteError(
                    "INVALID_MACHINE_SPEC",
                    f"{attr} must be a non-empty string",
                    {"field": attr, "value": val},
                )
        object.__setattr__(self, "description", "" if self.description is None else str(self.description))
        probe_dict = {} if self.probe is None else dict(self.probe)
        object.__setattr__(self, "probe", probe_dict)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "machine_id": self.machine_id,
            "ssh_alias": self.ssh_alias,
            "os_family": self.os_family,
            "arch": self.arch,
            "default_shell": self.default_shell,
            "default_mirror_root": self.default_mirror_root,
            "description": self.description,
            "probe": dict(self.probe),
        }
        if self.created_at:
            payload["created_at"] = self.created_at
        if self.updated_at:
            payload["updated_at"] = self.updated_at
        return payload

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], *, machine_id: str | None = None) -> MachineSpec:
        if not isinstance(data, Mapping):
            raise SshRemoteError("INVALID_MACHINE_SPEC", "Machine entry must be a mapping")
        resolved_id = data.get("machine_id") or machine_id
        if not resolved_id:
            raise SshRemoteError("INVALID_MACHINE_SPEC", "Machine entry is missing machine_id")
        if machine_id and data.get("machine_id") and data["machine_id"] != machine_id:
            raise SshRemoteError(
                "INVALID_MACHINE_SPEC",
                f"Mismatched machine_id: key {machine_id!r} != entry {data['machine_id']!r}",
                {"key": machine_id, "machine_id": data["machine_id"]},
            )
        try:
            return cls(
                machine_id=str(resolved_id),
                ssh_alias=str(data["ssh_alias"]),
                os_family=str(data["os_family"]),
                arch=str(data["arch"]),
                default_shell=str(data["default_shell"]),
                default_mirror_root=str(data["default_mirror_root"]),
                description=str(data.get("description", "")),
                probe=dict(data.get("probe") or {}),
                created_at=str(data["created_at"]) if data.get("created_at") else None,
                updated_at=str(data["updated_at"]) if data.get("updated_at") else None,
            )
        except KeyError as exc:
            raise SshRemoteError(
                "INVALID_MACHINE_SPEC",
                f"Missing required machine field: {exc.args[0]}",
                {"missing_field": exc.args[0]},
            ) from exc


@dataclass(frozen=True)
class ResolvedTarget:
    """Resolved local or remote execution and sync target with full WorkBundle attribution."""

    target_name: str
    machine: MachineSpec | None
    local_checkout_root: Path | str
    remote_mirror_root: str | None
    is_local: bool = False
    sync_excludes: tuple[str, ...] = ()
    preferred_sync: str = "auto"
    workspace_id: str | None = None
    workspace_root: Path | None = None
    repository_id: str | None = None
    environment: str | None = None
    execution_id: str | None = None
    is_execution_mirror: bool = False
    mirror_slug: str | None = None

    def __post_init__(self) -> None:
        _validate_identifier(self.target_name, "target_name")
        checkout = Path(self.local_checkout_root).expanduser()
        object.__setattr__(self, "local_checkout_root", checkout)
        if self.workspace_root is not None:
            object.__setattr__(self, "workspace_root", Path(self.workspace_root).expanduser())
        if not self.is_local and self.machine is None:
            raise SshRemoteError(
                "INVALID_RESOLVED_TARGET",
                "Remote ResolvedTarget requires a MachineSpec",
                {"target_name": self.target_name},
            )
        if self.is_local and not self.remote_mirror_root:
            object.__setattr__(self, "remote_mirror_root", str(checkout))
        elif not isinstance(self.remote_mirror_root, str) or not self.remote_mirror_root.strip():
            raise SshRemoteError(
                "INVALID_RESOLVED_TARGET",
                "remote_mirror_root must be a non-empty string",
                {"target_name": self.target_name},
            )
        if self.preferred_sync not in VALID_SYNC_MODES:
            raise SshRemoteError(
                "INVALID_SYNC_MODE",
                f"preferred_sync must be one of {VALID_SYNC_MODES}, got {self.preferred_sync!r}",
                {"preferred_sync": self.preferred_sync},
            )
        excludes = tuple(str(item) for item in (self.sync_excludes or ()))
        object.__setattr__(self, "sync_excludes", excludes)
        slug = self.mirror_slug or compute_mirror_slug(
            repository_id=self.repository_id,
            environment=self.environment,
            execution_id=self.execution_id,
            fallback_name=checkout.name or self.target_name,
        )
        object.__setattr__(self, "mirror_slug", sanitize_relative_slug(slug))

    def attribution(self) -> dict[str, str | None]:
        return {
            "workspace_id": self.workspace_id,
            "repository_id": self.repository_id,
            "environment": self.environment,
            "execution_id": self.execution_id,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_name": self.target_name,
            "machine": self.machine.to_dict() if self.machine is not None else None,
            "local_checkout_root": str(self.local_checkout_root),
            "remote_mirror_root": self.remote_mirror_root,
            "is_local": self.is_local,
            "sync_excludes": list(self.sync_excludes),
            "preferred_sync": self.preferred_sync,
            "workspace_id": self.workspace_id,
            "workspace_root": str(self.workspace_root) if self.workspace_root is not None else None,
            "repository_id": self.repository_id,
            "environment": self.environment,
            "execution_id": self.execution_id,
            "is_execution_mirror": self.is_execution_mirror,
            "mirror_slug": self.mirror_slug,
        }


def resolve_config_root(config_root: str | Path | None = None) -> Path:
    """Resolve device-local WorkBundle config root (--config-root > $WB_CONFIG_ROOT > ~/.work-bundle)."""
    if config_root is not None and str(config_root).strip():
        return Path(config_root).expanduser().resolve()
    env_root = os.environ.get("WB_CONFIG_ROOT", "").strip()
    if env_root:
        return Path(env_root).expanduser().resolve()
    return (Path.home() / ".work-bundle").resolve()


def resolve_remote_state_dir(config_root: str | Path | None = None) -> Path:
    """Return the device-local ssh-remote state directory under config root."""
    return resolve_config_root(config_root) / "ssh-remote"


# Alias preserved for sibling convenience.
ssh_remote_dir = resolve_remote_state_dir


_SCHEMA_CACHE: dict[Path, dict[str, Any]] = {}


def load_schema(schema_filename: str, *, infrastructure: bool = False) -> dict[str, Any]:
    """Load a bundled JSON Schema Draft 2020-12 contract."""
    base_dir = INFRA_SCHEMAS_DIR if infrastructure else REMOTE_SCHEMAS_DIR
    schema_path = (base_dir / schema_filename).resolve()
    if schema_path.parent != base_dir.resolve() or not schema_path.is_file():
        raise SshRemoteError(
            "SCHEMA_NOT_FOUND",
            f"Missing schema file: {schema_filename}",
            {"schema": schema_filename},
        )
    cached = _SCHEMA_CACHE.get(schema_path)
    if cached is not None:
        return cached
    loaded = json.loads(schema_path.read_text(encoding="utf-8"))
    _SCHEMA_CACHE[schema_path] = loaded
    return loaded


def validate_against_schema(
    data: Any,
    schema_filename: str,
    *,
    infrastructure: bool = False,
    error_code: str = "SCHEMA_VALIDATION_FAILED",
    context: Mapping[str, Any] | None = None,
) -> None:
    """Validate parsed YAML/JSON data against a bundled Draft 2020-12 schema."""
    schema = load_schema(schema_filename, infrastructure=infrastructure)
    validator = jsonschema.Draft202012Validator(schema)
    try:
        validator.validate(data)
    except jsonschema.ValidationError as exc:
        details = dict(context) if context else {}
        details["schema"] = schema_filename
        details["path"] = list(exc.absolute_path)
        details["keyword"] = exc.validator
        raise SshRemoteError(
            error_code,
            f"Schema validation failed ({schema_filename}): {exc.message}",
            details,
        ) from exc


def join_remote_path(base: str, rel_subpath: str | None, os_family: str) -> str:
    """Join a remote base mirror directory and relative subpath using host OS semantics."""
    clean_rel = (rel_subpath or "").strip()
    parts = [p for p in re.split(r"[/\\]+", clean_rel) if p and p != "."]
    if os_family == "linux":
        path_obj: PurePosixPath | PureWindowsPath = PurePosixPath(base)
        return str(path_obj.joinpath(*parts)) if parts else str(path_obj)
    if os_family == "windows":
        path_obj = PureWindowsPath(base)
        return str(path_obj.joinpath(*parts)) if parts else str(path_obj)
    raise SshRemoteError("INVALID_OS_FAMILY", f"Unsupported os_family: {os_family!r}", {"os_family": os_family})


@contextmanager
def locked_file(path: Path, *, shared: bool = False) -> Iterator[None]:
    """Acquire a cross-platform blocking sidecar file lock via platform_runtime."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    lock_path = target.parent / f".{target.name}.lock"
    with _platform_runtime.blocking_file_lock(lock_path, shared=shared):
        yield


def load_yaml_unique(path: str | Path, *, error_code: str = "YAML_PARSE_ERROR") -> dict[str, Any]:
    """Parse a YAML mapping using WorkBundle's _UniqueKeyLoader to reject duplicate keys."""
    source = Path(path)
    try:
        text = source.read_text(encoding="utf-8")
    except OSError as exc:
        raise SshRemoteError(error_code, f"Unable to read YAML file {source}: {exc}", {"path": str(source)}) from exc
    try:
        loaded = yaml.load(text, Loader=_UniqueKeyLoader)
    except yaml.YAMLError as exc:
        raise SshRemoteError(error_code, f"Invalid YAML in {source}: {exc}", {"path": str(source)}) from exc
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        raise SshRemoteError(error_code, f"Expected YAML mapping in {source}", {"path": str(source)})
    return loaded


def load_json_object(path: str | Path, *, error_code: str = "JSON_PARSE_ERROR") -> dict[str, Any]:
    """Read and parse a JSON object file."""
    source = Path(path)
    try:
        loaded = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SshRemoteError(error_code, f"Invalid JSON in {source}: {exc}", {"path": str(source)}) from exc
    if not isinstance(loaded, dict):
        raise SshRemoteError(error_code, f"Expected JSON object in {source}", {"path": str(source)})
    return loaded


def atomic_write_yaml(
    path: str | Path,
    data: Mapping[str, Any],
    *,
    mode: int | None = 0o600,
    sort_keys: bool = True,
    acquire_lock: bool = True,
) -> None:
    """Atomically and durably write YAML using platform_runtime locking and atomic_replace_bytes."""
    target = Path(path)
    rendered = yaml.safe_dump(dict(data), sort_keys=sort_keys, allow_unicode=True, default_flow_style=False)
    payload = rendered.encode("utf-8")
    if acquire_lock:
        with locked_file(target, shared=False):
            _platform_runtime.atomic_replace_bytes(target, payload, mode=mode)
    else:
        _platform_runtime.atomic_replace_bytes(target, payload, mode=mode)


def atomic_write_json(
    path: str | Path,
    data: Mapping[str, Any],
    *,
    mode: int | None = 0o600,
    acquire_lock: bool = True,
) -> None:
    """Atomically and durably write deterministic JSON using platform_runtime."""
    target = Path(path)
    rendered = json.dumps(dict(data), indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    payload = rendered.encode("utf-8")
    if acquire_lock:
        with locked_file(target, shared=False):
            _platform_runtime.atomic_replace_bytes(target, payload, mode=mode)
    else:
        _platform_runtime.atomic_replace_bytes(target, payload, mode=mode)
