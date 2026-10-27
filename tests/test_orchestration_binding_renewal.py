from __future__ import annotations

import argparse
import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/orchestration"))
import completion_provenance as cp
import execution_context as ec
import plans
import dispatcher
from review_identity import canonical_task_authority_identity
from artifact_store import read_artifact, write_artifact
from test_orchestration_plans import _plan_semantics, _phase_semantics, _task_semantics
from test_orchestration_repository_preflight import (
    write_workspace_metadata_v4, write_v4_registry, use_registry,
)

CATALOG = ec.PLAN_CATALOG
PLAN, PHASE, TASK = "plan-stage4", "phase-stage4", "task-stage4"
SCOPE = ["repo-main/src/current.py"]


def test_bound_external_runtime_admitted_without_local_index(case):
    binding = case['binding']
    target = Path(binding['execution_path'])
    assert case['root'] not in target.parents
    assert not (target / '.codegraph').exists()
    identity = canonical_task_authority_identity(case['root'], PLAN, TASK)
    metadata = (case['root'] / '.work-bundle/project.yaml').read_bytes()
    again = ec.create_or_load_task_execution_binding(
        control_root=case['root'], plan_id=PLAN, task_id=TASK, workspace_id='wb-test',
        execution_id='old', repository_id='repo-main', runtime_root=case['runtime'], write_scope=SCOPE)
    assert again['execution_path'] == binding['execution_path']
    assert again['baseline'] == binding['baseline']
    # Navigation cache bytes are not task or portable control-plane authority.
    exclude = Path(git(target, 'rev-parse', '--path-format=absolute', '--git-path', 'info/exclude'))
    exclude.write_text(exclude.read_text() + '\n.codegraph/\n')
    cache = target / '.codegraph'
    cache.mkdir()
    (cache / 'codegraph.db').write_text('synthetic disposable cache')
    assert git(target, 'status', '--porcelain') == ''
    assert canonical_task_authority_identity(case['root'], PLAN, TASK) == identity
    assert (case['root'] / '.work-bundle/project.yaml').read_bytes() == metadata


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


@pytest.fixture
def case(tmp_path, monkeypatch):
    root = tmp_path / "workspace"
    source = root / "repo-main"
    source.mkdir(parents=True)
    git(source, "init", "-q", "-b", "main")
    git(source, "config", "user.name", "Renewal")
    git(source, "config", "user.email", "renewal@example.invalid")
    (source / "src").mkdir()
    (source / "src/current.py").write_text("old = True\n")
    git(source, "add", ".")
    git(source, "commit", "-qm", "base")
    write_workspace_metadata_v4(root)
    registry = tmp_path / "registry.yaml"
    write_v4_registry(registry, root, source, observed_head=git(source, "rev-parse", "HEAD"))
    use_registry(monkeypatch, registry)
    monkeypatch.setattr(ec._loaded_core._infrastructure, "load_project_registry", lambda **_kwargs:
        ec._loaded_core._infrastructure.load_infrastructure_document(
            registry, family="project-registry", toolkit_root=ROOT))
    anchors = {"workspace_root": root}
    today = "2026-10-09"
    write_artifact(CATALOG, "specification", anchors, {
        "artifact_type": "specification", "schema_version": 1, "id": "spec-stage4",
        "title": "Renew task", "project": "test", "status": "verified",
        "purpose": "Renew a released task", "component": "orchestration", "version": "1",
        "date_created": today, "last_updated": today, "source_knowledge": [],
        "related_handoffs": [], "tags": [],
        "execution_workspace": {"isolation": "existing", "profile": "default", "cleanup": "manual"},
    }, state="active", body="# Renewal\n\n- **REQ-001A:** Renew an affected task.\n- **AC-001:** Fresh execution succeeds.\n")
    write_artifact(CATALOG, "root-plan", anchors, {
        **_plan_semantics(), "artifact_type": "root-plan", "schema_version": 1,
        "id": PLAN, "source_spec_id": "spec-stage4", "status": "verified",
        "goal": "Renew task", "purpose": "Renew released ownership", "component": "orchestration",
        "version": "1", "date_created": today, "last_updated": today,
    }, state="active", bindings={"source_spec": "spec-stage4"})
    phase = {**_phase_semantics(), "artifact_type": "phase", "schema_version": 1,
             "id": PHASE, "plan_id": PLAN, "name": "Renewal", "status": "planned",
             "date_created": today, "last_updated": today}
    phase["task_index"].append({"id": "task-sibling", "order": 2})
    write_artifact(CATALOG, "phase", anchors, phase, state="active", bindings={"plan": PLAN})
    task = {**_task_semantics(), "artifact_type": "task", "schema_version": 3,
            "id": TASK, "plan_id": PLAN, "phase_id": PHASE, "name": "Affected task",
            "status": "planned", "date_created": today, "last_updated": today,
            "source_files": SCOPE, "target_files": SCOPE}
    task["validation"][0]["process"]["repository_id"] = "repo-main"
    for tid, order, target in ((TASK, 1, SCOPE), ("task-sibling", 2, ["repo-main/src/sibling.py"])):
        row = copy.deepcopy(task)
        row.update(id=tid, order=order, target_files=target)
        row["evidence_capability"]["invariants"][0]["task_id"] = tid
        write_artifact(CATALOG, "task", anchors, row, state="active", bindings={"plan": PLAN, "phase": PHASE})
    runtime = tmp_path / "runtime"
    ew = ec._execution_workspace_module()
    import infrastructure as native_infrastructure
    monkeypatch.setattr(native_infrastructure, 'resolve_project_registry_path', lambda **kwargs: registry)
    monkeypatch.setattr(native_infrastructure, 'load_project_registry', lambda **kwargs:
        native_infrastructure.load_infrastructure_document(registry, family='project-registry', toolkit_root=ROOT))
    def prepare(execution_id, task_id=TASK):
        return ew.prepare_worktree(source, workspace_id="wb-test", execution_id=execution_id,
                                   repository_id="repo-main", branch=f"work/{execution_id}",
                                   created_for=task_id, runtime_root=runtime)
    prepare("old")
    binding = ec.create_or_load_task_execution_binding(
        control_root=root, plan_id=PLAN, task_id=TASK, workspace_id="wb-test",
        execution_id="old", repository_id="repo-main", runtime_root=runtime, write_scope=SCOPE)
    binding = ec.capture_task_baseline_once(binding, root)
    return {"root": root, "source": source, "runtime": runtime, "ew": ew, "registry": registry,
            "prepare": prepare, "binding": binding, "task": task}


