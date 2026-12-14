import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
KS_RULE_DIR = REPO_ROOT / "rules" / "keep-summarizing"
EXPECTED_RULE_NAMES = {
    "ks-persistence-and-scope.md",
    "ks-retrieval-and-authority.md",
}
ALLOWED_KS_IDENTIFIERS = {
    "ks-breakdown-design",
    "ks-doctor",
    "ks-what-is-helpful",
    "ks-write-knowledge",
    "ks-persistence-and-scope",
    "ks-retrieval-and-authority",
}
KS_TOKEN_RE = re.compile(r"\bks-[a-z][a-z0-9-]*\b")

sys.path.insert(0, str(REPO_ROOT / "scripts" / "work-bundle"))
try:
    import rules as rules_module
finally:
    if sys.path and sys.path[0] == str(REPO_ROOT / "scripts" / "work-bundle"):
        sys.path.pop(0)


def ks_rule_paths() -> list[Path]:
    return sorted(KS_RULE_DIR.glob("ks-*.md"))


def rule_document(path: Path) -> tuple[dict[str, object], str]:
    front, body = rules_module.split_front_matter(path.read_text(encoding="utf-8"))
    assert front is not None, f"{path.name} is missing front matter"
    return front, body


def test_ks_rules_exist_at_scoped_markdown_paths() -> None:
    paths = ks_rule_paths()
    assert {path.name for path in paths} == EXPECTED_RULE_NAMES
    assert len(paths) == 2


def test_index_entries_match_ks_rule_ids_and_paths() -> None:
    index = rules_module.load_rule_yaml((REPO_ROOT / "rules" / "index.yaml").read_text(encoding="utf-8"))
    entries = {entry["id"]: entry["path"] for entry in index["rules"]}
    expected_entries = {
        path.stem: f"keep-summarizing/{path.name}"
        for path in ks_rule_paths()
    }

    assert {rule_id: path for rule_id, path in entries.items() if rule_id.startswith("ks-")} == expected_entries

    for path in ks_rule_paths():
        front, _body = rule_document(path)
        assert front["id"] == path.stem


def test_ks_rules_have_required_body_sections() -> None:
    for path in ks_rule_paths():
        front, body = rule_document(path)
        assert front["enforcement"] == "mandatory"
        for section in rules_module.required_body_sections(str(front["enforcement"])):
            assert f"## {section}" in body, f"{path.name} missing {section}"


def test_ks_and_gateway_rules_use_only_canonical_ks_identifiers_and_fit_word_budget() -> None:
    checked = [
        *sorted((REPO_ROOT / "rules").rglob("*.md")),
    ]
    for path in checked:
        text = path.read_text(encoding="utf-8")
        referenced = set(KS_TOKEN_RE.findall(text))
        unexpected = sorted(referenced - ALLOWED_KS_IDENTIFIERS)
        assert unexpected == [], f"{path.relative_to(REPO_ROOT)} references non-canonical ks-* identifiers: {unexpected}"

    budget_checked = [
        *ks_rule_paths(),
        REPO_ROOT / "rules" / "orchestration" / "orch-knowledge-gateway.md",
        REPO_ROOT / "rules" / "work-bundle" / "wb-project-context-preflight.md",
    ]
    sys.path.insert(0, str(REPO_ROOT / "scripts" / "work-bundle"))
    try:
        import instruction_audit

        report = instruction_audit.audit_instructions(REPO_ROOT)
        assert report["broken_references"] == [], report["broken_references"]
        exceeded = {item["path"] for item in report["soft_threshold_files"]}
        for path in budget_checked:
            rel = path.relative_to(REPO_ROOT).as_posix()
            assert rel not in exceeded, f"{rel} exceeded instruction-audit soft word budget: {report['soft_threshold_files']}"
    finally:
        if sys.path and sys.path[0] == str(REPO_ROOT / "scripts" / "work-bundle"):
            sys.path.pop(0)
