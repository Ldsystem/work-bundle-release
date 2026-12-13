"""Schema-owned current specification-family adapter."""
from __future__ import annotations

from core import *
from core import _infrastructure
from bounded_closure import require_orchestration_admission, resolve_working_workspace
from artifact_presentation import retain_fields
from artifact_store import (
    ArtifactError, CURRENT_CATALOG_PATH as CATALOG_PATH, _fail, _scan_candidates,
    atomic_write_bytes,
    artifact_locations, canonical_artifact_path, family_policy, family_variants, load_catalog, parse_markdown_artifact,
    read_artifact, read_markdown_artifact, rebuild_index, serialize_markdown_mapping, transition_artifact,
    select_artifact_policy, serialize_artifact, validate_artifact, write_artifact,
)
from flow_specs import read_source, semantic_input, validate_specification

FAMILY = "specification"
QUALIFICATION_STATUSES = {"draft", "verified", "superseded"}
QUALIFICATION_TRANSITIONS = {
    "draft": {"verified", "superseded"},
    "verified": {"draft", "superseded"},
    "superseded": set(),
}
STRUCTURAL_INPUT_FIELDS = {
    "artifact_type", "schema_version", "id", "title", "status", "date_created",
    "last_updated", "purpose", "component", "version",
}


def _anchors(args: argparse.Namespace) -> dict[str, Path]:
    return {"workspace_root": resolve_workspace_root(args)}


def _policy() -> dict[str, object]:
    return family_policy(load_catalog(CATALOG_PATH), FAMILY)


def _creation_date(data: dict[str, object], today: str) -> str:
    value = data.get("date_created")
    if isinstance(value, str):
        try:
            if dt.date.fromisoformat(value).isoformat() == value:
                return value
        except ValueError:
            pass
    return today


def _path(args: argparse.Namespace, identity: str, state: str) -> Path:
    return canonical_artifact_path(_policy(), _anchors(args), identity=identity, state=state)


def _located(
    args: argparse.Namespace, identity: str, *, anchors: dict[str, Path] | None = None,
) -> tuple[str, Path]:
    anchors = _anchors(args) if anchors is None else anchors
    policy = _policy()
    candidates = [(item["state"], item["path"]) for item in artifact_locations(policy, anchors, identity=identity)]
    existing = [(state, path) for state, path in candidates if path.is_file()]
    if len(existing) > 1:
        raise SystemExit(f"Specification canonical identity collision: {identity}")
    if not existing:
        raise SystemExit(f"Specification not found at canonical location: {identity}")
    return existing[0]


def _row(
    args: argparse.Namespace, data: dict[str, object], *, path: Path | None = None,
    anchors: dict[str, Path],
) -> dict[str, object]:
    identity = str(data["id"])
    if path is None:
        _state, path = _located(args, identity, anchors=anchors)
    return {
        "type": "spec", "id": identity, "title": data["title"],
        "status": data["status"], "path": path.resolve().relative_to(anchors["workspace_root"]).as_posix(),
        "purpose": data["purpose"], "component": data["component"],
        "created_at": data["date_created"], "updated_at": data["last_updated"],
    }


def index_specs(args: argparse.Namespace) -> list[dict[str, object]]:
    anchors = _anchors(args)
    try:
        result = rebuild_index(CATALOG_PATH, FAMILY, anchors)
    except ArtifactError as error:
        print(json.dumps({"family": FAMILY, "index_effect": "stale",
                          "index_diagnostics": error.diagnostics,
                          "index_diagnostic_count": error.diagnostic_count}, sort_keys=True), file=sys.stderr)
        policy = _policy()
        observations = _scan_candidates(CATALOG_PATH, policy, anchors, policy["index"]["source_states"])
        return sorted([_row(args, item["data"], path=item["path"], anchors=anchors)
                       for item in observations if "diagnostic" not in item],
                      key=lambda row: str(row["id"]))
    else:
        raw_rows = [json.loads(line) for line in Path(str(result["path"])).read_text(encoding="utf-8").splitlines() if line.strip()]
    return [_row(args, row, anchors=anchors) for row in raw_rows]


def cmd_index_specs(args: argparse.Namespace) -> None:
    result = rebuild_index(CATALOG_PATH, FAMILY, _anchors(args))
    print(f"indexed {result['count']} specs")


def _semantic_input(path: str | Path) -> tuple[dict[str, object], str, int]:
    return semantic_input(path, STRUCTURAL_INPUT_FIELDS, "Specification")


def _next_identity(args: argparse.Namespace) -> str:
    date = now_date().replace("-", "")
    number = 1
    while any(item["path"].exists() for item in artifact_locations(
            _policy(), _anchors(args), identity=f"spec-{date}-{number:03d}")):
        number += 1
    return f"spec-{date}-{number:03d}"


