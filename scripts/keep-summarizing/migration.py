"""Explicit selected perspective relocation; no classification or promotion."""
from __future__ import annotations

from core import *
from core import _infrastructure, _perspectives
from transactions import (
    BACKFILL_EMPTY_LIST_FIELDS,
    KnowledgeError,
    canonical_catalog,
    content_digest,
    rebuild_projections,
    record_path,
    require,
    validate_links,
    validate_record,
)
from references import convert_legacy_reference


def _same_prose(before, after):
    # Reference destinations may change, not the surrounding knowledge content.
    pattern = r"(\[[^\]]+\]\()([^)]*)(\))"
    return re.sub(pattern, r"\1<reference>\3", before).strip() == re.sub(pattern, r"\1<reference>\3", after).strip()


def _safe_relocation_source(root: Path, kind: str, relative: object) -> Path:
    require(isinstance(relative, str) and bool(relative), "KS_INVALID_PATH", "source must be a knowledge-relative path")
    rel = Path(relative)
    category = "notes" if kind == "note" else "open-questions"
    require(
        not rel.is_absolute()
        and ".." not in rel.parts
        and rel.as_posix() == relative
        and len(rel.parts) >= 2
        and rel.parts[0] == category
        and rel.suffix == ".md"
        and rel.name != "index.md",
        "KS_INVALID_PATH",
        "source must be an existing record inside its knowledge category",
    )
    source = _perspectives._contained(root, relative)
    require(
        source.is_file()
        and not source.is_symlink()
        and is_relative_to(source, root / category)
        and not any(parent.is_symlink() for parent in [source, *source.parents] if parent != root),
        "KS_INVALID_PATH",
        "source must be an existing non-symlink record",
    )
    return source


