"""Shared structural contracts for WorkBundle infrastructure metadata."""

from __future__ import annotations

from copy import deepcopy
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import importlib.util
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Any, Mapping, Sequence

import jsonschema
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from invocation_observation import ObservedArgumentParser, observation_active, report_workspace


def git_head_observation(root: Path) -> str | None:
    """Return the commit, an exact unborn HEAD (empty), or an invalid observation."""
    def git(*args: str):
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=False)

    head = git("rev-parse", "--verify", "HEAD")
    if head.returncode == 0:
        return head.stdout.strip()
    symbolic = git("symbolic-ref", "-q", "HEAD")
    ref = symbolic.stdout.strip()
    if symbolic.returncode == 0 and ref.startswith("refs/heads/"):
        if git("show-ref", "--verify", "--quiet", ref).returncode == 1:
            return ""
    return None


class WBArgumentParser(ObservedArgumentParser):
    """Discard cwd attribution when the public native parser owns a target.

    Nested native parsing keeps facts already established by context resolution.
    No selector is resolved or parsed a second time for observation.
    """
    _started = ContextVar('wb_native_parser_started', default=False)

    @classmethod
    def begin_invocation(cls):
        cls._started.set(False)

    def parse_known_args(self, args=None, namespace=None):
        if observation_active() and not self._started.get():
            self._started.set(True)
            selectors = {action.dest for action in self._actions}
            if selectors & {'workspace_root', 'project_root'} or {'workspace_id', 'execution_id', 'repository_id'} <= selectors:
                report_workspace(None)
        return super().parse_known_args(args, namespace)


CATALOG_RELATIVE_PATH = Path(
    "references/assets/infrastructure/contract/infrastructure-schema-catalog-v2.yaml"
)
CONFIG_ROOT_TOKEN = "$work_bundle_config_root"


class InfrastructureError(RuntimeError):
    """Typed structural failure consumable by public dispatchers."""

    def __init__(self, code: str, message: str, *, details: Mapping[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.details = dict(details or {})


def perspective_module():
    """Share the catalog owner across the independently loaded CLI namespaces."""
    directory = Path(__file__).resolve().parent
    name = "work_bundle_perspectives"
    existing = sys.modules.get(name)
    if existing is not None:
        if Path(str(getattr(existing, "__file__", ""))).resolve() != directory / "perspectives.py":
            raise ImportError("work_bundle_perspectives module collision")
        return existing
    infrastructure = sys.modules.get("infrastructure")
    if infrastructure is not None and Path(str(getattr(infrastructure, "__file__", ""))).resolve() != directory / "infrastructure.py":
        raise ImportError("infrastructure module collision")
    spec = importlib.util.spec_from_file_location(name, directory / "perspectives.py")
    if spec is None or spec.loader is None:
        raise ImportError("perspectives module loader unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    sys.path.insert(0, str(directory))
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    finally:
        sys.path.remove(str(directory))
    return module


def sprint_policy_module():
    """Load the optional sprint settings owner without importing history storage."""
    directory = Path(__file__).resolve().parent
    name = __name__ + "_sprint_policy"
    existing = sys.modules.get(name)
    if existing is not None:
        if Path(str(getattr(existing, "__file__", ""))).resolve() != directory / "sprint_policy.py":
            raise ImportError("work_bundle_sprint_policy module collision")
        return existing
    spec = importlib.util.spec_from_file_location(name, directory / "sprint_policy.py")
    if spec is None or spec.loader is None:
        raise ImportError("sprint policy loader unavailable")
    module = importlib.util.module_from_spec(spec)
    # Infrastructure is also loaded by the orchestration CLI under its exact
    # alias. Supply that existing owner rather than importing a second copy.
    module._infrastructure = sys.modules[__name__]
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


def knowledge_policy_module():
    """Load the knowledge language settings owner bound to this infrastructure instance."""
    directory = Path(__file__).resolve().parent
    name = __name__ + "_knowledge_policy"
    existing = sys.modules.get(name)
    if existing is not None:
        if Path(str(getattr(existing, "__file__", ""))).resolve() != directory / "knowledge_policy.py":
            raise ImportError("work_bundle_knowledge_policy module collision")
        return existing
    spec = importlib.util.spec_from_file_location(name, directory / "knowledge_policy.py")
    if spec is None or spec.loader is None:
        raise ImportError("knowledge policy loader unavailable")
    module = importlib.util.module_from_spec(spec)
    module._infrastructure = sys.modules[__name__]
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


def atomic_publish(payloads: Mapping[Path, str], *, deletions=(), writer=None) -> list[str]:
    """Publish declared file effects with the existing bounded inverse on failure."""
    paths = [*payloads, *deletions]
    if len(set(paths)) != len(paths):
        raise InfrastructureError("WB_CONTROL_PLANE_TRANSACTION_CONFLICT", "Write and remove paths overlap.")
    before = {path: path.read_bytes() if path.is_file() else None for path in paths}
    changed = []
    try:
        for path, text in payloads.items():
            if writer is not None:
                applied = writer(path, text)
            else:
                applied = before[path] != text.encode("utf-8")
                if applied:
                    atomic_write_text(path, text)
            if applied:
                changed.append(str(path))
        for path in deletions:
            path.unlink()
            changed.append(str(path))
    except BaseException as exc:
        failures = []
        for path, value in before.items():
            try:
                if value is None:
                    path.unlink(missing_ok=True)
                elif not path.is_file() or path.read_bytes() != value:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    atomic_write_bytes(path, value)
            except BaseException:
                failures.append(str(path))
        code = "WB_CONTROL_PLANE_TRANSACTION_RECOVERY_REQUIRED" if failures else "WB_CONTROL_PLANE_TRANSACTION_FAILED"
        raise InfrastructureError(code, "File publication failed.",
                                  details={"rollback_failures": failures, "cause": type(exc).__name__}) from exc
    return changed


@dataclass(frozen=True)
class AnchorContext:
    config_root: Path
    workspace_root: Path
    project_root: Path | None
    workspace_id: str
    repository_id: str | None


@dataclass(frozen=True)
class WorkspaceContext:
    config_root: Path
    workspace_root: Path
    workspace_id: str


_YAML_SAFE_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


class _UniqueKeyLoader(_YAML_SAFE_LOADER):
    pass


_UniqueKeyLoader.yaml_implicit_resolvers = deepcopy(_YAML_SAFE_LOADER.yaml_implicit_resolvers)
for first_character, resolvers in list(_UniqueKeyLoader.yaml_implicit_resolvers.items()):
    _UniqueKeyLoader.yaml_implicit_resolvers[first_character] = [
        (tag, expression)
        for tag, expression in resolvers
        if tag != "tag:yaml.org,2002:timestamp"
    ]


def _construct_mapping(loader: _UniqueKeyLoader, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
    result: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in result:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                f"found duplicate key {key!r}",
                key_node.start_mark,
            )
        result[key] = loader.construct_object(value_node, deep=deep)
    return result


_UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)


def _toolkit_root(toolkit_root: str | Path | None) -> Path:
    return Path(toolkit_root).expanduser().resolve() if toolkit_root else Path(__file__).resolve().parents[2]


def parse_yaml_mapping(text: str, *, source: str) -> dict[str, Any]:
    try:
        loaded = yaml.load(text, Loader=_UniqueKeyLoader)
    except yaml.YAMLError as exc:
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_YAML_INVALID", f"Invalid YAML in {source}: {exc}", details={"source": source}
        ) from exc
    if not isinstance(loaded, dict):
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_MAPPING_REQUIRED",
            f"Infrastructure document must be a mapping: {source}",
            details={"source": source},
        )
    return loaded


