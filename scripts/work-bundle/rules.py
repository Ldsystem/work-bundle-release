"""Mechanical rule migration, index sync, and validation helpers.

This module performs structure-only checks: front matter keys, body section
headings, index consistency, path placement, line limits, and prohibited fields.
It does not judge semantic rule quality (for example vague ``applies_when``
wording); agents own that via ``wb-create-rule`` skill instructions.
"""

from __future__ import annotations

import hashlib
import importlib.util as _importlib_util
import re
from pathlib import Path as _Path
import yaml


_CORE_PATH = _Path(__file__).with_name("core.py")
_CORE_SPEC = _importlib_util.spec_from_file_location("_work_bundle_core_for_rules", _CORE_PATH)
if _CORE_SPEC is None or _CORE_SPEC.loader is None:
    raise ImportError(f"Unable to load WorkBundle core module from {_CORE_PATH}")
_CORE_MODULE = _importlib_util.module_from_spec(_CORE_SPEC)
_CORE_SPEC.loader.exec_module(_CORE_MODULE)
for _CORE_NAME in dir(_CORE_MODULE):
    if not _CORE_NAME.startswith("_"):
        globals()[_CORE_NAME] = getattr(_CORE_MODULE, _CORE_NAME)
del _CORE_NAME, _CORE_MODULE, _CORE_PATH, _CORE_SPEC, _importlib_util, _Path


VALIDATION_MANIFEST_REL = "references/wb-create-rule-validation.yaml"

_DEFAULT_REQUIRED_FRONT_MATTER = ["id", "applies_when", "enforcement", "load", "requires"]
_DEFAULT_CANONICAL_ENFORCEMENT_VALUES = ["mandatory", "advisory"]
_LEGACY_ENFORCEMENT_MAP = {
    "must": "mandatory",
    "should": "advisory",
}
_DEFAULT_REQUIRED_BODY_SECTIONS_BY_ENFORCEMENT = {
    "mandatory": ["Purpose", "Must", "Must Not"],
    "advisory": ["Purpose", "Advisory", "Avoid"],
}
_DEFAULT_OPTIONAL_BODY_SECTIONS = ["Validation", "On Violation"]
_DEFAULT_PROHIBITED_RULE_FIELDS = {"scope", "type", "blocks", "severity", "status", "source_authority"}
_DEFAULT_ALLOWED_SCOPES = ["work-bundle", "keep-summarizing", "orchestration"]
_DEFAULT_ID_PREFIX_SCOPE_MAP = {
    "wb-": "work-bundle",
    "ks-": "keep-summarizing",
    "orch-": "orchestration",
}
_DEFAULT_FORBIDDEN_PATH_PREFIXES = ["global"]
_RULE_STORE_SCOPES = {"toolkit", "global", "project"}

FAILURE_LEGACY_MIGRATION_REQUIRED = "WB_RULES_LEGACY_MIGRATION_REQUIRED"
WARNING_LEGACY_ENFORCEMENT = "WB_RULES_LEGACY_ENFORCEMENT"
WARNING_LEGACY_HEADINGS = "WB_RULES_LEGACY_HEADINGS"
WARNING_MISSING_CHECKSUM = "WB_RULES_MISSING_CHECKSUM"
CHECKSUM_HEX_LEN = 12
_CHECKSUM_RE = re.compile(rf"^[0-9a-f]{{{CHECKSUM_HEX_LEN}}}$")

_FRONT_MATTER_ENFORCEMENT_RE = re.compile(
    r'^(enforcement\s*:\s*)(?:"(must|should)"|\'(must|should)\'|(must|should))(\s*(?:#.*)?)$'
)
_ADVISORY_POSITIVE_H2_RE = re.compile(r"^## (Must|Should)[ \t]*$")
_ADVISORY_NEGATIVE_H2_RE = re.compile(r"^## (Must Not|Should Not)[ \t]*$")
_FENCE_OPEN_RE = re.compile(r"^[ ]{0,3}(`{3,}|~{3,})(.*)$")
_FENCE_CLOSE_RE = re.compile(r"^[ ]{0,3}(`{3,}|~{3,})[ \t]*$")

_VALIDATION_MANIFEST_CACHE: dict[str, object] | None = None
INDEX_MIRROR_FIELDS = ("id", "path", "applies_when", "enforcement", "load", "requires")
INDEX_DERIVED_FIELDS = ("checksum",)
INDEX_FIELDS = INDEX_MIRROR_FIELDS + INDEX_DERIVED_FIELDS


