"""Mechanical rule migration, index sync, and validation helpers.

This module performs structure-only checks: front matter keys, body section
headings, index consistency, path placement, line limits, and prohibited fields.
It does not judge semantic rule quality (for example vague ``applies_when``
wording); agents own that via ``wb-create-rule`` skill instructions.
"""

from __future__ import annotations

import yaml
import importlib.util as _importlib_util
from pathlib import Path as _Path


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
_DEFAULT_REQUIRED_BODY_SECTIONS = ["Purpose", "Must", "Must Not"]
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

_VALIDATION_MANIFEST_CACHE: dict[str, object] | None = None
INDEX_FIELDS = ("id", "path", "applies_when", "enforcement", "load", "requires")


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


def metadata_shape_failures(front: dict[str, object], *, indexed: bool = False) -> list[str]:
    failures = []
    fields = INDEX_FIELDS if indexed else _DEFAULT_REQUIRED_FRONT_MATTER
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
    if front.get("enforcement") not in ("must", "should"):
        failures.append("invalid_enforcement")
    if front.get("load") not in ("always", "conditional", "manual"):
        failures.append("invalid_load")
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


def _parse_nested_yaml_map(text: str, key: str) -> dict[str, str]:
    lines = text.splitlines()
    result: dict[str, str] = {}
    in_section = False
    for line in lines:
        if line.strip() == f"{key}:":
            in_section = True
            continue
        if not in_section:
            continue
        if line and not line.startswith("  "):
            break
        stripped = line.strip()
        if ":" in stripped:
            map_key, map_value = stripped.split(":", 1)
            result[map_key.strip()] = map_value.strip()
    return result


def _parse_nested_yaml_list(text: str, parent_key: str, child_key: str) -> list[str]:
    lines = text.splitlines()
    in_parent = False
    in_child = False
    values: list[str] = []
    for line in lines:
        if line.strip() == f"{parent_key}:":
            in_parent = True
            in_child = False
            continue
        if not in_parent:
            continue
        if line and not line.startswith("  "):
            break
        if line.strip() == f"{child_key}:":
            in_child = True
            continue
        if in_child:
            if line.startswith("  ") and not line.startswith("    "):
                break
            item = line.strip()
            if item.startswith("- "):
                values.append(item[2:].strip().strip('"'))
    return values


def load_validation_manifest() -> dict[str, object]:
    global _VALIDATION_MANIFEST_CACHE
    if _VALIDATION_MANIFEST_CACHE is not None:
        return _VALIDATION_MANIFEST_CACHE

    manifest_path = _validation_manifest_path()
    if manifest_path is None:
        _VALIDATION_MANIFEST_CACHE = {
            "required_front_matter": list(_DEFAULT_REQUIRED_FRONT_MATTER),
            "required_body_sections": list(_DEFAULT_REQUIRED_BODY_SECTIONS),
            "optional_body_sections": list(_DEFAULT_OPTIONAL_BODY_SECTIONS),
            "prohibited_rule_fields": sorted(_DEFAULT_PROHIBITED_RULE_FIELDS),
            "allowed_scopes": list(_DEFAULT_ALLOWED_SCOPES),
            "id_prefix_scope_map": dict(_DEFAULT_ID_PREFIX_SCOPE_MAP),
            "forbidden_path_prefixes": list(_DEFAULT_FORBIDDEN_PATH_PREFIXES),
        }
        return _VALIDATION_MANIFEST_CACHE

    text = read(manifest_path)
    parsed = parse_yaml_like(text)
    prefix_map = _parse_nested_yaml_map(text, "id_prefix_scope_map")
    forbidden = _parse_nested_yaml_list(text, "path_rules", "forbidden")
    forbidden_prefixes = [
        item.removeprefix("rules/").removesuffix("/**").split("/")[0]
        for item in forbidden
        if item.startswith("rules/")
    ]
    _VALIDATION_MANIFEST_CACHE = {
        "required_front_matter": yaml_list(parsed.get("required_front_matter"), _DEFAULT_REQUIRED_FRONT_MATTER),
        "required_body_sections": yaml_list(parsed.get("required_body_sections"), _DEFAULT_REQUIRED_BODY_SECTIONS),
        "optional_body_sections": yaml_list(parsed.get("optional_body_sections"), _DEFAULT_OPTIONAL_BODY_SECTIONS),
        "prohibited_rule_fields": yaml_list(parsed.get("prohibited_rule_fields"), sorted(_DEFAULT_PROHIBITED_RULE_FIELDS)),
        "allowed_scopes": yaml_list(parsed.get("allowed_scopes"), _DEFAULT_ALLOWED_SCOPES),
        "id_prefix_scope_map": prefix_map or dict(_DEFAULT_ID_PREFIX_SCOPE_MAP),
        "forbidden_path_prefixes": forbidden_prefixes or list(_DEFAULT_FORBIDDEN_PATH_PREFIXES),
    }
    return _VALIDATION_MANIFEST_CACHE


def required_front_matter() -> list[str]:
    return yaml_list(load_validation_manifest().get("required_front_matter"), _DEFAULT_REQUIRED_FRONT_MATTER)