def release(case, *, cleanup=True):
    old = case["binding"]
    store = cp.ManagedProvenanceStore(case["root"] / ".work-bundle/runtime/completion-provenance")
    ownership = cp.release_completion_binding(store, old["ownership"]["binding_id"], owner=TASK).to_dict()
    old = {**old, "ownership": ownership}
    ec._persist_binding(old, case["root"])
    case["ew"].mark_terminal(case["runtime"], "wb-test", "old", "repo-main",
                             lifecycle_status="integrated", evidence="settled earlier task",
                             completion_binding_ownership=ownership)
    if cleanup:
        case["ew"].cleanup_owned(case["runtime"], "wb-test", "old", "repo-main")
        assert not Path(old["execution_path"]).exists()
        assert not Path(old["state_path"]).exists()
    case["released"] = old
    return old


def test_cleanup_uses_released_current_owner_despite_stale_terminal_snapshot(case):
    ew = case["ew"]
    ew.mark_terminal(case["runtime"], "wb-test", "old", "repo-main",
        lifecycle_status="integrated", evidence="controller integrated task",
        completion_binding_ownership=case["binding"]["ownership"])
    store = cp.ManagedProvenanceStore(case["root"] / ".work-bundle/runtime/completion-provenance")
    released = cp.release_completion_binding(store, case["binding"]["ownership"]["binding_id"], owner=TASK).to_dict()
    ec._persist_binding({**case["binding"], "ownership": released}, case["root"])
    canonical = {path: path.read_bytes() for path in [ec._binding_path(case["root"], PLAN, TASK), store.path]}
    result = ew.cleanup_owned(case["runtime"], "wb-test", "old", "repo-main")
    assert result["status"] == "cleaned"
    assert result["completion_binding_ownership"] == released
    assert all(path.read_bytes() == before for path, before in canonical.items())


@pytest.mark.parametrize("current", ["active", "foreign"])
def test_cleanup_refuses_live_current_owner_despite_released_snapshot(case, current):
    ew = case["ew"]
    ew.mark_terminal(case["runtime"], "wb-test", "old", "repo-main",
        lifecycle_status="integrated", evidence="controller disposition")
    store = cp.ManagedProvenanceStore(case["root"] / ".work-bundle/runtime/completion-provenance")
    released = copy.deepcopy(case["binding"]["ownership"])
    released.update(state="released", releasable=True)
    record = Path(case["binding"]["state_path"])
    document = json.loads(record.read_text())
    document["execution_workspace_state"]["completion_binding_ownership"] = released
    record.write_text(json.dumps(document))
    if current == "foreign":
        owner = cp.retain_binding_owner(store, case["binding"]["ownership"]["binding_id"],
            repair_owner="foreign-worker", reason="Live repair").to_dict()
        ec._persist_binding({**case["binding"], "ownership": owner}, case["root"])
    before = record.read_bytes()
    with pytest.raises(ew.ExecutionWorkspaceError):
        ew.cleanup_owned(case["runtime"], "wb-test", "old", "repo-main")
    assert record.read_bytes() == before
    assert Path(case["binding"]["execution_path"]).is_dir()


def test_orphan_retirement_consumes_released_current_canonical_owner(case):
    old = release(case, cleanup=False)
    record = Path(old["state_path"])
    document = json.loads(record.read_text())
    document["execution_workspace_state"]["completion_binding_ownership"] = case["binding"]["ownership"]
    record.write_text(json.dumps(document))
    git(case["source"], "worktree", "remove", old["execution_path"])
    store = cp.ManagedProvenanceStore(case["root"] / ".work-bundle/runtime/completion-provenance")
    canonical = {path: path.read_bytes() for path in [ec._binding_path(case["root"], PLAN, TASK), store.path]}
    terminal = case["ew"].mark_terminal(case["runtime"], "wb-test", "old", "repo-main",
        lifecycle_status="retired", evidence="selected orphan retirement")
    assert terminal["execution_workspace_state"]["completion_binding_ownership"] == old["ownership"]
    result = case["ew"].cleanup_owned(case["runtime"], "wb-test", "old", "repo-main")
    assert result["removed"] == "runtime-state-only"
    assert all(path.read_bytes() == before for path, before in canonical.items())


