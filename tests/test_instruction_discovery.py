from __future__ import annotations

import sys
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/work-bundle"))


def fixture(relation="positive", actor="controller"):
    return {"id": relation, "relation": relation, "actor": actor, "stage": "implementation",
            "observable_signals": {"operation": ["edit"]}, "selected_rule_ids": ["example"],
            "carried_rule_ids": ["example"] if actor == "worker" else []}


def test_discovery_fixture_shapes_cover_agent_authored_positive_negative_adjacent_worker():
    from instruction_audit import validate_discovery_fixtures
    payload = {"fixtures": [fixture("positive"), fixture("negative"), fixture("adjacent"), fixture("worker", "worker")]}
    assert validate_discovery_fixtures(payload) == []
    # Meaning of the signals and selected IDs remains with the author/reviewer.
    payload["fixtures"][0]["observable_signals"] = {"operation": ["no matching keyword"]}
    assert validate_discovery_fixtures(payload) == []


def test_discovery_fixture_shape_rejects_invalid_and_duplicate_records():
    from instruction_audit import validate_discovery_fixtures
    item = fixture("worker", "worker")
    item["carried_rule_ids"] = "example"
    failures = validate_discovery_fixtures({"fixtures": [item, item]})
    assert any("duplicate_id" in failure for failure in failures)
    assert any("carried_rule_ids" in failure for failure in failures)
    assert validate_discovery_fixtures({"fixtures": "wrong"})


def test_discovery_fixture_public_route_reports_only_shape(tmp_path):
    import yaml
    root = tmp_path / "toolkit"
    root.mkdir()
    path = tmp_path / "fixtures.yaml"
    path.write_text(yaml.safe_dump({"fixtures": [fixture()]}))
    argv = [sys.executable, str(ROOT / "scripts/wb.py"), "instruction-audit", "--root", str(root),
            "--discovery-fixtures", str(path)]
    result = subprocess.run(argv, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout)["discovery_fixtures"]
    assert report == {"status": "shape-valid", "failures": [], "semantic_assessment": "agent-owned"}
    path.write_text("fixtures: wrong\n")
    result = subprocess.run(argv, capture_output=True, text=True)
    assert result.returncode == 1
    assert json.loads(result.stdout)["discovery_fixtures"]["failures"] == ["discovery_fixtures:fixtures_list_required"]


def test_repository_cases_have_valid_shape_and_existing_rule_references():
    import yaml
    from instruction_audit import validate_discovery_fixtures
    payload = yaml.safe_load((ROOT / "tests/fixtures/instruction_discovery_v1.yaml").read_text())
    assert validate_discovery_fixtures(payload) == []
    known = {entry["id"] for entry in yaml.safe_load((ROOT / "rules/index.yaml").read_text())["rules"]}
    assert {case["relation"] for case in payload["fixtures"]} == {"positive", "negative", "adjacent", "worker"}
    for case in payload["fixtures"]:
        assert case["observable_signals"]["prompt"]
        assert set(case["selected_rule_ids"]) <= known
        assert set(case["carried_rule_ids"]) <= known
    # These checks establish fixture integrity, not the meaning of any prompt,
    # applicability decision, or semantic coverage of the instruction corpus.


def test_instruction_audit_differentiated_soft_budgets_and_cli_override(tmp_path: Path):
    from instruction_audit import audit_instructions

    (tmp_path / "rules").mkdir(parents=True)
    (tmp_path / "skills/orch-plan").mkdir(parents=True)
    (tmp_path / "skills/wb-helper").mkdir(parents=True)

    (tmp_path / "rules/long-rule.md").write_text(
        "---\nid: long-rule\nload: conditional\n---\n\n" + " ".join(["word"] * 455) + "\n",
        encoding="utf-8",
    )
    (tmp_path / "skills/orch-plan/SKILL.md").write_text(
        "---\nname: orch-plan\ndescription: Orch skill.\n---\n\n" + " ".join(["word"] * 700) + "\n",
        encoding="utf-8",
    )
    (tmp_path / "skills/wb-helper/SKILL.md").write_text(
        "---\nname: wb-helper\ndescription: Ordinary skill.\n---\n\n" + " ".join(["word"] * 610) + "\n",
        encoding="utf-8",
    )

    report = audit_instructions(tmp_path)
    assert report["soft_threshold_words"] is None
    assert report["soft_budgets"] == {"rule": 450, "orch_skill": 900, "skill": 600}
    exceeded = {item["path"]: item["soft_budget"] for item in report["soft_threshold_files"]}
    assert exceeded == {
        "rules/long-rule.md": 450,
        "skills/wb-helper/SKILL.md": 600,
    }

    cli = subprocess.run(
        [sys.executable, str(ROOT / "scripts/wb.py"), "instruction-audit", "--root", str(tmp_path),
         "--soft-threshold-words", "800"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert cli.returncode == 0, cli.stdout + cli.stderr
    cli_report = json.loads(cli.stdout)
    assert cli_report["soft_threshold_words"] == 800
    assert cli_report["soft_budgets"] == {"rule": 800, "orch_skill": 800, "skill": 800}
    assert cli_report["soft_threshold_files"] == []


def test_instruction_audit_detects_broken_references_and_mirror_rules(tmp_path: Path):
    (tmp_path / "rules").mkdir(parents=True)
    (tmp_path / "references").mkdir(parents=True)
    (tmp_path / "skills/wb-sample/references").mkdir(parents=True)
    (tmp_path / "references/existing.yaml").write_text("ok: true\n", encoding="utf-8")
    (tmp_path / "skills/wb-sample/references/local.md").write_text("# Local\n", encoding="utf-8")
    (tmp_path / "rules/wb-sample.md").write_text(
        "---\nid: wb-sample\nload: conditional\n---\n\n"
        "See `references/existing.yaml`, `references/missing.yaml`, `rules/missing-rule.md`, "
        "and wildcard `rules/<scope>/*.md`.\n",
        encoding="utf-8",
    )
    (tmp_path / "skills/wb-sample/SKILL.md").write_text(
        "---\nname: wb-sample\ndescription: Sample.\n---\n\n"
        "Use `references/local.md` and `rules/wb-sample.md`, not references/gone.md.\n",
        encoding="utf-8",
    )

    cli = subprocess.run(
        [sys.executable, str(ROOT / "scripts/wb.py"), "instruction-audit", "--root", str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert cli.returncode == 0, cli.stdout + cli.stderr
    report = json.loads(cli.stdout)
    assert report["mirror_rule_ids"] == ["wb-sample"]
    assert report["broken_references"] == [
        {"path": "rules/wb-sample.md", "reference": "references/missing.yaml"},
        {"path": "rules/wb-sample.md", "reference": "rules/missing-rule.md"},
        {"path": "skills/wb-sample/SKILL.md", "reference": "references/gone.md"},
    ]


def test_repository_instruction_audit_has_zero_mirror_rules():
    from instruction_audit import audit_instructions

    report = audit_instructions(ROOT)
    assert report["mirror_rule_ids"] == []
    assert report["soft_budgets"] == {"rule": 450, "orch_skill": 900, "skill": 600}
    rule_broken = [item for item in report["broken_references"] if item["path"].startswith("rules/")]
    assert rule_broken == [], rule_broken
