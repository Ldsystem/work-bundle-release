from core import *
from core import _anchor_context, _infrastructure
from indexes import markdown_files, open_question_files, v3_note_issues
from references import requires_reference_migration

def cmd_doctor(args: argparse.Namespace) -> None:
    root = project_dir(args.project, args)
    leaves = readable_perspectives(root)
    config = project_config(root)
    issues = []
    if (skill_root() / "knowledge").exists():
        issues.append("forbidden bundled runtime knowledge directory: knowledge/")
    # Workspace metadata is already validated by the shared perspective resolver.
    # Standalone historical stores still supply their own configuration.
    if _infrastructure.find_workspace_root(root) is None and not (root / "project.yaml").exists():
        issues.append("missing project.yaml")
    language_policy = effective_knowledge_language_policy(root)
    if not language_policy["valid"]:
        for diag in language_policy.get("diagnostics", []):
            code = diag.get("code", "WB_KNOWLEDGE_SETTINGS_INVALID")
            message = diag.get("message", "invalid knowledge language settings")
            issues.append(f"invalid knowledge language settings ({code}): {message}")
    ids: dict[str, str] = {}
    for path in markdown_files(root):
        fm, _ = read_front_matter(path)
        if not fm:
            issues.append(f"missing front matter: {path.relative_to(root)}")
            continue
        for key in ["id", "title", "perspective", "status", "visibility", "sensitivity", "created_at", "updated_at"]:
            if key not in fm:
                issues.append(f"missing {key}: {path.relative_to(root)}")
        issues.extend(v3_note_issues(root, path, fm))
        if path.relative_to(root).parts[0] == "notes":
            for index, reference in enumerate(fm.get("evidence", []) if isinstance(fm.get("evidence"), list) else []):
                if requires_reference_migration(reference, root):
                    issues.append(f"migration-required: {path.relative_to(root).as_posix()} evidence[{index}]; use selected migrate-references with current digest")
        nid = str(fm.get("id", ""))
        if nid in ids:
            issues.append(f"duplicate id {nid}: {ids[nid]} and {path.relative_to(root)}")
        elif nid:
            ids[nid] = path.relative_to(root).as_posix()
        perspective = fm.get("perspective")
        if perspective in LEGACY_PERSPECTIVES:
            issues.append(f"legacy broad perspective used in curated note: {path.relative_to(root)}")
        elif perspective and perspective not in leaves:
            issues.append(f"invalid perspective {perspective}: {path.relative_to(root)}")
        if perspective and perspective in leaves and path.relative_to(root).parts[0] == "notes" and path.parent.relative_to(root).as_posix() != f"notes/{perspective}":
            issues.append(f"perspective/path mismatch: {path.relative_to(root)}")
        status = str(fm.get("status", ""))
        if status and status not in config["statuses"]:
            issues.append(f"invalid status {status}: {path.relative_to(root)}")
        sensitivity = str(fm.get("sensitivity", ""))
        if sensitivity and sensitivity not in DEFAULT_SENSITIVITIES:
            issues.append(f"invalid sensitivity {sensitivity}: {path.relative_to(root)}")
    for path in open_question_files(root):
        fm, _ = read_front_matter(path)
        if not fm:
            issues.append(f"missing front matter: {path.relative_to(root)}")
            continue
        for key in ["id", "title", "perspective", "status", "trigger_terms"]:
            if key not in fm:
                issues.append(f"missing {key}: {path.relative_to(root)}")
        status = str(fm.get("status", ""))
        if status and status not in QUESTION_STATUSES:
            issues.append(f"invalid open-question status {status}: {path.relative_to(root)}")
        perspective = fm.get("perspective")
        if perspective in LEGACY_PERSPECTIVES:
            issues.append(f"legacy broad perspective used in open question: {path.relative_to(root)}")
        elif perspective and perspective not in leaves:
            issues.append(f"invalid open-question perspective {perspective}: {path.relative_to(root)}")
        if perspective and path.parent.relative_to(root).as_posix() != f"open-questions/{perspective}":
            issues.append(f"open-question perspective/path mismatch: {path.relative_to(root)}")
    for path in sorted(markdown_files(root) + open_question_files(root)):
        for target in re.findall(r"\[[^\]]+\]\(([^)#]+)(?:#[^)]+)?\)", path.read_text(encoding="utf-8")):
            if re.match(r"^[a-z]+://", target) or target.startswith("mailto:") or target.startswith("?"):
                continue
            linked = (path.parent / target).resolve()
            if not is_relative_to(linked, root):
                issues.append(f"markdown link escapes knowledge root: {path.relative_to(root)} -> {target}")
            elif not linked.exists():
                issues.append(f"broken markdown link: {path.relative_to(root)} -> {target}")
    skill_paths = [
        path
        for path in skill_root().glob("**/*.md")
        if ".git" not in path.parts and "knowledge" not in path.relative_to(skill_root()).parts
    ]
    for path in sorted(skill_paths):
        for target in re.findall(r"\[[^\]]+\]\(([^)#]+)(?:#[^)]+)?\)", path.read_text(encoding="utf-8")):
            if re.match(r"^[a-z]+://", target) or target.startswith("mailto:") or target.startswith("?"):
                continue
            linked = (path.parent / target).resolve()
            if not is_relative_to(linked, skill_root()):
                issues.append(f"skill markdown link escapes skill root: {path.relative_to(skill_root())} -> {target}")
            elif not linked.exists():
                issues.append(f"broken skill markdown link: {path.relative_to(skill_root())} -> {target}")
    doc_registry = root / "indexes" / "document-registry.jsonl"
    oq_registry = root / "indexes" / "open-question-registry.jsonl"
    sqlite_registry = root / "indexes" / "knowledge.sqlite"
    vector_status = root / "indexes" / VECTOR_INDEX_STATUS_FILE
    vector_artifact = root / "indexes" / VECTOR_INDEX_ARTIFACT_FILE
    if markdown_files(root) and (not doc_registry.exists() or any(path.stat().st_mtime > doc_registry.stat().st_mtime for path in markdown_files(root))):
        issues.append("stale or missing document indexes")
    if markdown_files(root) and (not sqlite_registry.exists() or any(path.stat().st_mtime > sqlite_registry.stat().st_mtime for path in markdown_files(root))):
        issues.append("stale or missing SQLite FTS index")
    if markdown_files(root) and (not vector_status.exists() or not vector_artifact.exists()):
        issues.append("stale or missing vector index status")
    elif markdown_files(root) and any(path.stat().st_mtime > vector_status.stat().st_mtime for path in markdown_files(root)):
        issues.append("stale or missing vector index status")
    if open_question_files(root) and (not oq_registry.exists() or any(path.stat().st_mtime > oq_registry.stat().st_mtime for path in open_question_files(root))):
        issues.append("stale or missing open-question indexes")
    if issues:
        for issue in issues:
            print(issue)
        raise SystemExit(1)
    selectors: dict[str, object] = {}
    if getattr(args, "workspace_root", None):
        selectors["workspace_root"] = args.workspace_root
    elif getattr(args, "project_root", None):
        selectors["project_root"] = args.project_root
        selectors["cwd"] = args.project_root
    else:
        selectors["cwd"] = getattr(args, "cwd", None) or os.getcwd()
    _anchor_context(**selectors)
    print("ok")
