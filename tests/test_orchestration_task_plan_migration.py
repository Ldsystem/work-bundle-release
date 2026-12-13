"""Temporary fleet tests: no live registration or workspace is inspected."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest
import yaml


REPO = Path(__file__).resolve().parents[1]


def digest(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def write_yaml(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


@pytest.fixture
def fleet(tmp_path):
    config = tmp_path / "config"
    write_yaml(config / "bootstrap.yaml", {
        "bootstrap_version": "v1", "authority": "canonical", "work_bundle_root": str(REPO),
        "project_registry": "$work_bundle_config_root/registry/current.yaml",
        "skill_registry": "$work_bundle_config_root/registry/skills.yaml"})
    bindings = {}
    roots = []
    for name in ("one", "two"):
        root = tmp_path / name
        root.mkdir()
        (root / "source").mkdir()
        identity = "wb-" + name
        write_yaml(root / ".work-bundle/project.yaml", {
            "metadata_version": 4, "authority": "canonical",
            "workspace": {"id": identity, "slug": name, "mode": "multi-repository"},
            "control_plane": {"schema_version": 1, "repository": {"remote": ""}, "sync_policy": {"mode": "manual"}},
            "source_repositories": [{"id": "source", "role": "primary", "default_branch": "main",
                "locator": {"type": "manual", "value": "source"},
                "workspace_binding": {"type": "member", "name": "source"},
                "materialization": {"required": False}, "operation_policy": "manual"}]})
        bindings[identity] = {"slug": name, "workspace_root": str(root), "repositories": {
            "source": {"project_root": str(root / "source"), "checkout_kind": "manual",
                       "observed_branch": "", "observed_head": "", "observed_at": "2026-10-27T00:00:00Z", "git_common_dir": ""}}}
        roots.append(root)
    bindings["wb-unavailable"] = {"slug": "unavailable", "workspace_root": str(tmp_path / "absent"), "repositories": {}}
    registry = {"registry_schema_version": 1, "device_bindings": bindings,
                "projects": [{"slug": "old-one", "work_bundle_root": str(roots[0] / ".work-bundle")}]}
    write_yaml(config / "registry/current.yaml", registry)
    originals = {}
    for root, relative, content in [
        (roots[0], "active.md", "# Light work\n\nActual attempt. Old ID: legacy-7.\n"),
        (roots[0], "archived/retired.md", "# Retired work\n\nStopped after failed validation.\n"),
        (roots[0], "notes.md", "# Unrelated discussion\n"),
        (roots[0], "uncertain.md", "# Unclassified input\n"),
        (roots[1], "already.md", "# Known imported work\n"),
    ]:
        path = root / ".work-bundle/runtime/dev-plans" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode("utf-8"))
        originals[path] = path.read_bytes()
    unrelated = roots[0] / "source/do-not-read.md"
    unrelated.write_text("unrelated source\n")
    return config, roots, registry, originals


def run(config, *options, expected=0):
    result = subprocess.run([sys.executable, str(REPO / "scripts/orch.py"),
        "--config-root", str(config), "migrate-task-plans", "--all-registered", *options],
        cwd=REPO, capture_output=True, text=True)
    assert result.returncode == expected, result.stdout + result.stderr
    return json.loads(result.stdout)


def batch(fleet, *, resolved=False):
    config, roots, registry, originals = fleet
    if resolved:
        registry["device_bindings"].pop("wb-unavailable", None)
        write_yaml(config / "registry/current.yaml", registry)
    items = []
    for path, content in originals.items():
        root = next(root for root in roots if root in path.parents)
        text = content.decode("utf-8")
        classification = ("excluded" if path.name == "notes.md" else
                          "excluded" if resolved and path.name == "uncertain.md" else
                          "ambiguous" if path.name == "uncertain.md" else "lightweight")
        item = {"workspace_id": "wb-" + root.name, "workspace_root": str(root),
                "path": path.relative_to(root).as_posix(), "expected_sha256": digest(text),
                "classification": classification, "reason": "Controller supplied fixture classification"}
        if classification == "lightweight":
            item["original_content"] = text
            item["plan"] = {
                "id": "task-plan-" + path.stem, "title": "Retained " + path.stem,
                "source_spec_id": None, "status": "stopped", "state": "active",
                "outcome": {
                    "summary": "Actual stopped attempt", "validation_outcomes": ["Failed original check"],
                    "controller_assessment": "Stopped scope", "knowledge_disposition": "none: no conclusion",
                },
                "semantic": {
                    "goal": "# Retained execution account\n\n" + text + "\nEnd of original account.\n",
                    "methodology": {"method": "direct", "capabilities": ["source-editing"]},
                    "scope": {"read": ["source/"], "write": ["source/"], "effects": ["Migrated legacy plan"]},
                    "steps": [{"id": "step-migrated", "summary": "Preserve historical lightweight plan."}],
                    "essential_checks": ["Confirm original content preserved"],
                },
            }
            if path.parent.name == "archived":
                item["plan"]["state"] = "archived"
        items.append(item)
    return {"schema_version": 2, "items": items}


def input_file(fleet, request):
    path = fleet[0].parent / "batch.json"
    path.write_text(json.dumps(request), encoding="utf-8")
    return str(path)


def existing_target(config, item, *, changed=False):
    plan = item["plan"]
    semantic_payload = {"outcome": plan["outcome"], **plan["semantic"]}
    if changed:
        semantic_payload["goal"] = semantic_payload["goal"] + "Different later ownership\n"
    semantic = config.parent / "existing.yaml"
    semantic.write_text(yaml.safe_dump(semantic_payload, sort_keys=False), encoding="utf-8")
    result = subprocess.run([sys.executable, str(REPO / "scripts/orch.py"), "--config-root", str(config),
        "--workspace-root", item["workspace_root"], "write-task-plan", "--id", plan["id"],
        "--title", plan["title"], "--status", plan["status"], "--content-file", str(semantic)],
        cwd=REPO, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return Path(json.loads(result.stdout)["path"])


def test_discovery_accounts_device_bindings_legacy_alias_and_all_declared_candidates(fleet):
    config, roots, registry, originals = fleet
    report = run(config, "--dry-run", expected=1)
    assert report["status"] == "incomplete" and report["mutation_status"] == "unchanged"
    assert len(report["registrations"]) == 4
    assert [r["status"] for r in report["registrations"]].count("alias") == 1
    assert [r["status"] for r in report["registrations"]].count("blocked") == 1
    assert len(report["candidates"]) == 5
    assert {r["status"] for r in report["candidates"]} == {"blocked"}
    assert {Path(r["workspace_root"]) / r["path"] for r in report["candidates"]} == set(originals)
    assert all(path.read_bytes() == before for path, before in originals.items())
    assert not any((root / ".work-bundle/orchestration").exists() for root in roots)


def test_one_apply_preserves_originals_exclusions_and_exact_retry(fleet):
    config, roots, registry, originals = fleet
    request = batch(fleet, resolved=True)
    path = input_file(fleet, request)
    before = {p: p.read_bytes() for root in roots for p in root.rglob("*") if p.is_file()}
    dry = run(config, "--dry-run", "--input-file", path)
    assert dry["status"] == "complete" and dry["mutation_status"] == "unchanged"
    assert all(p.read_bytes() == content for p, content in before.items())
    applied = run(config, "--apply", "--input-file", path)
    assert applied["status"] == "complete"
    assert [r["status"] for r in applied["candidates"]].count("imported") == 3
    for item in request["items"]:
        root = Path(item["workspace_root"])
        source = root / item["path"]
        if item["classification"] == "excluded":
            assert source.read_bytes() == originals[source]
        else:
            target = root / ".work-bundle/orchestration/plan" / item["plan"]["state"] / (item["plan"]["id"] + ".task-plan.yaml")
            data = yaml.safe_load(target.read_text(encoding="utf-8"))
            assert item["original_content"] in data["goal"]
            assert data["schema_version"] == 3
            assert not source.exists()
    frozen = {p: p.read_bytes() for root in roots for p in (root / ".work-bundle/orchestration").rglob("*") if p.is_file() and p.suffix != ".jsonl"}
    retried = run(config, "--apply", "--input-file", path)
    assert retried["status"] == "complete"
    assert [r["status"] for r in retried["candidates"]].count("already-migrated") == 3
    assert all(p.read_bytes() == content for p, content in frozen.items())
    assert (roots[0] / "source/do-not-read.md").read_text() == "unrelated source\n"


def test_incomplete_fleet_accounts_ambiguous_unavailable_and_existing_target(fleet):
    config, roots, registry, originals = fleet
    request = batch(fleet)
    item = next(item for item in request["items"] if item["path"].endswith("already.md"))
    target = existing_target(config, item)
    original = target.read_bytes()
    result = run(config, "--apply", "--input-file", input_file(fleet, request), expected=1)
    assert result["status"] == "incomplete"
    assert result["coverage"]["blocked_registrations"] == 1
    assert result["coverage"]["pending_candidates"] == 1
    assert next(r for r in result["candidates"] if r["path"] == item["path"])["status"] == "already-migrated"
    assert target.read_bytes() == original
    for name in ("notes.md", "uncertain.md"):
        source = roots[0] / ".work-bundle/runtime/dev-plans" / name
        assert source.read_bytes() == originals[source]


@pytest.mark.parametrize("defect", ["changed", "missing", "association", "duplicate", "unsafe", "content", "nonterminal", "identity", "collision"])
def test_unsafe_planned_effect_refuses_entire_batch_before_mutation(fleet, defect):
    config, roots, registry, originals = fleet
    request = batch(fleet, resolved=True)
    selected = [item for item in request["items"] if item["classification"] == "lightweight"]
    item = selected[1]
    if defect == "changed":
        (Path(item["workspace_root"]) / item["path"]).write_text("Live owner changed source\n")
    elif defect == "missing":
        (Path(item["workspace_root"]) / item["path"]).unlink()
    elif defect == "association":
        item["plan"]["source_spec_id"] = "spec-missing"
    elif defect == "duplicate":
        item["plan"]["id"] = selected[0]["plan"]["id"]
    elif defect == "unsafe":
        item["path"] = "source/do-not-read.md"
    elif defect == "content":
        item["plan"]["semantic"]["goal"] = "Original source omitted"
    elif defect == "nonterminal":
        item["plan"].update(status="active", outcome=None)
    elif defect == "identity":
        item["plan"]["id"] = "legacy-invalid-id"
    elif defect == "collision":
        existing_target(config, selected[0], changed=True)
    before = {p: p.read_bytes() for root in roots for p in root.rglob("*") if p.is_file()}
    result = run(config, "--apply", "--input-file", input_file(fleet, request), expected=2)
    assert result["status"] == "incomplete" and result["mutation_status"] == "refused"
    after = {p: p.read_bytes() for root in roots for p in root.rglob("*") if p.is_file()}
    assert after == before


def injected_run(fleet, request, injection):
    script = ("import json, sys\nfrom pathlib import Path\n"
              "sys.path.insert(0, sys.argv[1])\nimport task_plan_migration as migration\n"
              "request = json.loads(Path(sys.argv[3]).read_text())\n" + injection
              + "\nprint(json.dumps(migration.migrate(sys.argv[2], request, apply=True)))\n")
    result = subprocess.run([sys.executable, "-c", script, str(REPO / "scripts/orchestration"),
                             str(fleet[0]), input_file(fleet, request)], cwd=REPO, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_partial_native_effects_resume_without_duplicate_or_historical_overwrite(fleet):
    config, roots, registry, originals = fleet
    request = batch(fleet, resolved=True)
    partial = injected_run(fleet, request, """
