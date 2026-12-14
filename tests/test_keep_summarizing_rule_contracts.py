import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
KS_RULE_DIR = REPO_ROOT / "rules" / "keep-summarizing"
EXPECTED_RULE_NAMES = {
    "ks-persistence-and-scope.md",
    "ks-retrieval-and-authority.md",
}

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
    required_sections = rules_module.required_body_sections()
    for path in ks_rule_paths():
        _front, body = rule_document(path)
        for section in required_sections:
            assert f"## {section}" in body, f"{path.name} missing {section}"


def test_ks_and_gateway_rules_have_no_retired_skill_references_and_fit_word_budget() -> None:
    retired = (
        "ks-build-context-pack",
        "ks-detect-structural-update",
        "ks-extract-valuable-points",
        "ks-guard-scope",
        "ks-maintain-indexes",
        "ks-manage-lifecycle",
        "ks-resolve-conflicts",
    )
    checked = [
        *ks_rule_paths(),
        REPO_ROOT / "rules" / "orchestration" / "orch-knowledge-gateway.md",
        REPO_ROOT / "rules" / "work-bundle" / "wb-project-context-preflight.md",
    ]
    for path in checked:
        text = path.read_text(encoding="utf-8")
        for name in retired:
            assert name not in text, f"{path.name} still references retired skill {name}"
    sys.path.insert(0, str(REPO_ROOT / "scripts" / "work-bundle"))
    try:
        import instruction_audit

        report = instruction_audit.audit_instructions(REPO_ROOT)
        assert report["broken_references"] == [], report["broken_references"]
        exceeded = {item["path"] for item in report["soft_threshold_files"]}
        for path in checked:
            rel = path.relative_to(REPO_ROOT).as_posix()
            assert rel not in exceeded, f"{rel} exceeded instruction-audit soft word budget: {report['soft_threshold_files']}"
    finally:
        if sys.path and sys.path[0] == str(REPO_ROOT / "scripts" / "work-bundle"):
            sys.path.pop(0)