def cmd_write_spec(args: argparse.Namespace) -> None:
    if getattr(args, "filename", None):
        raise SystemExit("Specification filename override is not supported by the canonical family")
    if args.status not in QUALIFICATION_STATUSES:
        raise SystemExit(f"Invalid spec qualification status: {args.status}")
    identity = args.id or _next_identity(args)
    root = resolve_workspace_root(args)
    authority = resolve_working_workspace(root)
    if authority is not None:
        require_orchestration_admission(authority, operation="ordinary_new", flow_id=identity)
    semantic, _body, version = _semantic_input(args.content_file)
    paths = [item for item in artifact_locations(_policy(), _anchors(args), identity=identity,
                                                        states=["active"]) if item["path"].exists()]
    if len(paths) > 1:
        raise SystemExit(f"Specification canonical identity collision: {identity}")
    existing = None
    if paths:
        if paths[0]["policy"]["representation"] != "yaml":
            _fail(
                f"Active Markdown specification {identity} cannot be mutated in place; convert it to canonical YAML via orch.py convert-flow-artifacts first",
                code="artifact.markdown-retired",
            )
        try:
            existing = read_source(paths[0]["path"], representation=paths[0]["policy"]["representation"])[0]
        except ArtifactError:
            existing = {}
    if existing is not None and args.status != "draft":
        raise SystemExit("Specification content updates must return the specification to draft")
    if existing is not None and existing.get("status") == "superseded":
        raise SystemExit("Superseded specification content cannot be changed")
    today = now_date()
    data = {
        **retain_fields(existing, semantic), "artifact_type": FAMILY, "schema_version": version, "id": identity,
        "title": args.title, "status": args.status,
        "date_created": _creation_date(existing or {}, today),
        "last_updated": today, "purpose": args.purpose, "component": args.component,
        "version": args.version,
    }
    if "project" not in data:
        existing_project = existing.get("project") if isinstance(existing, dict) else None
        if isinstance(existing_project, str) and existing_project.strip():
            data["project"] = existing_project
        else:
            data["project"] = str(_infrastructure.load_workspace_metadata(root)["workspace"]["slug"])
    primary_policy = family_variants(_policy())[0]
    validate_artifact(primary_policy, data, catalog_path=CATALOG_PATH)
    validate_specification(data)
    result = write_artifact(CATALOG_PATH, FAMILY, _anchors(args), data, state="active", body=None)
    if result["index_effect"] == "stale":
        print(json.dumps(result, sort_keys=True), file=sys.stderr)
    print(rel(Path(str(result["path"])), args))


def cmd_list_specs(args: argparse.Namespace) -> None:
    for row in index_specs(args):
        if args.status and row.get("status") != args.status:
            continue
        print(json.dumps(row, ensure_ascii=False))


def replace_front_matter_value(path: Path, key: str, value: str) -> None:
    data, body = read_source(path)
    data[key] = value
    for timestamp in ("last_updated", "updated_at"):
        if timestamp in data:
            data[timestamp] = now_date()
    if data.get("artifact_type") != FAMILY:
        atomic_write_bytes(path, serialize_markdown_mapping(data, body))
        return
    selected = select_artifact_policy(_policy(), data, catalog_path=CATALOG_PATH)
    validate_artifact(selected, data, catalog_path=CATALOG_PATH)
    validate_specification(data)
    atomic_write_bytes(path, serialize_artifact(selected, data, body))


def _rebuild_after_transition(args: argparse.Namespace, identity: str, *, effect: str = "moved") -> None:
    try:
        rebuild_index(CATALOG_PATH, FAMILY, _anchors(args))
    except (OSError, SystemExit) as exc:
        raise SystemExit(
            f"Specification {identity} {effect} but index rebuild failed (partial effect): {exc}"
        ) from exc


def cmd_set_spec_status(args: argparse.Namespace) -> None:
    if args.status == "archived":
        _archive_specification(args, args.id)
        print(args.id)
        return
    if args.status not in QUALIFICATION_STATUSES:
        raise SystemExit(f"Invalid spec qualification status: {args.status}")
    state, _current_path = _located(args, args.id)
    if state == "archived":
        if args.status != "superseded":
            raise SystemExit("Archived specification only permits explicit superseded metadata; content and requalification remain closed")
        _supersede_archived_specification(args)
        print(args.id)
        return
    current = read_artifact(CATALOG_PATH, FAMILY, _anchors(args), identity=args.id, state="active")
    if current["representation"] != "yaml":
        _fail(
            f"Active Markdown specification {args.id} cannot be mutated in place; convert it to canonical YAML via orch.py convert-flow-artifacts first",
            code="artifact.markdown-retired",
        )
    data = dict(current["data"])
    validate_specification(data)
    if data["status"] == args.status:
        print(args.id)
        return
    if args.status not in QUALIFICATION_TRANSITIONS.get(str(data["status"]), set()):
        raise SystemExit(
            f"Invalid specification qualification transition: {data['status']} -> {args.status}"
        )
    data["status"] = args.status
    data["last_updated"] = now_date()
    if data.get("schema_version") == 2:
        data["schema_version"] = 3
    write_artifact(CATALOG_PATH, FAMILY, _anchors(args), data, state="active", body=None)
    print(args.id)


