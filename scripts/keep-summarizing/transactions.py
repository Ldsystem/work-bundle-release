"""One declared record effect; Markdown authority precedes disposable projections.

Requests contain effect, kind, knowledge-relative path, expected_digest (null for
create, sha256:<hex> otherwise), complete record front matter, and body. No agent
reasoning or acceptance fields are inputs. Semantic decisions remain with callers.
"""

from __future__ import annotations

import tempfile
import copy
from urllib.parse import urlsplit

from core import *
from indexes import open_question_files, rebuild_indexes, v3_note_issues
from references import validate_note_schema, validate_new_reference, convert_legacy_reference, protected_file, workspace_root

EFFECTS = {"create", "update", "transition", "supersede", "deprecate"}
REQUEST_FIELDS = {"effect", "kind", "path", "expected_digest", "record", "body"}
NOTE_FIELDS = {
    "id", "title", "lifecycle_stage", "perspective", "status", "source_type", "summary",
    "tags", "created_at", "updated_at", "evidence", "related_notes", "supersedes",
    "superseded_by", "owner", "visibility", "sensitivity", "embedding",
}
QUESTION_FIELDS = {
    "id", "title", "perspective", "status", "created_at", "updated_at", "source_note_ids",
    "trigger_terms", "resolved_at", "resolved_by_note_id", "resolution_summary",
}


class KnowledgeError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def require(condition: bool, code: str, message: str) -> None:
    if not condition:
        raise KnowledgeError(code, message)


