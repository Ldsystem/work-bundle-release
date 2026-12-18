from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]


def run_wb(*args: str, cwd: Path | None = None, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    command_env = os.environ.copy()
    if env:
        command_env.update(env)
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts/wb.py"), *args],
        cwd=cwd or REPO_ROOT,
        env=command_env,
        check=False,
        capture_output=True,
        text=True,
    )


def valid_rule_md(
    rule_id: str,
    *,
    applies_when: list[str] | None = None,
    enforcement: str = "mandatory",
    load: str = "conditional",
    extra_front_matter: str = "",
) -> str:
    applies = applies_when if applies_when is not None else ["task runs"]
    applies_yaml = "\n".join(f"  - {item}" for item in applies)
    if enforcement == "advisory":
        body_sections = "## Advisory\n\n- advise\n\n## Avoid\n\n- avoid\n\n"
    else:
        body_sections = "## Must\n\n- must\n\n## Must Not\n\n- must not\n\n"
    return (
        "---\n"
        f"id: {rule_id}\n"
        "applies_when:\n"
        f"{applies_yaml}\n"
        f"enforcement: {enforcement}\n"
        f"load: {load}\n"
        "requires: []\n"
        f"{extra_front_matter}"
        "---\n\n"
        f"# {rule_id}\n\n"
        "## Purpose\n\n- purpose\n\n"
        f"{body_sections}"
        "## Validation\n\n- validate\n\n"
        "## On Violation\n\n- stop\n"
    )


def test_exact_index_mirror_and_dependencies(tmp_path: Path) -> None:
    sys.path.insert(0, str(REPO_ROOT / "scripts/work-bundle"))
    import rules
    import yaml

    root = tmp_path / "rules"
    root.mkdir()
    (root / "first.md").write_text(valid_rule_md("first"))
    (root / "second.md").write_text(valid_rule_md("second"))
    rules.sync_index(root)
    assert rules.validate_index(root) == []
    data = yaml.safe_load((root / "index.yaml").read_text())
    for field, value in (("path", "second.md"), ("load", "manual"), ("enforcement", "advisory"),
                         ("applies_when", ["different"]), ("requires", ["missing"])):
        changed = {"rules": [dict(entry) for entry in data["rules"]]}
        changed["rules"][0][field] = value
        (root / "index.yaml").write_text(yaml.safe_dump(changed))
        failures = rules.validate_index(root)
        assert any(f":mirror_mismatch:first:{field}" in failure for failure in failures), failures
    data["rules"][0]["requires"] = ["second"]
    data["rules"][1]["requires"] = ["first"]
    (root / "index.yaml").write_text(yaml.safe_dump(data))
    assert any("dependency_cycle:" in failure for failure in rules.validate_index(root))
    data["rules"].append(data["rules"][0])
    (root / "index.yaml").write_text(yaml.safe_dump(data))
    assert any("duplicate_rule_id:first" in failure for failure in rules.validate_index(root))


def test_index_rejects_malformed_yaml_shapes(tmp_path: Path) -> None:
    sys.path.insert(0, str(REPO_ROOT / "scripts/work-bundle"))
    import rules
    root = tmp_path / "rules"
    root.mkdir()
    for text in ("rules: wrong\n", "rules: [wrong]\n", "rules: [{id: x}]\n", "rules: [\n",
                 "rules: []\nrules: []\n", "? [a, b]\n: value\n"):
        (root / "index.yaml").write_text(text)
        assert rules.validate_index(root)


def test_scoped_validator_resolves_cross_scope_dependency_graph(tmp_path: Path) -> None:
    toolkit = tmp_path / "toolkit"
    config = tmp_path / "home/.work-bundle"
    project = tmp_path / "workspace"
    toolkit_rules = toolkit / "rules"
    global_rules = config / "rules"
    for root, rule_id, required in ((toolkit_rules, "toolkit-base", []), (global_rules, "global-rule", ["toolkit-base"])):
        root.mkdir(parents=True)
        body = valid_rule_md(rule_id).replace("requires: []", "requires: [" + ", ".join(required) + "]")
        (root / f"{rule_id}.md").write_text(body)
        assert run_wb("create-rules", str(root)).returncode == 0
    env = {"WB_WORK_BUNDLE_ROOT": str(toolkit), "HOME": str(config.parent), "USERPROFILE": str(config.parent)}
    result = run_wb("validate-rules", "--scope", "global", "--project-root", str(project), env=env)
    assert result.returncode == 0, result.stdout + result.stderr


def test_validate_current_rules_passes() -> None:
    sys.path.insert(0, str(REPO_ROOT / "scripts" / "work-bundle"))
    try:
        import rules as rules_module

        rules_root = REPO_ROOT / "rules"
        for path in rules_module.markdown_rules(rules_root):
            failures = rules_module.validate_rule_file(rules_root, path)
            assert failures == [], failures
        index_failures = rules_module.validate_index(rules_root)
        assert index_failures == [], index_failures
    finally:
        if sys.path and sys.path[0] == str(REPO_ROOT / "scripts" / "work-bundle"):
            sys.path.pop(0)


def test_validate_rules_rejects_scoped_rules_root(tmp_path: Path) -> None:
    root = tmp_path / "rules" / "work-bundle"
    root.mkdir(parents=True)
    (root / "wb-scoped-root.md").write_text(valid_rule_md("wb-scoped-root"), encoding="utf-8")

    result = run_wb("validate-rules", str(root))
    assert result.returncode == 1
    failures = json.loads(result.stdout)["failures"]
    assert any("scoped_rules_root_not_allowed" in failure for failure in failures)
    assert json.loads(result.stdout)["scope"] == "explicit"


def test_create_rules_rejects_scoped_rules_root(tmp_path: Path) -> None:
    root = tmp_path / "rules" / "work-bundle"
    root.mkdir(parents=True)
    (root / "wb-scoped-root.md").write_text(valid_rule_md("wb-scoped-root"), encoding="utf-8")

    result = run_wb("create-rules", str(root))
    assert result.returncode == 1
    failures = json.loads(result.stdout)["failures"]
    assert any("scoped_rules_root_not_allowed" in failure for failure in failures)
    assert not (root / "index.yaml").exists()


def test_scoped_validate_rules_resolves_toolkit_root(tmp_path: Path) -> None:
    toolkit = tmp_path / "toolkit"
    root = toolkit / "rules"
    scope = root / "work-bundle"
    scope.mkdir(parents=True)
    (scope / "wb-valid-rule.md").write_text(valid_rule_md("wb-valid-rule"), encoding="utf-8")
    created = run_wb("create-rules", str(root), env={"WB_WORK_BUNDLE_ROOT": str(toolkit)})
    assert created.returncode == 0, created.stdout + created.stderr

    result = run_wb(
        "validate-rules",
        "--scope",
        "toolkit",
        "--project-root",
        str(toolkit),
        env={"WB_WORK_BUNDLE_ROOT": str(toolkit)},
    )
    payload = json.loads(result.stdout)
    assert result.returncode == 0, result.stdout + result.stderr
    assert payload["scope"] == "toolkit"
    assert Path(payload["rules_root"]) == root.resolve()


