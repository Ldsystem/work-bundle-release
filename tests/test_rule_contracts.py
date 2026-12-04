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
    extra_front_matter: str = "",
) -> str:
    applies = applies_when if applies_when is not None else ["task runs"]
    applies_yaml = "\n".join(f"  - {item}" for item in applies)
    return (
        "---\n"
        f"id: {rule_id}\n"
        "applies_when:\n"
        f"{applies_yaml}\n"
        "enforcement: must\n"
        "load: conditional\n"
        "requires: []\n"
        f"{extra_front_matter}"
        "---\n\n"
        f"# {rule_id}\n\n"
        "## Purpose\n\n- purpose\n\n"
        "## Must\n\n- must\n\n"
        "## Must Not\n\n- must not\n\n"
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
    for field, value in (("path", "second.md"), ("load", "manual"), ("enforcement", "should"),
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

    validated = run_wb("validate-rules", str(root))
    assert validated.returncode == 0, validated.stdout + validated.stderr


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
        "    enforcement: must\n"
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
        "enforcement: must\n"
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


def test_ssh_core_rules_are_cross_cutting_standalone_and_self_contained(tmp_path: Path) -> None:
    import yaml

    sys.path.insert(0, str(REPO_ROOT / "scripts" / "work-bundle"))
    try:
        import instruction_audit
        import rules as rules_module

        assert rules_module.allowed_scopes() == {"work-bundle", "keep-summarizing", "orchestration"}
        index = yaml.safe_load((REPO_ROOT / "rules" / "index.yaml").read_text(encoding="utf-8"))
        by_id = {entry["id"]: entry for entry in index["rules"]}

        assert by_id["ssh-remote-development"]["path"] == "ssh-remote-development.md"
        assert by_id["ssh-remote-development"]["enforcement"] == "must"
        assert by_id["ssh-remote-development"]["load"] == "conditional"
        assert by_id["macos-ssh-public-key-keychain-authentication"]["path"] == (
            "macos-ssh-public-key-keychain-authentication.md"
        )
        assert by_id["macos-ssh-public-key-keychain-authentication"]["requires"] == []
        assert "ssh-remote-development" not in (
            REPO_ROOT / "rules" / "macos-ssh-public-key-keychain-authentication.md"
        ).read_text(encoding="utf-8")

        forbidden_tokens = (
            "operation-prerequisites-and-recovery",
            "restriction-value",
            "personal-agent-practices",
            "company-windows-ubuntu-vm",
            "work-bundle-gui",
        )
        checked_paths = (
            "rules/ssh-remote-development.md",
            "rules/macos-ssh-public-key-keychain-authentication.md",
            "rules/work-bundle/wb-script-runtime.md",
            "rules/work-bundle/wb-project-context-preflight.md",
            "skills/ssh-remote-dev/SKILL.md",
            "skills/orch-create-implementation-plan/SKILL.md",
            "skills/orch-execute-plan/SKILL.md",
            "skills/orch-create-handoff/SKILL.md",
            "skills/dev-test-driven-development/SKILL.md",
        )
        for rel in checked_paths:
            text = (REPO_ROOT / rel).read_text(encoding="utf-8")
            for token in forbidden_tokens:
                assert token not in text, f"{rel} must not reference {token}"

        assert "remote.py" in (REPO_ROOT / "rules/work-bundle/wb-script-runtime.md").read_text(encoding="utf-8")
        assert "remote_execution" in (
            REPO_ROOT / "rules/work-bundle/wb-project-context-preflight.md"
        ).read_text(encoding="utf-8")

        report = instruction_audit.audit_instructions(REPO_ROOT)
        assert report["broken_references"] == [], report["broken_references"]
        exceeded = {item["path"] for item in report["soft_threshold_files"]}
        for rel in checked_paths:
            assert rel not in exceeded, f"{rel} exceeded soft word budget: {report['soft_threshold_files']}"
    finally:
        if sys.path and sys.path[0] == str(REPO_ROOT / "scripts" / "work-bundle"):
            sys.path.pop(0)

    entry = tmp_path / "ssh_remote_builtin.yaml"
    entry.write_text(
        "type: external\n"
        f"source: {REPO_ROOT / 'skills/ssh-remote-dev/SKILL.md'}\n"
        "mode: native\npriority: optional\nused_by: [devops-engineer]\n"
        "stages: [implementation]\nallowed_outputs: [result]\n"
        "validation: [bounded]\nfallback: manual\n",
        encoding="utf-8",
    )
    validated = run_wb("validate-registry-entry", str(entry))
    assert validated.returncode == 1
    assert "built-in-work-bundle-skill-forbidden" in validated.stdout


def test_architecture_core_rules_and_optin_skill_contracts(tmp_path: Path) -> None:
    import yaml

    sys.path.insert(0, str(REPO_ROOT / "scripts" / "work-bundle"))
    try:
        import instruction_audit

        index = yaml.safe_load((REPO_ROOT / "rules" / "index.yaml").read_text(encoding="utf-8"))
        by_id = {entry["id"]: entry for entry in index["rules"]}

        for rule_id in ("pattern-first-composition", "bottom-up-composition-and-closure"):
            assert rule_id in by_id
            entry = by_id[rule_id]
            assert entry["path"] == f"{rule_id}.md"
            assert entry["load"] == "conditional"
            assert entry["enforcement"] == "must"
            assert entry["requires"] == []
            triggers_text = " ".join(entry["applies_when"]).lower()
            assert "standalone" in triggers_text and "lightweight" in triggers_text
            assert "orch-design-architecture" not in triggers_text

            rule_text = (REPO_ROOT / "rules" / f"{rule_id}.md").read_text(encoding="utf-8")
            assert len(rule_text.split()) <= 300, f"{rule_id}.md exceeded 300W: {len(rule_text.split())}"

        skill_path = REPO_ROOT / "skills" / "orch-design-architecture" / "SKILL.md"
        guide_path = REPO_ROOT / "skills" / "orch-design-architecture" / "references" / "outline-and-contract-guide.md"
        assert skill_path.is_file() and guide_path.is_file()
        skill_text = skill_path.read_text(encoding="utf-8")
        assert len(skill_text.split()) <= 600, f"orch-design-architecture SKILL.md exceeded 600W: {len(skill_text.split())}"

        forbidden_tokens = (
            "personal-agent-practices",
            "pstack-",
            "human-oriented-expression",
            "architect-branch-composition",
            "branch-isolated",
            "inter-branch",
            "whole-scene",
            "vertex budget",
            "scene zone",
            "contact/clearance",
        )
        checked_paths = (
            "rules/pattern-first-composition.md",
            "rules/bottom-up-composition-and-closure.md",
            "skills/orch-design-architecture/SKILL.md",
            "skills/orch-design-architecture/references/outline-and-contract-guide.md",
        )
        for rel in checked_paths:
            text = (REPO_ROOT / rel).read_text(encoding="utf-8").lower()
            for token in forbidden_tokens:
                assert token not in text, f"{rel} must not contain {token}"

        report = instruction_audit.audit_instructions(REPO_ROOT)
        assert report["broken_references"] == [], report["broken_references"]
        exceeded = {item["path"] for item in report["soft_threshold_files"]}
        for rel in checked_paths[:3]:
            assert rel not in exceeded, f"{rel} exceeded soft word budget: {report['soft_threshold_files']}"
    finally:
        if sys.path and sys.path[0] == str(REPO_ROOT / "scripts" / "work-bundle"):
            sys.path.pop(0)

    entry = tmp_path / "orch_design_arch_builtin.yaml"
    entry.write_text(
        "type: external\n"
        f"source: {REPO_ROOT / 'skills/orch-design-architecture/SKILL.md'}\n"
        "mode: native\npriority: optional\nused_by: [architect]\n"
        "stages: [specification]\nallowed_outputs: [outline]\n"
        "validation: [bounded]\nfallback: manual\n",
        encoding="utf-8",
    )
    validated = run_wb("validate-registry-entry", str(entry))
    assert validated.returncode == 1
    assert "built-in-work-bundle-skill-forbidden" in validated.stdout


def test_orch_open_questions_option_tendency_authority_and_word_budgets() -> None:
    import yaml

    sys.path.insert(0, str(REPO_ROOT / "scripts" / "work-bundle"))
    try:
        import instruction_audit

        index = yaml.safe_load((REPO_ROOT / "rules" / "index.yaml").read_text(encoding="utf-8"))
        by_id = {entry["id"]: entry for entry in index["rules"]}
        assert "orch-open-questions" in by_id
        assert by_id["orch-open-questions"]["path"] == "orchestration/orch-open-questions.md"

        rule_path = REPO_ROOT / "rules" / "orchestration" / "orch-open-questions.md"
        spec_skill_path = REPO_ROOT / "skills" / "orch-create-specification" / "SKILL.md"
        arch_skill_path = REPO_ROOT / "skills" / "orch-design-architecture" / "SKILL.md"

        rule_text = rule_path.read_text(encoding="utf-8")
        spec_skill_text = spec_skill_path.read_text(encoding="utf-8")
        arch_skill_text = arch_skill_path.read_text(encoding="utf-8")

        assert len(rule_text.split()) <= 450, f"orch-open-questions.md exceeded 450W: {len(rule_text.split())}"
        assert len(spec_skill_text.split()) <= 900, f"orch-create-specification SKILL.md exceeded 900W: {len(spec_skill_text.split())}"
        assert len(arch_skill_text.split()) <= 600, f"orch-design-architecture SKILL.md exceeded 600W: {len(arch_skill_text.split())}"

        tendencies = (
            "fundamental",
            "incremental-compromise",
            "transitional-compromise",
            "conservative-deferral",
            "convenience-tradeoff",
        )
        for tendency in tendencies:
            assert tendency in rule_text, f"Canonical tendency {tendency!r} missing from orch-open-questions.md"
        assert "orch.py guide write-spec" in rule_text

        for skill_label, skill_text in (
            ("orch-create-specification", spec_skill_text),
            ("orch-design-architecture", arch_skill_text),
        ):
            assert "orch-open-questions" in skill_text, f"{skill_label} must point to orch-open-questions"
            assert "tendency" in skill_text, f"{skill_label} must point to option tendency classification"
            assert "orch.py guide write-spec" in skill_text, f"{skill_label} must point to orch.py guide write-spec"
            for dup_token in ("transitional-compromise", "convenience-tradeoff"):
                assert dup_token not in skill_text, f"{skill_label} must not duplicate tendency enum table ({dup_token})"

        report = instruction_audit.audit_instructions(REPO_ROOT)
        assert report["broken_references"] == [], report["broken_references"]
        exceeded = {item["path"] for item in report["soft_threshold_files"]}
        for rel in (
            "rules/orchestration/orch-open-questions.md",
            "skills/orch-create-specification/SKILL.md",
            "skills/orch-design-architecture/SKILL.md",
        ):
            assert rel not in exceeded, f"{rel} exceeded instruction-audit soft word budget: {report['soft_threshold_files']}"
    finally:
        if sys.path and sys.path[0] == str(REPO_ROOT / "scripts" / "work-bundle"):
            sys.path.pop(0)
