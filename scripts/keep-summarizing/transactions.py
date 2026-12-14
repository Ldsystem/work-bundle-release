"""One declared record effect; Markdown authority precedes disposable projections.

Requests contain effect, kind, knowledge-relative path, expected_digest (null for
create, sha256:<hex> otherwise), complete record front matter, and body. No agent
reasoning or acceptance fields are inputs. Semantic decisions remain with callers.
"""

from __future__ import annotations

import copy
import tempfile
from urllib.parse import urlsplit

from core import *
from indexes import note_markdown_files, open_question_files, rebuild_indexes, v3_note_issues
from references import (
    convert_legacy_reference,
    protected_file,
    requires_reference_migration,
    validate_new_reference,
    validate_note_schema,
    workspace_root,
)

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
BACKFILL_EMPTY_LIST_FIELDS = ("tags", "evidence", "related_notes", "supersedes", "superseded_by")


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
        sv = record.get("schema_version", 1)
        try:
            if type(sv) is int and sv in {2, 3}:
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
        if sv == 3:
            require(
                isinstance(embedding, dict)
                and set(embedding) == {"include"}
                and isinstance(embedding["include"], bool),
                "KS_INVALID_RECORD",
                "embedding must contain only boolean include for schema_version 3",
            )
        else:
            require(
                isinstance(embedding, dict)
                and isinstance(embedding.get("include"), bool)
                and (
                    set(embedding) == {"include"}
                    or (set(embedding) == {"include", "chunk_strategy"} and embedding["chunk_strategy"] == "heading")
                ),
                "KS_INVALID_RECORD",
                "embedding must use the supported embedding contract",
            )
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
    paths = note_markdown_files(root) + open_question_files(root)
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
        if effect == "supersede":
            require(bool(record["superseded_by"]), "KS_INVALID_LINK", "replacement reference is required")


def rebuild_projections(root: Path, project: str) -> dict:
    return rebuild_indexes(root, project)