def test_scoped_validate_rules_resolves_global_and_project_roots(tmp_path: Path) -> None:
    toolkit = tmp_path / "toolkit"
    (toolkit / "rules").mkdir(parents=True)
    (toolkit / "rules/index.yaml").write_text("rules: []\n")
    env = {"HOME": str(tmp_path), "USERPROFILE": str(tmp_path), "WB_WORK_BUNDLE_ROOT": str(toolkit)}
    config = tmp_path / ".work-bundle"
    global_root = config / "rules"
    project = tmp_path / "project"
    project_root = project / ".work-bundle" / "rules"
    for root, rule_id in [(global_root, "global-cross-cutting"), (project_root, "project-cross-cutting")]:
        root.mkdir(parents=True)
        (root / f"{rule_id}.md").write_text(valid_rule_md(rule_id), encoding="utf-8")
        assert run_wb(
            "create-rules",
            str(root),
            env=env,
        ).returncode == 0

    global_result = run_wb(
        "validate-rules",
        "--scope",
        "global",
        env=env,
    )
    global_payload = json.loads(global_result.stdout)
    assert global_result.returncode == 0, global_result.stdout + global_result.stderr
    assert global_payload["scope"] == "global"
    assert Path(global_payload["rules_root"]) == global_root.resolve()

    project_result = run_wb(
        "validate-rules",
        "--scope",
        "project",
        "--project-root",
        str(project),
        env=env,
    )
    project_payload = json.loads(project_result.stdout)
    assert project_result.returncode == 0, project_result.stdout + project_result.stderr
    assert project_payload["scope"] == "project"
    assert Path(project_payload["rules_root"]) == project_root.resolve()


def test_toolkit_create_rules_blocks_when_project_root_differs_from_work_bundle_root(tmp_path: Path) -> None:
    toolkit = tmp_path / "toolkit"
    (toolkit / "rules").mkdir(parents=True)
    project = tmp_path / "project"
    project.mkdir()

    result = run_wb(
        "create-rules",
        "--scope",
        "toolkit",
        "--project-root",
        str(project),
        env={"WB_WORK_BUNDLE_ROOT": str(toolkit)},
    )
    payload = json.loads(result.stdout)
    assert result.returncode == 1
    assert payload["status"] == "blocked"
    assert any("toolkit_scope_write_forbidden" in failure for failure in payload["failures"])


def test_effective_rule_registry_reports_optional_missing_and_duplicate_ids(tmp_path: Path) -> None:
    sys.path.insert(0, str(REPO_ROOT / "scripts" / "work-bundle"))
    old_root = os.environ.get("WB_WORK_BUNDLE_ROOT")
    old_home = os.environ.get("HOME")
    old_userprofile = os.environ.get("USERPROFILE")
    try:
        os.environ["WB_WORK_BUNDLE_ROOT"] = str(tmp_path / "toolkit")
        os.environ["HOME"] = str(tmp_path / "home")
        os.environ["USERPROFILE"] = str(tmp_path / "home")
        sys.modules.pop("rules", None)
        import rules as rules_module

        toolkit_root = tmp_path / "toolkit" / "rules"
        project = tmp_path / "project"
        project_rules = project / ".work-bundle" / "rules"
        for root in [toolkit_root, project_rules]:
            (root / "work-bundle").mkdir(parents=True)
            (root / "work-bundle" / "wb-duplicate.md").write_text(valid_rule_md("wb-duplicate"), encoding="utf-8")
            rules_module.sync_index(root)

        registry = rules_module.build_effective_rule_registry(project)
        assert registry["status"] == "issues-found"
        assert "global" in registry["missing_optional"]
        assert any(str(failure).startswith("duplicate_rule_id:wb-duplicate:") for failure in registry["failures"])

        (toolkit_root / "index.yaml").unlink()
        missing_toolkit = rules_module.build_effective_rule_registry(project)
        assert any(str(failure).startswith("toolkit:index_missing:") for failure in missing_toolkit["failures"])

        rules_module.sync_index(toolkit_root)
        (project_rules / "work-bundle" / "wb-duplicate.md").unlink()
        first = project_rules / "work-bundle" / "wb-first.md"
        second = project_rules / "work-bundle" / "wb-second.md"
        first.write_text(valid_rule_md("wb-first").replace("requires: []", "requires:\n  - wb-unlisted"), encoding="utf-8")
        rules_module.sync_index(project_rules)
        missing_dependency = rules_module.build_effective_rule_registry(project)
        assert "missing_required_rule:wb-first:wb-unlisted" in missing_dependency["failures"]

        first.write_text(valid_rule_md("wb-first").replace("requires: []", "requires:\n  - wb-second"), encoding="utf-8")
        second.write_text(valid_rule_md("wb-second").replace("requires: []", "requires:\n  - wb-first"), encoding="utf-8")
        rules_module.sync_index(project_rules)
        dependency_cycle = rules_module.build_effective_rule_registry(project)
        assert any(str(failure).startswith("dependency_cycle:") for failure in dependency_cycle["failures"])
    finally:
        if old_root is None:
            os.environ.pop("WB_WORK_BUNDLE_ROOT", None)
        else:
            os.environ["WB_WORK_BUNDLE_ROOT"] = old_root
        if old_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = old_home
        if old_userprofile is None:
            os.environ.pop("USERPROFILE", None)
        else:
            os.environ["USERPROFILE"] = old_userprofile
        if sys.path and sys.path[0] == str(REPO_ROOT / "scripts" / "work-bundle"):
            sys.path.pop(0)


def test_validate_rules_rejects_nested_scope_index(tmp_path: Path) -> None:
    root = tmp_path / "rules"
    scope = root / "work-bundle"
    scope.mkdir(parents=True)
    (scope / "wb-valid-rule.md").write_text(valid_rule_md("wb-valid-rule"), encoding="utf-8")
    (scope / "index.yaml").write_text("rules: []\n", encoding="utf-8")

    result = run_wb("validate-rules", str(root))
    assert result.returncode == 1
    failures = json.loads(result.stdout)["failures"]
    assert "work-bundle/index.yaml:nested_index_not_allowed" in failures


def test_create_rules_migrates_legacy_yaml_to_markdown(tmp_path: Path) -> None:
    root = tmp_path / "rules"
    root.mkdir()
    (root / "legacy.yaml").write_text(
        "\n".join(
            [
                "id: rule-legacy",
                "status: current",
                "scope: work-bundle",
                "enable_when: [legacy activation]",
                "severity: must",
                "required_behavior: [do required work]",
                "prohibited_behavior: [do not do prohibited work]",
                "validation: [inspect migrated rule]",
                "source_authority: [legacy source]",
                "",
            ]
        ),
        encoding="utf-8",
    )

    created = run_wb("create-rules", str(root))
    assert created.returncode == 0, created.stdout + created.stderr
    assert not (root / "legacy.yaml").exists()
    assert (root / "legacy.md").exists()
    text = (root / "legacy.md").read_text(encoding="utf-8")
    assert "severity:" not in text
    assert "source_authority:" not in text
    assert "enforcement: mandatory" in text
    assert "## Must\n" in text
    assert "## Must Not\n" in text

    validated = run_wb("validate-rules", str(root))
    assert validated.returncode == 0, validated.stdout + validated.stderr
    assert json.loads(validated.stdout)["warnings"] == []