def content_digest(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(content).hexdigest()


def record_path(root: Path, kind: str, relative: object, record: dict) -> Path:
    require(isinstance(relative, str), "KS_INVALID_PATH", "path must be knowledge-relative")
    rel = Path(relative)
    category = "notes" if kind == "note" else "open-questions"
    require(
        not rel.is_absolute() and ".." not in rel.parts and rel.as_posix() == relative
        and rel.parent.as_posix() == f"{category}/{record.get('perspective')}"
        and rel.suffix == ".md" and rel.name != "index.md"
        and re.fullmatch(r"[a-z0-9][a-z0-9._-]*\.md", rel.name) is not None,
        "KS_INVALID_PATH", "path must name one canonical record in its leaf perspective",
    )
    path = root / rel
    require(is_relative_to(path, root) and not any(parent.is_symlink() for parent in [path, *path.parents] if parent != root),
            "KS_INVALID_PATH", "canonical path must not traverse symlinks")
    return path


def validate_record(root: Path, path: Path, kind: str, record: dict, body: str, *, old: dict | None = None, catalog=None) -> None:
    fields = NOTE_FIELDS if kind == "note" else QUESTION_FIELDS
    require(fields <= record.keys() and set(record) <= fields | ({"source", "schema_version"} if kind == "note" else set()),
            "KS_INVALID_RECORD", "complete contract front matter is required; unknown fields are not accepted")
    for key in ("id", "title", "perspective", "status", "created_at", "updated_at"):
        require(isinstance(record[key], str) and bool(record[key].strip()), "KS_INVALID_RECORD", f"{key} must be a nonempty string")
    require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", record["id"]) is not None,
            "KS_INVALID_RECORD", "id must be a stable identifier")
    for key in ("created_at", "updated_at"):
        try:
            dt.date.fromisoformat(record[key])
        except ValueError as exc:
            raise KnowledgeError("KS_INVALID_RECORD", f"{key} must be an ISO date") from exc
    require(record["updated_at"] >= record["created_at"], "KS_INVALID_RECORD", "updated_at must not precede created_at")
    try:
        if old is not None and old.get("perspective") == record["perspective"] and record["perspective"] in readable_perspectives(root):
            pass  # Existing writers permit retaining historical fields on replacement.
        elif catalog is not None:
            require(record["perspective"] in catalog.leaves, "KS_INVALID_RECORD", "target must be a current catalog leaf")
        else:
            validate_leaf_perspective(record["perspective"], root)
    except SystemExit as exc:
        raise KnowledgeError("KS_INVALID_RECORD", str(exc)) from exc
    require(isinstance(body, str) and bool(body.strip()), "KS_INVALID_RECORD", "body must be nonempty Markdown")
    list_fields = ("tags", "related_notes", "supersedes", "superseded_by") if kind == "note" else ("source_note_ids", "trigger_terms")
    for key in list_fields:
        require(isinstance(record[key], list) and all(isinstance(item, str) and item.strip() for item in record[key]),
                "KS_INVALID_RECORD", f"{key} must be a list of strings")
    if kind == "note":
        try:
            if record.get("schema_version", 1) == 2:
                validate_note_schema(record)
        except ValueError as exc:
            raise KnowledgeError("KS_INVALID_RECORD", str(exc)) from exc
        issues = v3_note_issues(root, path, record, catalog=catalog)
        require(not issues, "KS_INVALID_RECORD", "; ".join(issues))
        require(record["status"] in project_config(root)["statuses"], "KS_INVALID_RECORD", "status is outside project configuration")
        require(record["owner"] == "keep-summarizing" and record["visibility"] == "private"
                and isinstance(record["sensitivity"], str) and record["sensitivity"] in DEFAULT_SENSITIVITIES,
                "KS_INVALID_RECORD", "invalid owner, visibility, or sensitivity")
        require(isinstance(record["summary"], str), "KS_INVALID_RECORD", "summary must be a string")
        embedding = record["embedding"]
        require(isinstance(embedding, dict) and set(embedding) == {"include", "chunk_strategy"}
                and isinstance(embedding["include"], bool) and embedding["chunk_strategy"] == "heading",
                "KS_INVALID_RECORD", "embedding must use the heading contract")
        require(isinstance(record["evidence"], list), "KS_INVALID_RECORD", "evidence must be a list")
        if "source" in record:
            source = record["source"]
            require(isinstance(source, dict) and set(source) == {"type", "refs"}
                    and source["type"] == "curated" and isinstance(source["refs"], list)
                    and all(isinstance(ref, str) for ref in source["refs"]),
                    "KS_INVALID_RECORD", "source must use the curated source/ref contract")
        if record["status"] == "confirmed":
            require(bool(record["evidence"]), "KS_INVALID_RECORD", "confirmed note requires front matter evidence")
    else:
        require(bool(record["trigger_terms"]), "KS_INVALID_RECORD", "trigger_terms must be a nonempty list of nonempty strings")
        require(record["status"] in QUESTION_STATUSES, "KS_INVALID_RECORD", "invalid open-question status")
        for key in ("resolved_at", "resolved_by_note_id", "resolution_summary"):
            require(record[key] is None or isinstance(record[key], str), "KS_INVALID_RECORD", f"{key} must be a string or null")
        if record["status"] == "resolved":
            require(bool(record["resolved_at"]) and bool(record["resolution_summary"]),
                    "KS_INVALID_RECORD", "resolved question requires a date and resolution summary")
            try:
                dt.date.fromisoformat(record["resolved_at"])
            except ValueError as exc:
                raise KnowledgeError("KS_INVALID_RECORD", "resolved_at must be an ISO date") from exc


def canonical_catalog(root: Path) -> dict[str, list[Path]]:
    catalog: dict[str, list[Path]] = {}
    paths = sorted((root / "notes").glob("**/*.md")) + open_question_files(root)
    for path in paths:
        require(is_relative_to(path, root) and not path.is_symlink(), "KS_INVALID_PATH", "record candidate escapes canonical store")
        record, _ = read_front_matter(path)
        if isinstance(record.get("id"), str):
            catalog.setdefault(record["id"], []).append(path)
    return catalog


