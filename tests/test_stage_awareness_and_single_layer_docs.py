from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]


def _read(rel_path: str) -> str:
    return (REPO_ROOT / rel_path).read_text(encoding="utf-8")


def _parse_front_matter(text: str) -> dict[str, object]:
    lines = text.splitlines()
    assert lines and lines[0].strip() == "---", "missing YAML front matter opening fence"
    end = next(i for i, line in enumerate(lines[1:], start=1) if line.strip() == "---")
    parsed = yaml.safe_load("\n".join(lines[1:end]) + "\n")
    assert isinstance(parsed, dict)
    return parsed


def test_word_budgets_and_instruction_audit_clean() -> None:
    sys.path.insert(0, str(REPO_ROOT / "scripts" / "work-bundle"))
    try:
        import instruction_audit

        budgets: dict[str, int] = {
            "rules/pattern-first-composition.md": 300,
            "rules/bottom-up-composition-and-closure.md": 300,
            "rules/orchestration/orch-artifact-authoring.md": 450,
            "rules/orchestration/orch-orchestration-boundary.md": 450,
            "skills/orch-design-architecture/SKILL.md": 600,
            "skills/orch-create-specification/SKILL.md": 900,
            "skills/orch-create-implementation-plan/SKILL.md": 900,
            "skills/orch-execute-plan/SKILL.md": 900,
            "skills/orch-create-handoff/SKILL.md": 900,
            "skills/orch-review-plan/SKILL.md": 900,
            "skills/dev-create-task-plan/SKILL.md": 600,
        }
        for rel, cap in budgets.items():
            text = _read(rel)
            split_words = len(text.split())
            audit_words = instruction_audit.word_count(text)
            assert split_words <= cap, f"{rel} exceeded {cap}W (split={split_words})"
            assert audit_words <= cap, f"{rel} exceeded {cap}W (instruction_audit={audit_words})"

        report = instruction_audit.audit_instructions(REPO_ROOT)
        assert report["broken_references"] == [], report["broken_references"]
        exceeded = {item["path"] for item in report["soft_threshold_files"]}
        for rel in budgets:
            assert rel not in exceeded, f"{rel} exceeded instruction_audit soft budget: {report['soft_threshold_files']}"
    finally:
        if sys.path and sys.path[0] == str(REPO_ROOT / "scripts" / "work-bundle"):
            sys.path.pop(0)


def test_rules_index_trigger_parity_and_validation() -> None:
    sys.path.insert(0, str(REPO_ROOT / "scripts" / "work-bundle"))
    try:
        import rules as rules_module

        rules_root = REPO_ROOT / "rules"
        assert rules_module.validate_index(rules_root) == []
        for rel in (
            "pattern-first-composition.md",
            "bottom-up-composition-and-closure.md",
            "orchestration/orch-artifact-authoring.md",
            "orchestration/orch-orchestration-boundary.md",
        ):
            assert rules_module.validate_rule_file(rules_root, rules_root / rel) == []
    finally:
        if sys.path and sys.path[0] == str(REPO_ROOT / "scripts" / "work-bundle"):
            sys.path.pop(0)

    index = yaml.safe_load(_read("rules/index.yaml"))
    by_id = {entry["id"]: entry for entry in index["rules"]}

    for rule_id, required_tokens in (
        ("pattern-first-composition", ("standalone", "lightweight", "outline", "specification")),
        ("bottom-up-composition-and-closure", ("standalone", "lightweight", "phase", "task")),
    ):
        entry = by_id[rule_id]
        front_matter = _parse_front_matter(_read(f"rules/{rule_id}.md"))
        assert entry["load"] == "conditional"
        assert entry["enforcement"] == "must"
        assert entry["requires"] == []
        assert entry["applies_when"] == front_matter["applies_when"]

        joined = " ".join(entry["applies_when"]).lower()
        for token in required_tokens:
            assert token in joined, f"{rule_id} applies_when missing {token!r}"
        assert "orch-design-architecture" not in joined