def load_yaml_mapping(path: str | Path) -> dict[str, Any]:
    source_path = Path(path).expanduser().resolve()
    try:
        text = source_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_READ_FAILED", f"Unable to read {source_path}: {exc}", details={"path": str(source_path)}
        ) from exc
    return parse_yaml_mapping(text, source=str(source_path))


_DEFAULT_TOOLKIT_ROOT = Path(__file__).resolve().parents[2]
_BUNDLED_REFERENCES_ROOT = (_DEFAULT_TOOLKIT_ROOT / "references").resolve()
_SCHEMA_CATALOG_CACHE: dict[Path, tuple[tuple[int, int], dict[str, Any]]] = {}
_SCHEMA_DICT_CACHE: dict[Path, tuple[tuple[int, int], dict[str, Any]]] = {}
_VALIDATOR_CACHE: dict[tuple[Path, int, int], jsonschema.Draft202012Validator] = {}
_WORKSPACE_METADATA_CACHE: dict[
    tuple[str, Path, Path, bool],
    tuple[tuple[Any, ...], tuple[str, ...], dict[str, Any]],
] = {}
_WORKSPACE_LAYOUT_CACHE: dict[
    tuple[str, Path, tuple[str, ...]],
    tuple[Any, ...],
] = {}


def _file_sig(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def _lstat_sig(path: Path) -> tuple[int, int, int, int, int] | None:
    try:
        st = path.lstat()
    except OSError:
        return None
    return (st.st_mode, st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)


def _gitdir_pointer_target_sig(dot_git: Path) -> tuple[Any, ...] | None:
    try:
        if not dot_git.is_file() or dot_git.is_symlink():
            return None
        lines = dot_git.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return None
    if not lines:
        return None
    first_line = lines[0].strip()
    if not first_line.startswith("gitdir:"):
        return None
    raw_target = first_line[len("gitdir:"):].strip()
    if not raw_target:
        return None
    target = Path(raw_target)
    if not target.is_absolute():
        target = dot_git.parent / target
    return (
        _lstat_sig(target),
        _file_sig(target),
        _lstat_sig(target / "commondir"),
        _file_sig(target / "commondir"),
    )


def _workspace_layout_fingerprint(
    raw_root: Path,
    resolved_root: Path,
    member_segments: tuple[str, ...],
) -> tuple[Any, ...]:
    git_env = tuple(sorted((key, value) for key, value in os.environ.items() if key.startswith("GIT_")))
    control = resolved_root / ".work-bundle"
    ancestor_git = tuple(_lstat_sig(parent / ".git") for parent in (resolved_root, *resolved_root.parents))
    control_sig = (
        _lstat_sig(control),
        _lstat_sig(control / ".git"),
        _file_sig(control / ".git"),
        _lstat_sig(control / ".git/commondir"),
        _file_sig(control / ".git/commondir"),
        _gitdir_pointer_target_sig(control / ".git"),
    )
    member_sigs = tuple(
        (
            segment,
            _lstat_sig(resolved_root / segment),
            _lstat_sig(resolved_root / segment / ".git"),
            _file_sig(resolved_root / segment / ".git"),
            _lstat_sig(resolved_root / segment / ".git/commondir"),
            _file_sig(resolved_root / segment / ".git/commondir"),
            _gitdir_pointer_target_sig(resolved_root / segment / ".git"),
        )
        for segment in member_segments
    )
    return (
        git_env,
        _lstat_sig(raw_root),
        _lstat_sig(resolved_root),
        ancestor_git,
        control_sig,
        member_sigs,
    )


def _workspace_metadata_fingerprint(
    raw_root: Path,
    resolved_root: Path,
    resolved_toolkit: Path,
    *,
    historical: bool,
    member_segments: tuple[str, ...],
) -> tuple[Any, ...]:
    project_yaml = resolved_root / ".work-bundle/project.yaml"
    catalog_path = (resolved_toolkit / CATALOG_RELATIVE_PATH).resolve()
    schema_sigs = (
        _file_sig(catalog_path),
        _file_sig(_schema_descriptor_path("workspace-project-metadata", toolkit_root=resolved_toolkit)),
        _file_sig(_schema_descriptor_path("perspective-selection", toolkit_root=resolved_toolkit)),
        _file_sig(_schema_descriptor_path("repository-branch-policy", toolkit_root=resolved_toolkit)),
        _file_sig(_schema_descriptor_path("repository-remote-execution", toolkit_root=resolved_toolkit)),
    )
    base: tuple[Any, ...] = (
        _lstat_sig(project_yaml),
        _file_sig(project_yaml),
        schema_sigs,
    )
    if historical:
        return base
    return (*base, *_workspace_layout_fingerprint(raw_root, resolved_root, member_segments))


def _declared_member_segments(metadata: Mapping[str, Any]) -> tuple[str, ...]:
    segments: list[str] = []
    for repository in metadata.get("source_repositories", []):
        if not isinstance(repository, Mapping):
            continue
        binding = repository.get("workspace_binding", {})
        if not isinstance(binding, Mapping) or binding.get("type") != "member":
            continue
        segment = binding.get("path", binding.get("name"))
        if isinstance(segment, str) and segment:
            segments.append(segment)
    return tuple(segments)


def load_schema_catalog(*, toolkit_root: str | Path | None = None) -> dict[str, Any]:
    root = _toolkit_root(toolkit_root)
    catalog_path = (root / CATALOG_RELATIVE_PATH).resolve()
    sig = _file_sig(catalog_path)
    if sig is not None:
        cached = _SCHEMA_CATALOG_CACHE.get(catalog_path)
        if cached is not None and cached[0] == sig:
            return deepcopy(cached[1])
    catalog = load_yaml_mapping(catalog_path)
    if catalog.get("schema_version") != 1 or not isinstance(catalog.get("families"), dict):
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_CATALOG_INVALID", "Infrastructure schema catalog must be version 1"
        )
    if sig is not None:
        _SCHEMA_CATALOG_CACHE[catalog_path] = (sig, deepcopy(catalog))
    return catalog