def test_create_rules_migrates_legacy_warning_yaml_to_advisory_headings(tmp_path: Path) -> None:
    root = tmp_path / "rules"
    root.mkdir()
    (root / "advisory-legacy.yaml").write_text(
        "\n".join(
            [
                "id: rule-advisory-legacy",
                "enable_when: [advisory check runs]",
                "severity: warning",
                "required_behavior: [prefer concise helpers]",
                "prohibited_behavior: [avoid redundant indirection]",
                "",
            ]
        ),
        encoding="utf-8",
    )

    created = run_wb("create-rules", str(root))
    assert created.returncode == 0, created.stdout + created.stderr
    text = (root / "advisory-legacy.md").read_text(encoding="utf-8")
    assert "enforcement: advisory" in text
    assert "## Advisory\n" in text
    assert "## Avoid\n" in text
    assert "## Must\n" not in text
    assert "## Must Not\n" not in text

    validated = run_wb("validate-rules", str(root))
    assert validated.returncode == 0, validated.stdout + validated.stderr
    payload = json.loads(validated.stdout)
    assert payload["failures"] == []
    assert payload["warnings"] == []


def test_validate_rules_rejects_prohibited_front_matter(tmp_path: Path) -> None:
    root = tmp_path / "rules"
    root.mkdir()
    (root / "bad.md").write_text(
        valid_rule_md("bad-rule", extra_front_matter="scope: work-bundle\n"),
        encoding="utf-8",
    )
    (root / "index.yaml").write_text(
        "rules:\n"
        "  - id: bad-rule\n"
        "    path: bad.md\n"
        "    applies_when:\n"
        "      - bad activation\n"
        "    enforcement: mandatory\n"
        "    load: conditional\n"
        "    requires: []\n",
        encoding="utf-8",
    )

    result = run_wb("validate-rules", str(root))
    assert result.returncode == 1
    failures = json.loads(result.stdout)["failures"]
    assert "bad.md:prohibited_front_matter:scope" in failures


def test_validate_rules_rejects_empty_applies_when(tmp_path: Path) -> None:
    root = tmp_path / "rules"
    root.mkdir()
    (root / "work-bundle").mkdir()
    (root / "work-bundle" / "wb-empty-when.md").write_text(
        valid_rule_md("wb-empty-when", applies_when=[]),
        encoding="utf-8",
    )
    run_wb("create-rules", str(root))

    result = run_wb("validate-rules", str(root))
    assert result.returncode == 1
    failures = json.loads(result.stdout)["failures"]
    assert "work-bundle/wb-empty-when.md:empty_applies_when" in failures


def test_validate_rules_rejects_forbidden_global_path(tmp_path: Path) -> None:
    root = tmp_path / "rules"
    global_dir = root / "global"
    global_dir.mkdir(parents=True)
    (global_dir / "bad.md").write_text(valid_rule_md("cross-cutting-rule"), encoding="utf-8")
    run_wb("create-rules", str(root))

    result = run_wb("validate-rules", str(root))
    assert result.returncode == 1
    failures = json.loads(result.stdout)["failures"]
    assert "global/bad.md:forbidden_path:global" in failures


def test_validate_rules_rejects_scoped_rule_at_rules_root(tmp_path: Path) -> None:
    root = tmp_path / "rules"
    root.mkdir()
    (root / "wb-at-root.md").write_text(valid_rule_md("wb-at-root"), encoding="utf-8")
    run_wb("create-rules", str(root))

    result = run_wb("validate-rules", str(root))
    assert result.returncode == 1
    failures = json.loads(result.stdout)["failures"]
    assert "wb-at-root.md:scoped_rule_at_root:wb-at-root:work-bundle" in failures


def test_validate_rules_accepts_valid_scoped_placement(tmp_path: Path) -> None:
    root = tmp_path / "rules"
    scope = root / "work-bundle"
    scope.mkdir(parents=True)
    (scope / "wb-valid-rule.md").write_text(valid_rule_md("wb-valid-rule"), encoding="utf-8")
    run_wb("create-rules", str(root))

    result = run_wb("validate-rules", str(root))
    assert result.returncode == 0, result.stdout + result.stderr


def test_validate_rules_accepts_vague_applies_when_mechanically(tmp_path: Path) -> None:
    root = tmp_path / "rules"
    scope = root / "work-bundle"
    scope.mkdir(parents=True)
    (scope / "wb-vague-when.md").write_text(
        valid_rule_md("wb-vague-when", applies_when=["when appropriate", "as needed"]),
        encoding="utf-8",
    )
    run_wb("create-rules", str(root))

    result = run_wb("validate-rules", str(root))
    assert result.returncode == 0, result.stdout + result.stderr
    failures = json.loads(result.stdout).get("failures", [])
    assert not any("vague" in failure for failure in failures)


def test_validate_rules_rejects_scope_id_mismatch(tmp_path: Path) -> None:
    root = tmp_path / "rules"
    scope = root / "keep-summarizing"
    scope.mkdir(parents=True)
    (scope / "wb-wrong-scope.md").write_text(valid_rule_md("wb-wrong-scope"), encoding="utf-8")
    run_wb("create-rules", str(root))

    result = run_wb("validate-rules", str(root))
    assert result.returncode == 1
    failures = json.loads(result.stdout)["failures"]
    assert "keep-summarizing/wb-wrong-scope.md:scope_id_mismatch:wb-wrong-scope:work-bundle" in failures


def test_index_paths_stable_across_double_sync(tmp_path: Path) -> None:
    root = tmp_path / "rules"
    scope = root / "work-bundle"
    scope.mkdir(parents=True)
    (scope / "wb-index-stable.md").write_text(valid_rule_md("wb-index-stable"), encoding="utf-8")
    (root / "cross-cutting.md").write_text(valid_rule_md("cross-cutting-rule"), encoding="utf-8")

    first = run_wb("create-rules", str(root))
    assert first.returncode == 0, first.stdout + first.stderr
    index_after_first = (root / "index.yaml").read_text(encoding="utf-8")

    second = run_wb("create-rules", str(root))
    assert second.returncode == 0, second.stdout + second.stderr
    index_after_second = (root / "index.yaml").read_text(encoding="utf-8")

    assert index_after_first == index_after_second
    assert "path: work-bundle/wb-index-stable.md" in index_after_second
    assert "path: cross-cutting.md" in index_after_second
    assert "path: rules/" not in index_after_second
    assert "../" not in index_after_second