def test_two_flowchart_carrier_philosophy_and_path_proportionality_in_rules() -> None:
    pfc = _read("rules/pattern-first-composition.md")
    buc = _read("rules/bottom-up-composition-and-closure.md")
    authoring = _read("rules/orchestration/orch-artifact-authoring.md")
    boundary = _read("rules/orchestration/orch-orchestration-boundary.md")

    for text, label in ((pfc, "pattern-first-composition"), (buc, "bottom-up-composition-and-closure")):
        assert "business_flow" in text, f"{label} must anchor business_flow"
        assert "implementation_flow" in text, f"{label} must anchor implementation_flow"
        assert "orch-design-architecture" in text, f"{label} must distinguish orch-design-architecture"
        assert "outline-specification-v3" in text, f"{label} must name outline-specification-v3 extension"
        lowered = text.lower()
        assert "direct" in lowered and "lightweight" in lowered and "full orchestration" in lowered

    assert "node" in pfc.lower() and "root" in pfc.lower()
    assert "outputs[]" in buc and "inputs[].from" in buc

    for token in (
        "business_flow",
        "implementation_flow",
        "outline-specification-v3",
        "--outline-id",
        "--stage-id",
        "project.yaml",
        "validate-plan",
        "files.read",
        "files.forbidden",
        "spec.scope.forbidden",
        "MOD-*.excludes",
        "task.forbidden_files",
        "sidecar",
    ):
        assert token in authoring, f"orch-artifact-authoring.md missing {token!r}"
    assert "blocks sibling writes" not in authoring.lower()

    for token in (
        "validate-plan",
        "ready-wave",
        "files.read",
        "files.forbidden",
        "write-only",
        "spec.scope.forbidden",
        "MOD-*.excludes",
        "task.forbidden_files",
    ):
        assert token in boundary, f"orch-orchestration-boundary.md missing {token!r}"
    assert "blocks sibling writes" not in boundary.lower()


def test_all_six_orch_skills_and_dev_create_task_plan_single_layer_alignment() -> None:
    arch = _read("skills/orch-design-architecture/SKILL.md")
    guide = _read("skills/orch-design-architecture/references/outline-and-contract-guide.md")
    for token in (
        "orch.py guide",
        "outline-specification-v3.md",
        "orch-open-questions",
        "tendency",
        "orch.py guide write-spec",
        "business_flow",
        "implementation_flow",
        "--outline-id",
        "--stage-id",
        "business_flow_seeds",
        "implementation_flow_seeds",
        "build-task-brief",
    ):
        assert token in arch, f"orch-design-architecture/SKILL.md missing {token!r}"
    assert "never duplicate outline fields onto `specification-v3`" in arch.lower()
    for dup_token in ("transitional-compromise", "convenience-tradeoff"):
        assert dup_token not in arch
        assert dup_token not in guide
    for token in (
        "--outline-id",
        "--stage-id",
        "business_flow_seeds",
        "implementation_flow_seeds",
        "validate-plan",
        "`source_flow_context` (`business_targets`, `target_gaps`, `upstream_contracts`, `relations`)",
    ):
        assert token in guide, f"outline-and-contract-guide.md missing {token!r}"

    spec = _read("skills/orch-create-specification/SKILL.md")
    for token in (
        "business_flow",
        "implementation_flow",
        "outline-specification-v3",
        "--outline-id",
        "--stage-id",
        "business_flow_seeds",
        "implementation_flow_seeds",
        "orch-design-architecture",
        "orch-open-questions",
        "tendency",
        "orch.py guide write-spec",
        "pattern-first-composition",
    ):
        assert token in spec, f"orch-create-specification/SKILL.md missing {token!r}"
    for dup_token in ("transitional-compromise", "convenience-tradeoff"):
        assert dup_token not in spec

    plan = _read("skills/orch-create-implementation-plan/SKILL.md")
    for token in (
        "implementation_flow",
        "source_node_ids",
        "inputs[].from",
        "--source-node-id",
        "validate-plan",
        "write-task",
        "source_files",
        "target_files",
        "forbidden_files",
        "spec.scope.forbidden",
        "MOD-*.excludes",
        "project.yaml",
        "pattern-first-composition",
        "bottom-up-composition-and-closure",
    ):
        assert token in plan, f"orch-create-implementation-plan/SKILL.md missing {token!r}"
    assert "files.write" not in plan
    assert "oneOf" not in plan

    execute = _read("skills/orch-execute-plan/SKILL.md")
    for token in (
        "ready-wave",
        "build-task-brief",
        "decisions[]",
        "source_flow_context",
        "business_targets",
        "target_gaps",
        "accepted_dependencies",
        "files.read",
        "files.forbidden",
        "spec.scope.forbidden",
        "MOD-*.excludes",
        "task.forbidden_files",
        "execution-root",
        "bottom-up-composition-and-closure",
    ):
        assert token in execute, f"orch-execute-plan/SKILL.md missing {token!r}"
    assert "blocks sibling writes" not in execute.lower()

    handoff = _read("skills/orch-create-handoff/SKILL.md")
    for token in ("implementation_flow", "node_id:output_id", "accepted_dependencies", "executor-result-v2"):
        assert token in handoff, f"orch-create-handoff/SKILL.md missing {token!r}"

    review = _read("skills/orch-review-plan/SKILL.md")
    for token in (
        "implementation_flow",
        "business_flow",
        "inputs[].from",
        "outputs[]",
        "business_target_ids",
        "gap_ids",
        "files.forbidden",
        "bottom-up-composition-and-closure",
    ):
        assert token in review, f"orch-review-plan/SKILL.md missing {token!r}"

    light = _read("skills/dev-create-task-plan/SKILL.md")
    for token in (
        "pattern-first-composition",
        "bottom-up-composition-and-closure",
        "orch-create-specification",
        "orch-create-implementation-plan",
        "orch-design-architecture",
    ):
        assert token in light, f"dev-create-task-plan/SKILL.md missing {token!r}"