def _schema_descriptor_path(family: str, *, toolkit_root: str | Path | None) -> Path:
    root = _toolkit_root(toolkit_root)
    catalog = load_schema_catalog(toolkit_root=root)
    descriptor = catalog["families"].get(family)
    if not isinstance(descriptor, dict) or descriptor.get("version") != 1:
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_SCHEMA_FAMILY_UNKNOWN", f"Unknown infrastructure schema family: {family}"
        )
    relative = descriptor.get("schema")
    if not isinstance(relative, str) or not relative:
        raise InfrastructureError("WB_INFRASTRUCTURE_CATALOG_INVALID", f"Missing schema path for {family}")
    contract_root = (root / CATALOG_RELATIVE_PATH).parent.resolve()
    schema_path = (contract_root / relative).resolve()
    if schema_path.parent != contract_root:
        raise InfrastructureError("WB_INFRASTRUCTURE_CATALOG_INVALID", f"Schema path escapes catalog: {relative}")
    return schema_path


def _load_schema_mapping(schema_path: Path) -> tuple[tuple[int, int] | None, dict[str, Any]]:
    sig = _file_sig(schema_path)
    if sig is not None:
        cached = _SCHEMA_DICT_CACHE.get(schema_path)
        if cached is not None and cached[0] == sig:
            return sig, cached[1]
    try:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_SCHEMA_READ_FAILED", f"Unable to load schema {schema_path}: {exc}"
        ) from exc
    if not isinstance(schema, dict):
        raise InfrastructureError("WB_INFRASTRUCTURE_SCHEMA_INVALID", f"Schema is not an object: {schema_path}")
    if sig is not None:
        _SCHEMA_DICT_CACHE[schema_path] = (sig, schema)
    return sig, schema


def _schema_for(family: str, *, toolkit_root: str | Path | None) -> dict[str, Any]:
    schema_path = _schema_descriptor_path(family, toolkit_root=toolkit_root)
    _, schema = _load_schema_mapping(schema_path)
    return deepcopy(schema)


def _require_unique_strings(values: Sequence[Mapping[str, Any]], key: str, *, family: str) -> None:
    seen: set[str] = set()
    for item in values:
        value = item.get(key)
        if isinstance(value, str) and value in seen:
            raise InfrastructureError(
                "WB_INFRASTRUCTURE_ID_DUPLICATE",
                f"Duplicate {key} {value!r} in {family}",
                details={"family": family, "key": key, "value": value},
            )
        if isinstance(value, str):
            seen.add(value)


_IPV4_CANDIDATE_RE = re.compile(r"(?<!\d)(?<!\d\.)(?:\d{1,3}\.){3}\d{1,3}(?!\d)(?!\.\d)")
_IPV6_BRACKET_RE = re.compile(r"\[[0-9a-fA-F:]+\]")
_USER_AT_HOST_RE = re.compile(r"[A-Za-z0-9._-]+@[A-Za-z0-9._-]+")
_SSH_URI_RE = re.compile(r"(?i)\bssh://")


def _contains_forbidden_portable_target(text: str) -> bool:
    if _SSH_URI_RE.search(text) or _USER_AT_HOST_RE.search(text):
        return True
    for match in _IPV4_CANDIDATE_RE.finditer(text):
        try:
            ipaddress.IPv4Address(match.group(0))
            return True
        except ValueError:
            continue
    for match in _IPV6_BRACKET_RE.finditer(text):
        try:
            ipaddress.IPv6Address(match.group(0)[1:-1])
            return True
        except ValueError:
            continue
    for token in re.split(r"[\s,;\"']+", text):
        if ":" in token:
            try:
                ipaddress.IPv6Address(token)
                return True
            except ValueError:
                pass
    return False


def _validate_portable_remote_execution_strings(
    node: Any, path_parts: tuple[str, ...], *, family: str
) -> None:
    if isinstance(node, Mapping):
        for key, value in node.items():
            _validate_portable_remote_execution_strings(value, (*path_parts, str(key)), family=family)
    elif isinstance(node, list):
        for index, item in enumerate(node):
            _validate_portable_remote_execution_strings(item, (*path_parts, str(index)), family=family)
    elif isinstance(node, str) and _contains_forbidden_portable_target(node):
        path = "/".join(path_parts)
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_SCHEMA_INVALID",
            f"{family} failed structural validation{f' at {path}' if path else ''} (portable).",
            details={"family": family, "path": path, "keyword": "portable"},
        )


