from __future__ import annotations

import copy
import importlib
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from test_orchestration_binding_renewal import CATALOG, PHASE, PLAN, TASK, case as binding_case, git, release
from test_orchestration_stage5_current_path import _executor_semantics, _review_semantics
from artifact_store import write_artifact


ROOT = Path(__file__).resolve().parents[1]
LEGACY_V12 = ROOT / "references/assets/orchestration/contract/legacy/artifact-family-catalog-v12.yaml"


def reader():
    return importlib.import_module("execution_inventory")


@pytest.fixture
def case(binding_case, monkeypatch, tmp_path):
    module = reader()
    monkeypatch.setattr(module.infra, "resolve_project_registry_path", lambda **_kwargs: tmp_path / "registry.yaml")
    monkeypatch.setattr(module.infra, "resolve_config_root",
                        lambda config_root=None: Path(config_root) if config_root else tmp_path / "reader-config")
    return binding_case


def observe(case, **options):
    return reader().read_execution_inventory(case["root"], "repo-main", **options)


def validate(data):
    schema = json.loads((ROOT / f"references/execution-inventory-v{data['schema_version']}.schema.json").read_text())
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(data)


def owner_chain(data):
    record = next(row for row in data["records"] if row["execution_id"] == "old")
    return record["owner_chains"]["items"][0]


def write_acceptance(case, *, version=4, kind="commit", accepted_at=None):
    """Persist synthetic history through the existing artifact writer."""
    anchors, scope = {"workspace_root": case["root"]}, {"plan": PLAN, "task": TASK}
    today = "2026-10-09"
    executor = {
        **_executor_semantics(), "artifact_type": "executor-result", "schema_version": 2,
        "id": "result-inventory", "plan_id": PLAN, "phase_id": PHASE, "task_id": TASK,
        "date_created": today, "last_updated": today,
    }
    written_executor = write_artifact(CATALOG, "executor-result", anchors, executor,
                                      state="active", bindings=scope)
    # These are stored historical identities, deliberately unrelated to the current HEAD.
    target = {"kind": kind, "sha256": "c" * 64, "base_commit": "b" * 40,
              "manifest": [{"path": "src/current.py", "state": "present", "sha256": "d" * 64}]}
    authority = {"id": TASK, "sha256": "e" * 64}
    review = {
        **_review_semantics(target, authority_identity=authority),
        "artifact_type": "implementation-review", "schema_version": 4,
        "id": "review-inventory", "plan_id": PLAN, "task_id": TASK,
        "specification_id": "spec-stage4",
        "date_created": today, "last_updated": today,
    }
    written_review = write_artifact(CATALOG, "implementation-review", anchors, review,
                                    state="active", bindings=scope)
    accepted = {
        "artifact_type": "accepted-task-result", "schema_version": version,
        "id": "accepted-inventory", "plan_id": PLAN, "task_id": TASK,
        "product_identity": {"kind": kind, "sha256": target["sha256"]},
        "executor_result": {"id": executor["id"], "sha256": written_executor["digest"]},
        "implementation_review": {"id": review["id"], "sha256": written_review["digest"]},
        "validation_outcomes": [], "unresolved_material_defects": [],
        "knowledge_disposition": {"action": "none", "reason": "Synthetic stored history."},
        "date_created": today, "last_updated": today,
    }
    if version < 4:
        accepted["product_sha256"] = target["sha256"]
        accepted["knowledge_action"] = "none"
    if version >= 2:
        accepted["authority_identity"] = authority
    if version >= 3:
        accepted.update(started_at=None, accepted_at=accepted_at)
    catalog = CATALOG if version >= 4 else LEGACY_V12
    write_artifact(catalog, "accepted-task-result", anchors, accepted, state="active", bindings=scope)
    return {"accepted": accepted, "executor": written_executor,
            "review": written_review, "review_data": review}


def rewrite_acceptance(case, accepted):
    catalog = CATALOG if accepted.get("schema_version", 4) >= 4 else LEGACY_V12
    return write_artifact(catalog, "accepted-task-result", {"workspace_root": case["root"]},
                          accepted, state="active", bindings={"plan": PLAN, "task": TASK})