def test_mapped_references_and_eval_fixtures_in_lockstep() -> None:
    for doc in (
        "references/assets/orchestration/workflow.md",
        "scripts/orchestration/README.md",
        "AGENTS.md",
        "README.md",
    ):
        text = _read(doc)
        for token in (
            "business_flow",
            "implementation_flow",
            "outline-specification-v3",
            "validate-plan",
            "ready-wave",
            "orch-design-architecture",
        ):
            assert token in text, f"{doc} missing {token!r}"

    for doc in ("references/assets/orchestration/workflow.md", "scripts/orchestration/README.md"):
        text = _read(doc)
        for target in re.findall(r"\]\(([^)]+)\)", text):
            if not target.startswith(("http:", "https:", "#")):
                assert (REPO_ROOT / doc).parent.joinpath(target).resolve().exists(), f"{doc} broken link: {target}"

    orch_evals = json.loads(_read("references/evals/orchestration/evals.json"))
    for section in ("evals", "v4_evals"):
        items = orch_evals[section]
        assert items
        ids = [item["id"] for item in items]
        assert len(ids) == len(set(ids)), f"duplicate IDs in orchestration/evals.json[{section}]"
        for item in items:
            if "prompt" in item:
                assert item["prompt"].strip()
                assert item["expected_output"].strip()
                assert isinstance(item["files"], list)
    orch_v4_ids = {item["id"] for item in orch_evals["v4_evals"]}
    assert {
        "two-flowchart-carrier-and-outline-projection",
        "path-proportionality-and-lightweight-escalation",
        "ready-wave-validate-plan-and-write-only-fences",
        "bottom-up-seam-and-business-target-review",
    } <= orch_v4_ids

    sf_evals = json.loads(_read("references/evals/semantic-flow/evals.json"))["evals"]
    assert sf_evals
    sf_ids = [item["id"] for item in sf_evals]
    assert len(sf_ids) == len(set(sf_ids))
    assert all(item["prompt"].strip() and item["expected_output"].strip() and isinstance(item["files"], list) for item in sf_evals)
    sf_blob = json.dumps(sf_evals)
    for token in ("business_flow", "implementation_flow", "business_flow_seeds", "validate-plan", "files.forbidden"):
        assert token in sf_blob, f"semantic-flow/evals.json missing {token!r}"


def test_standalone_independence_and_template_agents_untouched() -> None:
    strict_forbidden = (
        "work-bundle-gui",
        "execution-flow",
        "agent-control-plane",
        "everything-is-mcp",
        "personal-agent-practices",
        "pstack-",
        "human-oriented-expression",
    )
    strict_paths = (
        "rules/pattern-first-composition.md",
        "rules/bottom-up-composition-and-closure.md",
        "rules/orchestration/orch-artifact-authoring.md",
        "rules/orchestration/orch-orchestration-boundary.md",
        "rules/index.yaml",
        "skills/orch-design-architecture/SKILL.md",
        "skills/orch-design-architecture/references/outline-and-contract-guide.md",
        "skills/orch-create-specification/SKILL.md",
        "skills/orch-create-implementation-plan/SKILL.md",
        "skills/orch-execute-plan/SKILL.md",
        "skills/orch-create-handoff/SKILL.md",
        "skills/orch-review-plan/SKILL.md",
        "skills/dev-create-task-plan/SKILL.md",
        "references/assets/orchestration/workflow.md",
        "scripts/orchestration/README.md",
        "AGENTS.md",
    )
    for rel in strict_paths:
        lowered = _read(rel).lower()
        for token in strict_forbidden:
            assert token not in lowered, f"{rel} must not couple to external token {token!r}"

    readme_lower = _read("README.md").lower()
    for token in (
        "work-bundle-gui",
        "agent-control-plane",
        "everything-is-mcp",
        "personal-agent-practices",
        "pstack-",
        "human-oriented-expression",
    ):
        assert token not in readme_lower, f"README.md must not reference {token!r}"

    template_path = REPO_ROOT / "references" / "assets" / "template" / "AGENTS.md"
    assert template_path.is_file()
    template_text = template_path.read_text(encoding="utf-8")
    for forbidden_template_token in (
        "ready-wave",
        "validate-plan",
        "business_flow",
        "implementation_flow",
        "outline-specification-v3",
        "orch-design-architecture",
    ):
        assert forbidden_template_token not in template_text

    if (REPO_ROOT / ".git").exists():
        diff = subprocess.run(
            ["git", "diff", "--exit-code", "references/assets/template/AGENTS.md"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert diff.returncode == 0, f"references/assets/template/AGENTS.md must stay untouched:\n{diff.stdout}"