def validate_infrastructure_document(
    data: Mapping[str, Any], *, family: str, toolkit_root: str | Path | None = None
) -> dict[str, Any]:
    schema_path = _schema_descriptor_path(family, toolkit_root=toolkit_root)
    sig = _file_sig(schema_path)
    validator = _VALIDATOR_CACHE.get((schema_path, sig[0], sig[1])) if sig is not None else None
    try:
        if validator is None:
            sig, schema = _load_schema_mapping(schema_path)
            if not schema_path.is_relative_to(_BUNDLED_REFERENCES_ROOT):
                jsonschema.Draft202012Validator.check_schema(schema)
            validator = jsonschema.Draft202012Validator(schema)
            if sig is not None:
                _VALIDATOR_CACHE[(schema_path, sig[0], sig[1])] = validator
        validator.validate(data)
    except (jsonschema.SchemaError, jsonschema.ValidationError) as exc:
        path = "/".join(str(part) for part in getattr(exc, "absolute_path", ()))
        if family.startswith("perspective-") or family in {
            "sprint-settings",
            "knowledge-settings",
            "repository-remote-execution",
        }:
            keyword = "schema" if isinstance(exc, jsonschema.SchemaError) else exc.validator
            raise InfrastructureError(
                "WB_INFRASTRUCTURE_SCHEMA_INVALID",
                f"{family} failed structural validation{f' at {path}' if path else ''} ({keyword}).",
                details={"family": family, "path": path, "keyword": keyword},
            ) from None
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_SCHEMA_INVALID",
            f"{family} failed structural validation{f' at {path}' if path else ''}: {exc.message}",
            details={"family": family, "path": path},
        ) from exc
    if family == "repository-remote-execution":
        environments = data.get("environments")
        default_environment = data.get("default_environment")
        if not isinstance(environments, Mapping) or default_environment not in environments:
            raise InfrastructureError(
                "WB_INFRASTRUCTURE_SCHEMA_INVALID",
                f"{family} failed structural validation at default_environment (default_environment).",
                details={"family": family, "path": "default_environment", "keyword": "default_environment"},
            )
        _validate_portable_remote_execution_strings(data, (), family=family)
    elif family == "workspace-project-metadata":
        if "perspective_catalog" in data:
            selection = validate_infrastructure_document(
                data["perspective_catalog"], family="perspective-selection", toolkit_root=toolkit_root
            )
            if selection["id"] != selection["imported_from"]["id"]:
                raise InfrastructureError(
                    "WB_PERSPECTIVE_BINDING_ID_MISMATCH",
                    "Binding and import provenance must identify the same catalog.",
                )
        repositories = data.get("source_repositories", [])
        if isinstance(repositories, list):
            _require_unique_strings(repositories, "id", family=family)
            workspace = data.get("workspace", {})
            mode = workspace.get("mode") if isinstance(workspace, Mapping) else None
            root_count = 0
            member_names: set[str] = set()
            for repository in repositories:
                if "branch_policy" in repository:
                    policy = repository["branch_policy"]
                    # v4 admits unknown descriptive metadata. Only a declared or
                    # attempted current policy belongs to the strict extension.
                    if not isinstance(policy, Mapping) or any(
                        key in policy for key in ("schema_version", "release_branch", "protected_patterns")
                    ):
                        validate_infrastructure_document(
                            policy, family="repository-branch-policy", toolkit_root=toolkit_root
                        )
                if "remote_execution" in repository:
                    validate_infrastructure_document(
                        repository["remote_execution"],
                        family="repository-remote-execution",
                        toolkit_root=toolkit_root,
                    )
                binding = repository.get("workspace_binding", {})
                binding_type = binding.get("type") if isinstance(binding, Mapping) else None
                if binding_type == "root":
                    root_count += 1
                elif binding_type == "member":
                    name = binding.get("name")
                    if name in member_names:
                        raise InfrastructureError(
                            "WB_INFRASTRUCTURE_ID_DUPLICATE",
                            f"Duplicate workspace member name {name!r}",
                            details={"family": family, "key": "workspace_binding.name", "value": name},
                        )
                    member_names.add(name)
            invalid_topology = (
                (mode == "single-repository" and (len(repositories) != 1 or root_count != 1))
                or (mode == "multi-repository" and root_count != 0)
                or (mode == "composite" and root_count != 1)
            )
            if invalid_topology:
                raise InfrastructureError(
                    "WB_INFRASTRUCTURE_SCHEMA_INVALID",
                    f"Repository bindings do not satisfy {mode!r} workspace topology",
                    details={"family": family, "mode": mode},
                )
    elif family == "project-registry":
        projects = data.get("projects", [])
        if isinstance(projects, list):
            _require_unique_strings(projects, "slug", family=family)
    elif family == "bootstrap-config":
        validate_infrastructure_document(
            {
                "perspective_registry": data.get("perspective_registry", CONFIG_ROOT_TOKEN + "/perspective/registry"),
                "perspective_overrides": data.get("perspective_overrides", CONFIG_ROOT_TOKEN + "/perspective/override"),
            },
            family="perspective-discovery", toolkit_root=toolkit_root,
        )
    return deepcopy(dict(data))


def load_infrastructure_document(
    path: str | Path, *, family: str, toolkit_root: str | Path | None = None
) -> dict[str, Any]:
    return validate_infrastructure_document(
        load_yaml_mapping(path), family=family, toolkit_root=toolkit_root
    )


def dump_canonical_yaml(data: Mapping[str, Any]) -> str:
    return yaml.safe_dump(dict(data), allow_unicode=True, default_flow_style=False, sort_keys=True)


def atomic_write_text(path: str | Path, content: str) -> None:
    target = Path(path).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        descriptor, temporary_name = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
        temporary = Path(temporary_name)
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
        temporary = None
    except OSError as exc:
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_ATOMIC_WRITE_FAILED", f"Unable to atomically write {target}: {exc}"
        ) from exc
    finally:
        if temporary is not None:
            try:
                temporary.unlink()
            except OSError:
                pass


def atomic_write_bytes(path: str | Path, content: bytes) -> None:
    target = Path(path).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        descriptor, temporary_name = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
        temporary = Path(temporary_name)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
        temporary = None
    except OSError as exc:
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_ATOMIC_WRITE_FAILED", f"Unable to atomically write {target}: {exc}"
        ) from exc
    finally:
        if temporary is not None:
            try:
                temporary.unlink()
            except OSError:
                pass


AGENTS_TEMPLATE_PATH = 'references/assets/template/AGENTS.md'


def validate_agents_sync_paths(workspace_root: Path) -> None:
    for path in (workspace_root, workspace_root / '.work-bundle', workspace_root / 'AGENTS.md', workspace_root / '.work-bundle/project.yaml'):
        if path.is_symlink() or (path.exists() and path.name in ('AGENTS.md', 'project.yaml') and not path.is_file()):
            raise InfrastructureError('WB_AGENTS_SYNC_PATH_UNSAFE', 'Managed AGENTS destination must be a regular workspace-local file.')


def sync_workspace_agents(workspace_root: Path, template: str, *, dry_run: bool = False) -> dict[str, Any]:
    """Compare actual content, validate both payloads, then publish bounded freshness effects."""
    agents_path = workspace_root / 'AGENTS.md'
    metadata_path = workspace_root / '.work-bundle/project.yaml'
    validate_agents_sync_paths(workspace_root)
    document = load_workspace_metadata(workspace_root)
    template = template.replace('\r\n', '\n').replace('\r', '\n').rstrip('\n') + '\n'
    checksum = hashlib.sha256(template.encode('utf-8')).hexdigest()
    agents_before = agents_path.read_bytes() if agents_path.is_file() else None
    stored = document.get('agents_sync')
    stored = stored if isinstance(stored, Mapping) else {}
    metadata_changed = any(stored.get(key) != value for key, value in {
        'managed_section': 'workspace-agents', 'template_path': AGENTS_TEMPLATE_PATH,
        'template_checksum_sha256': checksum, 'status': 'current',
    }.items())
    if metadata_changed:
        from datetime import datetime, timezone
        document['agents_sync'] = {
            'managed_section': 'workspace-agents', 'template_path': AGENTS_TEMPLATE_PATH,
            'template_checksum_sha256': checksum, 'status': 'current',
            'last_synced_at': datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z'),
        }
    validated = validate_infrastructure_document(document, family='workspace-project-metadata')
    metadata_rendered = dump_canonical_yaml(validated)
    agents_changed = template.encode('utf-8') != agents_before
    changed = ([str(agents_path)] if agents_changed else []) + ([str(metadata_path)] if metadata_changed else [])
    if not dry_run:
        if agents_changed:
            atomic_write_bytes(agents_path, template.encode('utf-8'))
        if metadata_changed:
            try:
                atomic_write_text(metadata_path, metadata_rendered)
            except InfrastructureError:
                if agents_changed:
                    if agents_before is None:
                        agents_path.unlink(missing_ok=True)
                    else:
                        atomic_write_bytes(agents_path, agents_before)
                raise
    return {
        'agents_status': ('created' if agents_before is None else 'updated') if agents_changed else 'unchanged',
        'template_checksum_sha256': checksum, 'changed_files': sorted(changed),
        'warnings': [], 'failures': [], 'dry_run': dry_run,
    }