def test_index_entry_paths_relative_to_rules_root(tmp_path: Path) -> None:
    sys.path.insert(0, str(REPO_ROOT / "scripts" / "work-bundle"))
    try:
        import rules as rules_module

        root = tmp_path / "rules"
        scope = root / "work-bundle"
        scope.mkdir(parents=True)
        rule_path = scope / "wb-relative-path.md"
        rule_path.write_text(valid_rule_md("wb-relative-path"), encoding="utf-8")

        entry = rules_module.index_entry(root, rule_path)
        assert entry["path"] == "work-bundle/wb-relative-path.md"

        first = rules_module.sync_index(root)
        second = rules_module.sync_index(root)
        assert first == second
        assert all(not str(entry["path"]).startswith("rules/") for entry in second)
        assert all(".." not in str(entry["path"]) for entry in second)
    finally:
        if sys.path and sys.path[0] == str(REPO_ROOT / "scripts" / "work-bundle"):
            sys.path.pop(0)


def test_registry_entry_validation_rejects_builtin_and_internal_skills(tmp_path: Path) -> None:
    common = (
        "mode: native\npriority: optional\nused_by: [backend-developer]\n"
        "stages: [implementation]\nallowed_outputs: [result]\n"
        "validation: [bounded]\nfallback: manual\n"
    )
    internal = tmp_path / "internal.yaml"
    internal.write_text(f"type: internal\nsource: /tmp/external-skill/SKILL.md\n{common}", encoding="utf-8")
    builtin = tmp_path / "builtin.yaml"
    builtin.write_text(
        f"type: external\nsource: {REPO_ROOT / 'skills/wb-credential-use/SKILL.md'}\n{common}",
        encoding="utf-8",
    )

    internal_result = run_wb("validate-registry-entry", str(internal))
    builtin_result = run_wb("validate-registry-entry", str(builtin))

    assert internal_result.returncode == 1
    assert "external-type-required" in internal_result.stdout
    assert builtin_result.returncode == 1
    assert "built-in-work-bundle-skill-forbidden" in builtin_result.stdout


def test_register_skill_refuses_builtin_before_registry_mutation(tmp_path: Path) -> None:
    registry = tmp_path / "registry.yaml"
    registry.write_text("skills: {}\n", encoding="utf-8")
    entry = tmp_path / "builtin.yaml"
    entry.write_text(
        "type: external\n"
        f"source: {REPO_ROOT / 'skills/wb-migrate-to-multi-repository/SKILL.md'}\n"
        "mode: native\npriority: optional\nused_by: [devops-engineer]\n"
        "stages: [implementation]\nallowed_outputs: [migration-result]\n"
        "validation: [bounded]\nfallback: manual\n",
        encoding="utf-8",
    )

    result = run_wb("register-skill", "--registry", str(registry), "--entry", str(entry), "--confirmed")

    assert result.returncode == 2
    assert "built-in-work-bundle-skill-forbidden" in result.stdout
    assert registry.read_text(encoding="utf-8") == "skills: {}\n"


def test_validate_rules_requires_core_headings_and_allows_optional_validation_on_violation(tmp_path: Path) -> None:
    sys.path.insert(0, str(REPO_ROOT / "scripts" / "work-bundle"))
    try:
        import rules as rules_module

        assert rules_module.required_body_sections() == ["Purpose", "Must", "Must Not"]
        assert rules_module.optional_body_sections() == ["Validation", "On Violation"]

        rendered_default = rules_module.render_rule({"id": "minimal-rule", "applies_when": ["event happens"]})
        assert "## Purpose" in rendered_default
        assert "## Must" in rendered_default
        assert "## Must Not" in rendered_default
        assert "## Validation" not in rendered_default
        assert "## On Violation" not in rendered_default

        rendered_with_optional = rules_module.render_rule(
            {"id": "extended-rule", "applies_when": ["event happens"]},
            body={"Validation": ["Run check"], "On Violation": ["Stop and fix"]},
        )
        assert "## Validation" in rendered_with_optional
        assert "## On Violation" in rendered_with_optional
    finally:
        if sys.path and sys.path[0] == str(REPO_ROOT / "scripts" / "work-bundle"):
            sys.path.pop(0)

    root = tmp_path / "rules"
    root.mkdir()
    minimal_md = (
        "---\n"
        "id: minimal-rule\n"
        "applies_when:\n"
        "  - task runs\n"
        "enforcement: mandatory\n"
        "load: conditional\n"
        "requires: []\n"
        "---\n\n"
        "# minimal-rule\n\n"
        "## Purpose\n\n- purpose\n\n"
        "## Must\n\n- must\n\n"
        "## Must Not\n\n- must not\n"
    )
    (root / "minimal-rule.md").write_text(minimal_md, encoding="utf-8")
    (root / "full-rule.md").write_text(valid_rule_md("full-rule"), encoding="utf-8")
    assert run_wb("create-rules", str(root)).returncode == 0
    valid = run_wb("validate-rules", str(root))
    assert valid.returncode == 0, valid.stdout + valid.stderr

    for required_heading in ("Purpose", "Must", "Must Not"):
        broken_root = tmp_path / f"missing-{required_heading.lower().replace(' ', '-')}"
        broken_root.mkdir()
        broken_text = minimal_md.replace(f"## {required_heading}", "## Other")
        (broken_root / "broken-rule.md").write_text(broken_text, encoding="utf-8")
        assert run_wb("create-rules", str(broken_root)).returncode == 0
        invalid = run_wb("validate-rules", str(broken_root))
        assert invalid.returncode == 1
        failures = json.loads(invalid.stdout)["failures"]
        assert f"broken-rule.md:missing_section:{required_heading}" in failures, failures