def required_body_sections() -> list[str]:
    return yaml_list(load_validation_manifest().get("required_body_sections"), _DEFAULT_REQUIRED_BODY_SECTIONS)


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


def resolve_rule_store_root(scope: str, project_root: Path | None = None) -> Path:
    if scope == "toolkit":
        root = resolve_work_bundle_root()
        if root is None:
            raise ValueError("work_bundle_root_unresolved")
        return root / "rules"
    if scope == "global":
        return work_bundle_config_root() / "rules"
    if scope == "project":
        if project_root is None:
            raise ValueError("project_root_required")
        return project_root / ".work-bundle" / "rules"
    raise ValueError(f"unsupported_rule_store_scope:{scope}")


def _parse_rules_command_args(args: list[str], prog: str) -> tuple[Path, str, Path | None, list[str] | None]:
    parser = WBArgumentParser(prog=prog)
    parser.add_argument("rules_root", nargs="?")
    parser.add_argument("--scope", choices=sorted(_RULE_STORE_SCOPES))
    parser.add_argument("--project-root", help="Workspace or project root (for --scope project or toolkit boundary)")
    parser.add_argument("--workspace-root", help="Workspace container root (alias for --project-root)")
    parsed = parser.parse_args(args)
    if parsed.rules_root and parsed.scope:
        return Path(parsed.rules_root), "explicit", None, ["rules_root_and_scope_are_mutually_exclusive"]
    if parsed.workspace_root and parsed.project_root:
        ws_resolved = Path(parsed.workspace_root).expanduser().resolve()
        pr_resolved = Path(parsed.project_root).expanduser().resolve()
        if ws_resolved != pr_resolved:
            return Path("."), parsed.scope or "explicit", None, ["workspace_root_and_project_root_conflict"]
    raw_root_arg = parsed.workspace_root or parsed.project_root
    if parsed.scope:
        project_root = _resolve_project_root(raw_root_arg)
        try:
            return resolve_rule_store_root(parsed.scope, project_root), parsed.scope, project_root, None
        except ValueError as exc:
            return Path("."), parsed.scope, project_root, [str(exc)]
    if parsed.rules_root:
        return Path(parsed.rules_root), "explicit", _resolve_project_root(raw_root_arg), None
    return Path("."), "explicit", None, ["rules_root_or_scope_required"]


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


def rule_store_sources(project_root: Path | None = None) -> list[dict[str, object]]:
    resolved_project_root = project_root or Path.cwd().resolve()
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
        "rules_root": work_bundle_config_root() / "rules",
        "index_path": work_bundle_config_root() / "rules" / "index.yaml",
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
        entries.append({**raw_entry, "store_scope": store_scope, "index_path": str(index_path.resolve()),
                        "rules_root": str(rules_root.resolve()), "body_path": str(body_path)})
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


def build_effective_rule_registry(project_root: Path | None = None) -> dict[str, object]:
    failures: list[str] = []
    missing_optional: list[str] = []
    discovered: list[dict[str, str]] = []
    entries: list[dict[str, object]] = []

    for source in rule_store_sources(project_root):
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
            entries.extend(_parse_rule_index(index_path, scope, rules_root))
        except (ValueError, OSError) as exc:
            failures.append(f"{scope}:{index_path}:{exc}")
    failures.extend(dependency_failures(entries))

    return {
        "status": "passed" if not failures else "issues-found",
        "discovered": discovered,
        "missing_optional": missing_optional,
        "rules": entries,
        "failures": sorted(set(failures)),
    }


def parse_yaml_like(text: str) -> dict[str, object]:
    data: dict[str, object] = {}
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        raw = lines[index]
        if not raw.strip() or raw.startswith(" ") or ":" not in raw:
            index += 1
            continue
        key, value = raw.split(":", 1)
        key = key.strip()
        value = value.strip()
        if value == "":
            values: list[str] = []
            index += 1
            while index < len(lines) and (lines[index].startswith("  ") or not lines[index].strip()):
                item = lines[index].strip()
                if item.startswith("- "):
                    values.append(item[2:].strip().strip('"'))
                index += 1
            data[key] = values
            continue
        if value.startswith("[") and value.endswith("]"):
            data[key] = [item.strip().strip('"') for item in value[1:-1].split(",") if item.strip()]
        else:
            data[key] = value.strip('"')
        index += 1
    return data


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
    return default or []


