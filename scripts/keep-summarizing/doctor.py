from core import *
from core import _anchor_context, _infrastructure
from indexes import inspect_index_freshness, markdown_files, open_question_files, v3_note_issues
from references import requires_reference_migration


def cmd_doctor(args: argparse.Namespace) -> None:
    root = project_dir(args.project, args)
    catalog = perspective_catalog(root)
    leaves = readable_perspectives(root)
    config = project_config(root)
    issues: list[str] = []

    def add_issue(message: str) -> None:
        if message not in issues:
            issues.append(message)

    if (skill_root() / "knowledge").exists():
        add_issue("forbidden bundled runtime knowledge directory: knowledge/")
    # Workspace metadata is already validated by the shared perspective resolver.
    # Standalone historical stores still supply their own configuration.
    if _infrastructure.find_workspace_root(root) is None and not (root / "project.yaml").exists():
        add_issue("missing project.yaml")
    language_policy = effective_knowledge_language_policy(root)
    if not language_policy["valid"]:
        for diag in language_policy.get("diagnostics", []):
            code = diag.get("code", "WB_KNOWLEDGE_SETTINGS_INVALID")
            message = diag.get("message", "invalid knowledge language settings")
            add_issue(f"invalid knowledge language settings ({code}): {message}")
    ids: dict[str, str] = {}
    for path in markdown_files(root):
        rel = path.relative_to(root).as_posix()
        fm, _ = read_front_matter(path)
        if not fm:
            add_issue(f"missing front matter: {rel}")
            continue
        for key in ["id", "title", "perspective", "status", "visibility", "sensitivity", "created_at", "updated_at"]:
            if key not in fm:
                add_issue(f"missing {key}: {rel}")
        for note_issue in v3_note_issues(root, path, fm, catalog=catalog):
            add_issue(note_issue)
        if path.relative_to(root).parts[0] == "notes":
            for index, reference in enumerate(fm.get("evidence", []) if isinstance(fm.get("evidence"), list) else []):
                if requires_reference_migration(reference, root):
                    add_issue(f"migration-required: {rel} evidence[{index}]; use selected migrate-references with current digest")
        nid = str(fm.get("id", ""))
        if nid in ids:
            add_issue(f"duplicate id {nid}: {ids[nid]} and {rel}")
        elif nid:
            ids[nid] = rel
        perspective = fm.get("perspective")
        if perspective in LEGACY_PERSPECTIVES:
            add_issue(f"legacy broad perspective used in curated note: {rel}")
        elif perspective and perspective not in leaves:
            add_issue(f"invalid perspective {perspective}: {rel}")
        if (
            perspective
            and perspective in leaves
            and path.relative_to(root).parts[0] == "notes"
            and path.parent.relative_to(root).as_posix() != f"notes/{perspective}"
        ):
            add_issue(f"perspective/path mismatch: {rel}")
        status = str(fm.get("status", ""))
        if status and status not in config["statuses"]:
            add_issue(f"invalid status {status}: {rel}")
        sensitivity = str(fm.get("sensitivity", ""))
        if sensitivity and sensitivity not in DEFAULT_SENSITIVITIES:
            add_issue(f"invalid sensitivity {sensitivity}: {rel}")
    for path in open_question_files(root):
        rel = path.relative_to(root).as_posix()
        fm, _ = read_front_matter(path)
        if not fm:
            add_issue(f"missing front matter: {rel}")
            continue
        for key in ["id", "title", "perspective", "status", "trigger_terms"]:
            if key not in fm:
                add_issue(f"missing {key}: {rel}")
        status = str(fm.get("status", ""))
        if status and status not in QUESTION_STATUSES:
            add_issue(f"invalid open-question status {status}: {rel}")
        perspective = fm.get("perspective")
        if perspective in LEGACY_PERSPECTIVES:
            add_issue(f"legacy broad perspective used in open question: {rel}")
        elif perspective and perspective not in leaves:
            add_issue(f"invalid open-question perspective {perspective}: {rel}")
        if perspective and path.parent.relative_to(root).as_posix() != f"open-questions/{perspective}":
            add_issue(f"open-question perspective/path mismatch: {rel}")
    for path in sorted(markdown_files(root) + open_question_files(root)):
        for target in re.findall(r"\[[^\]]+\]\(([^)#]+)(?:#[^)]+)?\)", path.read_text(encoding="utf-8")):
            if re.match(r"^[a-z]+://", target) or target.startswith("mailto:") or target.startswith("?"):
                continue
            linked = (path.parent / target).resolve()
            if not is_relative_to(linked, root):
                add_issue(f"markdown link escapes knowledge root: {path.relative_to(root)} -> {target}")
            elif not linked.exists():
                add_issue(f"broken markdown link: {path.relative_to(root)} -> {target}")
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
                add_issue(f"skill markdown link escapes skill root: {path.relative_to(skill_root())} -> {target}")
            elif not linked.exists():
                add_issue(f"broken skill markdown link: {path.relative_to(skill_root())} -> {target}")
    freshness = inspect_index_freshness(root)
    if freshness["needs_rebuild"]:
        add_issue(f"stale or missing knowledge indexes: {freshness['stale_reason']}")
    oq_registry = root / "indexes" / "open-question-registry.jsonl"
    if open_question_files(root) and (not oq_registry.exists() or any(path.stat().st_mtime > oq_registry.stat().st_mtime for path in open_question_files(root))):
        add_issue("stale or missing open-question indexes")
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