def resolve_config_root(config_root: str | Path | None = None) -> Path:
    if config_root is not None and str(config_root).strip():
        return Path(config_root).expanduser().resolve()
    env_root = os.environ.get("WB_CONFIG_ROOT", "").strip()
    if env_root:
        return Path(env_root).expanduser().resolve()
    if os.environ.get("WORK_BUNDLE_CONFIG_ROOT", "").strip():
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_CONFIG_ROOT_ENV_UNSUPPORTED",
            "WORK_BUNDLE_CONFIG_ROOT is not supported and is not an alias; set WB_CONFIG_ROOT or pass --config-root instead.",
            details={
                "unsupported_env": "WORK_BUNDLE_CONFIG_ROOT",
                "expected_env": "WB_CONFIG_ROOT",
                "expected_flag": "--config-root",
            },
        )
    return (Path.home() / ".work-bundle").resolve()


def load_bootstrap(
    *, config_root: str | Path | None = None, toolkit_root: str | Path | None = None
) -> dict[str, Any]:
    root = resolve_config_root(config_root)
    return load_infrastructure_document(
        root / "bootstrap.yaml", family="bootstrap-config", toolkit_root=toolkit_root
    )


def resolve_project_registry_path(
    *, config_root: str | Path | None = None, toolkit_root: str | Path | None = None
) -> Path:
    root = resolve_config_root(config_root)
    raw = load_bootstrap(config_root=root, toolkit_root=toolkit_root)["project_registry"]
    if raw == CONFIG_ROOT_TOKEN:
        return root
    prefix = CONFIG_ROOT_TOKEN + "/"
    return ((root / raw[len(prefix) :]) if raw.startswith(prefix) else Path(raw).expanduser()).resolve()


def load_project_registry(
    *, config_root: str | Path | None = None, toolkit_root: str | Path | None = None
) -> dict[str, Any]:
    return load_infrastructure_document(
        resolve_project_registry_path(config_root=config_root, toolkit_root=toolkit_root),
        family="project-registry",
        toolkit_root=toolkit_root,
    )


def find_workspace_root(start: str | Path) -> Path | None:
    candidate = Path(start).expanduser().resolve()
    if candidate.is_file():
        candidate = candidate.parent
    for current in (candidate, *candidate.parents):
        if (current / ".work-bundle/project.yaml").is_file():
            return current
    return None


def resolve_workspace_context(
    *,
    workspace_root: str | Path | None = None,
    project_root: str | Path | None = None,
    cwd: str | Path | None = None,
    config_root: str | Path | None = None,
    toolkit_root: str | Path | None = None,
) -> WorkspaceContext:
    """Resolve workspace authority without asserting source-checkout freshness."""
    report_workspace(None)
    selected_project = Path(project_root).expanduser().resolve() if project_root is not None else None
    selected_workspace = Path(workspace_root).expanduser().resolve() if workspace_root is not None else None
    if workspace_root is not None and Path(workspace_root).expanduser().is_symlink():
        raise InfrastructureError("WB_WORKSPACE_LAYOUT_NONCANONICAL", "Invalid current workspace layout: linked container")
    current = Path(cwd).expanduser().resolve() if cwd is not None else Path.cwd().resolve()
    inferred = find_workspace_root(selected_project or current)
    if selected_workspace is None:
        selected_workspace = inferred
    elif selected_project is not None and inferred != selected_workspace:
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_ANCHOR_CONFLICT",
            "Workspace and project selectors do not identify the same workspace",
        )
    if selected_workspace is None:
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_WORKSPACE_NOT_FOUND", "No containing WorkBundle workspace metadata was found"
        )

    metadata = load_workspace_metadata(selected_workspace, toolkit_root=toolkit_root)
    registry = load_yaml_mapping(
        resolve_project_registry_path(config_root=config_root, toolkit_root=toolkit_root)
    )
    if registry.get("registry_schema_version") != 1 or not isinstance(registry.get("device_bindings"), Mapping):
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_SCHEMA_INVALID",
            "Project registry workspace identity fields are invalid",
        )
    workspace = metadata.get("workspace")
    workspace_id = workspace.get("id") if isinstance(workspace, Mapping) else None
    bindings = registry.get("device_bindings")
    binding = bindings.get(workspace_id) if isinstance(bindings, Mapping) else None
    if not isinstance(binding, Mapping):
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_WORKSPACE_BINDING_MISSING",
            f"No device binding exists for workspace {workspace_id!r}",
            details={"workspace_id": workspace_id},
        )
    if binding.get("slug") != workspace.get("slug"):
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_WORKSPACE_BINDING_CONTRADICTORY",
            "The device binding slug contradicts portable workspace metadata",
        )
    if not isinstance(binding.get("repositories"), Mapping):
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_SCHEMA_INVALID",
            "The device binding repository collection is invalid",
        )
    bound_workspace = Path(str(binding.get("workspace_root", ""))).expanduser().resolve()
    if bound_workspace != selected_workspace:
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_WORKSPACE_BINDING_CONTRADICTORY",
            "The device binding workspace root contradicts the selected workspace",
        )
    report_workspace(selected_workspace)
    return WorkspaceContext(
        config_root=resolve_config_root(config_root),
        workspace_root=selected_workspace,
        workspace_id=str(workspace_id),
    )