@pytest.mark.parametrize("damage", ["missing-binding", "mismatched-binding", "mismatched-uncached", "store-mismatch", "live-owner", "foreign-owner"])
def test_orphan_retirement_refuses_uncertain_or_live_canonical_owner(case, damage):
    ew = case["ew"]
    ew.mark_terminal(case["runtime"], "wb-test", "old", "repo-main",
        lifecycle_status="integrated", evidence="retained runtime disposition")
    path = ec._binding_path(case["root"], PLAN, TASK)
    store = cp.ManagedProvenanceStore(case["root"] / ".work-bundle/runtime/completion-provenance")
    if damage == "missing-binding": path.unlink()
    if damage == "mismatched-binding":
        ec._persist_binding({**case["binding"], "execution_id": "foreign"}, case["root"])
    if damage == "mismatched-uncached":
        ec._persist_binding({**case["binding"], "execution_id": "foreign",
            "execution_path": str(case["runtime"] / "foreign")}, case["root"])
        record = Path(case["binding"]["state_path"])
        document = json.loads(record.read_text())
        document["execution_workspace_state"].pop("completion_binding_ownership", None)
        record.write_text(json.dumps(document))
    if damage in {"store-mismatch", "foreign-owner"}:
        owner = cp.retain_binding_owner(store, case["binding"]["ownership"]["binding_id"],
            repair_owner="foreign", reason="Live repair").to_dict()
        if damage == "foreign-owner": ec._persist_binding({**case["binding"], "ownership": owner}, case["root"])
    git(case["source"], "worktree", "remove", case["binding"]["execution_path"])
    record = Path(case["binding"]["state_path"])
    before = record.read_bytes()
    with pytest.raises(ew.ExecutionWorkspaceError):
        ew.mark_terminal(case["runtime"], "wb-test", "old", "repo-main",
            lifecycle_status="retired", evidence="selected orphan retirement")
    assert record.read_bytes() == before


@pytest.mark.parametrize('policy_owner', ['root-plan', 'specification'])
def test_required_isolation_checks_new_binding_not_existing_acceptance(case, policy_owner):
    root = case['root']
    path, plan = ec._find_plan(root, PLAN)
    if policy_owner == 'root-plan':
        plan['execution_workspace']['isolation'] = 'required'
        write_artifact(CATALOG, 'root-plan', {'workspace_root': root}, plan, state='active', bindings={'source_spec': 'spec-stage4'})
    else:
        spec = read_artifact(CATALOG, 'specification', {'workspace_root': root}, identity='spec-stage4', state='active')
        data = spec['data']
        data['execution_workspace']['isolation'] = 'required'
        write_artifact(CATALOG, 'specification', {'workspace_root': root}, data, state='active', body=spec['body'])
    # Existing bindings retain their historical policy and ownership.
    existing = ec.create_or_load_task_execution_binding(
        control_root=root, plan_id=PLAN, task_id=TASK, workspace_id='wb-test', execution_id='old',
        repository_id='repo-main', runtime_root=case['runtime'], write_scope=SCOPE)
    assert existing == case['binding']
    target = ec._binding_path(root, PLAN, 'task-sibling')
    with pytest.raises(case['ew'].ExecutionWorkspaceError, match='WB_WORKING_BRANCH_PROTECTED'):
        case['ew'].register_existing(case['source'], workspace_id='wb-test', execution_id='member',
            repository_id='repo-main', created_for='task-sibling', owner='user', runtime_root=case['runtime'])
    assert not target.exists()
    assert not case['ew'].state_path(case['runtime'], 'wb-test', 'member', 'repo-main').exists()
    detached = case['runtime'] / 'detached'
    git(case['source'], 'worktree', 'add', '--detach', str(detached), 'HEAD')
    with pytest.raises(case['ew'].ExecutionWorkspaceError, match='WB_BRANCH_NAME_INVALID'):
        case['ew'].register_existing(detached, workspace_id='wb-test', execution_id='detached',
            repository_id='repo-main', created_for='task-sibling', owner='user', runtime_root=case['runtime'])
    assert not target.exists()
    case['prepare']('isolated', 'task-sibling')
    fresh = ec.create_or_load_task_execution_binding(control_root=root, plan_id=PLAN, task_id='task-sibling',
        workspace_id='wb-test', execution_id='isolated', repository_id='repo-main',
        runtime_root=case['runtime'], write_scope=['repo-main/src/sibling.py'])
    assert fresh['execution_path'] != str(case['source'])


def test_active_task_amendment_uses_current_scope_without_replacing_runtime_snapshot(case):
    root, source, tid = case['root'], case['source'], 'task-sibling'
    git(source, 'checkout', '-qb', 'working')
    metadata = root / '.work-bundle/project.yaml'
    metadata.write_text(metadata.read_text().replace('default_branch: main', 'default_branch: working'))
    predecessor = source / 'src/predecessor.py'
    predecessor.write_text('accepted_predecessor = True\n')
    git(source, 'add', 'src/predecessor.py')
    (source / 'predecessor-untracked').write_text('accepted predecessor content\n')
    case['ew'].register_existing(source, workspace_id='wb-test', execution_id='active-member',
        repository_id='repo-main', created_for=tid, owner='user', runtime_root=case['runtime'])
    initial = ['repo-main/src/sibling.py']
    binding = ec.create_or_load_task_execution_binding(control_root=root, plan_id=PLAN, task_id=tid,
        workspace_id='wb-test', execution_id='active-member', repository_id='repo-main',
        runtime_root=case['runtime'], write_scope=initial)
    binding = ec.capture_task_baseline_once(binding, root)
    binding_path = ec._binding_path(root, PLAN, tid)
    before = binding_path.read_bytes()
    store = cp.ManagedProvenanceStore(root / '.work-bundle/runtime/completion-provenance')
    provenance_before = store.path.read_bytes()
    task_path = root / f'.work-bundle/orchestration/plan/active/{PLAN}/{PHASE}/{tid}.task.yaml'
    current = read_artifact(CATALOG, 'task', {'workspace_root': root}, identity=tid,
                            state='active', bindings={'plan': PLAN, 'phase': PHASE})['data']
    authority_before = canonical_task_authority_identity(root, PLAN, tid)
    semantic = {key: value for key, value in current.items() if key not in plans.TASK_STRUCTURAL_INPUT_FIELDS}
    approved = [*initial, 'repo-main/src/added.py']
    semantic['target_files'] = approved
    content = root / 'amendment.yaml'
    content.write_text(yaml.safe_dump(semantic))
    plans.cmd_set_plan_status(argparse.Namespace(workspace_root=str(root), project_root=None,
        id=PLAN, kind=None, status='draft'))
    plans.cmd_amend_task(argparse.Namespace(workspace_root=str(root), project_root=None,
        plan_id=PLAN, phase_id=PHASE, task_id=tid, title='Amended active task', content_file=str(content), status='planned'))
    plans.cmd_set_plan_status(argparse.Namespace(workspace_root=str(root), project_root=None,
        id=PLAN, kind=None, status='verified'))
    brief_path = ec.build_task_brief(argparse.Namespace(workspace_root=str(root), _resolved_root=str(root),
        task=str(task_path), workspace_id='wb-test', execution_id='active-member', repository_id='repo-main',
        execution_runtime_root=str(case['runtime'])))
    brief = yaml.safe_load(brief_path.read_text())['task_brief']
    assert brief['files']['write'] == approved
    assert canonical_task_authority_identity(root, PLAN, tid) != authority_before
    assert binding_path.read_bytes() == before
    assert store.path.read_bytes() == provenance_before
    assert ec.load_task_execution_binding(root, PLAN, tid)['write_scope'] == initial
    (source / 'src/added.py').write_text('new_task_change = True\n')
    from repository_preflight import task_caused_paths
    assert task_caused_paths(binding['baseline'], ec.capture_repository_evidence(source), source) == ['src/added.py']
    assert predecessor.read_text() == 'accepted_predecessor = True\n'


