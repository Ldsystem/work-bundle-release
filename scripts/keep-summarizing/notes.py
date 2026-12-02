from core import *
from core import _infrastructure
from transactions import cmd_mutate_knowledge

def cmd_write_note(args: argparse.Namespace) -> None:
    cmd_mutate_knowledge(args, kind="note")



def cmd_output(args: argparse.Namespace) -> None:
    raise SystemExit("The reader-facing output directive moved to orchestrator create-document. Use orchestrator to write under .work-bundle/orchestration/docs/.")


def source_points(text: str) -> list[dict[str, str]]:
    points: list[dict[str, str]] = []
    headings: list[str] = []
    pending: list[str] = []

    def flush() -> None:
        if not pending:
            return
        excerpt = " ".join(item.strip() for item in pending if item.strip())
        pending.clear()
        if excerpt:
            points.append(
                {
                    "heading": " > ".join(headings) if headings else "(root)",
                    "excerpt": excerpt,
                }
            )

    for raw_line in text.splitlines():
        line = raw_line.strip()
        heading = re.match(r"^(#{1,6})\s+(.+)$", line)
        if heading:
            flush()
            level = len(heading.group(1))
            headings = headings[: level - 1]
            headings.append(heading.group(2).strip())
            continue
        if not line:
            flush()
            continue
        if re.match(r"^([-*+]|\d+[.)])\s+", line):
            flush()
            points.append(
                {
                    "heading": " > ".join(headings) if headings else "(root)",
                    "excerpt": re.sub(r"^([-*+]|\d+[.)])\s+", "", line),
                }
            )
            continue
        pending.append(line)
    flush()
    return points


def cmd_breakdown_design(args: argparse.Namespace) -> None:
    root = project_dir(args.project, args)
    leaves = perspective_catalog(root).leaves
    default_parts = "development-design/architecture/decisions,development-design/workflow/data-flow,development-design/workflow/process-flow,development-design/architecture/patterns"
    if not args.parts and not set(default_parts.split(",")) <= leaves:
        raise SystemExit("This catalog requires explicit agent-selected leaves in --parts.")
    parts = [part.strip() for part in (args.parts or default_parts).split(",") if part.strip()]
    if not parts:
        raise SystemExit("Supply explicit agent-selected leaves in --parts.")
    for part in parts:
        validate_leaf_perspective(part, root)
    kp = _infrastructure.knowledge_policy_module()
    language_policy = effective_knowledge_language_policy(root)
    explicit_language = getattr(args, "language", None)
    if explicit_language is not None:
        if not kp.is_valid_language_tag(explicit_language):
            raise SystemExit(
                "Invalid --language value: must match canonical BCP-47 tag (e.g., en, en-US, zh-CN)."
            )
        target_language, language_source = explicit_language, "explicit"
    else:
        target_language, language_source = str(language_policy["language"]), str(language_policy["source"])
    text = Path(args.input).read_text(encoding="utf-8")
    points = source_points(text)
    if not points:
        raise SystemExit("No meaningful source points found.")
    print("Validated scaffold only. Agent semantic review is required before persistence.")
    print(f"Target knowledge language: {target_language} (source: {language_source})")
    print("")
    print("| point_order | source_heading | suggested_leaf_perspective | suggested_note_title | target_path | source_excerpt |")
    print("| --- | --- | --- | --- | --- | --- |")
    for index, point in enumerate(points, start=1):
        perspective = parts[(index - 1) % len(parts)]
        title = point["heading"] if point["heading"] != "(root)" else f"Source Point {index}"
        title = re.sub(r"\s+", " ", title).strip()
        note_title = f"{title} Point {index}"
        target = f"notes/{perspective}/{slugify(note_title)}.md"
        heading = point["heading"].replace("|", "\\|")
        escaped_title = note_title.replace("|", "\\|")
        excerpt = point["excerpt"].replace("|", "\\|")
        print(f"| {index} | {heading} | {perspective} | {escaped_title} | {target} | {excerpt} |")
    print("")
    print(f"Coverage: {len(points)} source points mapped to atomic note/update candidates.")