def test_advisory_enforcement_requires_advisory_avoid_and_rejects_must_headings(tmp_path: Path) -> None:
    sys.path.insert(0, str(REPO_ROOT / "scripts" / "work-bundle"))
    try:
        import rules as rules_module

        assert rules_module.canonical_enforcement_values() == ["mandatory", "advisory"]
        assert rules_module.required_body_sections("mandatory") == ["Purpose", "Must", "Must Not"]
        assert rules_module.required_body_sections("advisory") == ["Purpose", "Advisory", "Avoid"]

        rendered_advisory = rules_module.render_rule(
            {"id": "style-guide", "applies_when": ["drafting docs"], "enforcement": "advisory"}
        )
        assert "enforcement: advisory" in rendered_advisory
        assert "## Advisory" in rendered_advisory
        assert "## Avoid" in rendered_advisory
        assert "## Must" not in rendered_advisory
        assert "## Must Not" not in rendered_advisory
    finally:
        if sys.path and sys.path[0] == str(REPO_ROOT / "scripts" / "work-bundle"):
            sys.path.pop(0)

    root = tmp_path / "valid-advisory"
    root.mkdir()
    (root / "adv-good.md").write_text(valid_rule_md("adv-good", enforcement="advisory"), encoding="utf-8")
    assert run_wb("create-rules", str(root)).returncode == 0
    valid = run_wb("validate-rules", str(root))
    assert valid.returncode == 0, valid.stdout + valid.stderr
    valid_payload = json.loads(valid.stdout)
    assert valid_payload["failures"] == []
    assert valid_payload["warnings"] == []

    # Canonical advisory retaining ## Must / ## Must Not must fail even if ## Advisory / ## Avoid also exist.
    bad_root = tmp_path / "advisory-with-must"
    bad_root.mkdir()
    (bad_root / "adv-bad.md").write_text(
        valid_rule_md("adv-bad", enforcement="advisory") + "\n## Must\n\n- stray\n\n## Must Not\n\n- stray\n",
        encoding="utf-8",
    )
    assert run_wb("create-rules", str(bad_root)).returncode == 0
    bad_res = run_wb("validate-rules", str(bad_root))
    assert bad_res.returncode == 1
    bad_failures = json.loads(bad_res.stdout)["failures"]
    assert "adv-bad.md:prohibited_section_for_advisory:Must" in bad_failures
    assert "adv-bad.md:prohibited_section_for_advisory:Must Not" in bad_failures

    # Canonical advisory with only ## Must / ## Must Not fails on both missing and prohibited sections.
    only_must_root = tmp_path / "advisory-only-must"
    only_must_root.mkdir()
    (only_must_root / "adv-only-must.md").write_text(
        valid_rule_md("adv-only-must", enforcement="mandatory").replace("enforcement: mandatory", "enforcement: advisory"),
        encoding="utf-8",
    )
    assert run_wb("create-rules", str(only_must_root)).returncode == 0
    only_must_res = run_wb("validate-rules", str(only_must_root))
    assert only_must_res.returncode == 1
    only_must_failures = json.loads(only_must_res.stdout)["failures"]
    assert "adv-only-must.md:missing_section:Advisory" in only_must_failures
    assert "adv-only-must.md:missing_section:Avoid" in only_must_failures
    assert "adv-only-must.md:prohibited_section_for_advisory:Must" in only_must_failures

    # Unknown enforcement value is rejected.
    unknown_root = tmp_path / "unknown-enf"
    unknown_root.mkdir()
    (unknown_root / "unknown.md").write_text(
        valid_rule_md("unknown-enf").replace("enforcement: mandatory", "enforcement: recommended"),
        encoding="utf-8",
    )
    assert run_wb("create-rules", str(unknown_root)).returncode == 0
    unknown_res = run_wb("validate-rules", str(unknown_root))
    assert unknown_res.returncode == 1
    assert any("invalid_enforcement" in f for f in json.loads(unknown_res.stdout)["failures"])


def test_read_only_legacy_must_should_warnings_and_mirror_mismatch_rejection(tmp_path: Path) -> None:
    root = tmp_path / "legacy-store"
    root.mkdir()
    must_md = (
        "---\n"
        "id: legacy-must\n"
        "applies_when:\n"
        "  - a legacy must task runs\n"
        "enforcement: must\n"
        "load: conditional\n"
        "requires: []\n"
        "---\n\n"
        "# Legacy Must\n\n## Purpose\n\n- purpose\n\n## Must\n\n- do it\n\n## Must Not\n\n- skip it\n"
    )
    should_must_headings_md = (
        "---\n"
        "id: legacy-should-must-headings\n"
        "applies_when:\n"
        "  - a legacy should task runs\n"
        "enforcement: should\n"
        "load: conditional\n"
        "requires: []\n"
        "---\n\n"
        "# Legacy Should With Must Headings\n\n## Purpose\n\n- purpose\n\n## Must\n\n- advise\n\n## Must Not\n\n- avoid\n"
    )
    should_should_headings_md = (
        "---\n"
        "id: legacy-should-should-headings\n"
        "applies_when:\n"
        "  - another legacy should task runs\n"
        "enforcement: should\n"
        "load: conditional\n"
        "requires: []\n"
        "---\n\n"
        "# Legacy Should With Should Headings\n\n## Purpose\n\n- purpose\n\n## Should\n\n- advise\n\n## Should Not\n\n- avoid\n"
    )
    index_yaml = (
        "rules:\n"
        "  - id: legacy-must\n"
        "    path: legacy-must.md\n"
        "    applies_when:\n"
        "      - a legacy must task runs\n"
        "    enforcement: must\n"
        "    load: conditional\n"
        "    requires: []\n"
        "  - id: legacy-should-must-headings\n"
        "    path: legacy-should-must-headings.md\n"
        "    applies_when:\n"
        "      - a legacy should task runs\n"
        "    enforcement: should\n"
        "    load: conditional\n"
        "    requires: []\n"
        "  - id: legacy-should-should-headings\n"
        "    path: legacy-should-should-headings.md\n"
        "    applies_when:\n"
        "      - another legacy should task runs\n"
        "    enforcement: should\n"
        "    load: conditional\n"
        "    requires: []\n"
    )
    (root / "legacy-must.md").write_text(must_md, encoding="utf-8")
    (root / "legacy-should-must-headings.md").write_text(should_must_headings_md, encoding="utf-8")
    (root / "legacy-should-should-headings.md").write_text(should_should_headings_md, encoding="utf-8")
    (root / "index.yaml").write_text(index_yaml, encoding="utf-8")

    before = {p.name: p.read_bytes() for p in root.iterdir()}
    res = run_wb("validate-rules", str(root))
    assert res.returncode == 0, res.stdout + res.stderr
    payload = json.loads(res.stdout)
    assert payload["status"] == "passed"
    assert payload["failures"] == []
    assert "migrate-rules" in payload["migration_command"]
    codes = {(w["rule_id"], w["code"]) for w in payload["warnings"]}
    assert ("legacy-must", "WB_RULES_LEGACY_ENFORCEMENT") in codes
    assert ("legacy-should-must-headings", "WB_RULES_LEGACY_ENFORCEMENT") in codes
    assert ("legacy-should-must-headings", "WB_RULES_LEGACY_HEADINGS") in codes
    assert ("legacy-should-should-headings", "WB_RULES_LEGACY_ENFORCEMENT") in codes
    assert ("legacy-should-should-headings", "WB_RULES_LEGACY_HEADINGS") in codes
    # Strict read-only: zero disk mutations.
    assert {p.name: p.read_bytes() for p in root.iterdir()} == before

    # build_effective_rule_registry also surfaces read-only legacy warnings + migration_command.
    sys.path.insert(0, str(REPO_ROOT / "scripts" / "work-bundle"))
    old_root = os.environ.get("WB_WORK_BUNDLE_ROOT")
    try:
        os.environ["WB_WORK_BUNDLE_ROOT"] = str(REPO_ROOT)
        import rules as rules_module

        ws = tmp_path / "legacy-ws"
        ws_rules = ws / ".work-bundle" / "rules"
        ws_rules.mkdir(parents=True)
        (ws_rules / "legacy-must.md").write_text(must_md, encoding="utf-8")
        (ws_rules / "index.yaml").write_text(
            "rules:\n"
            "  - id: legacy-must\n"
            "    path: legacy-must.md\n"
            "    applies_when:\n"
            "      - a legacy must task runs\n"
            "    enforcement: must\n"
            "    load: conditional\n"
            "    requires: []\n",
            encoding="utf-8",
        )
        ws_before = {p.name: p.read_bytes() for p in ws_rules.iterdir()}
        empty_cfg = tmp_path / "empty-cfg"
        registry = rules_module.build_effective_rule_registry(ws, config_root=empty_cfg)
        assert registry["status"] == "passed"
        assert registry["failures"] == []
        assert any(w["code"] == "WB_RULES_LEGACY_ENFORCEMENT" and w["rule_id"] == "legacy-must" for w in registry["warnings"])
        assert "migrate-rules --scope project" in registry["migration_command"]
        assert {p.name: p.read_bytes() for p in ws_rules.iterdir()} == ws_before
    finally:
        if old_root is None:
            os.environ.pop("WB_WORK_BUNDLE_ROOT", None)
        else:
            os.environ["WB_WORK_BUNDLE_ROOT"] = old_root
        if sys.path and sys.path[0] == str(REPO_ROOT / "scripts" / "work-bundle"):
            sys.path.pop(0)

    # Index/body mirror mismatch between legacy and canonical enforcement must fail.
    (root / "index.yaml").write_text(index_yaml.replace("enforcement: must", "enforcement: mandatory", 1), encoding="utf-8")
    mismatch = run_wb("validate-rules", str(root))
    assert mismatch.returncode == 1
    assert any("mirror_mismatch:legacy-must:enforcement" in f for f in json.loads(mismatch.stdout)["failures"])


