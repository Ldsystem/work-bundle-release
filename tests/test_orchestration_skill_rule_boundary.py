from __future__ import annotations

from pathlib import Path
import json
import re
import subprocess


REPO_ROOT = Path(__file__).resolve().parents[1]
STAGE5_SKILLS = ("orch-execute-plan", "orch-create-handoff", "orch-review-plan")


def read(path: str) -> str:
    return (REPO_ROOT / path).read_text(encoding="utf-8")


def test_review_skills_reference_existing_rules() -> None:
    for name in STAGE5_SKILLS:
        text = read(f"skills/{name}/SKILL.md")
        for rule_path in re.findall(r"`(rules/orchestration/[^`]+)`", text):
            assert (REPO_ROOT / rule_path).is_file(), f"{name}: {rule_path}"


def test_instruction_audit_reports_current_rule_loading_heading(tmp_path: Path) -> None:
    for name in ("one", "two"):
        skill = tmp_path / "skills" / name / "SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text(
            f"---\nname: {name}\ndescription: Test skill.\n---\n\n"
            "## Rule Loading\n\nRead indexed rules.\n",
            encoding="utf-8",
        )
    result = subprocess.run(
        ["python3", "scripts/wb.py", "instruction-audit", "--root", str(tmp_path)],
        cwd=REPO_ROOT,
        text=True,
        capture_output=True,
        check=True,
    )
    report = json.loads(result.stdout)
    assert report["repeated_rule_loading_blocks"][0]["occurrences"] == 2