@pytest.mark.parametrize('response_version', [1, 2])
def test_public_reader_absent_runtime_is_a_closed_observation(case, tmp_path, response_version):
    config = tmp_path / "config"
    config.mkdir()
    (config / "bootstrap.yaml").write_text(
        f'bootstrap_version: v1\nauthority: canonical\nwork_bundle_root: "{ROOT}"\n'
        f'project_registry: "{tmp_path / "registry.yaml"}"\n'
        f'skill_registry: "{config / "skills.yaml"}"\n'
    )
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/orch.py"), "execution-inventory",
         "--workspace-root", str(case["root"]), "--config-root", str(config),
         "--repository-id", "repo-main", "--execution-id", "absent",
         *(['--response-version', '2'] if response_version == 2 else [])],
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    validate(data)
    assert data['schema_version'] == response_version
    assert data["workspace_id"] == "wb-test"
    assert data["records"] == []
    assert data["coverage"]["owner_chains"]["state"] == "not-loaded"
    assert not (config / "worktrees").exists()


def test_summary_is_pure_and_does_not_resolve_owners(case, monkeypatch):
    module = reader()
    monkeypatch.setattr(module, "_owner_chains", lambda *a, **k: pytest.fail("summary loaded owners"))
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in
              list((case["root"] / ".work-bundle").rglob("*")) + list(case["runtime"].rglob("*")) if p.is_file()}
    monkeypatch.setattr(Path, "mkdir", lambda *a, **k: pytest.fail("reader mkdir"))
    monkeypatch.setattr(Path, "touch", lambda *a, **k: pytest.fail("reader touch"))
    monkeypatch.setattr(Path, "write_text", lambda *a, **k: pytest.fail("reader write"))
    data = observe(case)
    validate(data)
    record = next(r for r in data["records"] if r["execution_id"] == "old")
    assert record["observed_binding_count"] == 1
    assert record["owner_chains"]["coverage"]["state"] == "not-loaded"
    assert all(p.read_bytes() == content and p.stat().st_mtime_ns == stamp
               for p, (content, stamp) in before.items())
    assert set(before) == {p for p in
        list((case["root"] / ".work-bundle").rglob("*")) + list(case["runtime"].rglob("*")) if p.is_file()}


def test_exhausted_read_budget_reports_partial_instead_of_known_absence(case, monkeypatch):
    monkeypatch.setattr(reader(), "MAX_FILES", 2)
    data = observe(case)
    validate(data)
    assert data["records"] == []
    assert data["coverage"]["bindings"]["state"] == "partial"
    assert data["counts"]["coverage"]["state"] == "partial"
    assert data["coverage"]["owner_chains"]["state"] == "not-loaded"
    assert any(row["code"] == "WB_EXECUTION_INVENTORY_LIMIT_EXCEEDED" for row in data["diagnostics"])


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="native FIFO unavailable")
def test_record_replaced_with_fifo_cannot_block_the_reader(tmp_path, monkeypatch):
    path, fifo = tmp_path / "record.json", tmp_path / "replacement-fifo"
    path.write_text("{}")
    os.mkfifo(fifo)
    original_open, original_path_open = os.open, Path.open
    swapped = False
    errors = []

    def swap():
        nonlocal swapped
        if not swapped:
            swapped = True
            os.replace(fifo, path)

    def racing_open(file, *args, **kwargs):
        if Path(file) == path:
            swap()
        return original_open(file, *args, **kwargs)

    def racing_path_open(file, *args, **kwargs):
        if file == path:
            swap()
        return original_path_open(file, *args, **kwargs)

    def read():
        try:
            reader().ReadContext(tmp_path).read(path, tmp_path)
        except reader().ObservationError as error:
            errors.append(error.code)

    monkeypatch.setattr(os, "open", racing_open)
    monkeypatch.setattr(Path, "open", racing_path_open)
    worker = threading.Thread(target=read, daemon=True)
    worker.start()
    worker.join(5)  # Test safety bound, not a throughput assertion.
    blocked = worker.is_alive()
    if blocked:
        # Release the old blocking open so a failing test leaves no live reader.
        descriptor = original_open(path, os.O_WRONLY | os.O_NONBLOCK)
        os.close(descriptor)
        worker.join(5)
    assert swapped
    assert not worker.is_alive()
    assert not blocked, "record read blocked after a FIFO replacement"
    assert errors