def test_new_execution_binding_rejects_other_repository_before_publication(case, tmp_path):
    foreign = tmp_path / 'foreign'
    subprocess.run(['git', 'clone', '-q', str(case['source']), str(foreign)], check=True)
    git(foreign, 'checkout', '-qb', 'work/foreign')
    case['ew'].register_existing(foreign, workspace_id='wb-test', execution_id='foreign',
        repository_id='repo-main', created_for='task-sibling', owner='user', runtime_root=case['runtime'])
    with pytest.raises(SystemExit, match='source Git identity'):
        ec.create_or_load_task_execution_binding(control_root=case['root'], plan_id=PLAN, task_id='task-sibling',
            workspace_id='wb-test', execution_id='foreign', repository_id='repo-main',
            runtime_root=case['runtime'], write_scope=['repo-main/src/sibling.py'])
    assert not ec._binding_path(case['root'], PLAN, 'task-sibling').exists()


def renewal_args(case):
    old = case["released"]
    return dict(control_root=case["root"], plan_id=PLAN, task_id=TASK,
                controller_authorized=True, prior_execution_id="old",
                prior_ownership_transition_id=old["ownership"]["history"][-1]["transition_id"],
                workspace_id="wb-test", execution_id="fresh", repository_id="repo-main",
                runtime_root=case["runtime"], write_scope=SCOPE, forbidden_scope=[])


def test_cleaned_released_task_renews_and_executes_with_bounded_retry(case):
    case["prepare"]("sibling", "task-sibling")
    sibling_binding = ec.create_or_load_task_execution_binding(
        control_root=case["root"], plan_id=PLAN, task_id="task-sibling", workspace_id="wb-test",
        execution_id="sibling", repository_id="repo-main", runtime_root=case["runtime"],
        write_scope=["repo-main/src/sibling.py"])
    store = cp.ManagedProvenanceStore(case["root"] / ".work-bundle/runtime/completion-provenance")
    sibling_owner = cp.release_completion_binding(store, sibling_binding["ownership"]["binding_id"], owner="task-sibling").to_dict()
    ec._persist_binding({**sibling_binding, "ownership": sibling_owner}, case["root"])
    sibling_binding_path = ec._binding_path(case["root"], PLAN, "task-sibling")
    sibling_binding_bytes = sibling_binding_path.read_bytes()
    sibling_authority = canonical_task_authority_identity(case["root"], PLAN, "task-sibling")
    accepted = write_artifact(CATALOG, "accepted-task-result", {"workspace_root": case["root"]}, {
        "artifact_type": "accepted-task-result", "schema_version": 2, "id": "accepted-sibling",
        "plan_id": PLAN, "task_id": "task-sibling", "authority_identity": sibling_authority,
        "product_identity": {"kind": "commit", "sha256": "1" * 64}, "product_sha256": "1" * 64,
        "executor_result": {"id": "result-sibling", "sha256": "2" * 64}, "implementation_review": None,
        "validation_outcomes": [{"id": "VAL-001", "result": "passed", "summary": "Earlier sibling observation."}],
        "unresolved_material_defects": [], "knowledge_disposition": {"action": "none", "reason": "No durable delta."},
        "knowledge_action": "none", "date_created": "2026-10-09", "last_updated": "2026-10-09",
    }, state="active", bindings={"plan": PLAN, "task": "task-sibling"})
    accepted_path = Path(accepted["path"])
    accepted_bytes = accepted_path.read_bytes()
    old = release(case)
    # A genuine ordinary amendment still compiles after the old workspace is gone.
    plans.cmd_set_plan_status(argparse.Namespace(workspace_root=str(case["root"]), project_root=None,
        id=PLAN, kind=None, status="draft"))
    semantic = {key: value for key, value in case["task"].items() if key not in plans.TASK_STRUCTURAL_INPUT_FIELDS}
    semantic["steps"] = ["Implement amended behavior in the fresh workspace."]
    content = case["root"] / "amendment.yaml"
    content.write_text(yaml.safe_dump(semantic))
    plans.cmd_amend_task(argparse.Namespace(workspace_root=str(case["root"]), project_root=None,
        plan_id=PLAN, phase_id=PHASE, task_id=TASK, title="Amended task", content_file=str(content), status="planned"))
    plans.cmd_set_plan_status(argparse.Namespace(workspace_root=str(case["root"]), project_root=None,
        id=PLAN, kind=None, status="verified"))
    sibling = case["root"] / f".work-bundle/orchestration/plan/active/{PLAN}/{PHASE}/task-sibling.task.yaml"
    sibling_bytes = sibling.read_bytes()
    case["prepare"]("fresh")
    fresh = ec.renew_task_execution_binding(**renewal_args(case))
    assert fresh["execution_id"] == "fresh"
    assert fresh["ownership"]["state"] == "active"
    assert fresh["ownership"]["history"] != old["ownership"]["history"]
    assert fresh["baseline"]["head"] == git(Path(fresh["execution_path"]), "rev-parse", "HEAD")
    assert ec.renew_task_execution_binding(**renewal_args(case)) == fresh
    assert ec.load_task_execution_binding(case["root"], PLAN, TASK) == fresh
    # The ordinary dispatch adapter recognizes the new binding without renewal.
    task_path = case["root"] / f".work-bundle/orchestration/plan/active/{PLAN}/{PHASE}/{TASK}.task.yaml"
    ec._maybe_bind_execution_from_args(argparse.Namespace(workspace_id="wb-test", execution_id="fresh",
        repository_id="repo-main", execution_runtime_root=str(case["runtime"])),
        ec.compile_task_authority(case["root"], task_path))
    assert ec.load_task_execution_binding(case["root"], PLAN, TASK) == fresh
    assert sibling.read_bytes() == sibling_bytes
    assert sibling_binding_path.read_bytes() == sibling_binding_bytes
    assert accepted_path.read_bytes() == accepted_bytes
    assert canonical_task_authority_identity(case["root"], PLAN, "task-sibling") == sibling_authority
    current_store = json.loads(store.path.read_text())
    assert current_store["bindings"][sibling_owner["binding_id"]] == sibling_owner
    execution = Path(fresh["execution_path"])
    (execution / "src/current.py").write_text("amended = True\n")
    git(execution, "add", "src/current.py")
    git(execution, "commit", "-qm", "amended task execution")
    terminal = ec.capture_repository_evidence(execution)
    from repository_preflight import task_caused_paths
    assert task_caused_paths(fresh["baseline"], terminal, execution) == ["src/current.py"]
    assert ec.load_task_execution_binding(case["root"], PLAN, TASK)["execution_id"] == "fresh"