def validate_links(root: Path, path: Path, kind: str, record: dict, body: str, catalog: dict, old: dict | None = None,
                   *, future=None, affected=None, reference_validator=None) -> None:
    future = future or {}
    def note_reference(value: str) -> None:
        if affected is not None and (not isinstance(value, str) or not value.startswith("notes/")
                                     or (root / value).resolve() not in affected):
            return
        matches = catalog.get(value, [])
        if not matches and value.startswith("notes/"):
            candidate = root / value
            if ".." not in Path(value).parts and is_relative_to(candidate, root) and (
                    candidate in future or candidate.is_file()):
                proposed = future.get(candidate)
                require(candidate not in future or proposed is not None, "KS_INVALID_LINK", f"removed note reference: {value}")
                linked = proposed[0] if proposed is not None else read_front_matter(candidate)[0]
                matches = catalog.get(linked.get("id"), [])
                require(matches == [candidate], "KS_INVALID_LINK", f"noncanonical note reference: {value}")
        require(len(matches) == 1 and matches[0] != path
                and matches[0].relative_to(root).parts[0] == "notes",
                "KS_INVALID_LINK", f"missing, ambiguous, or self note reference: {value}")

    keys = ("related_notes", "supersedes", "superseded_by") if kind == "note" else ("source_note_ids",)
    for key in keys:
        values = record.get(key, [])
        if affected is not None and not isinstance(values, list):
            continue
        for value in values:
            note_reference(value)
    if kind == "open-question" and record.get("resolved_by_note_id"):
        note_reference(record["resolved_by_note_id"])
    if kind == "note" and future:
        for evidence in record.get("evidence", []):
            if not isinstance(evidence, dict) or not isinstance(evidence.get("path"), str):
                continue
            value = evidence["path"]
            anchor = root if evidence.get("type") == "source_note" and value.startswith("notes/") else workspace_root(root)
            target = (anchor / value).resolve()
            require(target not in future or future[target] is not None,
                    "KS_INVALID_LINK", "removed evidence target requires an explicit equivalent ID reference: " + value)
    if kind == "note" and affected is None:
        retained = list((old or {}).get("evidence", []))
        for evidence in record["evidence"]:
            if evidence in retained:
                retained.remove(evidence)
                continue
            try:
                if reference_validator is not None and "id" in evidence:
                    reference_validator(evidence)
                else:
                    validate_new_reference(root, evidence)
            except ValueError as exc:
                raise KnowledgeError("KS_INVALID_LINK", str(exc)) from exc
    for target in re.findall(r"\[[^\]]+\]\(([^)#]*)(?:#[^)]+)?\)", body):
        if not target or urlsplit(target).scheme or target.startswith("?"):
            continue
        target = target.removeprefix("<").removesuffix(">")
        linked = path.parent / target
        if affected is not None and linked.resolve() not in affected:
            continue
        exists = future[linked.resolve()] is not None if linked.resolve() in future else linked.is_file()
        require(is_relative_to(linked, root) and (linked.resolve() == path.resolve() or exists),
                "KS_INVALID_LINK", f"broken or escaping Markdown link: {target}")


def validate_effect(effect: str, kind: str, old: dict | None, record: dict) -> None:
    require(kind == "note", "KS_INVALID_REQUEST", "knowledge mutations own durable notes")
    status = record["status"]
    if effect == "create":
        require(status not in {"superseded", "deprecated"}, "KS_INVALID_TRANSITION", "invalid initial state")
        return
    require(old is not None and isinstance(old.get("status"), str)
            and old["status"] in DEFAULT_STATUSES,
            "KS_INVALID_TRANSITION", "current canonical state is invalid")
    for key in ("id", "created_at", "perspective"):
        require(old.get(key) == record[key], "KS_IDENTITY_CONFLICT", f"{key} is immutable in a one-record replacement")
    old_status = old["status"]
    valid = (
        (effect == "update" and status == old_status)
        or (effect == "transition" and kind == "note" and status != old_status and status not in {"superseded", "deprecated"})
        or (effect == "supersede" and kind == "note" and status == "superseded" and old_status != status)
        or (effect == "deprecate" and kind == "note" and status == "deprecated" and old_status != status)
    )
    require(valid, "KS_INVALID_TRANSITION", "effect does not match the current and target state")
    if kind == "note":
        if status != old_status and status in AUTHORITY_STATUSES:
            require(bool(record["evidence"]), "KS_INVALID_TRANSITION", "promotion requires front matter evidence")
        if effect in {"supersede", "deprecate"}:
            require(bool(record["superseded_by"]), "KS_INVALID_LINK", "replacement reference is required")


def rebuild_projections(root: Path, project: str) -> dict:
    return rebuild_indexes(root, project)


