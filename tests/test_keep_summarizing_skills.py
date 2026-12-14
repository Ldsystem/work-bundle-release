import re
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
KS_SKILL_GLOB = "skills/ks-*/SKILL.md"
EXPECTED_KS_SKILLS = {
    "ks-breakdown-design",
    "ks-doctor",
    "ks-what-is-helpful",
    "ks-write-knowledge",
}
EXPECTED_KS_RULES = {
    "ks-persistence-and-scope",
    "ks-retrieval-and-authority",
}
ALLOWED_KS_IDENTIFIERS = EXPECTED_KS_SKILLS | EXPECTED_KS_RULES
KS_TOKEN_RE = re.compile(r"\bks-[a-z][a-z0-9-]*\b")


def ks_skill_paths() -> list[Path]:
    return sorted(REPO_ROOT.glob(KS_SKILL_GLOB))


def skill_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def runtime_rule_paths(text: str) -> list[str]:
    paths = re.findall(r"`(rules/keep-summarizing/[^`]+)`", text)
    return [path for path in paths if "*" not in path and "?" not in path]


def test_registered_keep_summarizing_skills() -> None:
    names = {path.parent.name for path in ks_skill_paths()}
    assert names == EXPECTED_KS_SKILLS
    all_ks_dirs = {path.name for path in (REPO_ROOT / "skills").glob("ks-*")}
    assert all_ks_dirs == EXPECTED_KS_SKILLS


def test_runtime_rules_paths_exist() -> None:
    for path in ks_skill_paths():
        for rule_path in runtime_rule_paths(skill_text(path)):
            target = REPO_ROOT / rule_path
            assert target.is_file(), f"{path.name} cites missing rule {rule_path}"


def test_consolidated_ks_skills_use_only_canonical_ks_identifiers_and_note_contract_v3() -> None:
    checked = [
        *sorted((REPO_ROOT / "skills").glob("*/SKILL.md")),
        REPO_ROOT / "references" / "assets" / "keep-summarizing" / "workflow.md",
        REPO_ROOT / "references" / "evals" / "keep-summarizing" / "evals.json",
        REPO_ROOT / "references" / "evals" / "orchestration" / "evals.json",
        REPO_ROOT / "references" / "evals" / "development" / "evals.json",
    ]
    for path in checked:
        text = path.read_text(encoding="utf-8")
        referenced = set(KS_TOKEN_RE.findall(text))
        unexpected = sorted(referenced - ALLOWED_KS_IDENTIFIERS)
        assert unexpected == [], f"{path.relative_to(REPO_ROOT)} references non-canonical ks-* identifiers: {unexpected}"

    for rel in (
        "references/assets/keep-summarizing/workflow.md",
        "skills/ks-doctor/SKILL.md",
        "skills/ks-write-knowledge/SKILL.md",
    ):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "note-contract-v3" in text, f"{rel} must point to note-contract-v3"
        assert "note-contract-v2" not in text, f"{rel} must not cite stale note-contract-v2"
        assert "schema_version: 2" not in text, f"{rel} must not cite stale schema_version: 2"


def test_consolidated_ks_skills_stay_within_instruction_audit_budgets() -> None:
    sys.path.insert(0, str(REPO_ROOT / "scripts" / "work-bundle"))
    try:
        import instruction_audit

        report = instruction_audit.audit_instructions(REPO_ROOT)
        assert report["broken_references"] == [], report["broken_references"]
        exceeded = {item["path"] for item in report["soft_threshold_files"]}
        for path in ks_skill_paths():
            rel = path.relative_to(REPO_ROOT).as_posix()
            assert rel not in exceeded, f"{rel} exceeded instruction-audit soft word budget: {report['soft_threshold_files']}"
    finally:
        if sys.path and sys.path[0] == str(REPO_ROOT / "scripts" / "work-bundle"):
            sys.path.pop(0)