def relocate_records(root: Path, project: str, request: dict, *, config_root=None, dry_run=False):
    """Validate one declared final state, publish canonical files, then project once."""
    root = root.resolve()
    require(isinstance(request, dict) and set(request) == {"schema_version", "catalog", "moves", "references"}
            and type(request["schema_version"]) is int and request["schema_version"] == 1,
            "KS_INVALID_REQUEST", "relocation requires schema_version 1, catalog, moves and references")
    require(isinstance(request["moves"], list) and bool(request["moves"])
            and isinstance(request["references"], list), "KS_INVALID_REQUEST", "moves must be nonempty; references must be a list")
    workspace = _infrastructure.find_workspace_root(root)
    previous = perspective_catalog(root)
    candidate = previous
    writes, observed = {}, {}
    if request["catalog"] is not None:
        selector = request["catalog"]
        require(workspace is not None and root == workspace / ".work-bundle/knowledge"
                and isinstance(selector, dict) and set(selector) == {"source", "id"},
                "KS_INVALID_REQUEST", "catalog selection requires the containing workspace and exact source/id")
        selection = _perspectives.resolve_catalog_selection(selector["source"], selector["id"], config_root,
                                                            toolkit_root=skill_root())
        candidate = selection.catalog
        writes, observed = _perspectives.selection_writes(workspace, selection, toolkit_root=skill_root())
    identities = canonical_catalog(root)
    future, removals, selected, changes = {}, [], set(), []
    backfill_keys = set(BACKFILL_EMPTY_LIST_FIELDS)
    for moving, items in ((True, request["moves"]), (False, request["references"])):
        for item in items:
            fields = {"kind", "source", "path", "expected_digest", "record", "body"} if moving else {
                "kind", "path", "expected_digest", "record", "body"}
            require(isinstance(item, dict) and set(item) == fields and isinstance(item["kind"], str)
                    and item["kind"] in {"note", "open-question"}
                    and isinstance(item["record"], dict) and isinstance(item["body"], str),
                    "KS_INVALID_REQUEST", "invalid complete relocation entry")
            relative = item["source"] if moving else item["path"]
            # Resolve only one existing record in its category, never a document intake.
            source = _safe_relocation_source(root, item["kind"], relative)
            old_bytes = source.read_bytes()
            old, body = parse_front_matter(old_bytes.decode("utf-8"))
            require(isinstance(old, dict) and isinstance(old.get("id"), str) and bool(old["id"].strip()),
                    "KS_INVALID_RECORD", "source needs managed identity")
            # Companion reference edits do not move, so their source must already be canonical.
            # Moving records may originate from a misplaced path under notes/ or open-questions/
            # and are strictly validated at their canonical destination below.
            if not moving:
                require(record_path(root, item["kind"], relative, old) == source, "KS_INVALID_PATH", "source is not canonical")
            require(item["expected_digest"] == content_digest(old_bytes), "KS_STALE_DIGEST", "source bytes differ")
            require(source not in selected, "KS_COLLISION", "source selected twice")
            selected.add(source)
            observed[source] = old_bytes
            record, new_body = item["record"], item["body"]
            allowed = {"perspective", "lifecycle_stage", "updated_at", "evidence"} if moving else {
                "related_notes", "supersedes", "superseded_by", "source_note_ids", "resolved_by_note_id", "updated_at", "evidence"}
            if old.get("evidence") != record.get("evidence"):
                if moving and "evidence" not in old and record.get("evidence") == []:
                    pass  # Permit legacy empty-list backfill during relocation.
                else:
                    before, after = old.get("evidence"), record.get("evidence")
                    require(isinstance(before, list) and isinstance(after, list) and len(before) == len(after),
                            "KS_IDENTITY_CONFLICT", "relocation preserves evidence; only equivalent path-to-ID edits are allowed")
                    for retained, proposed in zip(before, after):
                        if retained == proposed:
                            continue
                        require(isinstance(retained, dict) and isinstance(proposed, dict)
                                and "path" in retained, "KS_IDENTITY_CONFLICT", "evidence edit must retain its target")
                        converted, issue = convert_legacy_reference(root, retained)
                        require(issue is None and converted == proposed, "KS_IDENTITY_CONFLICT", "evidence edit must retain its target")
            old_preserved = {k: v for k, v in old.items() if k not in allowed}
            new_preserved = {k: v for k, v in record.items() if k not in allowed}
            if moving:
                # Permit backfilling absent legacy empty-list fields during relocation.
                for key in backfill_keys - allowed:
                    if key not in old_preserved and new_preserved.get(key) == []:
                        old_preserved[key] = []
            require(old_preserved == new_preserved and _same_prose(body, new_body), "KS_IDENTITY_CONFLICT",
                    "relocation preserves identity, state, evidence and prose except declared link destinations")
            destination = record_path(root, item["kind"], item["path"], record)
            _perspectives._contained(root, item["path"])
            require(moving or destination == source, "KS_INVALID_PATH", "reference edits retain placement")
            require(destination not in future, "KS_COLLISION", "target selected twice")
            require(identities.get(old["id"]) == [source], "KS_COLLISION", "source ID is ambiguous")
            if destination != source:
                require(not destination.exists() and not destination.is_symlink(), "KS_COLLISION", "target already exists")
                removals.append(source)
                future[source] = None
            if moving:
                validate_record(root, destination, item["kind"], record, new_body, catalog=candidate)
            else:
                require(isinstance(record.get("updated_at"), str)
                        and isinstance(record.get("created_at"), str)
                        and record["updated_at"] >= record["created_at"], "KS_INVALID_RECORD", "invalid update date")
                try:
                    dt.date.fromisoformat(record["updated_at"])
                except ValueError as exc:
                    raise KnowledgeError("KS_INVALID_RECORD", "invalid update date") from exc
                for key in ("related_notes", "supersedes", "superseded_by", "source_note_ids"):
                    if key in record:
                        require(isinstance(record[key], list) and all(isinstance(value, str) for value in record[key]),
                                "KS_INVALID_LINK", "reference fields must be string lists")
                if "resolved_by_note_id" in record:
                    require(record["resolved_by_note_id"] is None or isinstance(record["resolved_by_note_id"], str),
                            "KS_INVALID_LINK", "resolved note reference must be a string or null")
            rendered = "---\n" + yaml.safe_dump(record, sort_keys=False, allow_unicode=True) + "---\n" + new_body
            require(parse_front_matter(rendered) == (record, new_body), "KS_INVALID_RECORD", "record must round-trip")
            writes[destination] = rendered
            observed.setdefault(destination, old_bytes if destination == source else None)
            future[destination] = (record, new_body)
            changes.append((destination, item["kind"], record, new_body, old))
    # Preserve historical readers and unrelated bodies; inspect removed-leaf usage only.
    removed_leaves = previous.leaves - candidate.leaves
    if removed_leaves and workspace is not None:
        for reference in _perspectives._record_references(workspace):
            path = workspace / reference["path"]
            require(path in removals or reference["perspective"] not in removed_leaves,
                    "KS_REFERENCED_LEAF", "unselected record uses a removed leaf: " + reference["path"])
    projected = {}
    for identity, paths in identities.items():
        projected[identity] = [p for p in paths if p not in removals]
    for destination, _, record, _, _ in changes:
        if destination not in projected.setdefault(record["id"], []):
            projected[record["id"]].append(destination)
    for destination, kind, record, body, old in changes:
        validate_links(root, destination, kind, record, body, projected, old, future=future)
    # Unselected incoming path links must not dangle; unrelated outgoing links are not requalified.
    affected = {path.resolve() for path in removals}
    if affected:
        for paths in identities.values():
            for path in paths:
                if path in selected:
                    continue
                record, body = read_front_matter(path)
                kind = "note" if path.relative_to(root).parts[0] == "notes" else "open-question"
                validate_links(root, path, kind, record, body, projected, record, future=future, affected=affected)
    for path, before in observed.items():
        require((path.read_bytes() if path.is_file() else None) == before,
                "KS_STALE_DIGEST", "authoritative input changed before publication")
    result = {"canonical_status": "unchanged", "projection_status": "not-run", "dry_run": dry_run,
              "changed_files": [], "ids": [record["id"] for _, _, record, _, _ in changes]}
    if dry_run:
        return result
    result["changed_files"] = _infrastructure.atomic_publish(writes, deletions=removals)
    result["canonical_status"] = "relocated"
    try:
        result["projections"] = rebuild_projections(root, project)
        if result["projections"].get("vector_status", {}).get("status") != "rebuilt":
            raise RuntimeError("vector projection was not rebuilt")
        result["projection_status"] = "rebuilt"
    except Exception as exc:
        result.update(projection_status="stale", code="KS_PROJECTION_STALE", projection_error=str(exc),
                      rebuild_command=["scripts/ks.py", "index", "--project", project, "--knowledge-root", str(root)])
    return result


def cmd_relocate_perspectives(args):
    try:
        request = yaml.load(Path(args.request_file).read_text(encoding="utf-8"), Loader=KnowledgeLoader)
        slug, root = resolve_project_and_dir(args)
        result = relocate_records(root, slug, request,
                                  config_root=args.config_root, dry_run=args.dry_run)
    except (KnowledgeError, _perspectives.InfrastructureError, _infrastructure.InfrastructureError,
            OSError, ValueError, yaml.YAMLError) as exc:
        code = getattr(exc, "code", "KS_INVALID_REQUEST")
        if isinstance(code, str) and re.fullmatch(r"^(?:KS|WB)_[A-Z0-9_]{1,60}$", code):
            report_failure(code=code, code_safe=True)
        print(json.dumps({"code": code, "error": str(exc), "details": getattr(exc, "details", {}),
                          "canonical_status": "recovery-required" if code.endswith("RECOVERY_REQUIRED") else "unchanged"}))
        raise SystemExit(2) from exc
    print(json.dumps(result, ensure_ascii=False))
    if result["projection_status"] == "stale":
        report_failure(code="KS_PROJECTION_STALE", code_safe=True)
        raise SystemExit(1)
