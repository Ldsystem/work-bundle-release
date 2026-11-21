from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import importlib.util
from pathlib import Path
import re

_core_spec = importlib.util.spec_from_file_location("_work_bundle_core", Path(__file__).with_name("core.py"))
if _core_spec is None or _core_spec.loader is None:
    raise ImportError("cannot load Work-Bundle core")
_work_bundle_core = importlib.util.module_from_spec(_core_spec)
_core_spec.loader.exec_module(_work_bundle_core)
out = _work_bundle_core.out
WBArgumentParser = _work_bundle_core.WBArgumentParser
from workspace_resources import _load_yaml


WORD = re.compile(r"\b[\w]+(?:[-'][\w]+)*\b", re.UNICODE)
RULE_LOADING_HEADING = re.compile(r"^## Rule Loading(?: \(mandatory\))?\s*$", re.MULTILINE)
INLINE_REF_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_./-])((?:rules/[A-Za-z0-9_./*-]+\.md|references/[A-Za-z0-9_./*-]+(?:\.[A-Za-z0-9]+|/)))"
)
BACKTICK_REF_PATTERN = re.compile(r"`((?:rules/[^`\s]+\.md|references/[^`\s]+))`")
PLACEHOLDER_CHARS = set("*?<>{}$")

DEFAULT_RULE_SOFT_BUDGET = 450
DEFAULT_ORCH_SKILL_SOFT_BUDGET = 900
DEFAULT_SKILL_SOFT_BUDGET = 600


def word_count(text: str) -> int:
    return len(WORD.findall(text))


def validate_discovery_fixtures(payload: object) -> list[str]:
    """Check agent-authored scenario shapes; never evaluate trigger meaning."""
    if not isinstance(payload, dict) or set(payload) != {"fixtures"} or not isinstance(payload["fixtures"], list):
        return ["discovery_fixtures:fixtures_list_required"]
    failures, seen = [], set()
    fields = {"id", "relation", "actor", "stage", "observable_signals", "selected_rule_ids", "carried_rule_ids"}
    for number, fixture in enumerate(payload["fixtures"]):
        prefix = f"discovery_fixtures:{number}"
        if not isinstance(fixture, dict) or set(fixture) != fields:
            failures.append(f"{prefix}:record_shape")
            continue
        for key in ("id", "stage"):
            if not isinstance(fixture[key], str) or not fixture[key].strip():
                failures.append(f"{prefix}:invalid:{key}")
        rule_id = fixture["id"]
        if isinstance(rule_id, str):
            if rule_id in seen:
                failures.append(f"{prefix}:duplicate_id:{rule_id}")
            seen.add(rule_id)
        if fixture["relation"] not in ("positive", "negative", "adjacent", "worker"):
            failures.append(f"{prefix}:invalid:relation")
        if fixture["actor"] not in ("controller", "worker"):
            failures.append(f"{prefix}:invalid:actor")
        if fixture["relation"] == "worker" and fixture["actor"] != "worker":
            failures.append(f"{prefix}:worker_actor_required")
        signals = fixture["observable_signals"]
        if not isinstance(signals, dict) or not signals or any(
            not isinstance(key, str) or not key.strip() or not isinstance(values, list)
            or any(not isinstance(value, str) or not value.strip() for value in values)
            for key, values in signals.items()
        ):
            failures.append(f"{prefix}:invalid:observable_signals")
        for key in ("selected_rule_ids", "carried_rule_ids"):
            values = fixture[key]
            if not isinstance(values, list) or any(not isinstance(value, str) or not value.strip() for value in values):
                failures.append(f"{prefix}:invalid:{key}")
            elif len(values) != len(set(values)):
                failures.append(f"{prefix}:duplicate_items:{key}")
    return failures


def _front_matter(text: str) -> dict[str, object]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    try:
        end = next(index for index, line in enumerate(lines[1:], start=1) if line.strip() == "---")
    except StopIteration:
        return {}
    try:
        parsed = _load_yaml("\n".join(lines[1:end]) + "\n")
    except (ValueError, TypeError, SyntaxError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _rule_loading_blocks(text: str) -> list[str]:
    blocks: list[str] = []
    matches = list(RULE_LOADING_HEADING.finditer(text))
    for match in matches:
        following = re.search(r"^#{1,2} (?!#)", text[match.end():], re.MULTILINE)
        end = match.end() + following.start() if following else len(text)
        blocks.append(text[match.start():end].rstrip() + "\n")
    return blocks


def _instruction_files(root: Path) -> list[tuple[Path, str]]:
    selected: dict[Path, str] = {}
    skills_root = root / "skills"
    rules_root = root / "rules"
    if skills_root.is_dir():
        for path in skills_root.rglob("SKILL.md"):
            if path.is_file() and not path.is_symlink():
                selected[path] = "skill"
    if rules_root.is_dir():
        for path in rules_root.rglob("*.md"):
            if path.is_file() and not path.is_symlink():
                selected[path] = "rule"
    return sorted(selected.items())


def _extract_referenced_paths(text: str) -> list[str]:
    found: set[str] = set()
    for pattern in (BACKTICK_REF_PATTERN, INLINE_REF_PATTERN):
        for match in pattern.finditer(text):
            ref = match.group(1).rstrip(".,:;)")
            if not ref or any(ch in PLACEHOLDER_CHARS for ch in ref):
                continue
            if ".." in Path(ref).parts:
                continue
            found.add(ref)
    return sorted(found)


def _soft_budget_for_file(
    kind: str,
    skill_name: str,
    budgets: dict[str, int],
) -> int:
    if kind == "rule":
        return budgets["rule"]
    if skill_name.startswith("orch-"):
        return budgets["orch_skill"]
    return budgets["skill"]


def audit_instructions(root: Path, *, soft_threshold_words: int | None = None) -> dict[str, object]:
    if soft_threshold_words is not None and soft_threshold_words < 1:
        raise ValueError("WB_INSTRUCTION_AUDIT_THRESHOLD_INVALID")
    if soft_threshold_words is not None:
        soft_budgets = {
            "rule": soft_threshold_words,
            "orch_skill": soft_threshold_words,
            "skill": soft_threshold_words,
        }
    else:
        soft_budgets = {
            "rule": DEFAULT_RULE_SOFT_BUDGET,
            "orch_skill": DEFAULT_ORCH_SKILL_SOFT_BUDGET,
            "skill": DEFAULT_SKILL_SOFT_BUDGET,
        }

    root = root.expanduser().resolve()
    files: list[dict[str, object]] = []
    always_loaded: list[str] = []
    always_words = 0
    repeated: dict[str, list[dict[str, object]]] = defaultdict(list)
    broken_references: list[dict[str, str]] = []
    rule_ids: set[str] = set()
    skill_names: set[str] = set()

    for path, kind in _instruction_files(root):
        text = path.read_text(encoding="utf-8")
        relative = path.relative_to(root).as_posix()
        count = word_count(text)
        front_matter = _front_matter(text)
        skill_name = ""
        if kind == "skill":
            raw_name = front_matter.get("name")
            skill_name = raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else path.parent.name
            skill_names.add(skill_name)
        else:
            raw_id = front_matter.get("id")
            rule_id = raw_id.strip() if isinstance(raw_id, str) and raw_id.strip() else path.stem
            rule_ids.add(rule_id)

        budget = _soft_budget_for_file(kind, skill_name, soft_budgets)
        description = str(front_matter.get("description") or "") if kind == "skill" else ""
        item: dict[str, object] = {
            "path": relative,
            "kind": kind,
            "word_count": count,
            "soft_budget": budget,
        }
        if kind == "skill":
            item["description_length"] = {
                "characters": len(description),
                "words": word_count(description),
            }
        files.append(item)
        if kind == "rule" and front_matter.get("load") == "always":
            always_loaded.append(relative)
            always_words += count
        for block in _rule_loading_blocks(text):
            digest = hashlib.sha256(block.encode("utf-8")).hexdigest()
            repeated[digest].append({"path": relative, "word_count": word_count(block)})
        for ref in _extract_referenced_paths(text):
            target = root / ref
            exists = target.is_dir() if ref.endswith("/") else target.exists()
            if not exists and kind == "skill" and ref.startswith("references/"):
                local_target = path.parent / ref
                exists = local_target.is_dir() if ref.endswith("/") else local_target.exists()
            if not exists:
                broken_references.append({"path": relative, "reference": ref})

    repeated_blocks: list[dict[str, object]] = []
    for digest, occurrences in sorted(repeated.items()):
        if len(occurrences) < 2:
            continue
        repeated_blocks.append({
            "sha256": digest,
            "occurrences": len(occurrences),
            "word_count": occurrences[0]["word_count"],
            "files": [str(item["path"]) for item in occurrences],
        })
    threshold_files = [
        {
            "path": str(item["path"]),
            "kind": str(item["kind"]),
            "word_count": int(item["word_count"]),
            "soft_budget": int(item["soft_budget"]),
        }
        for item in files
        if int(item["word_count"]) > int(item["soft_budget"])
    ]
    return {
        "status": "reported",
        "root": str(root),
        "soft_threshold_words": soft_threshold_words,
        "soft_budgets": soft_budgets,
        "files": files,
        "always_loaded_rules": {
            "files": always_loaded,
            "total_words": always_words,
        },
        "repeated_rule_loading_blocks": repeated_blocks,
        "soft_threshold_files": threshold_files,
        "broken_references": broken_references,
        "mirror_rule_ids": sorted(rule_ids & skill_names),
    }


def cmd_instruction_audit(argv: list[str]) -> int:
    parser = WBArgumentParser(prog="wb.py instruction-audit")
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--soft-threshold-words", type=int, default=None)
    parser.add_argument("--discovery-fixtures", type=Path, help="Agent-authored YAML scenarios; shape checks only.")
    parsed = parser.parse_args(argv)
    try:
        result = audit_instructions(parsed.root, soft_threshold_words=parsed.soft_threshold_words)
        if parsed.discovery_fixtures:
            from rules import load_rule_yaml
            failures = validate_discovery_fixtures(load_rule_yaml(parsed.discovery_fixtures.read_text(encoding="utf-8")))
            result["discovery_fixtures"] = {"status": "issues-found" if failures else "shape-valid", "failures": failures,
                                            "semantic_assessment": "agent-owned"}
    except (OSError, ValueError) as exc:
        code = str(exc) if str(exc).startswith("WB_") else "WB_INSTRUCTION_AUDIT_FAILED"
        out({"command": "instruction-audit", "status": "blocked", "failure_code": code})
        return 1
    out({"command": "instruction-audit", **result})
    return 1 if result.get("discovery_fixtures", {}).get("failures") else 0