def _archive_specification(args: argparse.Namespace, spec_id: str) -> Path:
    state, path = _located(args, spec_id)
    if state == "archived":
        return path
    current = read_artifact(CATALOG_PATH, FAMILY, _anchors(args), identity=spec_id, state="active")
    if current["data"]["status"] == "draft":
        raise SystemExit(
            f"Specification {spec_id} is draft; declare superseded for retired intent, "
            "or qualify the completed specification before direct archive. No outcome was inferred."
        )
    from task_plans import associated_task_plans, preflight_archive, archive_record
    from outlines import _require_no_active_specification_consumer
    from plans import _raise_finalization_partial
    root = resolve_workspace_root(args)
    plans = associated_task_plans(root, spec_id, states=("active",))
    # Preflight the complete small archive set before moving the first plan.
    if any(item["path"].exists() for item in artifact_locations(_policy(), _anchors(args), identity=spec_id,
                                                               states=["archived"])):
        raise SystemExit("Specification archive destination already exists")
    for record in plans:
        preflight_archive(root, record)
    _require_no_active_specification_consumer(root, spec_id,
                                             closing_task_plans={record["data"]["id"] for record in plans})
    completed = []
    for record in plans:
        operation = {"operation": "artifact-transition", "family": "task-plan", "identity": record["data"]["id"]}
        try:
            moved = archive_record(root, record)
            if moved["index_effect"] == "stale":
                print(json.dumps(moved, sort_keys=True), file=sys.stderr)
        except (Exception, SystemExit) as error:
            _raise_finalization_partial(completed, operation, error)
        completed.append(operation)
    try:
        result = transition_artifact(CATALOG_PATH, FAMILY, _anchors(args), identity=spec_id, current_state="active", target_state="archived")
    except (Exception, SystemExit) as error:
        if completed:
            _raise_finalization_partial(completed, {"operation": "artifact-transition", "family": FAMILY, "identity": spec_id}, error)
        raise
    _rebuild_after_transition(args, spec_id)
    return Path(str(result["path"]))


def _supersede_archived_specification(args: argparse.Namespace) -> None:
    """Record the caller's terminal metadata without reopening archived content."""
    current = read_artifact(CATALOG_PATH, FAMILY, _anchors(args), identity=args.id, state="archived")
    path = Path(current["path"])
    if current["data"]["status"] == "superseded":
        _rebuild_after_transition(args, args.id, effect="updated")
        return
    original = path.read_bytes()
    if current["representation"] == "yaml":
        data = dict(current["data"])
        data.update(status="superseded", last_updated=now_date())
        selected = select_artifact_policy(_policy(), data, catalog_path=CATALOG_PATH)
        validate_artifact(selected, data, catalog_path=CATALOG_PATH)
        validate_specification(data)
        if path.read_bytes() != original:
            raise SystemExit("Archived specification changed before supersession")
        content = serialize_artifact(selected, data)
        atomic_write_bytes(path, content)
        if path.read_bytes() != content:
            raise SystemExit("Specification status updated but integrity check failed (partial effect)")
        _rebuild_after_transition(args, args.id, effect="updated")
        return
    data, body = parse_markdown_artifact(original.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n"), source=str(path))
    if data != current["data"] or body != current["body"]:
        raise SystemExit("Archived specification changed before supersession")
    data.update(status="superseded", last_updated=now_date())
    # Preserve the complete raw body, including CRLF and trailing whitespace.
    lines = original.splitlines(keepends=True)
    boundary = next(index for index, line in enumerate(lines[1:], 1)
                    if line in {b"---\n", b"---\r\n", b"---\r"})
    content = serialize_markdown_mapping(data, "") + b"".join(lines[boundary + 1:])
    staged, _body = parse_markdown_artifact(content.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n"), source=str(path))
    validate_artifact(_policy(), staged, catalog_path=CATALOG_PATH)
    if path.read_bytes() != original:
        raise SystemExit("Archived specification changed before supersession")
    atomic_write_bytes(path, content)
    if path.read_bytes() != content:
        raise SystemExit("Specification status updated but integrity check failed (partial effect)")
    _rebuild_after_transition(args, args.id, effect="updated")