@pytest.mark.parametrize("failure", ["unauthorized", "active", "foreign", "wrong_prior", "wrong_transition", "stale_id", "scope", "dirty", "workspace", "repository", "created_for", "terminal", "overlap", "foreign_source", "stale_baseline", "unqualified"])
def test_renewal_refuses_before_binding_or_provenance_mutation(case, failure):
    if failure in {"active", "foreign"}:
        if failure == "foreign":
            store = cp.ManagedProvenanceStore(case["root"] / ".work-bundle/runtime/completion-provenance")
            ownership = cp._load_failure_ownership(store, case["binding"]["ownership"]["binding_id"]).record_failure("foreign", "repair").to_dict()
            ec._persist_binding({**case["binding"], "ownership": ownership}, case["root"])
        case["released"] = ec._read_binding_file(ec._binding_path(case["root"], PLAN, TASK))
    else:
        release(case)
    prepared = case["prepare"]("fresh", "task-sibling" if failure == "created_for" else TASK)
    args = renewal_args(case)
    if failure == "unauthorized": args["controller_authorized"] = False
    if failure == "wrong_prior": args["prior_execution_id"] = "wrong"
    if failure == "wrong_transition": args["prior_ownership_transition_id"] = "wrong-transition"
    if failure == "stale_id": args["execution_id"] = "old"
    if failure == "scope": args["write_scope"] = ["repo-main/src/unapproved.py"]
    if failure == "workspace": args["workspace_id"] = "foreign-workspace"
    if failure == "repository": args["repository_id"] = "foreign-repo"
    if failure == "dirty": (Path(prepared["execution_workspace_state"]["path"]) / "dirty.txt").write_text("dirty")
    if failure == "stale_baseline":
        (case["source"] / "src/current.py").write_text("later = True\n")
        git(case["source"], "commit", "-qam", "later source baseline")
    if failure == "foreign_source":
        record = Path(prepared["state_path"])
        value = json.loads(record.read_text())
        value["git_identity"]["source_repository"] = str(case["root"] / "foreign")
        record.write_text(json.dumps(value))
    if failure == "terminal":
        case["ew"].mark_terminal(case["runtime"], "wb-test", "fresh", "repo-main", lifecycle_status="retired", evidence="terminal")
    if failure == "overlap":
        ec.create_or_load_task_execution_binding(control_root=case["root"], plan_id=PLAN, task_id="task-sibling",
            workspace_id="wb-test", execution_id="fresh", repository_id="repo-main", runtime_root=case["runtime"],
            write_scope=["repo-main/src/sibling.py"])
    if failure == "unqualified":
        record = read_artifact(CATALOG, "root-plan", {"workspace_root": case["root"]}, identity=PLAN,
            state="active", bindings={"source_spec": "spec-stage4"})["data"]
        write_artifact(CATALOG, "root-plan", {"workspace_root": case["root"]}, {**record, "status": "draft"},
            state="active", bindings={"source_spec": "spec-stage4"})
    binding_path = ec._binding_path(case["root"], PLAN, TASK)
    store_path = case["root"] / ".work-bundle/runtime/completion-provenance/completion-provenance-v1.json"
    workspace_path = Path(prepared["state_path"])
    before = [path.read_bytes() for path in (binding_path, store_path, workspace_path)]
    with pytest.raises(SystemExit):
        ec.renew_task_execution_binding(**args)
    assert [path.read_bytes() for path in (binding_path, store_path, workspace_path)] == before