def test_hardlinked_record_is_refused_before_content_read(tmp_path, monkeypatch):
    protected, alias = tmp_path / "synthetic-protected.json", tmp_path / "record.json"
    protected.write_text("{}")
    os.link(protected, alias)
    original_open, original_fdopen = Path.open, os.fdopen
    target = protected.stat()

    def guarded_open(file, *args, **kwargs):
        if file == alias:
            pytest.fail("attempted content open of a synthetic hard-link alias")
        return original_open(file, *args, **kwargs)

    def guarded_fdopen(descriptor, *args, **kwargs):
        opened = os.fstat(descriptor)
        if (opened.st_dev, opened.st_ino) == (target.st_dev, target.st_ino):
            pytest.fail("attempted content stream for a synthetic hard-link alias")
        return original_fdopen(descriptor, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded_open)
    monkeypatch.setattr(os, "fdopen", guarded_fdopen)
    with pytest.raises(reader().ObservationError):
        reader().ReadContext(tmp_path).read(alias, tmp_path)


def test_binding_only_retains_task_refs_after_cleanup(case):
    release(case)
    data = observe(case, detail="owners")
    validate(data)
    record = next(r for r in data["records"] if r["execution_id"] == "old")
    assert record["record_sources"] == ["binding"]
    assert record["owner"]["state"] == "unknown"
    assert record["lifecycle_status"]["state"] == "unknown"
    assert record["checkout_presence"] == {"state": "known", "value": "missing"}
    chain = record["owner_chains"]["items"][0]
    assert chain["task"]["value"]["id"] == "task-stage4"
    assert chain["outline"] == {"state": "known", "value": None}
    assert chain["ownership"]["value"]["state"] == "released"


def test_invalid_sidecar_cannot_export_free_text_or_revoke_binding(case):
    path = Path(case["binding"]["state_path"])
    data = json.loads(path.read_text())
    data["execution_workspace_state"]["owner"] = "credential-canary-do-not-export"
    path.write_text(json.dumps(data))
    result = observe(case, detail="owners")
    validate(result)
    assert "credential-canary" not in json.dumps(result)
    assert result["counts"]["invalid_candidates"] == 1
    assert result["coverage"]["runtime_records"]["state"] == "partial"
    assert result["records"][0]["owner_chains"]["items"][0]["task"]["state"] == "known"


def test_inventory_diagnostics_locate_only_selected_execution_candidates(case):
    module = reader()
    root = case['root']
    directory = root / '.work-bundle/runtime/execution' / PLAN
    foreign = directory / 'foreign' / 'execution-binding.json'
    foreign.parent.mkdir()
    foreign.write_text(json.dumps({
        'workspace_id': 'wb-test', 'repository_id': 'repo-main',
        'execution_id': 'unrelated', 'private': 'must-not-export',
    }))
    bad = directory / 'invalid' / 'execution-binding.json'
    bad.parent.mkdir()
    bad.write_text('{not valid json must-not-export')
    data = observe(case, execution_id='old')
    validate(data)
    assert data['schema_version'] == 2
    assert data['counts']['invalid_candidates'] == 1
    issue = next(row for row in data['diagnostics'] if row.get('source'))
    assert issue['source'] == {'root': 'workspace', 'path': bad.relative_to(root).as_posix()}
    assert 'must-not-export' not in json.dumps(data)


def test_inventory_cli_missing_repository_names_the_argument(capsys):
    import argparse
    with pytest.raises(SystemExit, match='--repository-id'):
        reader().cmd_execution_inventory(argparse.Namespace(
            workspace_root='/explicit/workspace', repository_id=None, detail='summary',
            execution_id=None, execution_runtime_root=None, config_root=None,
        ))


def test_identity_failure_is_safe_and_does_not_disclose_stderr(case):
    git(case["source"], "config", "core.bare", "token-canary-raw-error")
    failed = subprocess.run(["git", "-C", str(case["source"]), "rev-parse", "--git-common-dir"],
                            capture_output=True, text=True)
    assert failed.returncode != 0 and "token-canary-raw-error" in failed.stderr
    data = observe(case)
    validate(data)
    assert data["repository_git_common_dir"]["state"] == "unknown"
    assert data["coverage"]["runtime_records"]["state"] == "unavailable"
    assert data["counts"]["coverage"]["state"] == "unavailable"
    assert data["records"] == []
    assert "token-canary" not in json.dumps(data)


def test_duplicate_registry_keys_cannot_admit_selected_identity(case, tmp_path):
    registry = tmp_path / "registry.yaml"
    registry.write_text(registry.read_text() + "\nprojects: []\n")
    data = observe(case)
    validate(data)
    assert data["records"] == []
    assert data["coverage"]["bindings"]["state"] == "unavailable"