def mutate_record(root: Path, project: str, request: dict, *, dry_run: bool = False) -> dict:
    root = root.resolve()
    require(isinstance(request, dict) and set(request) == REQUEST_FIELDS,
            "KS_INVALID_REQUEST", "request must contain only effect, kind, path, expected_digest, record, body")
    effect, kind, record, body = (request[key] for key in ("effect", "kind", "record", "body"))
    require(isinstance(effect, str) and effect in EFFECTS and kind == "note"
            and isinstance(record, dict), "KS_INVALID_REQUEST", "invalid effect, kind, or record")
    path = record_path(root, kind, request["path"], record)
    old_bytes = path.read_bytes() if path.is_file() else None
    old = parse_front_matter(old_bytes.decode("utf-8"))[0] if old_bytes is not None else None
    if effect == "create":
        require(request["expected_digest"] is None and not path.exists(), "KS_COLLISION", "create requires an absent path and null digest")
    else:
        require(old_bytes is not None, "KS_RECORD_NOT_FOUND", "canonical record does not exist")
        require(request["expected_digest"] == content_digest(old_bytes), "KS_STALE_DIGEST", "expected digest differs from canonical bytes")
    if kind == "note":
        old_version = (old or {}).get("schema_version", 1)
        require(type(old_version) is int and old_version in {1, 2},
                "KS_INVALID_RECORD", "unsupported existing note schema version")
        supplied_version = record.get("schema_version", 2)
        require(type(supplied_version) is int and supplied_version == 2,
                "KS_INVALID_RECORD", "current writes require schema_version 2")
        record = copy.deepcopy(record)
        record["schema_version"] = 2
    validate_record(root, path, kind, record, body, old=old)
    validate_effect(effect, kind, old, record)
    catalog = canonical_catalog(root)
    require(not any(candidate != path for candidate in catalog.get(record["id"], [])), "KS_COLLISION", "record id already exists at another path")
    validate_links(root, path, kind, record, body, catalog, old)
    try:
        rendered = "---\n" + yaml.safe_dump(record, sort_keys=False, allow_unicode=True) + "---\n" + body
        require(parse_front_matter(rendered) == (record, body), "KS_INVALID_RECORD", "rendered record does not round-trip")
    except (yaml.YAMLError, TypeError, ValueError) as exc:
        raise KnowledgeError("KS_INVALID_RECORD", "record cannot be serialized losslessly") from exc
    result = {
        "effect": effect, "kind": kind, "path": request["path"], "id": record["id"],
        "old_status": old.get("status") if old else None, "status": record["status"],
        "digest": content_digest(rendered.encode("utf-8")),
        "canonical_status": "unchanged", "projection_status": "not-run", "dry_run": dry_run,
        "knowledge_language": redacted_knowledge_language(root),
    }
    if dry_run:
        return result
    path.parent.mkdir(parents=True, exist_ok=True)
    sibling = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False) as staged:
            sibling = Path(staged.name)
            staged.write(rendered)
            staged.flush()
            os.fsync(staged.fileno())
        require(parse_front_matter(sibling.read_bytes().decode("utf-8")) == (record, body),
                "KS_INVALID_RECORD", "staged sibling does not round-trip")
        current = path.read_bytes() if path.is_file() else None
        require(current == old_bytes and (old_bytes is not None or not path.exists()),
                "KS_STALE_DIGEST", "canonical bytes changed while staging")
        os.replace(sibling, path)
        result["canonical_status"] = "replaced"
    except OSError as exc:
        raise KnowledgeError("KS_WRITE_FAILED", str(exc)) from exc
    finally:
        if sibling is not None:
            sibling.unlink(missing_ok=True)
    try:
        projections = rebuild_projections(root, project)
        result["projections"] = projections
        vector = projections.get("vector_status", {})
        if vector.get("status") != "rebuilt":
            raise RuntimeError(vector.get("reason") or "vector projection was not rebuilt")
        result["projection_status"] = "rebuilt"
    except Exception as exc:
        result.update(projection_status="stale", code="KS_PROJECTION_STALE", projection_error=str(exc),
                      rebuild_command=["scripts/ks.py", "index", "--project", project, "--knowledge-root", str(root)])
    return result


_SAFE_KS_CODE_RE = re.compile(r"^(?:KS|WB)_[A-Z0-9_]{1,60}$")


def _report_safe_ks_code(code: object) -> None:
    if isinstance(code, str) and _SAFE_KS_CODE_RE.fullmatch(code):
        report_failure(code=code, code_safe=True)