def test_cli_exposes_explicit_exact_task_renewal():
    args = dispatcher.build_parser().parse_args([
        "renew-task-execution-binding", "--plan-id", PLAN, "--task-id", TASK,
        "--controller-authorized", "--prior-execution-id", "old",
        "--prior-ownership-transition-id", "transition-prior", "--workspace-id", "wb-test",
        "--execution-id", "fresh", "--repository-id", "repo-main", "--write-scope", SCOPE[0],
    ])
    assert args.controller_authorized is True and args.prior_execution_id == "old"


@pytest.mark.parametrize("change", ["foreign_owner", "authority", "prior", "execution", "runtime"])
def test_retry_requires_the_exact_fresh_identity_and_current_authority(case, change):
    release(case)
    case["prepare"]("fresh")
    args = renewal_args(case)
    fresh = ec.renew_task_execution_binding(**args)
    if change == "foreign_owner":
        store = cp.ManagedProvenanceStore(case["root"] / ".work-bundle/runtime/completion-provenance")
        owner = cp.retain_binding_owner(store, fresh["ownership"]["binding_id"], repair_owner="foreign", reason="repair").to_dict()
        ec._persist_binding({**fresh, "ownership": owner}, case["root"])
    if change == "authority":
        task = read_artifact(CATALOG, "task", {"workspace_root": case["root"]}, identity=TASK,
            state="active", bindings={"plan": PLAN, "phase": PHASE})["data"]
        task["steps"] = ["Another amendment"]
        write_artifact(CATALOG, "task", {"workspace_root": case["root"]}, task,
            state="active", bindings={"plan": PLAN, "phase": PHASE})
    if change == "prior": args["prior_execution_id"] = "wrong"
    if change == "execution": args["execution_id"] = "another-executor"
    if change == "runtime": args["runtime_root"] = case["runtime"] / "other"
    before = ec._binding_path(case["root"], PLAN, TASK).read_bytes()
    with pytest.raises(SystemExit): ec.renew_task_execution_binding(**args)
    assert ec._binding_path(case["root"], PLAN, TASK).read_bytes() == before


def test_partial_workspace_effect_is_reported_without_fabricating_provenance(case, monkeypatch):
    release(case)
    case["prepare"]("fresh")
    before = ec._binding_path(case["root"], PLAN, TASK).read_bytes()
    store = cp.ManagedProvenanceStore(case["root"] / ".work-bundle/runtime/completion-provenance")
    provenance_before = store.path.read_bytes()
    def fail(*_args): raise OSError("injected binding write failure")
    monkeypatch.setattr(ec, "_persist_binding", fail)
    with pytest.raises(SystemExit) as raised: ec.renew_task_execution_binding(**renewal_args(case))
    result = json.loads(str(raised.value))
    assert result["status"] == "partial"
    assert result["completed_operations"] == ["fresh-workspace-ownership"]
    assert ec._binding_path(case["root"], PLAN, TASK).read_bytes() == before
    assert store.path.read_bytes() == provenance_before


def test_binding_overlap_refuses_before_ownership_registration(case):
    store = cp.ManagedProvenanceStore(case["root"] / ".work-bundle/runtime/completion-provenance")
    before = store.path.read_bytes()
    sibling_path = ec._binding_path(case["root"], PLAN, "task-sibling")
    with pytest.raises(SystemExit, match="mutating sibling"):
        ec.create_or_load_task_execution_binding(
            control_root=case["root"], plan_id=PLAN, task_id="task-sibling",
            workspace_id="wb-test", execution_id="old", repository_id="repo-main",
            runtime_root=case["runtime"], write_scope=["repo-main/src/sibling.py"],
        )
    assert not sibling_path.exists()
    assert store.path.read_bytes() == before


def serial_successor(case):
    root = case['root']
    task = read_artifact(CATALOG, 'task', {'workspace_root': root}, identity='task-sibling',
        state='active', bindings={'plan': PLAN, 'phase': PHASE})['data']
    task['depends_on'] = [TASK]
    write_artifact(CATALOG, 'task', {'workspace_root': root}, task,
        state='active', bindings={'plan': PLAN, 'phase': PHASE})
    case['ew'].register_existing(Path(case['binding']['execution_path']), workspace_id='wb-test',
        execution_id='serial-successor', repository_id='repo-main', created_for='task-sibling',
        owner='user', runtime_root=case['runtime'])
    return dict(control_root=root, plan_id=PLAN, task_id='task-sibling', workspace_id='wb-test',
        execution_id='serial-successor', repository_id='repo-main', runtime_root=case['runtime'],
        write_scope=['repo-main/src/sibling.py'])


def accept_serial_predecessor(case, **changes):
    data = {
        'artifact_type': 'accepted-task-result', 'schema_version': 3, 'id': 'accepted-predecessor',
        'plan_id': PLAN, 'task_id': TASK,
        'authority_identity': canonical_task_authority_identity(case['root'], PLAN, TASK),
        'started_at': ec.task_binding_started_at(case['root'], PLAN, TASK),
        'accepted_at': cp._now_text(),
        'product_identity': {'kind': 'worktree', 'sha256': '1' * 64}, 'product_sha256': '1' * 64,
        'executor_result': {'id': 'result-predecessor', 'sha256': '2' * 64},
        'implementation_review': None,
        'validation_outcomes': [{'id': 'VAL-001', 'result': 'passed', 'summary': 'Prior task accepted.'}],
        'unresolved_material_defects': [],
        'knowledge_disposition': {'action': 'none', 'reason': 'No durable delta.'}, 'knowledge_action': 'none',
        'date_created': '2026-10-24', 'last_updated': '2026-10-24', **changes,
    }
    return write_artifact(CATALOG, 'accepted-task-result', {'workspace_root': case['root']}, data,
        state='active', bindings={'plan': PLAN, 'task': TASK})