def enforcement_from_legacy(value: object) -> str:
    raw = str(value or "must").strip().lower()
    if raw in {"warning", "should"}:
        return "should"
    return "must"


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
    body = body or {}
    lines = ["---", f"id: {rule_id}", "applies_when:"]
    lines.extend(f"  - {item}" for item in applies_when)
    lines.extend([f"enforcement: {front.get('enforcement', 'must')}", f"load: {front.get('load', 'conditional')}", "requires:"])
    if requires:
        lines.extend(f"  - {item}" for item in requires)
    else:
        lines[-1] = "requires: []"
    lines.extend(["---", "", f"# {title_from_id(rule_id)}", ""])
    sections: dict[str, list[str]] = {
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
    data = parse_yaml_like(read(path))
    if "id" not in data:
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
    front, _ = split_front_matter(read(path))
    if front is None:
        front = {}
    return {
        "id": str(front.get("id", path.stem)),
        "path": path.relative_to(root).as_posix(),
        "applies_when": yaml_list(front.get("applies_when")),
        "enforcement": str(front.get("enforcement", "")),
        "load": str(front.get("load", "")),
        "requires": yaml_list(front.get("requires")),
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
    return "\n".join(lines) + "\n"


def sync_index(root: Path) -> list[dict[str, object]]:
    entries = [index_entry(root, path) for path in markdown_rules(root)]
    write(root / "index.yaml", render_index(root, entries))
    return entries


def cmd_create_rules(args: list[str]) -> int:
    root, scope, project_root, parse_failures = _parse_rules_command_args(args, "wb.py create-rules")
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


def validate_rule_file(root: Path, path: Path) -> list[str]:
    failures: list[str] = []
    text = read(path)
    front, body = split_front_matter(text)
    rel = path.relative_to(root).as_posix()
    if front is None:
        return [f"{rel}:missing_front_matter"]
    failures.extend(f"{rel}:{failure}" for failure in metadata_shape_failures(front))
    for field in required_front_matter():
        if field not in front:
            failures.append(f"{rel}:missing_front_matter:{field}")
    for field in prohibited_rule_fields():
        if field in front:
            failures.append(f"{rel}:prohibited_front_matter:{field}")
    if front.get("enforcement") not in {"must", "should"}:
        failures.append(f"{rel}:invalid_enforcement")
    if front.get("load") not in {"always", "conditional", "manual"}:
        failures.append(f"{rel}:invalid_load")
    if not yaml_list(front.get("applies_when")):
        failures.append(f"{rel}:empty_applies_when")
    if len(text.splitlines()) >= 500:
        failures.append(f"{rel}:too_long")
    for section in required_body_sections():
        if f"## {section}" not in body:
            failures.append(f"{rel}:missing_section:{section}")
    failures.extend(validate_rule_path_placement(root, path))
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


def validate_index(root: Path, *, dependency_entries: list[dict[str, object]] | None = None) -> list[str]:
    failures: list[str] = []
    index_path = root / "index.yaml"
    if not index_path.exists():
        return ["index.yaml:missing"]
    try:
        entries = _parse_rule_index(index_path, "explicit", root)
    except (ValueError, OSError) as exc:
        return [f"index.yaml:{exc}"]
    failures.extend(f"index.yaml:{failure}" for failure in dependency_failures(entries if dependency_entries is None else dependency_entries))
    indexed = {entry["id"]: entry for entry in entries}
    bodies: dict[str, list[dict[str, object]]] = {}
    for path in markdown_rules(root):
        front, _ = split_front_matter(read(path))
        if front and front.get("id"):
            bodies.setdefault(str(front["id"]), []).append({**front, "path": path.relative_to(root).as_posix()})
    for rule_id, matching in bodies.items():
        if len(matching) > 1:
            failures.append(f"index.yaml:duplicate_body_id:{rule_id}")
        if rule_id in indexed:
            for field in INDEX_FIELDS:
                if indexed[rule_id][field] != matching[0].get(field):
                    failures.append(f"index.yaml:mirror_mismatch:{rule_id}:{field}")
    missing = sorted(set(bodies) - set(indexed))
    extra = sorted(set(indexed) - set(bodies))
    failures.extend(f"index.yaml:missing_rule:{rule_id}" for rule_id in missing)
    failures.extend(f"index.yaml:unknown_rule:{rule_id}" for rule_id in extra)
    return sorted(set(failures))


def cmd_validate_rules(args: list[str]) -> int:
    root, scope, project_root, parse_failures = _parse_rules_command_args(args, "wb.py validate-rules")
    if parse_failures:
        out({"status": "issues-found", "scope": scope, "rules_root": str(root), "failures": parse_failures})
        return 1
    if is_scoped_rules_subdirectory(root):
        out({"status": "issues-found", "scope": scope, "rules_root": str(root), "failures": [scoped_rules_root_error(root)]})
        return 1
    failures: list[str] = []
    dependency_entries = None
    if scope != "explicit":
        registry = build_effective_rule_registry(project_root)
        failures.extend(registry["failures"])
        dependency_entries = registry["rules"]
    if list(root.glob("**/*.mdc")):
        failures.append("generated_mdc_present")
    legacy_yaml = [path.relative_to(root).as_posix() for path in root.glob("**/*.yaml") if path.name != "index.yaml"]
    if legacy_yaml:
        failures.extend(f"legacy_yaml_rule:{path}" for path in legacy_yaml)
    for path in markdown_rules(root):
        failures.extend(validate_rule_file(root, path))
    failures.extend(validate_no_scoped_indexes(root))
    failures.extend(validate_index(root, dependency_entries=dependency_entries))
    out({"status": "passed" if not failures else "issues-found", "scope": scope, "rules_root": str(root.resolve()), "failures": failures})
    return 0 if not failures else 1