def cmd_mutate_knowledge(args: argparse.Namespace, *, kind: str | None = None, effects: set[str] | None = None) -> None:
    try:
        request = yaml.load(Path(args.request_file).read_text(encoding="utf-8"), Loader=KnowledgeLoader)
        require(isinstance(request, dict), "KS_INVALID_REQUEST", "request must be a mapping")
        require(kind is None or request.get("kind") == kind, "KS_INVALID_REQUEST", "command does not own this record kind")
        require(effects is None or (isinstance(request.get("effect"), str) and request["effect"] in effects),
                "KS_INVALID_REQUEST", "command does not own this effect")
        slug, root = resolve_project_and_dir(args)
        result = mutate_record(root, slug, request, dry_run=args.dry_run)
    except (KnowledgeError, PerspectiveCatalogError, yaml.YAMLError, ValueError, OSError) as exc:
        code = getattr(exc, "code", "KS_INVALID_REQUEST")
        _report_safe_ks_code(code)
        print(json.dumps({"code": code, "error": str(exc), "canonical_status": "unchanged",
                          **({"details": exc.details} if isinstance(exc, PerspectiveCatalogError) else {})}, ensure_ascii=False))
        raise SystemExit(2) from exc
    print(json.dumps(result, ensure_ascii=False))
    if result["projection_status"] == "stale":
        _report_safe_ks_code(result.get("code", "KS_PROJECTION_STALE"))
        raise SystemExit(1)


def migrate_note_references(root: Path, project: str, relative: str, expected_digest: str, *, dry_run: bool = False) -> dict:
    """A selected note is fully convertible or entirely unchanged."""
    root = root.resolve()
    target = root / relative
    require(isinstance(relative, str) and relative.startswith("notes/") and Path(relative).suffix == ".md"
            and protected_file(root, relative) is not None, "KS_INVALID_PATH", "invalid selected note path")
    original = target.read_bytes()
    require(content_digest(original) == expected_digest, "KS_STALE_DIGEST", "expected digest differs from canonical bytes")
    record, body = parse_front_matter(original.decode("utf-8"))
    require(record_path(root, "note", relative, record) == target, "KS_INVALID_PATH", "selected note is noncanonical")
    require(type(record.get("schema_version", 1)) is int and record.get("schema_version", 1) in {1, 2},
            "KS_INVALID_RECORD", "unsupported note version")
    converted, unresolved, candidates = [], [], []
    for index, evidence in enumerate(record.get("evidence", [])):
        try:
            reference, code = convert_legacy_reference(root, evidence)
        except (KeyError, TypeError, ValueError):
            reference, code = None, "KS_REFERENCE_SHAPE"
        if code:
            unresolved.append({"index": index, "code": code})
        else:
            converted.append(reference)
            if reference != evidence:
                candidates.append({"index": index, "reference": reference})
    if unresolved:
        return {"path": relative, "canonical_status": "unchanged", "projection_status": "not-run",
                "dry_run": dry_run, "convertible": candidates[:20], "unresolved": unresolved[:20],
                "unresolved_count": len(unresolved)}
    record = copy.deepcopy(record)
    record.update(schema_version=2, evidence=converted)
    outcome = mutate_record(root, project, {"effect": "update", "kind": "note", "path": relative,
                            "expected_digest": expected_digest, "record": record, "body": body}, dry_run=dry_run)
    outcome.update(convertible=candidates[:20], unresolved=[], unresolved_count=0)
    return outcome


def cmd_migrate_references(args: argparse.Namespace) -> None:
    try:
        slug, root = resolve_project_and_dir(args)
        result = migrate_note_references(root, slug, args.note,
                                        args.expected_digest, dry_run=args.dry_run)
    except (KnowledgeError, PerspectiveCatalogError, yaml.YAMLError, ValueError, OSError) as exc:
        code = getattr(exc, "code", "KS_INVALID_REQUEST")
        _report_safe_ks_code(code)
        print(json.dumps({"code": code, "error": str(exc), "canonical_status": "unchanged",
                          **({"details": exc.details} if isinstance(exc, PerspectiveCatalogError) else {})}))
        raise SystemExit(2) from exc
    print(json.dumps(result, ensure_ascii=False))
    if result.get("unresolved_count"):
        _report_safe_ks_code("KS_REFERENCE_UNRESOLVED")
        raise SystemExit(1)
    if result["projection_status"] == "stale":
        _report_safe_ks_code(result.get("code", "KS_PROJECTION_STALE"))
        raise SystemExit(1)