native = migration._retire
count = 0
def interrupted(source, expected):
    global count
    count += 1
    if count == 2:
        raise OSError('fixture retirement interruption')
    native(source, expected)
migration._retire = interrupted
""")
    assert partial["status"] == "incomplete" and partial["mutation_status"] == "partial"
    assert [r["status"] for r in partial["candidates"]].count("imported") == 1
    failed = next(r for r in partial["candidates"] if r["status"] == "failed")
    assert failed["applied_operations"] == ["written", "archived"]
    assert failed["failure_observation"]["source_present"] is True
    assert failed["failure_observation"]["target_state"] == "archived"
    preserved = {p: p.read_bytes() for root in roots for p in (root / ".work-bundle/orchestration").rglob("*.task-plan.yaml")}
    retried = run(config, "--apply", "--input-file", input_file(fleet, request))
    assert retried["status"] == "complete"
    assert [r["status"] for r in retried["candidates"]].count("already-migrated") == 2
    assert all(p.read_bytes() == content for p, content in preserved.items())
    assert len(list(roots[0].rglob("*.task-plan.yaml"))) == 2


def test_live_owner_change_before_retirement_keeps_source_and_preserved_attempt(fleet):
    request = batch(fleet, resolved=True)
    report = injected_run(fleet, request, """