def test_create_rules_fails_closed_on_legacy_markdown_without_mutating_files(tmp_path: Path) -> None:
    root = tmp_path / "unmigrated"
    root.mkdir()
    legacy_text = valid_rule_md("legacy-rule").replace("enforcement: mandatory", "enforcement: must")
    (root / "legacy-rule.md").write_text(legacy_text, encoding="utf-8")

    result = run_wb("create-rules", str(root))
    assert result.returncode == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    assert payload["failure_code"] == "WB_RULES_LEGACY_MIGRATION_REQUIRED"
    assert "migrate-rules" in payload["migration_command"]
    assert payload["legacy_rules"] == [
        {
            "id": "legacy-rule",
            "path": "legacy-rule.md",
            "enforcement": "must",
            "canonical_enforcement": "mandatory",
        }
    ]
    assert not (root / "index.yaml").exists()
    assert (root / "legacy-rule.md").read_text(encoding="utf-8") == legacy_text


def test_migrate_rules_dry_run_apply_idempotency_and_write_guards(tmp_path: Path) -> None:
    root = tmp_path / "rules"
    root.mkdir()
    must_text = (
        "---\n"
        "id: rule-alpha\n"
        "applies_when:\n"
        "  - alpha runs\n"
        "enforcement: must\n"
        "load: conditional\n"
        "requires: []\n"
        "---\n\n"
        "# Rule Alpha\n\n"
        "## Purpose\n\nKeep alpha binding.\n\n"
        "## Must\n\n- Keep Must prose untouched.\n\n"
        "## Must Not\n\n- Skip binding check.\n"
    )
    should_text = (
        "---\n"
        "id: rule-beta\n"
        "applies_when:\n"
        "  - beta runs\n"
        "enforcement: should\n"
        "load: conditional\n"
        "requires: []\n"
        "---\n\n"
        "# Rule Beta\n\n"
        "## Purpose\n\nAdvise on beta without touching prose like Must or Should.\n\n"
        "## Must\n\n"
        "- Mention Must and Should inside prose freely.\n\n"
        "```markdown\n"
        "## Must\n"
        "## Must Not\n"
        "```\n\n"
        "## Must Not\n\n- Avoid brittle patterns.\n"
    )
    should_alt_text = (
        "---\n"
        "id: rule-gamma\n"
        "applies_when:\n"
        "  - gamma runs\n"
        "enforcement: should\n"
        "load: conditional\n"
        "requires: []\n"
        "---\n\n"
        "# Rule Gamma\n\n"
        "## Purpose\n\nGamma guidance.\n\n"
        "## Should\n\n- Prefer clarity.\n\n"
        "## Should Not\n\n- Overcomplicate.\n"
    )
    (root / "rule-alpha.md").write_text(must_text, encoding="utf-8")
    (root / "rule-beta.md").write_text(should_text, encoding="utf-8")
    (root / "rule-gamma.md").write_text(should_alt_text, encoding="utf-8")

    # Default (no --apply) is dry-run preview without modifying disk files.
    preview = run_wb("migrate-rules", str(root))
    assert preview.returncode == 0, preview.stdout + preview.stderr
    preview_data = json.loads(preview.stdout)
    assert preview_data["status"] == "passed"
    assert preview_data["dry_run"] is True
    assert preview_data["changed_count"] == 3
    assert preview_data["index_updated"] is False
    assert preview_data["index_would_update"] is True
    assert (root / "rule-alpha.md").read_text(encoding="utf-8") == must_text
    assert (root / "rule-beta.md").read_text(encoding="utf-8") == should_text
    assert not (root / "index.yaml").exists()

    # --apply mutates front matter, advisory headings (outside fences), and syncs index.yaml.
    applied = run_wb("migrate-rules", str(root), "--apply")
    assert applied.returncode == 0, applied.stdout + applied.stderr
    applied_data = json.loads(applied.stdout)
    assert applied_data["status"] == "passed"
    assert applied_data["dry_run"] is False
    assert applied_data["changed_count"] == 3
    assert applied_data["index_updated"] is True

    alpha_after = (root / "rule-alpha.md").read_text(encoding="utf-8")
    assert "enforcement: mandatory\n" in alpha_after
    assert "## Must\n" in alpha_after
    assert "## Must Not\n" in alpha_after

    beta_after = (root / "rule-beta.md").read_text(encoding="utf-8")
    assert "enforcement: advisory\n" in beta_after
    assert "## Advisory\n" in beta_after
    assert "## Avoid\n" in beta_after
    assert "Mention Must and Should inside prose freely." in beta_after
    assert "```markdown\n## Must\n## Must Not\n```" in beta_after

    gamma_after = (root / "rule-gamma.md").read_text(encoding="utf-8")
    assert "enforcement: advisory\n" in gamma_after
    assert "## Advisory\n" in gamma_after
    assert "## Avoid\n" in gamma_after

    # Validate-rules passes cleanly with zero warnings, and create-rules succeeds.
    val_after = run_wb("validate-rules", str(root))
    assert val_after.returncode == 0, val_after.stdout + val_after.stderr
    val_payload = json.loads(val_after.stdout)
    assert val_payload["failures"] == []
    assert val_payload["warnings"] == []
    assert "migration_command" not in val_payload
    assert run_wb("create-rules", str(root)).returncode == 0

    # Idempotency: second --apply makes zero changes.
    second = run_wb("migrate-rules", str(root), "--apply")
    assert second.returncode == 0, second.stdout + second.stderr
    second_data = json.loads(second.stdout)
    assert second_data["changed_count"] == 0
    assert second_data["migrated"] == []
    assert second_data["index_updated"] is False
    assert second_data["index_would_update"] is False

    # --scope global with --config-root works cleanly, and --scope toolkit enforces write boundary.
    custom_cfg = tmp_path / "custom-config"
    (custom_cfg / "rules").mkdir(parents=True)
    (custom_cfg / "rules" / "g-rule.md").write_text(
        valid_rule_md("g-rule").replace("enforcement: mandatory", "enforcement: must"),
        encoding="utf-8",
    )
    global_res = run_wb("migrate-rules", "--scope", "global", "--config-root", str(custom_cfg), "--apply")
    assert global_res.returncode == 0, global_res.stdout + global_res.stderr
    assert json.loads(global_res.stdout)["changed_count"] == 1
    assert "enforcement: mandatory\n" in (custom_cfg / "rules" / "g-rule.md").read_text(encoding="utf-8")

    toolkit = tmp_path / "toolkit"
    (toolkit / "rules").mkdir(parents=True)
    other_project = tmp_path / "other-project"
    other_project.mkdir()
    blocked = run_wb(
        "migrate-rules",
        "--scope",
        "toolkit",
        "--project-root",
        str(other_project),
        "--apply",
        env={"WB_WORK_BUNDLE_ROOT": str(toolkit)},
    )
    assert blocked.returncode == 1
    blocked_payload = json.loads(blocked.stdout)
    assert blocked_payload["status"] == "blocked"
    assert any("toolkit_scope_write_forbidden" in f for f in blocked_payload["failures"])