def load_workspace_metadata(
    workspace_root: str | Path, *, toolkit_root: str | Path | None = None,
    historical: bool = False,
) -> dict[str, Any]:
    raw_root = Path(workspace_root).expanduser()
    resolved_root = raw_root.resolve()
    resolved_toolkit = _toolkit_root(toolkit_root)
    cache_key = (str(raw_root), resolved_root, resolved_toolkit, bool(historical))
    cached = _WORKSPACE_METADATA_CACHE.get(cache_key)
    if cached is not None:
        saved_fingerprint, member_segments, saved_metadata = cached
        try:
            current_fingerprint = _workspace_metadata_fingerprint(
                raw_root,
                resolved_root,
                resolved_toolkit,
                historical=historical,
                member_segments=member_segments,
            )
        except InfrastructureError:
            current_fingerprint = None
        if current_fingerprint == saved_fingerprint:
            return deepcopy(saved_metadata)

    metadata = load_infrastructure_document(
        resolved_root / ".work-bundle/project.yaml",
        family="workspace-project-metadata",
        toolkit_root=resolved_toolkit,
    )
    if not historical:
        validate_current_workspace_layout(metadata, workspace_root=workspace_root)
    member_segments = _declared_member_segments(metadata)
    fingerprint = _workspace_metadata_fingerprint(
        raw_root,
        resolved_root,
        resolved_toolkit,
        historical=historical,
        member_segments=member_segments,
    )
    _WORKSPACE_METADATA_CACHE[cache_key] = (fingerprint, member_segments, deepcopy(metadata))
    return metadata


def validate_current_workspace_layout(
    metadata: Mapping[str, Any], *, workspace_root: str | Path | None = None
) -> None:
    """Admit current containers separately from immutable historical schemas.

    Only declared portable members are inspected. Package directories inside a
    source and execution trees owned by runtime provenance are not members.
    """
    def refuse(reason: str, repository_id: str | None = None) -> None:
        root = Path(workspace_root).expanduser() if workspace_root is not None else None
        roots = []
        for repository in metadata.get("source_repositories", []):
            binding = repository.get("workspace_binding", {})
            relative = "." if binding.get("type") == "root" else str(binding.get("path", binding.get("name", "")))
            declared = root / relative if root is not None else Path(relative)
            actual = ""
            if root is not None and declared.is_dir():
                observed = subprocess.run(["git", "-C", str(declared), "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False)
                actual = observed.stdout.strip() if observed.returncode == 0 else ""
            roots.append({"repository_id": str(repository.get("id", "")), "declared_root": str(declared), "actual_root": actual})
        raise InfrastructureError(
            "WB_WORKSPACE_LAYOUT_NONCANONICAL",
            f"Invalid current workspace layout: {reason}",
            details={"reason": reason, "declared_mode": metadata.get("workspace", {}).get("mode"), "workspace_root": str(root) if root is not None else None, "roots": roots, "required_command": "migrate-control-plane" if metadata.get("workspace", {}).get("mode") == "single-repository" else None, "required_action": "explicit legacy-single conversion" if metadata.get("workspace", {}).get("mode") == "single-repository" else "separately authorized canonical replication", **({"repository_id": repository_id} if repository_id else {})},
        )

    workspace = metadata.get("workspace", {})
    repositories = metadata.get("source_repositories", [])
    if workspace.get("mode") != "multi-repository" or not repositories:
        refuse("a nonsource container with one or more direct source members is required")
    names: set[str] = set()
    paths: set[str] = set()
    members: list[tuple[str, str]] = []
    for repository in repositories:
        repository_id = str(repository.get("id") or "")
        binding = repository.get("workspace_binding", {})
        name = binding.get("name")
        path = binding.get("path", name)
        for segment in (name, path):
            if (
                not isinstance(segment, str) or not segment
                or segment in {".", "..", ".git", ".work-bundle", "script", "credentials", "AGENTS.md"}
                or "/" in segment or "\\" in segment
                or Path(segment).is_absolute()
            ):
                refuse("source names and paths must be direct nonreserved children", repository_id)
        if binding.get("type") != "member" or name in names or path in paths:
            refuse("source bindings must be unique named members", repository_id)
        names.add(name)
        paths.add(path)
        members.append((repository_id, path))
    if workspace_root is None:
        return
    raw_root = Path(workspace_root).expanduser()
    if raw_root.is_symlink():
        refuse("the container cannot be a symbolic link")
    root = raw_root.resolve()
    control = root / ".work-bundle"
    if control.is_symlink():
        refuse("the control plane cannot be a symbolic link")
    project_yaml = root / ".work-bundle/project.yaml"
    member_segments = tuple(segment for _repository_id, segment in members)
    layout_key = (str(raw_root), root, member_segments)
    layout_fingerprint = (
        _lstat_sig(project_yaml),
        _file_sig(project_yaml),
        *_workspace_layout_fingerprint(raw_root, root, member_segments),
    )
    if _WORKSPACE_LAYOUT_CACHE.get(layout_key) == layout_fingerprint:
        return

    def git_value(path: Path, *args: str) -> str:
        if not path.is_dir():
            return ""
        result = subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True, check=False)
        return result.stdout.strip() if result.returncode == 0 else ""

    if (root / ".git").exists() or git_value(root, "rev-parse", "--show-toplevel"):
        refuse("the container must not be a source checkout")
    control_common = git_value(control, "rev-parse", "--path-format=absolute", "--git-common-dir")
    control_top = git_value(control, "rev-parse", "--show-toplevel")
    if control_top and Path(control_top).resolve() != control:
        refuse("the control plane must have an independent Git identity")
    for repository_id, segment in members:
        member = root / segment
        if member.is_symlink() or member.resolve().parent != root:
            refuse("source members cannot be linked or escape the container", repository_id)
        actual_top = git_value(member, "rev-parse", "--show-toplevel")
        if actual_top and Path(actual_top).resolve() != member:
            refuse("a member directory cannot inherit another checkout", repository_id)
        common = git_value(member, "rev-parse", "--path-format=absolute", "--git-common-dir")
        if common and control_common and Path(common).resolve() == Path(control_common).resolve():
            refuse("source and control plane cannot share a Git common directory", repository_id)
    _WORKSPACE_LAYOUT_CACHE[layout_key] = layout_fingerprint


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def join_workspace_binding(
    metadata: Mapping[str, Any],
    registry: Mapping[str, Any],
    *,
    expected_workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    if expected_workspace_root is not None:
        report_workspace(None)
    workspace = metadata.get("workspace")
    workspace_id = workspace.get("id") if isinstance(workspace, Mapping) else None
    bindings = registry.get("device_bindings")
    binding = bindings.get(workspace_id) if isinstance(bindings, Mapping) else None
    if not isinstance(binding, Mapping):
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_WORKSPACE_BINDING_MISSING",
            f"No device binding exists for workspace {workspace_id!r}",
            details={"workspace_id": workspace_id},
        )
    if binding.get("slug") != workspace.get("slug"):
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_WORKSPACE_BINDING_CONTRADICTORY",
            "The device binding slug contradicts portable workspace metadata",
        )
    actual_workspace = Path(str(binding.get("workspace_root", ""))).expanduser().resolve()
    validate_current_workspace_layout(metadata, workspace_root=actual_workspace)
    if expected_workspace_root is not None and actual_workspace != Path(expected_workspace_root).expanduser().resolve():
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_WORKSPACE_BINDING_CONTRADICTORY",
            "The device binding workspace root contradicts the selected workspace",
        )
    portable_repositories = metadata.get("source_repositories")
    bound_repositories = binding.get("repositories")
    if not isinstance(portable_repositories, list) or not isinstance(bound_repositories, Mapping):
        raise InfrastructureError("WB_INFRASTRUCTURE_BINDING_INVALID", "Workspace binding repositories are invalid")
    portable_ids = {repository.get("id") for repository in portable_repositories if isinstance(repository, Mapping)}
    if set(bound_repositories) - portable_ids:
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_REPOSITORY_BINDING_CONTRADICTORY",
            "Device binding contains repositories absent from portable metadata",
        )
    normalized_repositories: dict[str, dict[str, Any]] = {}
    for repository in portable_repositories:
        repository_id = repository.get("id") if isinstance(repository, Mapping) else None
        local = bound_repositories.get(repository_id)
        materialization = repository.get("materialization", {}) if isinstance(repository, Mapping) else {}
        required = materialization.get("required", False) if isinstance(materialization, Mapping) else False
        materialization_state = materialization.get("state") if isinstance(materialization, Mapping) else None
        if not isinstance(local, Mapping):
            if materialization_state in {"deferred", "failed"}:
                continue
            if required:
                raise InfrastructureError(
                    "WB_INFRASTRUCTURE_REPOSITORY_BINDING_MISSING",
                    f"No device binding exists for repository {repository_id!r}",
                )
            continue
        raw_project_root = Path(str(local.get("project_root", ""))).expanduser()
        if raw_project_root.is_symlink():
            raise InfrastructureError("WB_WORKSPACE_LAYOUT_NONCANONICAL", "Invalid current workspace layout: linked device binding")
        project_root = raw_project_root.resolve()
        portable_binding = repository.get("workspace_binding", {})
        expected_project_root = (actual_workspace / str(portable_binding.get("path") or portable_binding.get("name") or "")).resolve()
        if project_root != expected_project_root:
            raise InfrastructureError(
                "WB_INFRASTRUCTURE_PROJECT_ROOT_ESCAPE",
                f"Repository {repository_id!r} does not match its portable workspace binding",
                details={"repository_id": repository_id, "project_root": str(project_root)},
            )
        checkout_kind = str(local.get("checkout_kind") or "")
        observed_at = str(local.get("observed_at") or "")
        if not checkout_kind or not observed_at:
            raise InfrastructureError(
                "WB_INFRASTRUCTURE_OBSERVATION_MISSING",
                f"Repository {repository_id!r} device binding lacks checkout or observation evidence",
                details={"repository_id": repository_id},
            )
        portable_locator = repository.get("locator") if isinstance(repository, Mapping) else None
        if checkout_kind == "manual":
            if not isinstance(portable_locator, Mapping) or portable_locator.get("type") != "manual":
                raise InfrastructureError(
                    "WB_INFRASTRUCTURE_REPOSITORY_BINDING_CONTRADICTORY",
                    f"Repository {repository_id!r} uses a manual binding without a portable manual locator",
                )
        elif checkout_kind == "unmaterialized-member":
            if any(str(local.get(field) or "") for field in ("observed_branch", "observed_head", "git_common_dir")):
                raise InfrastructureError(
                    "WB_INFRASTRUCTURE_REPOSITORY_BINDING_CONTRADICTORY",
                    f"Unmaterialized repository {repository_id!r} carries invented checkout observations",
                )
        else:
            missing_observations = [
                field for field in ("observed_branch", "observed_head", "git_common_dir")
                if not str(local.get(field) or "")
            ]
            if missing_observations:
                raise InfrastructureError(
                    "WB_INFRASTRUCTURE_OBSERVATION_MISSING",
                    f"Repository {repository_id!r} device binding lacks checkout observations",
                    details={"repository_id": repository_id, "fields": missing_observations},
                )
        common_raw = str(local.get("git_common_dir") or "")
        if common_raw:
            common_dir = Path(common_raw).expanduser()
            if not common_dir.is_absolute():
                common_dir = project_root / common_dir
            common_dir = common_dir.resolve()
            if not _is_within(common_dir, actual_workspace):
                raise InfrastructureError(
                    "WB_INFRASTRUCTURE_GIT_COMMON_DIR_ESCAPE",
                    f"Repository {repository_id!r} git common directory escapes the workspace",
                )
        normalized = deepcopy(dict(local))
        normalized["project_root"] = project_root
        normalized_repositories[str(repository_id)] = normalized
    result = deepcopy(dict(binding))
    result["workspace_root"] = actual_workspace
    result["repositories"] = normalized_repositories
    if expected_workspace_root is not None:
        report_workspace(actual_workspace)
    return result