native = migration._retire
def changed(source, expected):
    source.write_bytes(source.read_bytes() + b'Live owner continuation\\n')
    native(source, expected)
migration._retire = changed
""")
    assert report["mutation_status"] == "partial" and report["status"] == "incomplete"
    failed = next(r for r in report["candidates"] if r["status"] == "failed")
    source = Path(failed["workspace_root"]) / failed["path"]
    assert source.read_bytes().endswith(b"Live owner continuation\n")
    target = Path(failed["failure_observation"]["target_path"])
    assert request["items"][0]["original_content"] in yaml.safe_load(target.read_text(encoding="utf-8"))["goal"]
    frozen = target.read_bytes()
    stale = run(fleet[0], "--apply", "--input-file", input_file(fleet, request), expected=2)
    assert stale["mutation_status"] == "refused" and target.read_bytes() == frozen


def test_archive_location_never_supplies_semantic_status_or_source_specification(fleet):
    config, roots, _, _ = fleet
    request = batch(fleet, resolved=True)
    item = next(item for item in request["items"] if "/archived/" in item["path"])
    item["plan"].update(status="active", state="active", outcome=None)
    result = run(config, "--apply", "--input-file", input_file(fleet, request))
    assert result["status"] == "complete"
    target = roots[0] / ".work-bundle/orchestration/plan/active/task-plan-retired.task-plan.yaml"
    data = yaml.safe_load(target.read_text(encoding="utf-8"))
    assert data["status"] == "active" and data["source_spec_id"] is None and data["outcome"] is None


def test_new_candidate_during_apply_is_reported_incomplete(fleet):
    request = batch(fleet, resolved=True)
    result = injected_run(fleet, request, """