def _stage_and_replace(path: Path, rendered: str, record: dict, body: str, old_bytes: bytes | None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    sibling = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as staged:
            sibling = Path(staged.name)
            staged.write(rendered)
            staged.flush()
            os.fsync(staged.fileno())
        require(
            parse_front_matter(sibling.read_bytes().decode("utf-8")) == (record, body),
            "KS_INVALID_RECORD",
            "staged sibling does not round-trip",
        )
        current = path.read_bytes() if path.is_file() else None
        require(
            current == old_bytes and (old_bytes is not None or not path.exists()),
            "KS_STALE_DIGEST",
            "canonical bytes changed while staging",
        )
        os.replace(sibling, path)
    except OSError as exc:
        raise KnowledgeError("KS_WRITE_FAILED", str(exc)) from exc
    finally:
        if sibling is not None:
            sibling.unlink(missing_ok=True)


def _apply_projection_rebuild(result: dict, root: Path, project: str) -> None:
    try:
        projections = rebuild_projections(root, project)
        result["projections"] = projections
        vector = projections.get("vector_status", {})
        if vector.get("status") != "rebuilt":
            raise RuntimeError(vector.get("reason") or "vector projection was not rebuilt")
        result["projection_status"] = "rebuilt"
    except Exception as exc:
        result.update(
            projection_status="stale",
            code="KS_PROJECTION_STALE",
            projection_error=str(exc),
            rebuild_command=["scripts/ks.py", "index", "--project", project, "--knowledge-root", str(root)],
        )


def mutate_record(root: Path, project: str, request: dict, *, dry_run: bool = False, rebuild: bool = True) -> dict:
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
        require(type(old_version) is int and old_version in {1, 2, 3},
                "KS_INVALID_RECORD", "unsupported existing note schema version")
        supplied_version = record.get("schema_version", 3)
        require(type(supplied_version) is int and supplied_version == 3,
                "KS_INVALID_RECORD", "current writes require schema_version 3")
        record = copy.deepcopy(record)
        record["schema_version"] = 3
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
    _stage_and_replace(path, rendered, record, body, old_bytes)
    result["canonical_status"] = "replaced"
    if rebuild:
        _apply_projection_rebuild(result, root, project)
    else:
        result["projection_status"] = "deferred"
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


def _prepare_v3_record_for_migration(record: dict, evidence: list) -> dict:
    updated = copy.deepcopy(record)
    updated["schema_version"] = 3
    updated["evidence"] = evidence
    for key in BACKFILL_EMPTY_LIST_FIELDS:
        if key not in updated:
            updated[key] = []
    embedding = updated.get("embedding")
    if isinstance(embedding, dict):
        include_val = embedding.get("include", True)
        updated["embedding"] = {"include": bool(include_val)}
    else:
        updated["embedding"] = {"include": True}
    return updated


def migrate_note_references(
    root: Path,
    project: str,
    relative: str,
    expected_digest: str,
    *,
    dry_run: bool = False,
    allow_partial: bool = False,
    rebuild: bool = True,
) -> dict:
    """Convert legacy evidence references in one selected note.

    Strict fail-closed by default (all-or-unchanged). When allow_partial=True,
    resolvable entries are converted while unconvertible entries are preserved
    verbatim and reported in unresolved diagnostics.
    """
    root = root.resolve()
    require(
        isinstance(relative, str)
        and relative.startswith("notes/")
        and Path(relative).suffix == ".md"
        and protected_file(root, relative) is not None,
        "KS_INVALID_PATH",
        "invalid selected note path",
    )
    target = root / relative
    require(target.is_file(), "KS_RECORD_NOT_FOUND", "selected note does not exist")
    original = target.read_bytes()
    require(content_digest(original) == expected_digest, "KS_STALE_DIGEST", "expected digest differs from canonical bytes")
    record, body = parse_front_matter(original.decode("utf-8"))
    require(record_path(root, "note", relative, record) == target, "KS_INVALID_PATH", "selected note is noncanonical")
    old_version = record.get("schema_version", 1)
    require(type(old_version) is int and old_version in {1, 2, 3}, "KS_INVALID_RECORD", "unsupported note version")

    raw_evidence = record.get("evidence", [])
    require(isinstance(raw_evidence, list), "KS_INVALID_RECORD", "evidence must be a list")

    resulting_evidence: list[object] = []
    unresolved: list[dict[str, object]] = []
    candidates: list[dict[str, object]] = []
    for index, evidence in enumerate(raw_evidence):
        try:
            reference, code = convert_legacy_reference(root, evidence)
        except (KeyError, TypeError, ValueError):
            reference, code = None, "KS_REFERENCE_SHAPE"
        if code:
            unresolved.append({"index": index, "code": code})
            resulting_evidence.append(evidence)
        else:
            resulting_evidence.append(reference)
            if reference != evidence:
                candidates.append({"index": index, "reference": reference})

    if unresolved and not allow_partial:
        return {
            "path": relative,
            "canonical_status": "unchanged",
            "projection_status": "not-run",
            "dry_run": dry_run,
            "allow_partial": False,
            "convertible": candidates[:20],
            "unresolved": unresolved[:20],
            "unresolved_count": len(unresolved),
        }

    if unresolved and allow_partial:
        if not candidates:
            return {
                "path": relative,
                "canonical_status": "unchanged",
                "projection_status": "not-run",
                "dry_run": dry_run,
                "allow_partial": True,
                "partial": True,
                "convertible": [],
                "unresolved": unresolved[:20],
                "unresolved_count": len(unresolved),
            }
        v3_candidate = _prepare_v3_record_for_migration(record, resulting_evidence)
        can_upgrade_v3 = True
        try:
            validate_note_schema(v3_candidate)
        except ValueError:
            can_upgrade_v3 = False

        if can_upgrade_v3:
            outcome = mutate_record(
                root,
                project,
                {
                    "effect": "update",
                    "kind": "note",
                    "path": relative,
                    "expected_digest": expected_digest,
                    "record": v3_candidate,
                    "body": body,
                },
                dry_run=dry_run,
                rebuild=rebuild,
            )
        else:
            # Preserve existing legacy schema_version when non-v3 unresolved entries remain
            # so canonical notes never claim schema_version=3 while holding legacy evidence shapes.
            partial_record = copy.deepcopy(record)
            partial_record["evidence"] = resulting_evidence
            catalog = canonical_catalog(root)
            validate_links(root, target, "note", partial_record, body, catalog, record)
            rendered = "---\n" + yaml.safe_dump(partial_record, sort_keys=False, allow_unicode=True) + "---\n" + body
            require(parse_front_matter(rendered) == (partial_record, body), "KS_INVALID_RECORD", "rendered record does not round-trip")
            outcome = {
                "effect": "update",
                "kind": "note",
                "path": relative,
                "id": partial_record.get("id", ""),
                "old_status": record.get("status"),
                "status": partial_record.get("status"),
                "digest": content_digest(rendered.encode("utf-8")),
                "canonical_status": "unchanged",
                "projection_status": "not-run",
                "dry_run": dry_run,
                "knowledge_language": redacted_knowledge_language(root),
            }
            if not dry_run:
                _stage_and_replace(target, rendered, partial_record, body, original)
                outcome["canonical_status"] = "replaced"
                if rebuild:
                    _apply_projection_rebuild(outcome, root, project)
                else:
                    outcome["projection_status"] = "deferred"
        outcome.update(
            allow_partial=True,
            partial=True,
            convertible=candidates[:20],
            unresolved=unresolved[:20],
            unresolved_count=len(unresolved),
        )
        return outcome

    v3_record = _prepare_v3_record_for_migration(record, resulting_evidence)
    outcome = mutate_record(
        root,
        project,
        {
            "effect": "update",
            "kind": "note",
            "path": relative,
            "expected_digest": expected_digest,
            "record": v3_record,
            "body": body,
        },
        dry_run=dry_run,
        rebuild=rebuild,
    )
    outcome.update(
        allow_partial=allow_partial,
        convertible=candidates[:20],
        unresolved=[],
        unresolved_count=0,
    )
    return outcome


def migrate_references(
    root: Path,
    project: str,
    *,
    note: str | None = None,
    expected_digest: str | None = None,
    notes: list[str] | None = None,
    select_all: bool = False,
    allow_partial: bool = False,
    dry_run: bool = False,
) -> dict:
    """Unified single-note and batch reference migration with single batch index rebuild."""
    root = root.resolve()
    selectors = int(note is not None) + int(bool(notes)) + int(bool(select_all))
    require(selectors == 1, "KS_INVALID_REQUEST", "specify exactly one of --note, --notes, or --all")

    if note is not None:
        require(isinstance(expected_digest, str) and bool(expected_digest), "KS_INVALID_REQUEST", "--expected-digest is required with --note")
        return migrate_note_references(
            root,
            project,
            note,
            expected_digest,
            dry_run=dry_run,
            allow_partial=allow_partial,
            rebuild=True,
        )

    require(expected_digest is None, "KS_INVALID_REQUEST", "--expected-digest is only supported with single --note")
    if select_all:
        selected_paths: list[str] = []
        for path in note_markdown_files(root):
            rel = path.relative_to(root).as_posix()
            if protected_file(root, rel) is None:
                continue
            try:
                fm, _ = read_front_matter(path)
            except (OSError, ValueError, yaml.YAMLError):
                continue
            if not isinstance(fm, dict) or not fm:
                continue
            try:
                if record_path(root, "note", rel, fm) != path:
                    continue
            except KnowledgeError:
                continue
            evidence = fm.get("evidence", [])
            if isinstance(evidence, list) and any(requires_reference_migration(ev, root) for ev in evidence):
                selected_paths.append(rel)
    else:
        selected_paths = list(notes or [])
        require(len(selected_paths) == len(set(selected_paths)), "KS_COLLISION", "duplicate note paths in batch selection")
        for rel in selected_paths:
            require(
                isinstance(rel, str)
                and rel.startswith("notes/")
                and Path(rel).suffix == ".md"
                and protected_file(root, rel) is not None,
                "KS_INVALID_PATH",
                f"invalid selected note path: {rel}",
            )

    # Pre-validate existence and readable bytes of every selected target before mutating any note
    # so missing-file or invalid-selector pre-flight failures stay strictly canonical_status="unchanged".
    selected_targets: list[tuple[str, Path]] = []
    for rel in selected_paths:
        target = root / rel
        require(target.is_file(), "KS_RECORD_NOT_FOUND", f"selected note does not exist: {rel}")
        selected_targets.append((rel, target))

    results: list[dict] = []
    errors: list[dict[str, str]] = []
    notes_migrated = 0
    notes_unchanged = 0
    notes_failed = 0
    total_unresolved = 0
    for rel, target in selected_targets:
        try:
            current_digest = content_digest(target.read_bytes())
            outcome = migrate_note_references(
                root,
                project,
                rel,
                current_digest,
                dry_run=dry_run,
                allow_partial=allow_partial,
                rebuild=False,
            )
            results.append(outcome)
            if outcome.get("canonical_status") == "replaced":
                notes_migrated += 1
            else:
                notes_unchanged += 1
            total_unresolved += int(outcome.get("unresolved_count") or 0)
        except (KnowledgeError, PerspectiveCatalogError, ValueError, yaml.YAMLError, OSError) as exc:
            code = getattr(exc, "code", "KS_INVALID_RECORD")
            error_entry = {
                "path": rel,
                "canonical_status": "unchanged",
                "projection_status": "not-run",
                "dry_run": dry_run,
                "code": code,
                "error": str(exc),
                "unresolved": [],
                "unresolved_count": 0,
            }
            results.append(error_entry)
            errors.append({"path": rel, "code": code, "error": str(exc)})
            notes_failed += 1
            notes_unchanged += 1

    batch: dict[str, object] = {
        "mode": "batch",
        "dry_run": dry_run,
        "allow_partial": allow_partial,
        "canonical_status": "replaced" if notes_migrated > 0 else "unchanged",
        "projection_status": "not-run",
        "notes_selected": len(selected_targets),
        "notes_migrated": notes_migrated,
        "notes_unchanged": notes_unchanged,
        "notes_failed": notes_failed,
        "unresolved_count": total_unresolved,
        "errors": errors,
        "results": results,
    }
    if notes_migrated > 0 and not dry_run:
        _apply_projection_rebuild(batch, root, project)
    return batch


def cmd_migrate_references(args: argparse.Namespace) -> None:
    try:
        slug, root = resolve_project_and_dir(args)
        allow_partial = bool(getattr(args, "allow_partial", False))
        result = migrate_references(
            root,
            slug,
            note=getattr(args, "note", None),
            expected_digest=getattr(args, "expected_digest", None),
            notes=getattr(args, "notes", None),
            select_all=bool(getattr(args, "select_all", False)),
            allow_partial=allow_partial,
            dry_run=bool(args.dry_run),
        )
    except (KnowledgeError, PerspectiveCatalogError, yaml.YAMLError, ValueError, OSError) as exc:
        code = getattr(exc, "code", "KS_INVALID_REQUEST")
        _report_safe_ks_code(code)
        print(json.dumps({"code": code, "error": str(exc), "canonical_status": "unchanged",
                          **({"details": exc.details} if isinstance(exc, PerspectiveCatalogError) else {})}))
        raise SystemExit(2) from exc
    print(json.dumps(result, ensure_ascii=False))
    if result.get("projection_status") == "stale":
        _report_safe_ks_code(result.get("code", "KS_PROJECTION_STALE"))
        raise SystemExit(1)
    if result.get("notes_failed"):
        first_code = result["errors"][0]["code"] if result.get("errors") else "KS_INVALID_RECORD"
        _report_safe_ks_code(first_code)
        raise SystemExit(1)
    if result.get("unresolved_count") and not allow_partial:
        _report_safe_ks_code("KS_REFERENCE_UNRESOLVED")
        raise SystemExit(1)