def publish_repository_head_observation(snapshot: Mapping[str, Any], head: str, *, dry_run: bool = False) -> dict[str, Any]:
    """Publish one already-verified member observation, preserving other rows."""
    path = Path(snapshot['path'])
    if path.is_symlink() or path.parent.is_symlink():
        raise InfrastructureError('WB_INFRASTRUCTURE_REGISTRY_PATH_UNSAFE', 'Linked registry path')
    before = path.read_bytes()
    document = load_infrastructure_document(path, family='project-registry')
    workspace = document.get('device_bindings', {}).get(snapshot['workspace_id'], {})
    local = workspace.get('repositories', {}).get(snapshot['repository_id'])
    if workspace.get('workspace_root') != snapshot['workspace_root'] or local != snapshot['local']:
        raise InfrastructureError('WB_INFRASTRUCTURE_OBSERVATION_CHANGED', 'Selected observation changed')
    if local.get('observed_head') == head:
        return {'status': 'unchanged', 'observed_head': head, 'changed_files': []}
    local.update(observed_head=head, observed_at=datetime.now(timezone.utc).isoformat())
    validate_infrastructure_document(document, family='project-registry')
    if path.read_bytes() != before:
        raise InfrastructureError('WB_INFRASTRUCTURE_OBSERVATION_CHANGED', 'Registry changed during observation')
    if dry_run:
        return {'status': 'would-update', 'observed_head': head, 'changed_files': []}
    changed = atomic_publish({path: dump_canonical_yaml(document)})
    return {'status': 'updated', 'observed_head': head, 'changed_files': changed}