native = migration._retire
def added(source, expected):
    native(source, expected)
    (source.parent / 'new-owner-plan.md').write_text('# New owner account\\n')
migration._retire = added
""")
    assert result["status"] == "incomplete" and result["coverage_changed"] is True
    assert any(row["path"].endswith("new-owner-plan.md") and row["status"] == "blocked" for row in result["candidates"])


def test_available_control_plane_does_not_require_a_materialized_source_checkout(fleet):
    config, roots, registry, _ = fleet
    request = batch(fleet, resolved=True)
    (roots[1] / "source").rmdir()
    registry["device_bindings"]["wb-two"]["repositories"]["source"].update(
        checkout_kind="managed", observed_branch="main", observed_head="a" * 40,
        git_common_dir=str(roots[1] / ".work-bundle/git/source.git"))
    write_yaml(config / "registry/current.yaml", registry)
    result = run(config, "--apply", "--input-file", input_file(fleet, request))
    assert result["status"] == "complete"
    assert not (roots[1] / "source").exists()
    assert (roots[1] / ".work-bundle/orchestration/plan/active/task-plan-already.task-plan.yaml").is_file()


@pytest.mark.parametrize("project", ["one", "dtm-rpg"])
@pytest.mark.parametrize("parent_state", ["active", "archived"])
def test_known_specification_binding_is_exact_and_does_not_rewrite_authority(fleet, project, parent_state):
    config, roots, _, _ = fleet
    request = batch(fleet, resolved=True)
    content = config.parent / "scope.yaml"
    semantic = {
        "project": project, "source_knowledge": [], "related_handoffs": [], "tags": [],
        "execution_workspace": {"isolation": "existing", "profile": "fixture", "cleanup": "manual"},
        "initial_user_purpose": "Retain actual account.",
        "requirement_breakdown": ["Retain actual account"],
        "truth_basis": {
            "purpose": "Bounded fixture", "as_is_evidence": ["Fixture"],
            "decision_authority": ["none-relevant"], "expected_delta": ["Retain actual account"],
            "conflict_status": "clear",
        },
        "scope": {"read": ["source/"], "write": ["source/"], "effects": ["Fixture"]},
        "obligations": [{"id": "REQ-001", "kind": "requirement", "text": "Retain actual account."}],
        "business_flow": {
            "source_basis": {"kind": "authored", "availability": "unavailable", "repository_ids": [], "summary": "Fixture"},
            "nodes": [{"id": "bf-1", "title": "Entry", "summary": "Entry", "repository_ids": []}],
        },
        "implementation_flow": {
            "nodes": [{"id": "if-1", "title": "Impl", "summary": "Impl", "repository_ids": [], "business_target_ids": ["bf-1"]}],
        },
        "knowledge_disposition": {"disposition": "not-needed", "rationale": "Fixture"},
        "semantic_model_disposition": {"disposition": "not-needed", "rationale": "Fixture"},
    }
    content.write_text(yaml.safe_dump(semantic, sort_keys=False), encoding="utf-8")
    created = subprocess.run([sys.executable, str(REPO / "scripts/orch.py"), "--config-root", str(config),
        "--workspace-root", str(roots[0]), "write-spec", "--id", "spec-known", "--title", "Known scope",
        "--purpose", "Bounded fixture", "--component", "test", "--content-file", str(content)],
        cwd=REPO, capture_output=True, text=True)
    assert created.returncode == 0, created.stdout + created.stderr
    if parent_state == "archived":
        for status in ("verified", "archived"):
            changed = subprocess.run([sys.executable, str(REPO / "scripts/orch.py"), "--config-root", str(config),
                "--workspace-root", str(roots[0]), "set-spec-status", "--id", "spec-known", "--status", status],
                cwd=REPO, capture_output=True, text=True)
            assert changed.returncode == 0, changed.stdout + changed.stderr
    specification = roots[0] / f".work-bundle/orchestration/spec/{parent_state}/spec-known.spec.yaml"
    original = specification.read_bytes()
    request["items"][0]["plan"]["source_spec_id"] = "spec-known"
    request["items"][0]["plan"]["state"] = "archived"
    result = run(config, "--apply", "--input-file", input_file(fleet, request))
    assert result["status"] == "complete" and specification.read_bytes() == original
    target = roots[0] / ".work-bundle/orchestration/plan/archived/task-plan-active.task-plan.yaml"
    data = yaml.safe_load(target.read_text(encoding="utf-8"))
    assert data["source_spec_id"] == "spec-known" and data["project"] == project
    frozen = target.read_bytes()
    assert run(config, "--apply", "--input-file", input_file(fleet, request))["status"] == "complete"
    assert target.read_bytes() == frozen and specification.read_bytes() == original


def test_linked_candidate_refuses_without_reading_or_altering_external_file(fleet):
    config, roots, registry, originals = fleet
    request = batch(fleet, resolved=True)
    external = config.parent / "external.md"
    external.write_text("External data\n")
    link = roots[0] / ".work-bundle/runtime/dev-plans/linked.md"
    try:
        link.symlink_to(external)
    except (OSError, NotImplementedError):
        pytest.skip("Local platform does not permit file symlink creation")
    report = run(config, "--dry-run", expected=1)
    observed = next(row for row in report["candidates"] if row["path"].endswith("linked.md"))
    assert observed["code"] == "migration.linked-path" and "sha256" not in observed
    request["items"].append({"workspace_id": "wb-one", "workspace_root": str(roots[0]),
        "path": link.relative_to(roots[0]).as_posix(), "expected_sha256": digest("External data\n"),
        "classification": "excluded", "reason": "Unsafe fixture link"})
    refused = run(config, "--apply", "--input-file", input_file(fleet, request), expected=2)
    assert refused["mutation_status"] == "refused" and external.read_text() == "External data\n"
    assert all(path.read_bytes() == content for path, content in originals.items())


def test_post_effect_registry_read_failure_keeps_exact_apply_observations(fleet):
    request = batch(fleet, resolved=True)
    result = injected_run(fleet, request, """