def test_serial_successor_builds_public_brief_without_changing_predecessor(case):
    arguments = serial_successor(case)
    accepted = accept_serial_predecessor(case)
    binding_path = ec._binding_path(case['root'], PLAN, TASK)
    retained = {binding_path: binding_path.read_bytes(),
                Path(accepted['path']): Path(accepted['path']).read_bytes()}
    ownership = copy.deepcopy(case['binding']['ownership'])
    task_path = case['root'] / f'.work-bundle/orchestration/plan/active/{PLAN}/{PHASE}/task-sibling.task.yaml'
    brief = ec.build_task_brief(argparse.Namespace(workspace_root=str(case['root']),
        _resolved_root=str(case['root']), task=str(task_path), workspace_id='wb-test',
        execution_id='serial-successor', repository_id='repo-main',
        execution_runtime_root=str(case['runtime'])))
    assert yaml.safe_load(brief.read_text())['task_brief']['task_id'] == 'task-sibling'
    binding = ec.load_task_execution_binding(case['root'], PLAN, 'task-sibling')
    assert binding['execution_path'] == case['binding']['execution_path']
    assert cp.validate_execution_binding_ownership(
        case['root'] / '.work-bundle/runtime/completion-provenance', ownership) == ownership
    assert all(path.read_bytes() == before for path, before in retained.items())
    # Acceptance is not permission to resume the old writer over its successor.
    with pytest.raises(SystemExit, match='mutating sibling'):
        ec.create_or_load_task_execution_binding(**{**arguments, 'task_id': TASK, 'execution_id': 'old',
                                                   'write_scope': SCOPE})


def test_serial_successor_prevents_exact_renewal_retry_of_predecessor(case):
    release(case)
    case['prepare']('fresh')
    retry = renewal_args(case)
    case['binding'] = ec.renew_task_execution_binding(**retry)
    arguments = serial_successor(case)
    accepted = accept_serial_predecessor(case)
    ec.create_or_load_task_execution_binding(**arguments)
    paths = [ec._binding_path(case['root'], PLAN, task) for task in (TASK, 'task-sibling')]
    paths.append(Path(accepted['path']))
    paths.append(cp.ManagedProvenanceStore(case['root'] / '.work-bundle/runtime/completion-provenance').path)
    retained = {path: path.read_bytes() for path in paths}
    with pytest.raises(SystemExit, match='mutating sibling'):
        ec.renew_task_execution_binding(**retry)
    assert all(path.read_bytes() == before for path, before in retained.items())


@pytest.mark.parametrize('unsafe', [
    'unaccepted', 'unrelated', 'stale-authority', 'old-binding', 'before-binding',
    'repair', 'rereview', 'ambiguous', 'material-defect', 'provenance-mismatch',
])
def test_serial_reuse_rejects_unsafe_predecessor_before_publication(case, unsafe):
    arguments = serial_successor(case)
    changes = {}
    if unsafe == 'stale-authority': changes['authority_identity'] = {'id': TASK, 'sha256': '0' * 64}
    if unsafe == 'old-binding': changes['started_at'] = '2000-01-01T00:00:00Z'
    if unsafe == 'before-binding': changes['accepted_at'] = '2000-01-01T00:00:00Z'
    if unsafe == 'material-defect': changes['unresolved_material_defects'] = ['Unresolved material defect']
    if unsafe != 'unaccepted': accept_serial_predecessor(case, **changes)
    if unsafe == 'unrelated':
        task = read_artifact(CATALOG, 'task', {'workspace_root': case['root']}, identity='task-sibling',
            state='active', bindings={'plan': PLAN, 'phase': PHASE})['data']
        task['depends_on'] = []
        write_artifact(CATALOG, 'task', {'workspace_root': case['root']}, task,
            state='active', bindings={'plan': PLAN, 'phase': PHASE})
    store = cp.ManagedProvenanceStore(case['root'] / '.work-bundle/runtime/completion-provenance')
    if unsafe in {'repair', 'rereview', 'provenance-mismatch'}:
        owner = cp.retain_binding_owner(store, case['binding']['ownership']['binding_id'],
            repair_owner='repair-worker', reason='Current repair')
        if unsafe == 'rereview': owner = owner.complete_repair('repair-worker', 'review-worker')
        if unsafe != 'provenance-mismatch':
            ec._persist_binding({**case['binding'], 'ownership': owner.to_dict()}, case['root'])
    if unsafe == 'ambiguous': accept_serial_predecessor(case, id='accepted-duplicate')
    before = store.path.read_bytes()
    with pytest.raises(SystemExit, match='mutating sibling'):
        ec.create_or_load_task_execution_binding(**arguments)
    assert not ec._binding_path(case['root'], PLAN, 'task-sibling').exists()
    assert store.path.read_bytes() == before


def test_binding_persist_failure_rolls_back_exact_uninstalled_registration(case, monkeypatch):
    case["prepare"]("sibling", "task-sibling")
    store = cp.ManagedProvenanceStore(case["root"] / ".work-bundle/runtime/completion-provenance")
    before = store.path.read_bytes()
    original = ec._persist_binding
    def fail(*_args):
        raise OSError("synthetic binding installation failed")
    monkeypatch.setattr(ec, "_persist_binding", fail)
    arguments = dict(control_root=case["root"], plan_id=PLAN, task_id="task-sibling",
        workspace_id="wb-test", execution_id="sibling", repository_id="repo-main",
        runtime_root=case["runtime"], write_scope=["repo-main/src/sibling.py"])
    with pytest.raises(OSError, match="installation failed"):
        ec.create_or_load_task_execution_binding(**arguments)
    assert not ec._binding_path(case["root"], PLAN, "task-sibling").exists()
    assert store.path.read_bytes() == before
    monkeypatch.setattr(ec, "_persist_binding", original)
    binding = ec.create_or_load_task_execution_binding(**arguments)
    assert binding["ownership"]["state"] == "active"
    assert ec.load_task_execution_binding(case["root"], PLAN, "task-sibling") == binding