def test_git_admission_screens_credentials_and_redirection(case, monkeypatch):
    module = reader()
    popen = subprocess.Popen
    calls, deadlines = [], []
    monkeypatch.setenv("OPENAI_API_KEY", "token-canary")
    monkeypatch.setenv("GIT_DIR", "/token-canary")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "core.sshCommand")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "token-canary")
    def inspect(argv, **kwargs):
        calls.append((argv, kwargs))
        assert "token-canary" not in json.dumps([argv, kwargs.get("env")])
        assert argv[argv.index("rev-parse") + 1:] == [
            "--show-toplevel", "--path-format=absolute", "--git-common-dir", "--git-dir"]
        assert not kwargs.get("shell")
        assert kwargs["stdin"] == subprocess.DEVNULL
        assert kwargs["stdout"] == kwargs["stderr"] == subprocess.PIPE
        assert not any(key.startswith("GIT_CONFIG_KEY_") for key in kwargs["env"])
        process = popen(argv, **kwargs)
        wait = process.wait
        def bounded_wait(timeout=None):
            if timeout is not None:
                deadlines.append(timeout)
                assert 0 < timeout <= 5
            return wait(timeout=timeout)
        process.wait = bounded_wait
        return process
    monkeypatch.setattr(module.subprocess, "Popen", inspect)
    data = observe(case)
    validate(data)
    assert data["repository_git_common_dir"]["state"] == "known"
    assert len(calls) == 1
    assert deadlines


@pytest.mark.parametrize("kind", ["commit", "worktree"])
def test_only_exact_stored_commit_review_supplies_acceptance_commit(case, kind):
    stored = write_acceptance(case, kind=kind)
    # Amend current source and branch after the historical records were written.
    checkout = Path(case["binding"]["execution_path"])
    git(checkout, "switch", "-q", "-c", "work/continued")
    (checkout / "src/current.py").write_text("current = 'unreviewed continuation'\n")
    data = observe(case, detail="owners")
    validate(data)
    chain = owner_chain(data)
    accepted = chain["accepted_results"]["items"][0]
    assert accepted["reference"]["id"] == stored["accepted"]["id"]
    if kind == "commit":
        assert accepted["acceptance_commit"]["value"]["id"] == "b" * 40
        assert accepted["acceptance_commit"]["value"]["provenance"] == "implementation-review-commit"
        assert accepted["acceptance_commit"]["value"]["review"]["id"] == "review-inventory"
    else:
        assert accepted["acceptance_commit"]["state"] == "unknown"
    record = data["records"][0]
    assert record["recorded_identity"]["branch_ref"]["value"] == "refs/heads/work/old"
    assert record["recorded_identity"]["creation_head"]["value"] != "b" * 40


@pytest.mark.parametrize("damage", ["executor-missing", "executor-digest", "review-missing",
                                    "review-digest", "review-null", "product-digest", "product-kind"])
def test_incomplete_or_mismatched_history_cannot_supply_acceptance_commit(case, damage):
    stored = write_acceptance(case)
    accepted = stored["accepted"]
    if damage == "executor-missing":
        Path(stored["executor"]["path"]).unlink()
    elif damage == "review-missing":
        Path(stored["review"]["path"]).unlink()
    elif damage == "executor-digest":
        accepted["executor_result"]["sha256"] = "f" * 64
    elif damage == "review-digest":
        accepted["implementation_review"]["sha256"] = "f" * 64
    elif damage == "review-null":
        accepted["implementation_review"] = None
    elif damage == "product-kind":
        accepted["product_identity"]["kind"] = "worktree"
    else:
        accepted["product_identity"]["sha256"] = "f" * 64
        if "product_sha256" in accepted:
            accepted["product_sha256"] = "f" * 64
    rewrite_acceptance(case, accepted)
    data = observe(case, detail="owners")
    validate(data)
    results = owner_chain(data)["accepted_results"]
    assert all(row["acceptance_commit"]["state"] == "unknown" for row in results["items"])
    if damage.startswith("executor-"):
        assert results["coverage"]["state"] != "complete"
        assert data["coverage"]["accepted_results"]["state"] != "complete"
    else:
        assert len(results["items"]) == 1