native = migration.discover
count = 0
def interrupted(config):
    global count
    count += 1
    if count == 3:
        raise OSError('fixture final observation interruption')
    return native(config)
migration.discover = interrupted
""")
    assert result["status"] == "incomplete" and result["mutation_status"] == "partial"
    assert [row["status"] for row in result["candidates"]].count("imported") == 3
    assert result["errors"][0]["code"] == "migration.post-observation-failed"
    retried = run(fleet[0], "--apply", "--input-file", input_file(fleet, request))
    assert retried["status"] == "complete"


@pytest.mark.parametrize("newline", ["\r\n", "\r"])
def test_native_text_normalization_preserves_crlf_and_bare_cr_accounts(fleet, newline):
    config, roots, _, originals = fleet
    source = roots[0] / ".work-bundle/runtime/dev-plans/active.md"
    raw = originals[source].decode().replace("\n", newline).encode("utf-8")
    source.write_bytes(raw)
    originals[source] = raw
    request = batch(fleet, resolved=True)
    item = request["items"][0]
    assert item["expected_sha256"] == hashlib.sha256(raw).hexdigest()
    path = input_file(fleet, request)
    preview = run(config, "--dry-run", "--input-file", path)
    assert preview["status"] == "complete" and source.read_bytes() == raw
    applied = run(config, "--apply", "--input-file", path)
    assert applied["status"] == "complete" and not source.exists()
    target = roots[0] / ".work-bundle/orchestration/plan/active/task-plan-active.task-plan.yaml"
    normalized = raw.decode().replace("\r\n", "\n").replace("\r", "\n")
    assert normalized in yaml.safe_load(target.read_text(encoding="utf-8"))["goal"]
    original = target.read_bytes()
    assert run(config, "--apply", "--input-file", path)["status"] == "complete"
    assert target.read_bytes() == original