def test_binding_persist_failure_after_install_retains_truthful_partial_effect(case, monkeypatch):
    case["prepare"]("sibling", "task-sibling")
    original = ec._persist_binding
    def installed_then_failed(binding, root):
        original(binding, root)
        raise OSError("synthetic post-install failure")
    monkeypatch.setattr(ec, "_persist_binding", installed_then_failed)
    with pytest.raises(SystemExit) as raised:
        ec.create_or_load_task_execution_binding(
            control_root=case["root"], plan_id=PLAN, task_id="task-sibling",
            workspace_id="wb-test", execution_id="sibling", repository_id="repo-main",
            runtime_root=case["runtime"], write_scope=["repo-main/src/sibling.py"],
        )
    result = json.loads(str(raised.value))
    assert result["status"] == "partial"
    assert result["binding_path_present"] is True
    binding = ec.load_task_execution_binding(case["root"], PLAN, "task-sibling")
    assert binding["ownership"]["state"] == "active"


def test_new_binding_guards_legacy_protected_registration_without_requalifying_existing(case):
    # A readable historical native registration may predate branch protection.
    prepared = case['prepare']('legacy', 'task-sibling')
    execution = Path(prepared['execution_workspace_state']['path'])
    git(execution, 'branch', '-m', 'release/v1')
    record = Path(prepared['state_path'])
    document = json.loads(record.read_text())
    document['execution_workspace_state']['branch'] = 'release/v1'
    document['git_identity']['branch_ref'] = 'refs/heads/release/v1'
    record.write_text(json.dumps(document))
    assert case['ew'].load_state(case['runtime'], 'wb-test', 'legacy', 'repo-main')['git_identity']['branch_ref'] == 'refs/heads/release/v1'
    before = (case['root'] / '.work-bundle/runtime/completion-provenance').rglob('*')
    store_before = {str(path): path.read_bytes() for path in before if path.is_file()}
    with pytest.raises(SystemExit, match='WB_WORKING_BRANCH_PROTECTED'):
        ec.create_or_load_task_execution_binding(control_root=case['root'], plan_id=PLAN, task_id='task-sibling',
            workspace_id='wb-test', execution_id='legacy', repository_id='repo-main',
            runtime_root=case['runtime'], write_scope=['repo-main/src/sibling.py'])
    assert not ec._binding_path(case['root'], PLAN, 'task-sibling').exists()
    assert {str(path): path.read_bytes() for path in (case['root'] / '.work-bundle/runtime/completion-provenance').rglob('*') if path.is_file()} == store_before
    assert ec.create_or_load_task_execution_binding(control_root=case['root'], plan_id=PLAN, task_id=TASK,
        workspace_id='wb-test', execution_id='old', repository_id='repo-main', runtime_root=case['runtime'], write_scope=SCOPE) == case['binding']


def test_native_integration_refuses_foreign_repair_and_active_target_writer(case):
    source, ew = case['source'], case['ew']
    git(source, 'checkout', '-qb', 'working')
    metadata = case['root'] / '.work-bundle/project.yaml'
    metadata.write_text(metadata.read_text().replace('default_branch: main', 'default_branch: working'))
    registry = yaml.safe_load(case['registry'].read_text())
    registry['device_bindings']['wb-test']['repositories']['repo-main']['observed_branch'] = 'working'
    case['registry'].write_text(yaml.safe_dump(registry))
    execution = Path(case['binding']['execution_path'])
    kwargs = dict(workspace_root=case['root'], source_repository=source, target_repository=source,
                  expected_source_head=git(execution, 'rev-parse', 'HEAD'), expected_target_head=git(source, 'rev-parse', 'HEAD'))
    original = cp.validate_ownership_shape(case['binding']['ownership'])
    owner = cp._load_failure_ownership(cp.ManagedProvenanceStore(case['root'] / '.work-bundle/runtime/completion-provenance'), original['binding_id'])
    foreign = owner.record_failure('foreign-repair', 'current repair is owned elsewhere')
    ec._persist_binding({**case['binding'], 'ownership': foreign.to_dict()}, case['root'])
    with pytest.raises(ew.ExecutionWorkspaceError, match='WB_EXECUTION_BINDING_RETAINED'):
        ew.integrate_working(case['runtime'], 'wb-test', 'old', 'repo-main', **kwargs)
    # Current target writer refusal is independent of read-only source relations.
    ew.register_existing(source, workspace_id='wb-test', execution_id='writer', repository_id='repo-main',
                         created_for='task-sibling', owner='user', runtime_root=case['runtime'])
    ec.create_or_load_task_execution_binding(control_root=case['root'], plan_id=PLAN, task_id='task-sibling',
        workspace_id='wb-test', execution_id='writer', repository_id='repo-main', runtime_root=case['runtime'],
        write_scope=['repo-main/src/sibling.py'])
    with pytest.raises(ew.ExecutionWorkspaceError, match='WB_EXECUTION_INTEGRATION_TARGET_OWNED'):
        ew.integrate_working(case['runtime'], 'wb-test', 'old', 'repo-main', **kwargs)
    assert git(source, 'rev-parse', 'HEAD') == kwargs['expected_target_head']