def resolve_anchor_context(
    *,
    workspace_root: str | Path | None = None,
    project_root: str | Path | None = None,
    cwd: str | Path | None = None,
    config_root: str | Path | None = None,
    toolkit_root: str | Path | None = None,
    member_required: bool = False,
) -> AnchorContext:
    report_workspace(None)
    selected_project = Path(project_root).expanduser().resolve() if project_root is not None else None
    selected_workspace = Path(workspace_root).expanduser().resolve() if workspace_root is not None else None
    if workspace_root is not None and Path(workspace_root).expanduser().is_symlink():
        raise InfrastructureError("WB_WORKSPACE_LAYOUT_NONCANONICAL", "Invalid current workspace layout: linked container")
    current = Path(cwd).expanduser().resolve() if cwd is not None else Path.cwd().resolve()
    inferred = find_workspace_root(selected_project or current)
    if selected_workspace is None:
        selected_workspace = inferred
    elif selected_project is not None and inferred is not None and inferred != selected_workspace:
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_ANCHOR_CONFLICT", "Workspace and project selectors do not identify the same workspace"
        )
    if selected_workspace is None:
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_WORKSPACE_NOT_FOUND", "No containing WorkBundle workspace metadata was found"
        )
    metadata = load_workspace_metadata(selected_workspace, toolkit_root=toolkit_root)
    registry = load_project_registry(config_root=config_root, toolkit_root=toolkit_root)
    binding = join_workspace_binding(metadata, registry, expected_workspace_root=selected_workspace)
    # The joined root is provisional until this requested member/freshness resolves.
    report_workspace(None)
    repositories = binding["repositories"]
    matches: list[tuple[str, Path]] = []
    anchor = selected_project or (current if workspace_root is None else None)
    if anchor is not None:
        for repository_id, local in repositories.items():
            if local.get("checkout_kind") == "unmaterialized-member":
                continue
            candidate = local["project_root"]
            if anchor == candidate or (selected_project is None and _is_within(anchor, candidate)):
                matches.append((repository_id, candidate))
        matches.sort(key=lambda item: len(item[1].parts), reverse=True)
    repository_id: str | None = matches[0][0] if matches else None
    resolved_project: Path | None = matches[0][1] if matches else None
    if selected_project is not None and resolved_project is None:
        unmaterialized = [
            identifier for identifier, local in repositories.items()
            if local.get("checkout_kind") == "unmaterialized-member" and local["project_root"] == selected_project
        ]
        if unmaterialized:
            raise InfrastructureError(
                "WB_INFRASTRUCTURE_REPOSITORY_UNMATERIALIZED",
                f"Selected repository {unmaterialized[0]!r} is explicitly unmaterialized",
                details={"repository_id": unmaterialized[0]},
            )
        raise InfrastructureError(
            "WB_INFRASTRUCTURE_PROJECT_BINDING_MISSING", "Selected project does not match an exact device-bound member"
        )
    if member_required and resolved_project is None:
        candidates = [
            (identifier, local["project_root"])
            for identifier, local in repositories.items()
            if local.get("checkout_kind") != "unmaterialized-member"
        ]
        if len(candidates) != 1:
            if not candidates and any(
                local.get("checkout_kind") == "unmaterialized-member" for local in repositories.values()
            ):
                raise InfrastructureError(
                    "WB_INFRASTRUCTURE_REPOSITORY_UNMATERIALIZED",
                    "A member is required but all device-bound repositories are explicitly unmaterialized",
                )
            raise InfrastructureError(
                "WB_INFRASTRUCTURE_MEMBER_AMBIGUOUS",
                "A member is required but the workspace does not have exactly one eligible binding",
                details={"candidate_count": len(candidates)},
            )
        repository_id, resolved_project = candidates[0]
    if resolved_project is not None:
        if not resolved_project.is_dir():
            raise InfrastructureError(
                "WB_INFRASTRUCTURE_PROJECT_ROOT_MISSING",
                f"Selected repository root does not exist: {resolved_project}",
            )
        local = repositories[str(repository_id)]
        manual = local.get("checkout_kind") == "manual"
        git_entry = resolved_project / ".git"
        if manual and not local.get("git_common_dir") and not (git_entry.exists() or git_entry.is_symlink()):
            workspace_id = str(metadata["workspace"]["id"])
            report_workspace(selected_workspace)
            return AnchorContext(
                config_root=resolve_config_root(config_root),
                workspace_root=selected_workspace,
                project_root=resolved_project,
                workspace_id=workspace_id,
                repository_id=repository_id,
            )
        for field, command in (
            ("observed_branch", ("branch", "--show-current")),
            ("observed_head", ("rev-parse", "HEAD")),
        ):
            expected = str(local.get(field) or "")
            if not expected and not (manual and field == "observed_head" and field in local):
                raise InfrastructureError(
                    "WB_INFRASTRUCTURE_OBSERVATION_MISSING",
                    f"Device observation {field} is missing for repository {repository_id!r}",
                    details={"repository_id": repository_id, "field": field},
                )
            if field == "observed_head":
                actual = git_head_observation(resolved_project)
            else:
                completed = subprocess.run(
                    ["git", "-C", str(resolved_project), *command],
                    capture_output=True, text=True, check=False,
                )
                actual = completed.stdout.strip() if completed.returncode == 0 else None
            if actual != expected:
                raise InfrastructureError(
                    "WB_INFRASTRUCTURE_OBSERVATION_STALE",
                    f"Device observation {field} is stale for repository {repository_id!r}",
                    details={"repository_id": repository_id, "field": field},
                )
        if not local.get("git_common_dir"):
            raise InfrastructureError("WB_INFRASTRUCTURE_OBSERVATION_MISSING", "Git common-directory observation is missing")
        expected_common = Path(str(local["git_common_dir"])).expanduser()
        if not expected_common.is_absolute():
            expected_common = resolved_project / expected_common
        completed = subprocess.run(
            ["git", "-C", str(resolved_project), "rev-parse", "--path-format=absolute", "--git-common-dir"],
            capture_output=True, text=True, check=False,
        )
        if completed.returncode != 0 or Path(completed.stdout.strip()).resolve() != expected_common.resolve():
            raise InfrastructureError(
                "WB_INFRASTRUCTURE_OBSERVATION_STALE",
                f"Device observation git_common_dir is stale for repository {repository_id!r}",
                details={"repository_id": repository_id, "field": "git_common_dir"},
            )
    workspace_id = str(metadata["workspace"]["id"])
    report_workspace(selected_workspace)
    return AnchorContext(
        config_root=resolve_config_root(config_root),
        workspace_root=selected_workspace,
        project_root=resolved_project,
        workspace_id=workspace_id,
        repository_id=repository_id,
    )