def test_sibling_task_review_cannot_supply_acceptance_commit_even_with_matching_digest(case):
    stored = write_acceptance(case)
    review = stored["review_data"]
    review.update(id="review-sibling-inventory", task_id="task-sibling",
                  authority_identity={"id": "task-sibling", "sha256": "f" * 64})
    sibling = write_artifact(CATALOG, "implementation-review", {"workspace_root": case["root"]},
        review, state="active", bindings={"plan": PLAN, "task": "task-sibling"})
    accepted = stored["accepted"]
    accepted["implementation_review"] = {"id": review["id"], "sha256": sibling["digest"]}
    rewrite_acceptance(case, accepted)
    data = observe(case, detail="owners")
    validate(data)
    results = owner_chain(data)["accepted_results"]["items"]
    assert len(results) == 1
    assert results[0]["acceptance_commit"]["state"] == "unknown"


@pytest.mark.parametrize("version", [1, 2])
def test_legacy_acceptance_keeps_date_precision_and_uses_actual_binding_activity(case, version):
    write_acceptance(case, version=version)
    data = observe(case, detail="owners")
    validate(data)
    chain = owner_chain(data)
    accepted = chain["accepted_results"]["items"][0]
    assert accepted["recorded_date"] == "2026-10-09"
    assert accepted["accepted_at"]["state"] == "unknown"
    activity = chain["activity_at"]["value"]
    assert activity["source"] == "binding-transition"
    assert activity["at"] == case["binding"]["ownership"]["history"][-1]["timestamp"]


@pytest.mark.parametrize("suffix", ["Z", "+00:00"])
def test_v3_utc_acceptance_retains_its_stored_instant_and_activity_source(case, suffix):
    started = datetime.fromisoformat(case["binding"]["ownership"]["history"][-1]["timestamp"])
    expected = (started + timedelta(minutes=1)).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    stamp = expected if suffix == "Z" else expected[:-1] + suffix
    write_acceptance(case, accepted_at=stamp)
    data = observe(case, detail="owners")
    validate(data)
    chain = owner_chain(data)
    assert chain["accepted_results"]["items"][0]["accepted_at"] == {"state": "known", "value": expected}
    assert chain["activity_at"]["value"]["at"] == expected
    assert chain["activity_at"]["value"]["source"] == "accepted-result"


@pytest.mark.parametrize("linked", ["sidecar", "provenance"])
def test_linked_records_and_protected_store_are_never_opened(case, monkeypatch, linked):
    protected = case["root"] / "credentials/credentials.yaml"
    protected.parent.mkdir()
    protected.write_text("synthetic-credential-canary\n")
    path = (Path(case["binding"]["state_path"]) if linked == "sidecar" else
            case["root"] / ".work-bundle/runtime/completion-provenance/completion-provenance-v1.json")
    path.unlink()
    path.symlink_to(protected)
    original_open = Path.open
    def guarded_open(self, *args, **kwargs):
        if self.resolve() == protected or protected.parent in self.parents:
            pytest.fail("reader opened the protected synthetic store")
        return original_open(self, *args, **kwargs)
    monkeypatch.setattr(Path, "open", guarded_open)
    data = observe(case, detail="owners")
    validate(data)
    assert "synthetic-credential-canary" not in json.dumps(data)
    if linked == "sidecar":
        assert data["records"] == []
        assert data["coverage"]["bindings"]["state"] == "partial"
    else:
        assert len(data["records"]) == 1
        assert owner_chain(data)["ownership"]["state"] == "unknown"
        assert data["coverage"]["owner_chains"]["state"] == "partial"


def test_foreign_binding_does_not_attach_to_the_selected_repository(case):
    path = case["root"] / f".work-bundle/runtime/execution/{PLAN}/{TASK}/execution-binding.json"
    binding = json.loads(path.read_text())
    binding["repository_id"] = "repo-foreign"
    path.write_text(json.dumps(binding))
    data = observe(case)
    validate(data)
    # An external root carried only by a foreign binding is outside selected discovery.
    assert data["records"] == []
    assert data["coverage"]["bindings"]["state"] == "complete"


@pytest.mark.parametrize("changes", [
    {"workspace_id": None}, {"repository_id": None},
    {"workspace_id": 42}, {"repository_id": ""},
    {"workspace_id": "wb-foreign", "repository_id": []},
    {"workspace_id": "bad whitespace"},
])
def test_unclassifiable_binding_is_partial_and_counted_not_assumed_foreign(case, changes):
    path = case["root"] / f".work-bundle/runtime/execution/{PLAN}/{TASK}/execution-binding.json"
    binding = json.loads(path.read_text())
    binding.update(changes)
    path.write_text(json.dumps(binding))
    data = observe(case)
    validate(data)
    assert data["records"] == []
    assert data["coverage"]["bindings"]["state"] == "partial"
    assert data["counts"]["coverage"]["state"] == "partial"
    assert data["counts"]["invalid_candidates"] == 1
    assert any(row["code"] == "WB_EXECUTION_INVENTORY_RECORD_INVALID" for row in data["diagnostics"])