def test_toolkit_rules_axioms_vocabulary_and_instruction_audit_budgets() -> None:
    import yaml

    sys.path.insert(0, str(REPO_ROOT / "scripts" / "work-bundle"))
    try:
        import instruction_audit
        import rules as rules_module

        assert rules_module.allowed_scopes() == {"work-bundle", "keep-summarizing", "orchestration"}
        index = yaml.safe_load((REPO_ROOT / "rules" / "index.yaml").read_text(encoding="utf-8"))
        entries = index["rules"]
        by_id = {entry["id"]: entry for entry in entries}

        assert len(entries) == 27
        assert all(entry["enforcement"] == "mandatory" for entry in entries)

        always_ids = {entry["id"] for entry in entries if entry["load"] == "always"}
        expected_axioms = {
            "wb-truth-basis-evidence",
            "verification-evidence-before-claim",
            "wb-project-context-preflight",
        }
        assert always_ids == expected_axioms
        for axiom_id in expected_axioms:
            assert len(by_id[axiom_id]["applies_when"]) >= 1

        assert by_id["ssh-remote-development"]["path"] == "ssh-remote-development.md"
        assert by_id["macos-ssh-public-key-keychain-authentication"]["path"] == (
            "macos-ssh-public-key-keychain-authentication.md"
        )
        assert by_id["macos-ssh-public-key-keychain-authentication"]["requires"] == []

        for rule_id in ("pattern-first-composition", "bottom-up-composition-and-closure"):
            assert by_id[rule_id]["path"] == f"{rule_id}.md"
            assert by_id[rule_id]["load"] == "conditional"
            assert by_id[rule_id]["requires"] == []

        assert by_id["orch-open-questions"]["path"] == "orchestration/orch-open-questions.md"

        report = instruction_audit.audit_instructions(REPO_ROOT)
        assert report["broken_references"] == [], report["broken_references"]
        assert report["soft_threshold_files"] == [], report["soft_threshold_files"]
        assert report["mirror_rule_ids"] == [], report["mirror_rule_ids"]
        assert set(report["always_loaded_rules"]["files"]) == {
            "rules/verification-evidence-before-claim.md",
            "rules/work-bundle/wb-project-context-preflight.md",
            "rules/work-bundle/wb-truth-basis-evidence.md",
        }
    finally:
        if sys.path and sys.path[0] == str(REPO_ROOT / "scripts" / "work-bundle"):
            sys.path.pop(0)


def test_builtin_ssh_and_architecture_skills_rejected_from_external_registry(tmp_path: Path) -> None:
    for skill_name in ("ssh-remote-dev", "orch-design-architecture"):
        entry = tmp_path / f"{skill_name}.yaml"
        entry.write_text(
            "type: external\n"
            f"source: {REPO_ROOT / 'skills' / skill_name / 'SKILL.md'}\n"
            "mode: native\npriority: optional\nused_by: [devops-engineer]\n"
            "stages: [implementation]\nallowed_outputs: [result]\n"
            "validation: [bounded]\nfallback: manual\n",
            encoding="utf-8",
        )
        validated = run_wb("validate-registry-entry", str(entry))
        assert validated.returncode == 1
        assert "built-in-work-bundle-skill-forbidden" in validated.stdout


def test_migrate_rules_preserves_inline_yaml_comment_and_rewrites_advisory_headings(tmp_path: Path) -> None:
    root = tmp_path / "rules"
    root.mkdir()
    (root / "commented.md").write_text(
        "---\n"
        "id: commented-advisory\n"
        "applies_when:\n"
        "  - a commented advisory task runs\n"
        "enforcement: should  # soft guidance\n"
        "load: conditional\n"
        "requires: []\n"
        "---\n\n"
        "# Commented Advisory\n\n"
        "## Purpose\n\nPreserve inline comment on migration.\n\n"
        "## Must\n\n- Prefer clarity.\n\n"
        "## Must Not\n\n- Avoid noise.\n",
        encoding="utf-8",
    )

    applied = run_wb("migrate-rules", str(root), "--apply")
    assert applied.returncode == 0, applied.stdout + applied.stderr
    data = json.loads(applied.stdout)
    assert data["status"] == "passed"
    assert data["changed_count"] == 1
    assert data["index_updated"] is True

    migrated_text = (root / "commented.md").read_text(encoding="utf-8")
    assert "enforcement: advisory  # soft guidance\n" in migrated_text
    assert "## Advisory\n" in migrated_text
    assert "## Avoid\n" in migrated_text
    assert "## Must\n" not in migrated_text
    assert "## Must Not\n" not in migrated_text

    validated = run_wb("validate-rules", str(root))
    assert validated.returncode == 0, validated.stdout + validated.stderr
    val_payload = json.loads(validated.stdout)
    assert val_payload["failures"] == []
    assert val_payload["warnings"] == []


