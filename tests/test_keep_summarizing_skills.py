import re
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
KS_SKILL_GLOB = "skills/ks-*/SKILL.md"
EXPECTED_KS_SKILLS = {
    "ks-breakdown-design",
    "ks-build-context-pack",
    "ks-detect-structural-update",
    "ks-doctor",
    "ks-extract-valuable-points",
    "ks-guard-scope",
    "ks-maintain-indexes",
    "ks-manage-lifecycle",
    "ks-resolve-conflicts",
    "ks-resolve-open-question",
    "ks-track-open-questions",
    "ks-what-is-helpful",
    "ks-write-knowledge",
}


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


def test_runtime_rules_paths_exist() -> None:
    for path in ks_skill_paths():
        for rule_path in runtime_rule_paths(skill_text(path)):
            target = REPO_ROOT / rule_path
            assert target.is_file(), f"{path.name} cites missing rule {rule_path}"