def test_invalid_selected_binding_is_counted_separately_from_valid_native_records(case):
    path = case["root"] / f".work-bundle/runtime/execution/{PLAN}/{TASK}/execution-binding.json"
    binding = json.loads(path.read_text())
    binding["ownership"]["original_owner"] = "task-not-the-bound-task"
    path.write_text(json.dumps(binding))
    data = observe(case)
    validate(data)
    assert data["coverage"]["bindings"]["state"] == "partial"
    assert data["counts"]["invalid_candidates"] == 1


@pytest.mark.parametrize("field", ["source_repository", "git_common_dir", "git_dir"])
def test_mismatched_git_tuple_cannot_revoke_the_exact_binding(case, field, tmp_path):
    path = Path(case["binding"]["state_path"])
    document = json.loads(path.read_text())
    document["git_identity"][field] = str(tmp_path / "foreign-canary")
    path.write_text(json.dumps(document))
    data = observe(case)
    validate(data)
    assert data["records"][0]["record_sources"] == ["binding"]
    assert data["records"][0]["observed_binding_count"] == 1
    assert data["coverage"]["runtime_records"]["state"] == "partial"
    assert "foreign-canary" not in json.dumps(data)


def test_conflicting_recorded_branches_are_not_silently_merged(case):
    path = Path(case["binding"]["state_path"])
    document = json.loads(path.read_text())
    document["git_identity"]["branch_ref"] = "refs/heads/foreign-history"
    path.write_text(json.dumps(document))
    data = observe(case)
    validate(data)
    assert data["coverage"]["runtime_records"]["state"] == "partial"
    assert all(row["record_sources"] != ["sidecar", "binding"] for row in data["records"])
    assert any(row["observed_binding_count"] == 1 for row in data["records"])


def test_missing_owner_artifact_is_unavailable_not_an_empty_complete_collection(case):
    task = case["root"] / f".work-bundle/orchestration/plan/active/{PLAN}/{PHASE}/{TASK}.task.yaml"
    task.unlink()
    data = observe(case, detail="owners")
    validate(data)
    chain = owner_chain(data)
    assert chain["task"]["state"] == "unknown"
    assert chain["accepted_results"]["items"] == []
    assert chain["accepted_results"]["coverage"]["state"] == "unavailable"
    assert data["coverage"]["owner_chains"]["state"] == "partial"


def test_retired_missing_record_remains_visible_with_observed_counts(case):
    release(case, cleanup=False)
    git(case["source"], "worktree", "remove", case["binding"]["execution_path"])
    case["ew"].mark_terminal(case["runtime"], "wb-test", "old", "repo-main",
                             lifecycle_status="retired", evidence="Synthetic orphan retirement")
    data = observe(case)
    validate(data)
    assert data["counts"]["observed_records"] == 1
    assert data["counts"]["observed_missing"] == 1
    assert data["counts"]["observed_retired"] == 1


def test_valid_binding_accepts_execution_scoped_and_legacy_binding_ids(case):
    assert case["binding"]["ownership"]["binding_id"] == f"binding:{PLAN}:{TASK}:old"
    scoped_data = observe(case)
    validate(scoped_data)
    assert len(scoped_data["records"]) == 1
    assert scoped_data["records"][0]["observed_binding_count"] == 1
    assert scoped_data["counts"]["invalid_candidates"] == 0

    binding_path = case["root"] / f".work-bundle/runtime/execution/{PLAN}/{TASK}/execution-binding.json"
    legacy = json.loads(binding_path.read_text())
    legacy["ownership"]["binding_id"] = f"binding:{PLAN}:{TASK}"
    binding_path.write_text(json.dumps(legacy))
    legacy_data = observe(case)
    validate(legacy_data)
    assert len(legacy_data["records"]) == 1
    assert legacy_data["records"][0]["observed_binding_count"] == 1
    assert legacy_data["counts"]["invalid_candidates"] == 0

    wrong_exec = copy.deepcopy(legacy)
    wrong_exec["ownership"]["binding_id"] = f"binding:{PLAN}:{TASK}:other-exec"
    binding_path.write_text(json.dumps(wrong_exec))
    bad_data = observe(case)
    validate(bad_data)
    assert bad_data["counts"]["invalid_candidates"] == 1