def rule_content_checksum(text: str) -> str:
    """Return a deterministic 12-char SHA-256 hex digest of UTF-8 LF-normalized rule text."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:CHECKSUM_HEX_LEN]


class _UniqueKeyLoader(yaml.SafeLoader):
    pass


def _unique_mapping(loader, node, deep=False):
    result = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if not isinstance(key, str):
            raise ValueError("yaml_mapping_key_must_be_string")
        if key in result:
            raise ValueError(f"duplicate_yaml_key:{key}")
        result[key] = loader.construct_object(value_node, deep=deep)
    return result


_UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _unique_mapping)


def load_rule_yaml(text: str) -> object:
    try:
        return yaml.load(text, Loader=_UniqueKeyLoader)
    except yaml.YAMLError as exc:
        raise ValueError("invalid_yaml") from exc


def _allowed_read_enforcement_values() -> set[str]:
    return set(canonical_enforcement_values()) | set(_LEGACY_ENFORCEMENT_MAP)


def _normalize_enforcement(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if raw in canonical_enforcement_values():
        return raw
    return _LEGACY_ENFORCEMENT_MAP.get(raw)


def _migration_command(
    scope: str,
    root: Path,
    project_root: Path | None = None,
    config_root: Path | None = None,
) -> str:
    if scope == "toolkit":
        return "wb.py migrate-rules --scope toolkit --apply"
    if scope == "global":
        if config_root is not None:
            return f"wb.py migrate-rules --scope global --config-root {config_root} --apply"
        return "wb.py migrate-rules --scope global --apply"
    if scope == "project":
        ws = project_root if project_root is not None else root.parent.parent
        return f"wb.py migrate-rules --scope project --workspace-root {ws} --apply"
    return f"wb.py migrate-rules {root} --apply"


def _sync_rules_command(
    scope: str,
    root: Path,
    project_root: Path | None = None,
    config_root: Path | None = None,
) -> str:
    if scope == "toolkit":
        return "wb.py create-rules --scope toolkit"
    if scope == "global":
        if config_root is not None:
            return f"wb.py create-rules --scope global --config-root {config_root}"
        return "wb.py create-rules --scope global"
    if scope == "project":
        ws = project_root if project_root is not None else root.parent.parent
        return f"wb.py create-rules --scope project --workspace-root {ws}"
    return f"wb.py create-rules {root}"


def metadata_shape_failures(front: dict[str, object], *, indexed: bool = False) -> list[str]:
    failures = []
    fields = INDEX_MIRROR_FIELDS if indexed else _DEFAULT_REQUIRED_FRONT_MATTER
    for field in fields:
        if field not in front:
            failures.append(f"missing_field:{field}")
    for field in ("id", "path") if indexed else ("id",):
        if not isinstance(front.get(field), str) or not front[field].strip():
            failures.append(f"invalid_field:{field}")
    for field in ("applies_when", "requires"):
        value = front.get(field)
        if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
            failures.append(f"invalid_field:{field}")
        elif len(value) != len(set(value)):
            failures.append(f"duplicate_items:{field}")
    if front.get("applies_when") == []:
        failures.append("empty_applies_when")
    if front.get("enforcement") not in _allowed_read_enforcement_values():
        failures.append("invalid_enforcement")
    if front.get("load") not in ("always", "conditional", "manual"):
        failures.append("invalid_load")
    if indexed and "checksum" in front:
        raw_checksum = front.get("checksum")
        if not isinstance(raw_checksum, str) or not _CHECKSUM_RE.match(raw_checksum):
            failures.append("invalid_field:checksum")
    for field in prohibited_rule_fields():
        if field in front:
            failures.append(f"prohibited_field:{field}")
    if indexed:
        for field in set(front) - set(INDEX_FIELDS) - prohibited_rule_fields():
            failures.append(f"unknown_field:{field}")
    return failures


def _validation_manifest_path() -> Path | None:
    script_repo_root = Path(__file__).resolve().parents[2]
    candidate = script_repo_root / VALIDATION_MANIFEST_REL
    if candidate.is_file():
        return candidate
    wb_root = resolve_work_bundle_root()
    if wb_root is not None:
        candidate = wb_root / VALIDATION_MANIFEST_REL
        if candidate.is_file():
            return candidate
    return None


def _default_validation_manifest() -> dict[str, object]:
    return {
        "required_front_matter": list(_DEFAULT_REQUIRED_FRONT_MATTER),
        "canonical_enforcement_values": list(_DEFAULT_CANONICAL_ENFORCEMENT_VALUES),
        "required_body_sections_by_enforcement": {
            key: list(values) for key, values in _DEFAULT_REQUIRED_BODY_SECTIONS_BY_ENFORCEMENT.items()
        },
        "optional_body_sections": list(_DEFAULT_OPTIONAL_BODY_SECTIONS),
        "prohibited_rule_fields": sorted(_DEFAULT_PROHIBITED_RULE_FIELDS),
        "allowed_scopes": list(_DEFAULT_ALLOWED_SCOPES),
        "id_prefix_scope_map": dict(_DEFAULT_ID_PREFIX_SCOPE_MAP),
        "forbidden_path_prefixes": list(_DEFAULT_FORBIDDEN_PATH_PREFIXES),
    }


def load_validation_manifest() -> dict[str, object]:
    global _VALIDATION_MANIFEST_CACHE
    if _VALIDATION_MANIFEST_CACHE is not None:
        return _VALIDATION_MANIFEST_CACHE

    manifest_path = _validation_manifest_path()
    if manifest_path is None:
        _VALIDATION_MANIFEST_CACHE = _default_validation_manifest()
        return _VALIDATION_MANIFEST_CACHE

    raw_parsed = load_rule_yaml(read(manifest_path))
    parsed = raw_parsed if isinstance(raw_parsed, dict) else {}

    raw_prefix_map = parsed.get("id_prefix_scope_map")
    prefix_map = (
        {str(key): str(value) for key, value in raw_prefix_map.items()}
        if isinstance(raw_prefix_map, dict) and raw_prefix_map
        else dict(_DEFAULT_ID_PREFIX_SCOPE_MAP)
    )

    path_rules = parsed.get("path_rules")
    raw_forbidden = path_rules.get("forbidden") if isinstance(path_rules, dict) else None
    forbidden_list = yaml_list(raw_forbidden)
    forbidden_prefixes = [
        item.removeprefix("rules/").removesuffix("/**").split("/")[0]
        for item in forbidden_list
        if item.startswith("rules/")
    ]

    raw_by_enf = parsed.get("required_body_sections_by_enforcement")
    by_enforcement: dict[str, list[str]] = {
        key: list(values) for key, values in _DEFAULT_REQUIRED_BODY_SECTIONS_BY_ENFORCEMENT.items()
    }
    if isinstance(raw_by_enf, dict):
        for enf_key, sections in raw_by_enf.items():
            parsed_sections = yaml_list(sections)
            if parsed_sections:
                by_enforcement[str(enf_key)] = parsed_sections
    elif "required_body_sections" in parsed:
        legacy_sections = yaml_list(parsed.get("required_body_sections"))
        if legacy_sections:
            by_enforcement["mandatory"] = legacy_sections

    _VALIDATION_MANIFEST_CACHE = {
        "required_front_matter": yaml_list(parsed.get("required_front_matter"), _DEFAULT_REQUIRED_FRONT_MATTER),
        "canonical_enforcement_values": yaml_list(
            parsed.get("canonical_enforcement_values"),
            _DEFAULT_CANONICAL_ENFORCEMENT_VALUES,
        ),
        "required_body_sections_by_enforcement": by_enforcement,
        "optional_body_sections": yaml_list(parsed.get("optional_body_sections"), _DEFAULT_OPTIONAL_BODY_SECTIONS),
        "prohibited_rule_fields": yaml_list(parsed.get("prohibited_rule_fields"), sorted(_DEFAULT_PROHIBITED_RULE_FIELDS)),
        "allowed_scopes": yaml_list(parsed.get("allowed_scopes"), _DEFAULT_ALLOWED_SCOPES),
        "id_prefix_scope_map": prefix_map,
        "forbidden_path_prefixes": forbidden_prefixes or list(_DEFAULT_FORBIDDEN_PATH_PREFIXES),
    }
    return _VALIDATION_MANIFEST_CACHE


def required_front_matter() -> list[str]:
    return yaml_list(load_validation_manifest().get("required_front_matter"), _DEFAULT_REQUIRED_FRONT_MATTER)


def canonical_enforcement_values() -> list[str]:
    return yaml_list(
        load_validation_manifest().get("canonical_enforcement_values"),
        _DEFAULT_CANONICAL_ENFORCEMENT_VALUES,
    )


def required_body_sections(enforcement: str = "mandatory") -> list[str]:
    normalized = _normalize_enforcement(enforcement) or "mandatory"
    by_enf = load_validation_manifest().get("required_body_sections_by_enforcement")
    if isinstance(by_enf, dict):
        sections = yaml_list(by_enf.get(normalized))
        if sections:
            return sections
    return list(_DEFAULT_REQUIRED_BODY_SECTIONS_BY_ENFORCEMENT.get(normalized, _DEFAULT_REQUIRED_BODY_SECTIONS_BY_ENFORCEMENT["mandatory"]))


def optional_body_sections() -> list[str]:
    return yaml_list(load_validation_manifest().get("optional_body_sections"), _DEFAULT_OPTIONAL_BODY_SECTIONS)


def prohibited_rule_fields() -> set[str]:
    return set(yaml_list(load_validation_manifest().get("prohibited_rule_fields"), sorted(_DEFAULT_PROHIBITED_RULE_FIELDS)))


def allowed_scopes() -> set[str]:
    return set(yaml_list(load_validation_manifest().get("allowed_scopes"), _DEFAULT_ALLOWED_SCOPES))


def id_prefix_scope_map() -> dict[str, str]:
    raw = load_validation_manifest().get("id_prefix_scope_map")
    if isinstance(raw, dict) and raw:
        return {str(key): str(value) for key, value in raw.items()}
    return dict(_DEFAULT_ID_PREFIX_SCOPE_MAP)


def forbidden_path_prefixes() -> set[str]:
    return set(yaml_list(load_validation_manifest().get("forbidden_path_prefixes"), _DEFAULT_FORBIDDEN_PATH_PREFIXES))


def is_scoped_rules_subdirectory(root: Path) -> bool:
    """Return True when ``root`` is a scope directory such as ``rules/work-bundle/``."""
    return root.name in allowed_scopes() and root.parent.name == "rules"


def scoped_rules_root_error(root: Path) -> str:
    canonical = root.parent
    return (
        f"{root}:scoped_rules_root_not_allowed:"
        f"use canonical rules root {canonical} instead of scope directory {root.name}/"
    )


def _resolve_project_root(value: str | None = None) -> Path:
    return Path(value).expanduser().resolve() if value else Path.cwd().resolve()


def _resolve_config_root_arg(value: str | None = None) -> Path | None:
    return Path(value).expanduser().resolve() if value else None


def resolve_rule_store_root(
    scope: str,
    project_root: Path | None = None,
    config_root: Path | None = None,
) -> Path:
    if scope == "toolkit":
        root = resolve_work_bundle_root()
        if root is None:
            raise ValueError("work_bundle_root_unresolved")
        return root / "rules"
    if scope == "global":
        effective_config = config_root.expanduser().resolve() if config_root is not None else work_bundle_config_root()
        return effective_config / "rules"
    if scope == "project":
        if project_root is None:
            raise ValueError("project_root_required")
        return project_root / ".work-bundle" / "rules"
    raise ValueError(f"unsupported_rule_store_scope:{scope}")


def _build_rules_arg_parser(prog: str, *, include_migrate_flags: bool = False) -> WBArgumentParser:
    parser = WBArgumentParser(prog=prog)
    parser.add_argument("rules_root", nargs="?")
    parser.add_argument("--scope", choices=sorted(_RULE_STORE_SCOPES))
    parser.add_argument("--project-root", help="Workspace or project root (for --scope project or toolkit boundary)")
    parser.add_argument("--workspace-root", help="Workspace container root (alias for --project-root)")
    parser.add_argument("--config-root", help="Config root override for --scope global (defaults to ~/.work-bundle)")
    if include_migrate_flags:
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument(
            "--dry-run",
            action="store_true",
            help="Preview legacy rule vocabulary migration without modifying files (default).",
        )
        mode.add_argument(
            "--apply",
            action="store_true",
            help="Apply legacy rule vocabulary migration and sync index.yaml.",
        )
    return parser


def _resolve_rules_parsed_args(
    parsed,
) -> tuple[Path, str, Path | None, Path | None, list[str] | None]:
    config_root = _resolve_config_root_arg(getattr(parsed, "config_root", None))
    if parsed.rules_root and parsed.scope:
        return Path(parsed.rules_root), "explicit", None, config_root, ["rules_root_and_scope_are_mutually_exclusive"]
    if parsed.workspace_root and parsed.project_root:
        ws_resolved = Path(parsed.workspace_root).expanduser().resolve()
        pr_resolved = Path(parsed.project_root).expanduser().resolve()
        if ws_resolved != pr_resolved:
            return Path("."), parsed.scope or "explicit", None, config_root, ["workspace_root_and_project_root_conflict"]
    raw_root_arg = parsed.workspace_root or parsed.project_root
    if parsed.scope:
        project_root = _resolve_project_root(raw_root_arg)
        try:
            return (
                resolve_rule_store_root(parsed.scope, project_root, config_root=config_root),
                parsed.scope,
                project_root,
                config_root,
                None,
            )
        except ValueError as exc:
            return Path("."), parsed.scope, project_root, config_root, [str(exc)]
    if parsed.rules_root:
        return Path(parsed.rules_root), "explicit", _resolve_project_root(raw_root_arg), config_root, None
    return Path("."), "explicit", None, config_root, ["rules_root_or_scope_required"]


def _parse_rules_command_args(args: list[str], prog: str) -> tuple[Path, str, Path | None, Path | None, list[str] | None]:
    parser = _build_rules_arg_parser(prog)
    parsed = parser.parse_args(args)
    return _resolve_rules_parsed_args(parsed)


def validate_toolkit_write_boundary(scope: str, project_root: Path | None) -> list[str]:
    if scope != "toolkit":
        return []
    work_bundle_root = resolve_work_bundle_root()
    if work_bundle_root is None:
        return ["toolkit_scope:work_bundle_root_unresolved"]
    effective_project_root = (project_root or Path.cwd()).resolve()
    if effective_project_root != work_bundle_root.resolve():
        return [
            "toolkit_scope_write_forbidden:"
            f"project_root:{effective_project_root}:work_bundle_root:{work_bundle_root.resolve()}"
        ]
    return []


def rule_store_sources(
    project_root: Path | None = None,
    config_root: Path | None = None,
) -> list[dict[str, object]]:
    resolved_project_root = project_root or Path.cwd().resolve()
    effective_config_root = config_root.expanduser().resolve() if config_root is not None else work_bundle_config_root()
    sources: list[dict[str, object]] = []
    toolkit_root = resolve_work_bundle_root()
    if toolkit_root is not None:
        sources.append({
            "scope": "toolkit",
            "rules_root": toolkit_root / "rules",
            "index_path": toolkit_root / "rules" / "index.yaml",
            "required": True,
        })
    else:
        sources.append({
            "scope": "toolkit",
            "rules_root": None,
            "index_path": None,
            "required": True,
        })
    sources.append({
        "scope": "global",
        "rules_root": effective_config_root / "rules",
        "index_path": effective_config_root / "rules" / "index.yaml",
        "required": False,
    })
    sources.append({
        "scope": "project",
        "rules_root": resolved_project_root / ".work-bundle" / "rules",
        "index_path": resolved_project_root / ".work-bundle" / "rules" / "index.yaml",
        "required": False,
    })
    return sources


def _parse_rule_index(index_path: Path, store_scope: str, rules_root: Path) -> list[dict[str, object]]:
    data = load_rule_yaml(read(index_path))
    if not isinstance(data, dict) or set(data) != {"rules"}:
        raise ValueError("index_shape:expected_rules_mapping")
    raw_entries = data["rules"]
    # The managed empty index is rendered as `rules:`.
    if raw_entries is None:
        raw_entries = []
    if not isinstance(raw_entries, list):
        raise ValueError("index_shape:rules_list_required")
    entries = []
    for number, raw_entry in enumerate(raw_entries):
        if not isinstance(raw_entry, dict):
            raise ValueError(f"index_shape:entry_mapping_required:{number}")
        failures = metadata_shape_failures(raw_entry, indexed=True)
        if failures:
            raise ValueError(f"index_shape:{number}:" + ",".join(failures))
        path = Path(raw_entry["path"])
        if path.is_absolute() or ".." in path.parts or path.suffix != ".md":
            raise ValueError(f"invalid_rule_path:{raw_entry['id']}:{path}")
        body_path = (rules_root / path).resolve()
        if not body_path.is_relative_to(rules_root.resolve()):
            raise ValueError(f"rule_path_outside_store:{raw_entry['id']}")
        entries.append({
            **raw_entry,
            "store_scope": store_scope,
            "index_path": str(index_path.resolve()),
            "rules_root": str(rules_root.resolve()),
            "body_path": str(body_path),
        })
    return entries


def dependency_failures(entries: list[dict[str, object]]) -> list[str]:
    failures = []
    by_id: dict[str, list[dict[str, object]]] = {}
    for entry in entries:
        by_id.setdefault(entry["id"], []).append(entry)
    for rule_id, matching in sorted(by_id.items()):
        if len(matching) > 1:
            locations = ",".join(f"{item['store_scope']}:{item['body_path']}" for item in matching)
            failures.append(f"duplicate_rule_id:{rule_id}:{locations}")
    graph = {entry["id"]: entry["requires"] for entry in entries}
    for rule_id, requires in graph.items():
        failures.extend(f"missing_required_rule:{rule_id}:{required}" for required in requires if required not in graph)
    visiting, visited = set(), set()

    def visit(rule_id, path):
        if rule_id in visiting:
            failures.append("dependency_cycle:" + "->".join(path + [rule_id]))
            return
        if rule_id in visited:
            return
        visiting.add(rule_id)
        for required in graph[rule_id]:
            if required in graph:
                visit(required, path + [rule_id])
        visiting.remove(rule_id)
        visited.add(rule_id)

    for rule_id in sorted(graph):
        visit(rule_id, [])
    return sorted(set(failures))


def _legacy_enforcement_warning(
    *,
    scope: str,
    rule_id: str,
    rel_path: str,
    raw_enforcement: str,
    migration_command: str,
) -> dict[str, object]:
    canonical = _LEGACY_ENFORCEMENT_MAP[raw_enforcement]
    return {
        "code": WARNING_LEGACY_ENFORCEMENT,
        "scope": scope,
        "rule_id": rule_id,
        "path": rel_path,
        "enforcement": raw_enforcement,
        "canonical_enforcement": canonical,
        "message": f"Rule '{rule_id}' uses legacy enforcement '{raw_enforcement}'; migrate to '{canonical}'.",
        "migration_command": migration_command,
    }


def _legacy_headings_warning(
    *,
    scope: str,
    rule_id: str,
    rel_path: str,
    legacy_headings: list[str],
    migration_command: str,
) -> dict[str, object]:
    return {
        "code": WARNING_LEGACY_HEADINGS,
        "scope": scope,
        "rule_id": rule_id,
        "path": rel_path,
        "legacy_headings": legacy_headings,
        "expected_headings": required_body_sections("advisory"),
        "message": (
            f"Legacy advisory rule '{rule_id}' uses historical headings {legacy_headings}; "
            "migrate to '## Advisory' and '## Avoid'."
        ),
        "migration_command": migration_command,
    }


def build_effective_rule_registry(
    project_root: Path | None = None,
    config_root: Path | None = None,
) -> dict[str, object]:
    failures: list[str] = []
    warnings: list[dict[str, object]] = []
    missing_optional: list[str] = []
    discovered: list[dict[str, str]] = []
    entries: list[dict[str, object]] = []

    for source in rule_store_sources(project_root, config_root=config_root):
        scope = str(source["scope"])
        rules_root = source.get("rules_root")
        index_path = source.get("index_path")
        required = bool(source["required"])
        if not isinstance(rules_root, Path) or not isinstance(index_path, Path):
            failures.append(f"{scope}:rules_root_unresolved")
            continue
        discovered.append({"scope": scope, "rules_root": str(rules_root), "index_path": str(index_path)})
        if not index_path.exists():
            if required:
                failures.append(f"{scope}:index_missing:{index_path}")
            else:
                missing_optional.append(scope)
            continue
        try:
            parsed_entries = _parse_rule_index(index_path, scope, rules_root)
            entries.extend(parsed_entries)
            cmd = _migration_command(scope, rules_root, project_root, config_root)
            for entry in parsed_entries:
                raw_enforcement = entry.get("enforcement")
                if isinstance(raw_enforcement, str) and raw_enforcement in _LEGACY_ENFORCEMENT_MAP:
                    warnings.append(
                        _legacy_enforcement_warning(
                            scope=scope,
                            rule_id=str(entry["id"]),
                            rel_path=str(entry["path"]),
                            raw_enforcement=raw_enforcement,
                            migration_command=cmd,
                        )
                    )
        except (ValueError, OSError) as exc:
            failures.append(f"{scope}:{index_path}:{exc}")
    failures.extend(dependency_failures(entries))

    result: dict[str, object] = {
        "status": "passed" if not failures else "issues-found",
        "discovered": discovered,
        "missing_optional": missing_optional,
        "rules": entries,
        "failures": sorted(set(failures)),
        "warnings": warnings,
    }
    if warnings:
        result["migration_command"] = str(warnings[0]["migration_command"])
    return result


def split_front_matter(text: str) -> tuple[dict[str, object], str] | tuple[None, str]:
    text = text.replace("\r\n", "\n")
    if not text.startswith("---\n"):
        return None, text
    end = text.find("\n---\n", 4)
    if end == -1:
        return None, text
    try:
        front = load_rule_yaml(text[4:end])
    except ValueError:
        return None, text
    return (front if isinstance(front, dict) else None), text[end + 5 :]


def yaml_list(value: object, default: list[str] | None = None) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value if str(item).strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return list(default) if default is not None else []


def enforcement_from_legacy(value: object) -> str:
    raw = str(value or "mandatory").strip().lower()
    if raw in {"warning", "should", "advisory"}:
        return "advisory"
    return "mandatory"


def title_from_id(rule_id: str) -> str:
    raw = rule_id
    for prefix in ["rule-work-bundle-", "rule-", "wb-", "ks-", "orch-"]:
        if raw.startswith(prefix):
            raw = raw[len(prefix) :]
            break
    return raw.replace("-", " ").title()


def render_rule(front: dict[str, object], body: dict[str, list[str]] | None = None) -> str:
    rule_id = str(front["id"])
    applies_when = yaml_list(front.get("applies_when"), ["rule file is selected by rules/index.yaml"])
    requires = yaml_list(front.get("requires"))
    enforcement = enforcement_from_legacy(front.get("enforcement"))
    body = body or {}
    lines = ["---", f"id: {rule_id}", "applies_when:"]
    lines.extend(f"  - {item}" for item in applies_when)
    lines.extend([f"enforcement: {enforcement}", f"load: {front.get('load', 'conditional')}", "requires:"])
    if requires:
        lines.extend(f"  - {item}" for item in requires)
    else:
        lines[-1] = "requires: []"
    lines.extend(["---", "", f"# {title_from_id(rule_id)}", ""])
    if enforcement == "advisory":
        sections: dict[str, list[str]] = {
            "Purpose": body.get("Purpose") or [f"Define the advisory guidance for `{rule_id}`."],
            "Advisory": (
                body.get("Advisory")
                or body.get("Must")
                or yaml_list(
                    front.get("required_behavior"),
                    ["Follow this guidance when its activation conditions match, or report material deviations."],
                )
            ),
            "Avoid": (
                body.get("Avoid")
                or body.get("Must Not")
                or yaml_list(
                    front.get("prohibited_behavior"),
                    ["Avoid bypassing this guidance without reporting the deviation."],
                )
            ),
        }
    else:
        sections = {
            "Purpose": body.get("Purpose") or [f"Define the enforceable contract for `{rule_id}`."],
            "Must": body.get("Must") or yaml_list(front.get("required_behavior"), ["Follow this rule when its activation conditions match."]),
            "Must Not": body.get("Must Not") or yaml_list(front.get("prohibited_behavior"), ["Do not bypass this rule when it is selected."]),
        }
    validation_items = body.get("Validation") or yaml_list(front.get("validation"))
    if validation_items:
        sections["Validation"] = validation_items
    on_violation_items = body.get("On Violation")
    if on_violation_items:
        sections["On Violation"] = on_violation_items
    for section, items in sections.items():
        lines.extend([f"## {section}", ""])
        for item in items:
            lines.append(f"- {item}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def legacy_front_matter(data: dict[str, object]) -> dict[str, object]:
    return {
        "id": data.get("id", "rule-unknown"),
        "applies_when": yaml_list(data.get("applies_when")) or yaml_list(data.get("enable_when")),
        "enforcement": enforcement_from_legacy(data.get("enforcement") or data.get("severity")),
        "load": data.get("load", "conditional"),
        "requires": yaml_list(data.get("requires")),
        "required_behavior": data.get("required_behavior"),
        "prohibited_behavior": data.get("prohibited_behavior"),
        "validation": data.get("validation"),
    }


def migrate_legacy_yaml(path: Path) -> Path | None:
    if path.name == "index.yaml":
        return None
    try:
        data = load_rule_yaml(read(path))
    except ValueError:
        return None
    if not isinstance(data, dict) or "id" not in data:
        return None
    target = path.with_suffix(".md")
    write(target, render_rule(legacy_front_matter(data)))
    path.unlink()
    return target


def markdown_rules(root: Path) -> list[Path]:
    return sorted(path for path in root.glob("**/*.md") if path.is_file())


def scoped_rule_id_prefix(rule_id: str) -> str | None:
    for prefix, _scope in sorted(id_prefix_scope_map().items(), key=lambda item: len(item[0]), reverse=True):
        if rule_id.startswith(prefix):
            return prefix
    return None


def expected_scope_for_rule_id(rule_id: str) -> str | None:
    for prefix, scope in sorted(id_prefix_scope_map().items(), key=lambda item: len(item[0]), reverse=True):
        if rule_id.startswith(prefix):
            return scope
    return None


def index_entry(root: Path, path: Path) -> dict[str, object]:
    text = read(path)
    front, _ = split_front_matter(text)
    if front is None:
        front = {}
    return {
        "id": str(front.get("id", path.stem)),
        "path": path.relative_to(root).as_posix(),
        "applies_when": yaml_list(front.get("applies_when")),
        "enforcement": str(front.get("enforcement", "")),
        "load": str(front.get("load", "")),
        "requires": yaml_list(front.get("requires")),
        "checksum": rule_content_checksum(text),
    }


def render_index(root: Path, entries: list[dict[str, object]]) -> str:
    lines = ["rules:"]
    for entry in sorted(entries, key=lambda item: str(item["id"])):
        lines.append(f"  - id: {entry['id']}")
        lines.append(f"    path: {entry['path']}")
        lines.append("    applies_when:")
        for item in yaml_list(entry.get("applies_when")):
            lines.append(f"      - {item}")
        lines.append(f"    enforcement: {entry['enforcement']}")
        lines.append(f"    load: {entry['load']}")
        requires = yaml_list(entry.get("requires"))
        if requires:
            lines.append("    requires:")
            for item in requires:
                lines.append(f"      - {item}")
        else:
            lines.append("    requires: []")
        checksum = entry.get("checksum")
        if isinstance(checksum, str) and checksum:
            lines.append(f'    checksum: "{checksum}"')
    return "\n".join(lines) + "\n"


def sync_index(root: Path) -> list[dict[str, object]]:
    entries = [index_entry(root, path) for path in markdown_rules(root)]
    write(root / "index.yaml", render_index(root, entries))
    return entries


def _detect_legacy_markdown_rules(root: Path) -> list[dict[str, str]]:
    if not root.exists():
        return []
    legacy: list[dict[str, str]] = []
    for path in markdown_rules(root):
        front, _ = split_front_matter(read(path))
        if not isinstance(front, dict):
            continue
        raw_enforcement = front.get("enforcement")
        if isinstance(raw_enforcement, str) and raw_enforcement in _LEGACY_ENFORCEMENT_MAP:
            legacy.append({
                "id": str(front.get("id", path.stem)),
                "path": path.relative_to(root).as_posix(),
                "enforcement": raw_enforcement,
                "canonical_enforcement": _LEGACY_ENFORCEMENT_MAP[raw_enforcement],
            })
    return legacy


def cmd_create_rules(args: list[str]) -> int:
    root, scope, project_root, config_root, parse_failures = _parse_rules_command_args(args, "wb.py create-rules")
    if parse_failures:
        out({"status": "issues-found", "scope": scope, "rules_root": str(root), "failures": parse_failures})
        return 1
    boundary_failures = validate_toolkit_write_boundary(scope, project_root)
    if boundary_failures:
        out({"status": "blocked", "scope": scope, "rules_root": str(root), "failures": boundary_failures})
        return 1
    if is_scoped_rules_subdirectory(root):
        out({"status": "issues-found", "scope": scope, "rules_root": str(root), "failures": [scoped_rules_root_error(root)]})
        return 1
    legacy_rules = _detect_legacy_markdown_rules(root)
    if legacy_rules:
        out({
            "status": "blocked",
            "scope": scope,
            "rules_root": str(root.resolve()),
            "failure_code": FAILURE_LEGACY_MIGRATION_REQUIRED,
            "migration_command": _migration_command(scope, root, project_root, config_root),
            "legacy_rules": legacy_rules,
        })
        return 1
    root.mkdir(parents=True, exist_ok=True)
    migrated = []
    for path in sorted(root.glob("**/*.yaml")):
        if path.name == "index.yaml":
            continue
        migrated_path = migrate_legacy_yaml(path)
        if migrated_path:
            migrated.append(str(migrated_path))
    entries = sync_index(root)
    out({"status": "passed", "scope": scope, "rules_root": str(root.resolve()), "migrated": migrated, "rules": [entry["id"] for entry in entries]})
    return 0


def _update_fence_state(
    line: str,
    active_fence: tuple[str, int] | None,
) -> tuple[tuple[str, int] | None, bool]:
    """Track CommonMark fenced code block state across lines.

    Returns ``(next_fence, is_fenced_line)`` where ``active_fence`` stores
    ``(fence_char, opening_len)``.
    """
    if active_fence is not None:
        open_char, open_len = active_fence
        close_match = _FENCE_CLOSE_RE.match(line)
        if close_match:
            run = close_match.group(1)
            if run[0] == open_char and len(run) >= open_len:
                return None, True
        return active_fence, True

    open_match = _FENCE_OPEN_RE.match(line)
    if open_match:
        run, info = open_match.group(1), open_match.group(2)
        if run[0] == "`" and "`" in info:
            return None, False
        return (run[0], len(run)), True
    return None, False


def _body_h2_headings(body: str) -> list[str]:
    headings: list[str] = []
    active_fence: tuple[str, int] | None = None
    for line in body.splitlines():
        active_fence, is_fenced = _update_fence_state(line, active_fence)
        if is_fenced:
            continue
        if line.startswith("## ") and not line.startswith("###"):
            headings.append(line[3:].strip())
    return headings


def _migrate_rule_markdown(text: str) -> tuple[str, dict[str, object] | None]:
    normalized = text.replace("\r\n", "\n")
    if not normalized.startswith("---\n"):
        return text, None
    end = normalized.find("\n---\n", 4)
    if end == -1:
        return text, None
    front_text = normalized[4:end]
    body_text = normalized[end + 5 :]
    front = load_rule_yaml(front_text)
    if not isinstance(front, dict):
        return text, None
    raw_enforcement = front.get("enforcement")
    if not isinstance(raw_enforcement, str) or raw_enforcement not in _LEGACY_ENFORCEMENT_MAP:
        return text, None
    target_enforcement = _LEGACY_ENFORCEMENT_MAP[raw_enforcement]

    rewritten_front = False
    new_front_lines: list[str] = []
    for line in front_text.splitlines():
        match = _FRONT_MATTER_ENFORCEMENT_RE.match(line)
        if match and not rewritten_front:
            new_front_lines.append(f"{match.group(1)}{target_enforcement}{match.group(5)}")
            rewritten_front = True
        else:
            new_front_lines.append(line)
    if not rewritten_front:
        raise ValueError("unrewritable_legacy_enforcement")
    new_front_text = "\n".join(new_front_lines)
    try:
        reparsed_front = load_rule_yaml(new_front_text)
    except ValueError as exc:
        raise ValueError("unrewritable_legacy_enforcement") from exc
    if not isinstance(reparsed_front, dict) or reparsed_front.get("enforcement") != target_enforcement:
        raise ValueError("unrewritable_legacy_enforcement")

    heading_rewrites: list[dict[str, str]] = []
    new_body_text = body_text
    if target_enforcement == "advisory":
        body_lines = body_text.splitlines()
        rewritten_lines: list[str] = []
        active_fence: tuple[str, int] | None = None
        for line in body_lines:
            active_fence, is_fenced = _update_fence_state(line, active_fence)
            if is_fenced:
                rewritten_lines.append(line)
                continue
            if _ADVISORY_POSITIVE_H2_RE.match(line):
                heading_rewrites.append({"from": line.strip(), "to": "## Advisory"})
                rewritten_lines.append("## Advisory")
            elif _ADVISORY_NEGATIVE_H2_RE.match(line):
                heading_rewrites.append({"from": line.strip(), "to": "## Avoid"})
                rewritten_lines.append("## Avoid")
            else:
                rewritten_lines.append(line)
        trailing_newline = "\n" if body_text.endswith("\n") else ""
        new_body_text = "\n".join(rewritten_lines) + trailing_newline

    new_text = f"---\n{new_front_text}\n---\n{new_body_text}"
    if "\r\n" in text:
        new_text = new_text.replace("\n", "\r\n")
    return new_text, {
        "from_enforcement": raw_enforcement,
        "to_enforcement": target_enforcement,
        "heading_rewrites": heading_rewrites,
    }


def cmd_migrate_rules(args: list[str]) -> int:
    parser = _build_rules_arg_parser("wb.py migrate-rules", include_migrate_flags=True)
    parsed = parser.parse_args(args)
    root, scope, project_root, config_root, parse_failures = _resolve_rules_parsed_args(parsed)
    apply = bool(parsed.apply)
    if parse_failures:
        out({"command": "migrate-rules", "status": "issues-found", "scope": scope, "rules_root": str(root), "failures": parse_failures})
        return 1
    boundary_failures = validate_toolkit_write_boundary(scope, project_root)
    if boundary_failures:
        out({"command": "migrate-rules", "status": "blocked", "scope": scope, "rules_root": str(root), "failures": boundary_failures})
        return 1
    if is_scoped_rules_subdirectory(root):
        out({"command": "migrate-rules", "status": "issues-found", "scope": scope, "rules_root": str(root), "failures": [scoped_rules_root_error(root)]})
        return 1
    if not root.exists():
        out({
            "command": "migrate-rules",
            "status": "issues-found",
            "scope": scope,
            "rules_root": str(root),
            "failures": [f"{root}:rules_root_missing"],
        })
        return 1

    failures: list[str] = []
    planned_writes: list[tuple[Path, str]] = []
    migrated: list[dict[str, object]] = []
    projected_entries: list[dict[str, object]] = []

    for path in markdown_rules(root):
        rel = path.relative_to(root).as_posix()
        text = read(path)
        front, _ = split_front_matter(text)
        if front is None:
            failures.append(f"{rel}:missing_front_matter")
            continue
        raw_enforcement = front.get("enforcement")
        if raw_enforcement not in _allowed_read_enforcement_values():
            failures.append(f"{rel}:invalid_enforcement")
            continue

        try:
            new_text, delta = _migrate_rule_markdown(text)
        except ValueError as exc:
            failures.append(f"{rel}:{exc}")
            continue
        effective_enforcement = str(raw_enforcement)
        if delta is not None:
            effective_enforcement = str(delta["to_enforcement"])
            planned_writes.append((path, new_text))
            migrated.append({
                "id": str(front.get("id", path.stem)),
                "path": rel,
                "from_enforcement": delta["from_enforcement"],
                "to_enforcement": delta["to_enforcement"],
                "heading_rewrites": delta["heading_rewrites"],
            })

        projected_entries.append({
            "id": str(front.get("id", path.stem)),
            "path": rel,
            "applies_when": yaml_list(front.get("applies_when")),
            "enforcement": effective_enforcement,
            "load": str(front.get("load", "")),
            "requires": yaml_list(front.get("requires")),
            "checksum": rule_content_checksum(new_text),
        })

    if failures:
        out({
            "command": "migrate-rules",
            "status": "issues-found",
            "mode": "apply" if apply else "dry-run",
            "dry_run": not apply,
            "scope": scope,
            "rules_root": str(root.resolve()),
            "failures": sorted(set(failures)),
        })
        return 1

    expected_index = render_index(root, projected_entries)
    index_path = root / "index.yaml"
    index_would_update = (not index_path.exists()) or (read(index_path) != expected_index)
    index_updated = False
    if apply:
        for path, new_text in planned_writes:
            write(path, new_text)
        if index_would_update:
            index_updated = write(index_path, expected_index)

    out({
        "command": "migrate-rules",
        "status": "passed",
        "mode": "apply" if apply else "dry-run",
        "dry_run": not apply,
        "scope": scope,
        "rules_root": str(root.resolve()),
        "migrated": migrated,
        "changed_count": len(migrated),
        "index_updated": index_updated,
        "index_would_update": index_would_update,
    })
    return 0


def validate_rule_path_placement(root: Path, path: Path) -> list[str]:
    failures: list[str] = []
    rel = path.relative_to(root)
    rel_text = rel.as_posix()
    parts = rel.parts

    if parts and parts[0] in forbidden_path_prefixes():
        failures.append(f"{rel_text}:forbidden_path:{parts[0]}")
        return failures

    if len(parts) == 1:
        front, _ = split_front_matter(read(path))
        rule_id = str(front.get("id", path.stem)) if front else path.stem
        expected_scope = expected_scope_for_rule_id(rule_id)
        if expected_scope is not None:
            if root.name in allowed_scopes() and root.name == expected_scope:
                return failures
            failures.append(f"{rel_text}:scoped_rule_at_root:{rule_id}:{expected_scope}")
        return failures

    if len(parts) == 2:
        scope = parts[0]
        if scope not in allowed_scopes():
            failures.append(f"{rel_text}:invalid_scope_directory:{scope}")
        front, _ = split_front_matter(read(path))
        rule_id = str(front.get("id", path.stem)) if front else path.stem
        expected_scope = expected_scope_for_rule_id(rule_id)
        if expected_scope is not None and expected_scope != scope:
            failures.append(f"{rel_text}:scope_id_mismatch:{rule_id}:{expected_scope}")
        elif expected_scope is None and scoped_rule_id_prefix(rule_id) is None:
            failures.append(f"{rel_text}:cross_cutting_in_scope_directory:{scope}")
        return failures

    failures.append(f"{rel_text}:invalid_path_depth")
    return failures


def inspect_rule_file(
    root: Path,
    path: Path,
    *,
    scope: str = "explicit",
    migration_command: str | None = None,
) -> tuple[list[str], list[dict[str, object]]]:
    failures: list[str] = []
    warnings: list[dict[str, object]] = []
    text = read(path)
    front, body = split_front_matter(text)
    rel = path.relative_to(root).as_posix()
    if front is None:
        return [f"{rel}:missing_front_matter"], warnings

    failures.extend(f"{rel}:{failure}" for failure in metadata_shape_failures(front))
    for field in required_front_matter():
        if field not in front:
            failures.append(f"{rel}:missing_front_matter:{field}")
    for field in prohibited_rule_fields():
        if field in front:
            failures.append(f"{rel}:prohibited_front_matter:{field}")
    raw_enforcement = front.get("enforcement")
    if raw_enforcement not in _allowed_read_enforcement_values():
        failures.append(f"{rel}:invalid_enforcement")
    if front.get("load") not in {"always", "conditional", "manual"}:
        failures.append(f"{rel}:invalid_load")
    if not yaml_list(front.get("applies_when")):
        failures.append(f"{rel}:empty_applies_when")
    if len(text.splitlines()) >= 500:
        failures.append(f"{rel}:too_long")

    rule_id = str(front.get("id", path.stem))
    cmd = migration_command or _migration_command(scope, root)
    headings = set(_body_h2_headings(body))

    if raw_enforcement == "mandatory":
        for section in required_body_sections("mandatory"):
            if section not in headings:
                failures.append(f"{rel}:missing_section:{section}")
    elif raw_enforcement == "advisory":
        for section in required_body_sections("advisory"):
            if section not in headings:
                failures.append(f"{rel}:missing_section:{section}")
        for forbidden_heading in ("Must", "Must Not"):
            if forbidden_heading in headings:
                failures.append(f"{rel}:prohibited_section_for_advisory:{forbidden_heading}")
    elif raw_enforcement == "must":
        warnings.append(
            _legacy_enforcement_warning(
                scope=scope,
                rule_id=rule_id,
                rel_path=rel,
                raw_enforcement="must",
                migration_command=cmd,
            )
        )
        for section in required_body_sections("mandatory"):
            if section not in headings:
                failures.append(f"{rel}:missing_section:{section}")
    elif raw_enforcement == "should":
        warnings.append(
            _legacy_enforcement_warning(
                scope=scope,
                rule_id=rule_id,
                rel_path=rel,
                raw_enforcement="should",
                migration_command=cmd,
            )
        )
        if "Purpose" not in headings:
            failures.append(f"{rel}:missing_section:Purpose")
        has_positive = bool({"Advisory", "Must", "Should"} & headings)
        has_negative = bool({"Avoid", "Must Not", "Should Not"} & headings)
        if not has_positive:
            failures.append(f"{rel}:missing_section:Advisory")
        if not has_negative:
            failures.append(f"{rel}:missing_section:Avoid")
        legacy_headings_found = [h for h in ("Must", "Should", "Must Not", "Should Not") if h in headings]
        if legacy_headings_found:
            warnings.append(
                _legacy_headings_warning(
                    scope=scope,
                    rule_id=rule_id,
                    rel_path=rel,
                    legacy_headings=legacy_headings_found,
                    migration_command=cmd,
                )
            )
    else:
        for section in required_body_sections("mandatory"):
            if section not in headings:
                failures.append(f"{rel}:missing_section:{section}")

    failures.extend(validate_rule_path_placement(root, path))
    return failures, warnings


def validate_rule_file(root: Path, path: Path) -> list[str]:
    failures, _warnings = inspect_rule_file(root, path)
    return failures


def validate_no_scoped_indexes(root: Path) -> list[str]:
    failures: list[str] = []
    if root.name != "rules":
        return failures
    for scope in sorted(allowed_scopes()):
        nested = root / scope / "index.yaml"
        if nested.exists():
            failures.append(f"{scope}/index.yaml:nested_index_not_allowed")
    return failures


def _missing_checksum_warning(
    *,
    scope: str,
    rule_id: str,
    rel_path: str,
    repair_command: str,
) -> dict[str, object]:
    return {
        "code": WARNING_MISSING_CHECKSUM,
        "scope": scope,
        "rule_id": rule_id,
        "path": rel_path,
        "message": f"Indexed rule '{rule_id}' has no content checksum; run '{repair_command}' to refresh rules/index.yaml.",
        "repair_command": repair_command,
    }


def _validate_index_detailed(
    root: Path,
    *,
    dependency_entries: list[dict[str, object]] | None = None,
    scope: str = "explicit",
    repair_command: str | None = None,
) -> tuple[list[str], list[dict[str, object]]]:
    failures: list[str] = []
    warnings: list[dict[str, object]] = []
    index_path = root / "index.yaml"
    if not index_path.exists():
        return ["index.yaml:missing"], warnings
    try:
        entries = _parse_rule_index(index_path, "explicit", root)
    except (ValueError, OSError) as exc:
        return [f"index.yaml:{exc}"], warnings
    failures.extend(f"index.yaml:{failure}" for failure in dependency_failures(entries if dependency_entries is None else dependency_entries))
    indexed = {entry["id"]: entry for entry in entries}
    bodies: dict[str, list[dict[str, object]]] = {}
    for path in markdown_rules(root):
        text = read(path)
        front, _ = split_front_matter(text)
        if front and front.get("id"):
            bodies.setdefault(str(front["id"]), []).append({
                **front,
                "path": path.relative_to(root).as_posix(),
                "checksum": rule_content_checksum(text),
            })
    cmd = repair_command or _sync_rules_command(scope, root)
    for rule_id, matching in bodies.items():
        if len(matching) > 1:
            failures.append(f"index.yaml:duplicate_body_id:{rule_id}")
        if rule_id in indexed:
            for field in INDEX_MIRROR_FIELDS:
                if indexed[rule_id][field] != matching[0].get(field):
                    failures.append(f"index.yaml:mirror_mismatch:{rule_id}:{field}")
            indexed_checksum = indexed[rule_id].get("checksum")
            if indexed_checksum is None:
                warnings.append(
                    _missing_checksum_warning(
                        scope=scope,
                        rule_id=rule_id,
                        rel_path=str(matching[0]["path"]),
                        repair_command=cmd,
                    )
                )
            elif indexed_checksum != matching[0]["checksum"]:
                failures.append(f"index.yaml:checksum_mismatch:{rule_id}")
    missing = sorted(set(bodies) - set(indexed))
    extra = sorted(set(indexed) - set(bodies))
    failures.extend(f"index.yaml:missing_rule:{rule_id}" for rule_id in missing)
    failures.extend(f"index.yaml:unknown_rule:{rule_id}" for rule_id in extra)
    return sorted(set(failures)), warnings


def validate_index(root: Path, *, dependency_entries: list[dict[str, object]] | None = None) -> list[str]:
    failures, _warnings = _validate_index_detailed(root, dependency_entries=dependency_entries)
    return failures


def _dedupe_warnings(warnings: list[dict[str, object]]) -> list[dict[str, object]]:
    seen: set[tuple[object, ...]] = set()
    unique: list[dict[str, object]] = []
    for warning in warnings:
        key = (
            warning.get("code"),
            warning.get("scope"),
            warning.get("rule_id"),
            warning.get("path"),
        )
        if key not in seen:
            seen.add(key)
            unique.append(warning)
    return unique


def cmd_validate_rules(args: list[str]) -> int:
    root, scope, project_root, config_root, parse_failures = _parse_rules_command_args(args, "wb.py validate-rules")
    if parse_failures:
        out({"status": "issues-found", "scope": scope, "rules_root": str(root), "failures": parse_failures, "warnings": []})
        return 1
    if is_scoped_rules_subdirectory(root):
        out({"status": "issues-found", "scope": scope, "rules_root": str(root), "failures": [scoped_rules_root_error(root)], "warnings": []})
        return 1
    failures: list[str] = []
    warnings: list[dict[str, object]] = []
    dependency_entries = None
    if scope != "explicit":
        registry = build_effective_rule_registry(project_root, config_root=config_root)
        failures.extend(registry["failures"])
        warnings.extend(registry.get("warnings", []))
        dependency_entries = registry["rules"]
    if list(root.glob("**/*.mdc")):
        failures.append("generated_mdc_present")
    legacy_yaml = [path.relative_to(root).as_posix() for path in root.glob("**/*.yaml") if path.name != "index.yaml"]
    if legacy_yaml:
        failures.extend(f"legacy_yaml_rule:{path}" for path in legacy_yaml)
    store_cmd = _migration_command(scope, root, project_root, config_root)
    for path in markdown_rules(root):
        file_failures, file_warnings = inspect_rule_file(root, path, scope=scope, migration_command=store_cmd)
        failures.extend(file_failures)
        warnings.extend(file_warnings)
    failures.extend(validate_no_scoped_indexes(root))
    sync_cmd = _sync_rules_command(scope, root, project_root, config_root)
    index_failures, index_warnings = _validate_index_detailed(
        root,
        dependency_entries=dependency_entries,
        scope=scope,
        repair_command=sync_cmd,
    )
    failures.extend(index_failures)
    warnings.extend(index_warnings)
    warnings = _dedupe_warnings(warnings)
    payload: dict[str, object] = {
        "status": "passed" if not failures else "issues-found",
        "scope": scope,
        "rules_root": str(root.resolve()),
        "failures": failures,
        "warnings": warnings,
    }
    migration_warnings = [w for w in warnings if "migration_command" in w]
    if migration_warnings:
        target_warning = next((w for w in migration_warnings if w.get("scope") == scope), migration_warnings[0])
        payload["migration_command"] = str(target_warning["migration_command"])
    out(payload)
    return 0 if not failures else 1