def test_migrate_rules_fails_closed_on_unrewritable_legacy_front_matter_without_mutation(tmp_path: Path) -> None:
    root = tmp_path / "rules"
    root.mkdir()
    normal_legacy = valid_rule_md("normal-legacy").replace("enforcement: mandatory", "enforcement: must")
    multiline_legacy = (
        "---\n"
        "id: multiline-legacy\n"
        "applies_when:\n"
        "  - a multiline scalar legacy rule runs\n"
        "enforcement: >-\n"
        "  should\n"
        "load: conditional\n"
        "requires: []\n"
        "---\n\n"
        "# Multiline Legacy\n\n"
        "## Purpose\n\nBlock unrewritable scalar.\n\n"
        "## Must\n\n- advise\n\n"
        "## Must Not\n\n- avoid\n"
    )
    (root / "normal-legacy.md").write_text(normal_legacy, encoding="utf-8")
    (root / "multiline-legacy.md").write_text(multiline_legacy, encoding="utf-8")

    before = {p.name: p.read_bytes() for p in root.iterdir()}
    result = run_wb("migrate-rules", str(root), "--apply")
    assert result.returncode == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "issues-found"
    assert "multiline-legacy.md:unrewritable_legacy_enforcement" in payload["failures"]
    # Fail closed: neither file nor index.yaml is written or modified.
    assert not (root / "index.yaml").exists()
    assert {p.name: p.read_bytes() for p in root.iterdir()} == before


def test_nested_and_mismatched_code_fences_preserve_fenced_example_headings(tmp_path: Path) -> None:
    root = tmp_path / "rules"
    root.mkdir()
    fenced_legacy = (
        "---\n"
        "id: nested-fence-advisory\n"
        "applies_when:\n"
        "  - authoring rule examples with nested code fences\n"
        "enforcement: should\n"
        "load: conditional\n"
        "requires: []\n"
        "---\n\n"
        "# Nested Fence Advisory\n\n"
        "## Purpose\n\nVerify CommonMark fence matching.\n\n"
        "## Must\n\n"
        "- Show nested fence examples without breaking heading detection:\n\n"
        "```markdown\n"
        "~~~\n"
        "## Must\n"
        "## Must Not\n"
        "~~~\n"
        "```\n\n"
        "````markdown\n"
        "```yaml\n"
        "example: true\n"
        "```\n"
        "## Must\n"
        "## Must Not\n"
        "````\n\n"
        "## Must Not\n\n- Avoid leaking fenced examples as real headings.\n"
    )
    (root / "nested-fence-advisory.md").write_text(fenced_legacy, encoding="utf-8")

    applied = run_wb("migrate-rules", str(root), "--apply")
    assert applied.returncode == 0, applied.stdout + applied.stderr
    after = (root / "nested-fence-advisory.md").read_text(encoding="utf-8")
    assert "enforcement: advisory\n" in after
    assert "## Advisory\n" in after
    assert "## Avoid\n" in after
    assert "```markdown\n~~~\n## Must\n## Must Not\n~~~\n```" in after
    assert "````markdown\n```yaml\nexample: true\n```\n## Must\n## Must Not\n````" in after

    # Canonical advisory validation must also ignore fenced ## Must / ## Must Not inside nested fences.
    validated = run_wb("validate-rules", str(root))
    assert validated.returncode == 0, validated.stdout + validated.stderr
    val_payload = json.loads(validated.stdout)
    assert val_payload["failures"] == []
    assert val_payload["warnings"] == []


def test_rule_index_checksum_generation_lf_normalization_and_body_drift(tmp_path: Path) -> None:
    import hashlib
    import yaml

    root = tmp_path / "rules"
    root.mkdir()
    lf_body = valid_rule_md("alpha-rule")
    crlf_body = lf_body.replace("\n", "\r\n")
    expected_checksum = hashlib.sha256(lf_body.encode("utf-8")).hexdigest()[:12]

    (root / "alpha-rule.md").write_bytes(crlf_body.encode("utf-8"))
    created = run_wb("create-rules", str(root))
    assert created.returncode == 0, created.stdout + created.stderr

    index = yaml.safe_load((root / "index.yaml").read_text(encoding="utf-8"))
    assert index["rules"][0]["checksum"] == expected_checksum

    validated = run_wb("validate-rules", str(root))
    assert validated.returncode == 0, validated.stdout + validated.stderr
    payload = json.loads(validated.stdout)
    assert payload["failures"] == []
    assert payload["warnings"] == []

    # Editing rule body prose without regenerating index.yaml must fail with checksum_mismatch.
    updated_body = lf_body.replace("- must\n", "- must verify updated behavior\n")
    (root / "alpha-rule.md").write_text(updated_body, encoding="utf-8")
    stale = run_wb("validate-rules", str(root))
    assert stale.returncode == 1
    stale_payload = json.loads(stale.stdout)
    assert "index.yaml:checksum_mismatch:alpha-rule" in stale_payload["failures"]

    # Re-running create-rules recomputes checksums for all rules and restores valid state.
    rebuilt = run_wb("create-rules", str(root))
    assert rebuilt.returncode == 0, rebuilt.stdout + rebuilt.stderr
    rebuilt_index = yaml.safe_load((root / "index.yaml").read_text(encoding="utf-8"))
    assert rebuilt_index["rules"][0]["checksum"] == hashlib.sha256(updated_body.encode("utf-8")).hexdigest()[:12]
    assert rebuilt_index["rules"][0]["checksum"] != expected_checksum
    revalidated = run_wb("validate-rules", str(root))
    assert revalidated.returncode == 0, revalidated.stdout + revalidated.stderr


def test_rule_index_checksum_legacy_missing_warns_and_malformed_fails(tmp_path: Path) -> None:
    root = tmp_path / "rules"
    root.mkdir()
    (root / "legacy-no-checksum.md").write_text(valid_rule_md("legacy-no-checksum"), encoding="utf-8")
    legacy_index = (
        "rules:\n"
        "  - id: legacy-no-checksum\n"
        "    path: legacy-no-checksum.md\n"
        "    applies_when:\n"
        "      - task runs\n"
        "    enforcement: mandatory\n"
        "    load: conditional\n"
        "    requires: []\n"
    )
    (root / "index.yaml").write_text(legacy_index, encoding="utf-8")

    validated = run_wb("validate-rules", str(root))
    assert validated.returncode == 0, validated.stdout + validated.stderr
    payload = json.loads(validated.stdout)
    assert payload["failures"] == []
    assert any(w["code"] == "WB_RULES_MISSING_CHECKSUM" and w["rule_id"] == "legacy-no-checksum" for w in payload["warnings"])
    assert "migration_command" not in payload
    assert (root / "index.yaml").read_text(encoding="utf-8") == legacy_index

    # Malformed checksum fails validation.
    (root / "index.yaml").write_text(legacy_index + "    checksum: NOTHEX\n", encoding="utf-8")
    bad = run_wb("validate-rules", str(root))
    assert bad.returncode == 1
    assert any("invalid_field:checksum" in f for f in json.loads(bad.stdout)["failures"])

