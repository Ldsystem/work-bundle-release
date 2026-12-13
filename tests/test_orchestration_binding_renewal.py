from __future__ import annotations

import argparse
import copy
import json
import subprocess
import sys
from pathlib import Path

import jsonschema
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


def test_declared_repository_labels_preserve_exact_task_and_plan_authority(case):
    from review_identity import canonical_plan_tree_identity
    root = case['root']
    task_before = canonical_task_authority_identity(root, PLAN, TASK)
    plan_before = canonical_plan_tree_identity(root, PLAN)
    records = [
        ('specification', 'spec-stage4', {}),
        ('root-plan', PLAN, {'source_spec': 'spec-stage4'}),
        ('phase', PHASE, {'plan': PLAN}),
        ('task', TASK, {'plan': PLAN, 'phase': PHASE}),
    ]
    for family, identity, bindings in records:
        record = read_artifact(CATALOG, family, {'workspace_root': root},
                               identity=identity, state='active', bindings=bindings)
        data = {**record['data'], 'repository_ids': ['repo-main']}
        write_artifact(CATALOG, family, {'workspace_root': root}, data, state='active',
                       bindings=bindings, body=record.get('body'))
    assert canonical_task_authority_identity(root, PLAN, TASK) == task_before
    assert canonical_plan_tree_identity(root, PLAN) == plan_before
    task = read_artifact(CATALOG, 'task', {'workspace_root': root}, identity=TASK,
                          state='active', bindings={'plan': PLAN, 'phase': PHASE})['data']
    task['target_files'].append('repo-main/src/actual-new-obligation.py')
    write_artifact(CATALOG, 'task', {'workspace_root': root}, task, state='active',
                   bindings={'plan': PLAN, 'phase': PHASE})
    assert canonical_task_authority_identity(root, PLAN, TASK) != task_before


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
        "artifact_type": "specification", "schema_version": 3, "id": "spec-stage4",
        "title": "Renew task", "project": "test", "status": "verified",
        "purpose": "Renew a released task", "component": "orchestration", "version": "1",
        "date_created": today, "last_updated": today, "source_knowledge": [],
        "related_handoffs": [], "tags": [],
        "execution_workspace": {"isolation": "existing", "profile": "default", "cleanup": "manual"},
        "initial_user_purpose": "Renew a released task.",
        "requirement_breakdown": ["Renew an affected task", "Fresh execution succeeds"],
        "truth_basis": {
            "purpose": "Renew a released task", "as_is_evidence": ["Fixture"],
            "decision_authority": ["none-relevant"], "expected_delta": ["Renewed"],
            "conflict_status": "clear",
        },
        "scope": {"read": ["repo-main/src/"], "write": ["repo-main/src/"], "effects": ["Fixture"]},
        "obligations": [
            {"id": "REQ-001A", "kind": "requirement", "text": "Preserve exact specification authority in the compiled task."},
            {"id": "AC-001", "kind": "acceptance", "text": "The canonical YAML task compiles from structured plan authority."},
        ],
        "business_flow": {
            "source_basis": {"kind": "authored", "availability": "unavailable", "repository_ids": [], "summary": "Fixture"},
            "nodes": [{"id": "bf-stage4", "title": "Stage 4", "summary": "Stage 4", "repository_ids": []}],
        },
        "implementation_flow": {
            "nodes": [{"id": "if-stage4", "title": "Stage 4 impl", "summary": "Stage 4 impl", "repository_ids": [], "business_target_ids": ["bf-stage4"]}],
        },
        "knowledge_disposition": {"disposition": "not-needed", "rationale": "Fixture"},
        "semantic_model_disposition": {"disposition": "not-needed", "rationale": "Fixture"},
    }, state="active", body=None)
    write_artifact(CATALOG, "root-plan", anchors, {
        **_plan_semantics(), "artifact_type": "root-plan", "schema_version": 1,
        "id": PLAN, "source_spec_id": "spec-stage4", "status": "verified",
        "goal": "Renew task", "purpose": "Renew released ownership", "component": "orchestration",
        "version": "1", "date_created": today, "last_updated": today,
    }, state="active", bindings={"source_spec": "spec-stage4"})
    phase = {**_phase_semantics(), "artifact_type": "phase", "schema_version": 3,
             "id": PHASE, "plan_id": PLAN, "name": "Renewal", "status": "planned",
             "date_created": today, "last_updated": today}
    phase["task_index"].append({"id": "task-sibling", "order": 2})
    write_artifact(CATALOG, "phase", anchors, phase, state="active", bindings={"plan": PLAN})
    task = {**_task_semantics(), "artifact_type": "task", "schema_version": 5,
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
    case["ew"].mark_terminal(case["runtime"], "wb-test", "old", "repo-main",
        lifecycle_status="retired", evidence="selected orphan retirement")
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
    assert brief['schema_version'] == 2
    assert brief['phase_id'] == PHASE
    assert brief['workspace']['repository_id'] == 'repo-main'
    assert brief['files']['path_base'] == 'execution_root'
    assert brief['files']['write'] == ['src/sibling.py', 'src/added.py']
    assert canonical_task_authority_identity(root, PLAN, tid) != authority_before
    assert binding_path.read_bytes() == before
    assert store.path.read_bytes() == provenance_before
    loaded_binding = ec.load_task_execution_binding(root, PLAN, tid)
    assert loaded_binding['write_scope'] == ['src/sibling.py']
    assert loaded_binding['phase_id'] == PHASE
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
        "artifact_type": "accepted-task-result", "schema_version": 4, "id": "accepted-sibling",
        "plan_id": PLAN, "task_id": "task-sibling", "authority_identity": sibling_authority,
        "product_identity": {"kind": "commit", "sha256": "1" * 64},
        "executor_result": {"id": "result-sibling", "sha256": "2" * 64}, "implementation_review": None,
        "validation_outcomes": [{"id": "VAL-001", "result": "passed", "summary": "Earlier sibling observation."}],
        "unresolved_material_defects": [], "knowledge_disposition": {"action": "none", "reason": "No durable delta."},
        "date_created": "2026-10-09", "last_updated": "2026-10-09",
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
    assert fresh["phase_id"] == PHASE
    assert fresh["write_scope"] == ["src/current.py"]
    assert fresh["forbidden_scope"] == ["src/sibling.py"]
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
    fresh_prepared = case["prepare"]("fresh")
    before = ec._binding_path(case["root"], PLAN, TASK).read_bytes()
    store = cp.ManagedProvenanceStore(case["root"] / ".work-bundle/runtime/completion-provenance")
    provenance_before = store.path.read_bytes()
    state_before = Path(fresh_prepared["state_path"]).read_bytes()
    def fail(*_args): raise OSError("injected binding write failure")
    monkeypatch.setattr(ec, "_persist_binding", fail)
    with pytest.raises(SystemExit, match="injected binding write failure"):
        ec.renew_task_execution_binding(**renewal_args(case))
    assert ec._binding_path(case["root"], PLAN, TASK).read_bytes() == before
    assert store.path.read_bytes() == provenance_before
    assert Path(fresh_prepared["state_path"]).read_bytes() == state_before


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
        'artifact_type': 'accepted-task-result', 'schema_version': 4, 'id': 'accepted-predecessor',
        'plan_id': PLAN, 'task_id': TASK,
        'authority_identity': canonical_task_authority_identity(case['root'], PLAN, TASK),
        'started_at': ec.task_binding_started_at(case['root'], PLAN, TASK),
        'accepted_at': cp._now_text(),
        'product_identity': {'kind': 'worktree', 'sha256': '1' * 64},
        'executor_result': {'id': 'result-predecessor', 'sha256': '2' * 64},
        'implementation_review': None,
        'validation_outcomes': [{'id': 'VAL-001', 'result': 'passed', 'summary': 'Prior task accepted.'}],
        'unresolved_material_defects': [],
        'knowledge_disposition': {'action': 'none', 'reason': 'No durable delta.'},
        'date_created': '2026-10-24', 'last_updated': '2026-10-24', **changes,
    }
    return write_artifact(CATALOG, 'accepted-task-result', {'workspace_root': case['root']}, data,
        state='active', bindings={'plan': PLAN, 'task': TASK})


@pytest.mark.parametrize('scenario', ['active', 'moved', 'wrong-digest', 'retired-selection', 'competing-active', 'ambiguous-archive'])
def test_final_authority_uses_declared_dependency_without_reviving_retired_history(case, scenario):
    from artifact_store import transition_artifact
    from review_identity import task_authority_identity_is_current

    serial_successor(case)
    anchors, bindings = {'workspace_root': case['root']}, {'plan': PLAN, 'task': TASK}
    history = []
    for identity in ('accepted-retired-first', 'accepted-retired-second'):
        retired = accept_serial_predecessor(case, id=identity)
        moved = transition_artifact(CATALOG, 'accepted-task-result', anchors, identity=identity,
            current_state='active', target_state='archived', bindings=bindings)
        history.append((Path(moved['path']), Path(moved['path']).read_bytes()))
    current = accept_serial_predecessor(case)
    expected = canonical_task_authority_identity(case['root'], PLAN, 'task-sibling')
    references = [{'task_id': TASK, 'id': 'accepted-predecessor', 'sha256': current['digest']}]
    if scenario in {'moved', 'ambiguous-archive'}:
        transition_artifact(CATALOG, 'accepted-task-result', anchors, identity='accepted-predecessor',
            current_state='active', target_state='archived', bindings=bindings)
    if scenario == 'wrong-digest':
        references[0]['sha256'] = '0' * 64
    if scenario == 'retired-selection':
        references[0].update(id='accepted-retired-second', sha256=retired['digest'])
    if scenario == 'competing-active':
        accept_serial_predecessor(case, id='accepted-competing')
    if scenario == 'ambiguous-archive':
        references = None
    if scenario == 'active':
        assert canonical_task_authority_identity(case['root'], PLAN, 'task-sibling', finalization=True) == expected
    if scenario in {'active', 'moved'}:
        assert task_authority_identity_is_current(case['root'], PLAN, 'task-sibling', expected,
            finalization=True, accepted_results=references)
    else:
        with pytest.raises(SystemExit, match='accepted dependency result'):
            task_authority_identity_is_current(case['root'], PLAN, 'task-sibling', expected,
                finalization=True, accepted_results=references)
    assert all(path.read_bytes() == content for path, content in history)


@pytest.mark.parametrize('scenario', ['unrelated', 'reviewed', 'staged', 'untracked-reviewed', 'wrong-head', 'wrong-store', 'isolated', 'missing-review', 'unbound-reviewed', 'artifact-reviewed', 'integrated-current', 'integrated-unknown', 'no-native-integrated'])
def test_finalization_preserves_unrelated_dirt_only_for_proven_permanent_source(case, scenario):
    source, root = case['source'], case['root']
    git(source, 'checkout', '-qb', 'working')
    metadata = root / '.work-bundle/project.yaml'
    metadata.write_text(metadata.read_text().replace('default_branch: main', 'default_branch: working'))
    reviewed, unrelated = source / 'src/sibling.py', source / 'local-config.txt'
    reviewed.write_text('accepted = True\n')
    unrelated.write_text('existing user configuration\n')
    git(source, 'add', 'src/sibling.py', 'local-config.txt')
    git(source, 'commit', '-qm', 'accepted source and existing local configuration')
    head = git(source, 'rev-parse', 'HEAD')
    registry = yaml.safe_load(case['registry'].read_text())
    local = registry['device_bindings']['wb-test']['repositories']['repo-main']
    local.update(observed_branch='working', observed_head=head)
    case['registry'].write_text(yaml.safe_dump(registry))
    case['ew'].register_existing(source, workspace_id='wb-test', execution_id='member',
        repository_id='repo-main', created_for='task-sibling', owner='user', runtime_root=case['runtime'])
    ec.create_or_load_task_execution_binding(control_root=root, plan_id=PLAN, task_id='task-sibling',
        workspace_id='wb-test', execution_id='member', repository_id='repo-main', runtime_root=case['runtime'],
        write_scope=['repo-main/src/sibling.py'])
    # Keep this native isolated resource outside the selected baseline repository for the normal case.
    old = ec._binding_path(root, PLAN, TASK)
    original_iter = plans._iter_task_bindings
    # The final chain contains only this selected task; unrelated bindings are not its authority.
    selected = [b for b in original_iter(root) if b['task_id'] == 'task-sibling']
    candidate = ec.build_implementation_review_candidate(source_root=source, kind='worktree',
        changed_paths=['src/sibling.py'], base_commit=head)
    chain = {'review_records': [{'data': {'scope': 'task', 'task_id': 'task-sibling', 'target': candidate}}]}
    if scenario == 'unbound-reviewed':
        additional = ec.build_implementation_review_candidate(source_root=source, kind='worktree',
            changed_paths=['local-config.txt'], base_commit=head)
        chain['review_records'].append({'data': {'scope': 'task', 'task_id': TASK, 'target': additional}})
    if scenario == 'artifact-reviewed':
        control = root / '.work-bundle'
        git(control, 'init', '-q', '-b', 'control')
        git(control, 'config', 'user.name', 'Control')
        git(control, 'config', 'user.email', 'control@example.invalid')
        (control / 'control-plane.md').write_text('accepted workspace document\n')
        git(control, 'add', 'control-plane.md')
        git(control, 'commit', '-qm', 'workspace artifact')
        artifact = ec.build_implementation_review_candidate(source_root=control, kind='worktree',
            changed_paths=['control-plane.md'], base_commit=git(control, 'rev-parse', 'HEAD'))
        chain['review_records'].append({'data': {'scope': 'task', 'task_id': TASK, 'target': artifact}})
        chain['tree'] = {'tasks': {TASK: {'target_files': ['.work-bundle/control-plane.md']}}}
    data = {'repository_finalization': {'repositories': [{'repository_id': 'repo-main', 'root': str(source), 'head': head}]}}
    unrelated.write_text('preserve this unrelated user edit\n')
    if scenario == 'reviewed':
        reviewed.write_text('unreviewed = True\n')
    if scenario == 'staged':
        reviewed.write_text('staged = True\n')
        git(source, 'add', 'src/sibling.py')
        reviewed.write_text('accepted = True\n')
    if scenario == 'untracked-reviewed':
        git(source, 'rm', '--cached', 'src/sibling.py')
        git(source, 'commit', '-qm', 'reviewed path no longer committed')
        data['repository_finalization']['repositories'][0]['head'] = git(source, 'rev-parse', 'HEAD')
    if scenario == 'wrong-head':
        data['repository_finalization']['repositories'][0]['head'] = '0' * 40
    if scenario == 'wrong-store':
        registry['device_bindings']['wb-test']['repositories']['repo-main']['git_common_dir'] = str(root / 'foreign.git')
        case['registry'].write_text(yaml.safe_dump(registry))
    if scenario == 'isolated':
        selected = [b for b in original_iter(root) if b['task_id'] == TASK]
    if scenario == 'missing-review':
        chain['review_records'] = []
    if scenario == 'integrated-current':
        reviewed.write_text('current_integrated = True\n')
        git(source, 'add', 'src/sibling.py')
        git(source, 'commit', '-qm', 'current integrated source')
        data['repository_finalization']['repositories'][0]['head'] = git(source, 'rev-parse', 'HEAD')
        target = ec.build_implementation_review_candidate(source_root=source, kind='worktree',
            changed_paths=['src/sibling.py'], base_commit=git(source, 'rev-parse', 'HEAD'))
        chain['review_records'].append({'data': {'scope': 'integrated', 'target': target}})
    if scenario == 'integrated-unknown':
        chain['review_records'].append({'data': {'scope': 'integrated', 'target': {**candidate, 'base_commit': '0' * 40}}})
    if scenario == 'no-native-integrated':
        selected = []
        chain['review_records'] = [{'data': {'scope': 'integrated', 'target': candidate}}]
    chain.setdefault('tree', {}).setdefault('tasks', {})['task-sibling'] = {
        'depends_on': [], 'target_files': ['repo-main/src/sibling.py']}
    chain['accepted_records'] = []
    for index, record in enumerate(chain['review_records']):
        if record['data']['scope'] == 'task':
            record['data']['id'], record['digest'] = f'review-{index}', str(index) * 64
            chain['accepted_records'].append(({'data': {'task_id': record['data']['task_id'],
                'implementation_review': {'id': record['data']['id'], 'sha256': record['digest']}}}, {}))
    before = {p: p.read_bytes() for p in (reviewed, unrelated, old, ec._binding_path(root, PLAN, 'task-sibling'))}
    index = Path(git(source, 'rev-parse', '--path-format=absolute', '--git-path', 'index'))
    index_before = index.read_bytes()
    # Supply the exact finalization task selection without weakening native binding/Git verification.
    from unittest.mock import patch
    with patch.object(plans, '_iter_task_bindings', return_value=selected):
        if scenario in {'unrelated', 'artifact-reviewed', 'integrated-current'}:
            plans._validate_finalization_baselines(root, PLAN, data, chain)
        else:
            with pytest.raises(SystemExit, match='Finalization|Task execution binding'):
                plans._validate_finalization_baselines(root, PLAN, data, chain)
    assert all(p.read_bytes() == content for p, content in before.items())
    assert index.read_bytes() == index_before


@pytest.mark.parametrize('scenario', [
    'ordered', 'reversed', 'transitive', 'integrated-control', 'ignored-stale-review', 'deleted',
    'unordered', 'unordered-identical', 'undeclared', 'not-accepted', 'wrong-review-digest',
    'missing-review', 'nonaccepted-current', 'tampered-history', 'missing-history-commit',
    'changed-bytes', 'staged', 'uncommitted-reviewed', 'untracked-reviewed', 'unknown-owned',
    'uncommitted-deletion', 'wrong-root', 'ambiguous-store', 'empty-files-write', 'files-write-outside',
    'omitted-unchanged', 'omitted-committed', 'omitted-deleted',
    'omitted-commit-kind-unchanged', 'omitted-commit-kind-changed',
    'ordered-omitted', 'unordered-omitted', 'ordered-omitted-changed',
])
def test_finalization_uses_exact_accepted_successor_manifest(case, scenario):
    source, root = case['source'], case['root']
    release(case)
    git(source, 'checkout', '-qb', 'working')
    metadata = root / '.work-bundle/project.yaml'
    metadata.write_text(metadata.read_text().replace('default_branch: main', 'default_branch: working'))
    registry = yaml.safe_load(case['registry'].read_text())
    registry['device_bindings']['wb-test']['repositories']['repo-main']['observed_branch'] = 'working'
    case['registry'].write_text(yaml.safe_dump(registry))
    case['ew'].register_existing(source, workspace_id='wb-test', execution_id='fresh',
        repository_id='repo-main', created_for=TASK, owner='user', runtime_root=case['runtime'])
    case['binding'] = ec.renew_task_execution_binding(**renewal_args(case))
    anchors, scope = {'workspace_root': root}, {'plan': PLAN, 'phase': PHASE}
    task = read_artifact(CATALOG, 'task', anchors, identity='task-sibling',
                         state='active', bindings=scope)['data']
    task.update(depends_on=[TASK], target_files=SCOPE)
    write_artifact(CATALOG, 'task', anchors, task, state='active', bindings=scope)
    accept_serial_predecessor(case)
    case['ew'].register_existing(source, workspace_id='wb-test', execution_id='successor',
        repository_id='repo-main', created_for='task-sibling', owner='user', runtime_root=case['runtime'])
    ec.create_or_load_task_execution_binding(control_root=root, plan_id=PLAN, task_id='task-sibling',
        workspace_id='wb-test', execution_id='successor', repository_id='repo-main',
        runtime_root=case['runtime'], write_scope=SCOPE)
    if scenario.startswith('omitted-'):
        (source / 'src/omitted.py').write_text('unchanged declared source\n')
        git(source, 'add', 'src/omitted.py')
        git(source, 'commit', '-qm', 'existing declared source')
    base = git(source, 'rev-parse', 'HEAD')
    predecessor = ec.build_implementation_review_candidate(source_root=source, kind='worktree',
        changed_paths=['src/current.py'], base_commit=base)
    reviewed = source / 'src/current.py'
    if scenario in {'deleted', 'uncommitted-deletion'}:
        reviewed.unlink()
    else:
        reviewed.write_text('accepted_successor = True\n')
    declaration_only_overlap = scenario in {'ordered-omitted', 'unordered-omitted', 'ordered-omitted-changed'}
    if declaration_only_overlap:
        if scenario != 'ordered-omitted-changed':
            reviewed.write_text('old = True\n')
        (source / 'src/sibling.py').write_text('accepted_sibling = True\n')
        git(source, 'add', 'src/sibling.py')
    git(source, 'add', 'src/current.py')
    git(source, 'commit', '-qm', 'accepted successor')
    successor = ec.build_implementation_review_candidate(source_root=source, kind='worktree',
        changed_paths=['src/sibling.py'] if declaration_only_overlap else ['src/current.py'], base_commit=base)
    if scenario.startswith('omitted-commit-kind-'):
        successor = ec.build_implementation_review_candidate(source_root=source, kind='commit',
            changed_paths=['src/current.py'], candidate_commit=git(source, 'rev-parse', 'HEAD'))
    records = [{'data': {'id': f'review-{tid}', 'scope': 'task', 'task_id': tid, 'target': target},
                'digest': str(index) * 64}
               for index, (tid, target) in enumerate(((TASK, predecessor), ('task-sibling', successor)), 1)]
    chain = {'tree': {'tasks': {tid: read_artifact(CATALOG, 'task', anchors, identity=tid,
                state='active', bindings=scope)['data'] for tid in (TASK, 'task-sibling')}},
        'review_records': records,
        'accepted_records': [({'data': {'task_id': record['data']['task_id'],
            'implementation_review': {'id': record['data']['id'], 'sha256': record['digest']}}},
            {'plan': PLAN, 'task': record['data']['task_id']}) for record in records]}
    if scenario == 'reversed':
        chain['review_records'].reverse()
    tasks = chain['tree']['tasks']
    if scenario.startswith('omitted-'):
        tasks['task-sibling']['target_files'].append('repo-main/src/omitted.py')
        if scenario in {'omitted-committed', 'omitted-deleted', 'omitted-commit-kind-changed'}:
            omitted = source / 'src/omitted.py'
            if scenario == 'omitted-deleted':
                omitted.unlink()
            else:
                omitted.write_text('unreviewed committed source\n')
            git(source, 'add', 'src/omitted.py')
            git(source, 'commit', '-qm', 'unreviewed declared source change')
    if declaration_only_overlap:
        tasks['task-sibling']['target_files'].append('repo-main/src/sibling.py')
        if scenario == 'unordered-omitted':
            tasks['task-sibling']['depends_on'] = []
    if scenario == 'transitive':
        tasks['task-bridge'] = {'depends_on': [TASK], 'target_files': ['.work-bundle/bridge.md']}
        tasks['task-sibling']['depends_on'] = ['task-bridge']
        chain['accepted_records'].append(({'data': {'task_id': 'task-bridge', 'implementation_review': None}}, {}))
    if scenario in {'empty-files-write', 'files-write-outside'}:
        tasks['task-sibling']['files'] = {'write': [] if scenario == 'empty-files-write'
                                         else ['repo-main/src/other.py']}
    if scenario in {'unordered', 'unordered-identical'}:
        tasks['task-sibling']['depends_on'] = []
        if scenario == 'unordered-identical':
            records[0]['data']['target'] = successor
    if scenario == 'undeclared':
        tasks['task-sibling']['target_files'] = ['repo-main/src/other.py']
    if scenario == 'not-accepted':
        chain['accepted_records'].pop()
    if scenario == 'wrong-review-digest':
        chain['accepted_records'][1][0]['data']['implementation_review']['sha256'] = '0' * 64
    if scenario == 'missing-review':
        chain['review_records'].pop()
    if scenario == 'nonaccepted-current':
        records[1]['data']['target'] = predecessor
        records.append({'data': {'id': 'unaccepted-current', 'scope': 'task',
            'task_id': 'task-sibling', 'target': successor}, 'digest': '9' * 64})
    if scenario == 'ignored-stale-review':
        records.append({'data': {'id': 'unaccepted-stale', 'scope': 'task', 'task_id': 'task-sibling',
            'target': {**predecessor, 'base_commit': '0' * 40}}, 'digest': '9' * 64})
    if scenario == 'tampered-history':
        records[0]['data']['target'] = {**predecessor, 'sha256': '0' * 64}
    if scenario == 'missing-history-commit':
        records[0]['data']['target'] = {**predecessor, 'base_commit': '0' * 40}
    if scenario == 'changed-bytes':
        reviewed.write_text('unreviewed = True\n')
    if scenario == 'staged':
        reviewed.write_text('staged = True\n')
        git(source, 'add', 'src/current.py')
        reviewed.write_text('accepted_successor = True\n')
    if scenario in {'uncommitted-reviewed', 'uncommitted-deletion'}:
        git(source, 'reset', '--soft', base)
    if scenario == 'untracked-reviewed':
        git(source, 'rm', '--cached', 'src/current.py')
        git(source, 'commit', '-qm', 'reviewed file no longer committed')
    if scenario == 'unknown-owned':
        tasks['task-sibling']['target_files'].append('repo-main/src/unknown.py')
        (source / 'src/unknown.py').write_text('unreviewed = True\n')
    if scenario in {'integrated-control', 'ambiguous-store'}:
        control = root / '.work-bundle'
        git(control, 'init', '-q', '-b', 'control')
        git(control, 'config', 'user.name', 'Control')
        git(control, 'config', 'user.email', 'control@example.invalid')
        (control / 'control.md').write_text('accepted final decision\n')
        git(control, 'add', 'control.md')
        git(control, 'commit', '-qm', 'control-plane final candidate')
        target = ec.build_implementation_review_candidate(source_root=control, kind='worktree',
            changed_paths=['control.md'], base_commit=git(control, 'rev-parse', 'HEAD'))
        if scenario == 'ambiguous-store':
            git(source, 'fetch', '-q', str(control), 'control')
        records.append({'data': {'scope': 'integrated', 'target': target}})
    (source / 'unrelated.txt').write_text('preserve unrelated local content\n')
    data = {'repository_finalization': {'repositories': [{'repository_id': 'repo-main',
        'root': str(source), 'head': git(source, 'rev-parse', 'HEAD')}]}}
    if scenario == 'wrong-root':
        foreign = root / 'foreign'
        subprocess.run(['git', 'clone', '-q', str(source), str(foreign)], check=True)
        (foreign / 'unrelated.txt').write_text('foreign dirt\n')
        data['repository_finalization']['repositories'][0]['root'] = str(foreign)
    retained = {p: p.read_bytes() for p in (source / 'unrelated.txt',
        ec._binding_path(root, PLAN, TASK), ec._binding_path(root, PLAN, 'task-sibling'))}
    reviewed_before = reviewed.read_bytes() if reviewed.exists() else None
    index = Path(git(source, 'rev-parse', '--path-format=absolute', '--git-path', 'index'))
    index_before = index.read_bytes()
    if scenario in {'ordered', 'reversed', 'transitive', 'integrated-control', 'ignored-stale-review', 'deleted',
                    'empty-files-write', 'omitted-unchanged', 'omitted-commit-kind-unchanged', 'ordered-omitted'}:
        plans._validate_finalization_baselines(root, PLAN, data, chain)
    else:
        with pytest.raises(SystemExit, match='Finalization|Implementation candidate'):
            plans._validate_finalization_baselines(root, PLAN, data, chain)
    assert all(path.read_bytes() == content for path, content in retained.items())
    assert (reviewed.read_bytes() if reviewed.exists() else None) == reviewed_before
    assert index.read_bytes() == index_before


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


def test_successor_scope_amendment_keeps_accepted_predecessor_current(case):
    arguments = serial_successor(case)
    accepted = accept_serial_predecessor(case)
    accepted_path = Path(accepted['path'])
    retained = accepted_path.read_bytes()
    prior_authority = canonical_task_authority_identity(case['root'], PLAN, TASK)
    scope = {'plan': PLAN, 'phase': PHASE}
    task = read_artifact(CATALOG, 'task', {'workspace_root': case['root']},
        identity='task-sibling', state='active', bindings=scope)['data']
    task['target_files'].append(SCOPE[0])
    write_artifact(CATALOG, 'task', {'workspace_root': case['root']}, task,
        state='active', bindings=scope)
    assert canonical_task_authority_identity(case['root'], PLAN, TASK) == prior_authority
    binding = ec.create_or_load_task_execution_binding(**{
        **arguments, 'write_scope': arguments['write_scope'] + [SCOPE[0]],
    })
    assert binding['execution_path'] == case['binding']['execution_path']
    assert accepted_path.read_bytes() == retained


def test_serial_successor_preserves_supported_historical_peer_projection(case):
    anchors, scope = {'workspace_root': case['root']}, {'plan': PLAN, 'phase': PHASE}
    task = read_artifact(CATALOG, 'task', anchors, identity='task-sibling',
                         state='active', bindings=scope)['data']
    task['target_files'].append(SCOPE[0])
    write_artifact(CATALOG, 'task', anchors, task, state='active', bindings=scope)
    historical_authority = canonical_task_authority_identity(case['root'], PLAN, TASK)
    arguments = serial_successor(case)
    assert canonical_task_authority_identity(case['root'], PLAN, TASK) != historical_authority
    accepted = accept_serial_predecessor(case, authority_identity=historical_authority)
    path = Path(accepted['path'])
    retained = path.read_bytes()
    ec.create_or_load_task_execution_binding(**arguments)
    assert path.read_bytes() == retained
    predecessor = read_artifact(CATALOG, 'task', anchors, identity=TASK, state='active', bindings=scope)['data']
    predecessor['steps'].append('Changed governing implementation obligation')
    write_artifact(CATALOG, 'task', anchors, predecessor, state='active', bindings=scope)
    from review_identity import task_authority_identity_is_current
    assert not task_authority_identity_is_current(case['root'], PLAN, TASK, historical_authority)


def test_unverifiable_retained_authority_is_distinct_from_concurrent_execution(case):
    anchors, scope = {'workspace_root': case['root']}, {'plan': PLAN, 'phase': PHASE}
    fixture = 'repo-main/src/fixture.py'
    predecessor = read_artifact(CATALOG, 'task', anchors, identity=TASK, state='active', bindings=scope)['data']
    predecessor['target_files'].append(fixture)
    write_artifact(CATALOG, 'task', anchors, predecessor, state='active', bindings=scope)
    successor = read_artifact(CATALOG, 'task', anchors, identity='task-sibling', state='active', bindings=scope)['data']
    successor['target_files'].append(SCOPE[0])
    write_artifact(CATALOG, 'task', anchors, successor, state='active', bindings=scope)
    retained_authority = canonical_task_authority_identity(case['root'], PLAN, TASK)
    arguments = serial_successor(case)
    accepted = accept_serial_predecessor(case, authority_identity=retained_authority)
    path, before = Path(accepted['path']), Path(accepted['path']).read_bytes()
    successor = read_artifact(CATALOG, 'task', anchors, identity='task-sibling', state='active', bindings=scope)['data']
    successor['target_files'].append(fixture)
    write_artifact(CATALOG, 'task', anchors, successor, state='active', bindings=scope)
    with pytest.raises(SystemExit, match='accepted predecessor authority is stale or unverifiable'):
        ec.create_or_load_task_execution_binding(**arguments)
    assert path.read_bytes() == before
    assert not ec._binding_path(case['root'], PLAN, 'task-sibling').exists()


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
    expected = 'accepted predecessor authority' if unsafe == 'stale-authority' else 'mutating sibling'
    with pytest.raises(SystemExit, match=expected):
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


def reused_checkout_integration(case, *, released=True, bind_current=True):
    """Real old/new bindings and native registrations for one reused Git checkout."""
    if released:
        release(case, cleanup=False)
    root, source, execution = case['root'], case['source'], Path(case['binding']['execution_path'])
    git(source, 'checkout', '-qb', 'working')
    metadata = root / '.work-bundle/project.yaml'
    metadata.write_text(metadata.read_text().replace('default_branch: main', 'default_branch: working'))
    registry = yaml.safe_load(case['registry'].read_text())
    registry['device_bindings']['wb-test']['repositories']['repo-main'].update(
        observed_branch='working', observed_head=git(source, 'rev-parse', 'HEAD'))
    case['registry'].write_text(yaml.safe_dump(registry))
    # A new registration can have a different creation HEAD on the same resource.
    (execution / 'prior.txt').write_text('closed predecessor implementation\n')
    git(execution, 'add', 'prior.txt')
    git(execution, 'commit', '-qm', 'prior accepted implementation')
    case['ew'].register_existing(execution, workspace_id='wb-test', execution_id='reused',
        repository_id='repo-main', created_for='task-sibling', owner='harness',
        runtime_root=case['runtime'], workspace_root=root)
    binding = None
    if bind_current:
        binding = ec.create_or_load_task_execution_binding(control_root=root, plan_id=PLAN,
            task_id='task-sibling', workspace_id='wb-test', execution_id='reused',
            repository_id='repo-main', runtime_root=case['runtime'], write_scope=['repo-main/src/sibling.py'])
    (execution / 'src/sibling.py').write_text('current_accepted = True\n')
    git(execution, 'add', 'src/sibling.py')
    git(execution, 'commit', '-qm', 'current accepted implementation')
    kwargs = dict(workspace_root=root, source_repository=execution, target_repository=source,
        expected_source_head=git(execution, 'rev-parse', 'HEAD'),
        expected_target_head=git(source, 'rev-parse', 'HEAD'))
    return kwargs, binding


def test_native_integration_ignores_proven_released_prior_checkout_binding(case):
    kwargs, current = reused_checkout_integration(case)
    paths = [ec._binding_path(case['root'], PLAN, tid) for tid in (TASK, 'task-sibling')]
    paths.append(cp.ManagedProvenanceStore(case['root'] / '.work-bundle/runtime/completion-provenance').path)
    history = {path: path.read_bytes() for path in paths}
    result = case['ew'].integrate_working(case['runtime'], 'wb-test', 'reused', 'repo-main', **kwargs)
    assert result['status'] == 'integrated'
    assert git(case['source'], 'rev-parse', 'HEAD') == kwargs['expected_source_head']
    assert (case['source'] / 'src/sibling.py').read_text() == 'current_accepted = True\n'
    assert ec.load_task_execution_binding(case['root'], PLAN, 'task-sibling')['ownership'] == current['ownership']
    assert all(path.read_bytes() == before for path, before in history.items())


@pytest.mark.parametrize('damage', ['active-prior', 'forged-release', 'prior-state-path',
    'prior-git', 'current-state-path', 'released-current-state-path'])
def test_reused_checkout_integration_retains_unproven_and_current_resource_guards(case, damage):
    active = damage in {'active-prior', 'forged-release'}
    kwargs, current = reused_checkout_integration(case, released=not active, bind_current=not active)
    prior = ec._read_binding_file(ec._binding_path(case['root'], PLAN, TASK))
    if damage == 'forged-release':
        ownership = {**prior['ownership'], 'state': 'released', 'releasable': True}
        ec._persist_binding({**prior, 'ownership': ownership}, case['root'])
    if damage == 'prior-state-path':
        ec._persist_binding({**prior, 'state_path': str(case['root'] / 'forged-state.json')}, case['root'])
    if damage == 'prior-git':
        ec._persist_binding({**prior, 'git_identity': {**prior['git_identity'],
            'git_dir': str(case['root'] / 'foreign.git')}}, case['root'])
    if damage in {'current-state-path', 'released-current-state-path'}:
        if damage == 'released-current-state-path':
            store = cp.ManagedProvenanceStore(case['root'] / '.work-bundle/runtime/completion-provenance')
            current = {**current, 'ownership': cp.release_completion_binding(store,
                current['ownership']['binding_id'], owner='task-sibling').to_dict()}
        ec._persist_binding({**current, 'state_path': prior['state_path']}, case['root'])
    paths = [ec._binding_path(case['root'], PLAN, TASK),
        cp.ManagedProvenanceStore(case['root'] / '.work-bundle/runtime/completion-provenance').path]
    if current:
        paths.append(ec._binding_path(case['root'], PLAN, 'task-sibling'))
    history = {path: path.read_bytes() for path in paths}
    state = case['ew'].state_path(case['runtime'], 'wb-test', 'reused', 'repo-main')
    before = state.read_bytes()
    with pytest.raises(case['ew'].ExecutionWorkspaceError):
        case['ew'].integrate_working(case['runtime'], 'wb-test', 'reused', 'repo-main', **kwargs)
    assert git(case['source'], 'rev-parse', 'HEAD') == kwargs['expected_target_head']
    assert state.read_bytes() == before
    assert all(path.read_bytes() == content for path, content in history.items())


def test_execution_scoped_binding_and_prior_worktree_cleanup_after_renewal(case):
    old = case["binding"]
    assert old["ownership"]["binding_id"] == f"binding:{PLAN}:{TASK}:old"
    assert ec.task_binding_started_at(case["root"], PLAN, TASK) == old["ownership"]["history"][0]["timestamp"]

    old_exec = Path(old["execution_path"])
    (old_exec / "old.txt").write_text("old-attempt\n")
    git(old_exec, "add", "old.txt")
    git(old_exec, "commit", "-qm", "old attempt")

    released_old = release(case, cleanup=False)
    case["prepare"]("fresh")
    fresh = ec.renew_task_execution_binding(
        control_root=case["root"],
        plan_id=PLAN,
        task_id=TASK,
        controller_authorized=True,
        prior_execution_id="old",
        prior_ownership_transition_id=released_old["ownership"]["history"][-1]["transition_id"],
        workspace_id="wb-test",
        execution_id="fresh",
        repository_id="repo-main",
        runtime_root=case["runtime"],
        write_scope=SCOPE,
    )
    assert fresh["ownership"]["binding_id"] == f"binding:{PLAN}:{TASK}:fresh"

    # After renewal onto fresh worktree, prior released worktree cleans up cleanly!
    cleaned = case["ew"].cleanup_owned(case["runtime"], "wb-test", "old", "repo-main")
    assert cleaned["status"] == "cleaned"
    assert not old_exec.exists()
    assert ec.load_task_execution_binding(case["root"], PLAN, TASK) == fresh

    # Legacy 3-part binding IDs remain accepted for loading and integration (CON-002).
    store = cp.ManagedProvenanceStore(case["root"] / ".work-bundle/runtime/completion-provenance")
    legacy_id = f"binding:{PLAN}:task-sibling"
    legacy_owner = cp.FailureOwnershipV1.create(store, legacy_id, "isolated_worktree", "task-sibling").to_dict()
    prep_sib = case["prepare"]("sib-legacy", "task-sibling")
    legacy_binding = {
        **fresh,
        "task_id": "task-sibling",
        "execution_id": "sib-legacy",
        "execution_path": prep_sib["execution_workspace_state"]["path"],
        "state_path": prep_sib["state_path"],
        "git_identity": prep_sib["git_identity"],
        "write_scope": ["repo-main/src/sibling.py"],
        "ownership": legacy_owner,
    }
    ec._persist_binding(legacy_binding, case["root"])
    assert ec.load_task_execution_binding(case["root"], PLAN, "task-sibling")["ownership"]["binding_id"] == legacy_id
    assert ec.task_binding_started_at(case["root"], PLAN, "task-sibling") == legacy_owner["history"][0]["timestamp"]


def test_same_plan_integration_skips_released_and_exempts_accepted_siblings_only(case):
    root, source, ew = case["root"], case["source"], case["ew"]
    git(source, "checkout", "-qb", "working")
    metadata = root / ".work-bundle/project.yaml"
    metadata.write_text(metadata.read_text().replace("default_branch: main", "default_branch: working"))
    registry = yaml.safe_load(case["registry"].read_text())
    registry["device_bindings"]["wb-test"]["repositories"]["repo-main"].update(
        observed_branch="working", observed_head=git(source, "rev-parse", "HEAD"),
    )
    case["registry"].write_text(yaml.safe_dump(registry))

    # Release primary task and remove its execution worktree cleanly (simulating cleaned sibling).
    release(case, cleanup=True)

    # Create a second isolated sibling committed change.
    case["prepare"]("sib-iso", "task-sibling")
    sib_binding = ec.create_or_load_task_execution_binding(
        control_root=root, plan_id=PLAN, task_id="task-sibling", workspace_id="wb-test",
        execution_id="sib-iso", repository_id="repo-main", runtime_root=case["runtime"],
        write_scope=["repo-main/src/sibling.py"],
    )
    sib_exec = Path(sib_binding["execution_path"])
    (sib_exec / "src/sibling.py").write_text("sibling_accepted = True\n")
    git(sib_exec, "add", "src/sibling.py")
    git(sib_exec, "commit", "-qm", "sibling accepted")
    sib_head = git(sib_exec, "rev-parse", "HEAD")

    # Also register an active mutating kind='existing' writer directly on the target checkout!
    # Unverified CLI / direct integrate_working without finalizing_plan_id still blocks it.
    ew.register_existing(
        source, workspace_id="wb-test", execution_id="target-writer", repository_id="repo-main",
        created_for="task-in-place", owner="user", runtime_root=case["runtime"],
    )
    store = cp.ManagedProvenanceStore(root / ".work-bundle/runtime/completion-provenance")
    writer_id = cp.execution_binding_id(PLAN, "task-in-place", "target-writer")
    writer_owner = cp.FailureOwnershipV1.create(store, writer_id, "git_backed", "task-in-place").to_dict()
    loaded_writer = ew.load_state(case["runtime"], "wb-test", "target-writer", "repo-main")
    ec._persist_binding({
        "plan_id": PLAN, "task_id": "task-in-place", "control_root": str(root),
        "workspace_id": "wb-test", "execution_id": "target-writer", "repository_id": "repo-main",
        "runtime_root": str(case["runtime"]), "execution_path": str(source.resolve()),
        "state_path": loaded_writer["state_path"], "git_identity": loaded_writer["git_identity"],
        "write_scope": ["repo-main/src/inplace.py"], "forbidden_scope": [], "mutating": True,
        "baseline": None, "ownership": writer_owner,
    }, root)

    direct_args = dict(
        workspace_root=root, source_repository=source, target_repository=source,
        expected_source_head=sib_head, expected_target_head=git(source, "rev-parse", "HEAD"),
    )
    with pytest.raises(ew.ExecutionWorkspaceError, match="WB_EXECUTION_INTEGRATION_TARGET_OWNED"):
        ew.integrate_working(case["runtime"], "wb-test", "sib-iso", "repo-main", **direct_args)

    # Verified finalizing_plan_id + accepted_task_ids unblocks the accepted same-plan sibling,
    # while skipping the already-released TASK binding!
    review = {
        "repository_finalization": {"repositories": [{"repository_id": "repo-main", "root": str(sib_exec), "head": sib_head}]},
    }
    completed, outcomes = [], []
    all_bindings = [b for b in ec._iter_task_bindings(root) if b["plan_id"] == PLAN]
    plans._integrate_plan_resources(
        root, PLAN, review, all_bindings, completed, outcomes,
        accepted_task_ids={TASK, "task-sibling", "task-in-place"},
    )
    statuses = {row["task_id"]: row for row in outcomes}
    assert statuses[TASK]["status"] == "retained" and statuses[TASK]["reason"] == "binding-already-released"
    assert statuses["task-sibling"]["status"] == "integrated"
    assert statuses["task-in-place"]["status"] == "retained" and statuses["task-in-place"]["reason"] == "persistent-in-place-execution"

    # Unrelated plan writer on target remains strictly blocked even with finalizing_plan_id!
    other_id = cp.execution_binding_id("plan-other", "task-other", "target-writer")
    other_owner = cp.FailureOwnershipV1.create(store, other_id, "git_backed", "task-other").to_dict()
    ec._persist_binding({
        "plan_id": "plan-other", "task_id": "task-other", "control_root": str(root),
        "workspace_id": "wb-test", "execution_id": "target-writer", "repository_id": "repo-main",
        "runtime_root": str(case["runtime"]), "execution_path": str(source.resolve()),
        "state_path": loaded_writer["state_path"], "git_identity": loaded_writer["git_identity"],
        "write_scope": ["repo-main/src/other.py"], "forbidden_scope": [], "mutating": True,
        "baseline": None, "ownership": other_owner,
    }, root)
    with pytest.raises(SystemExit, match="WB_EXECUTION_INTEGRATION_TARGET_OWNED"):
        plans._integrate_plan_resources(
            root, PLAN, review, [sib_binding], [], [],
            accepted_task_ids={TASK, "task-sibling", "task-in-place"},
        )

    # Clean up prior target-writer bindings and verify two accepted serial siblings sharing ONE
    # kind='existing' checkout integrate cleanly under verified finalizing_plan_id + accepted_task_ids,
    # while a non-accepted sibling sharing the same checkout remains blocked (AC-003(c), CON-001).
    ec._binding_path(root, "plan-other", "task-other").unlink()
    ec._binding_path(root, PLAN, "task-in-place").unlink()
    ec._binding_path(root, PLAN, TASK).unlink()
    ec._binding_path(root, PLAN, "task-sibling").unlink()
    shared_prep = case["prepare"]("shared-checkout", TASK)
    shared_exec = Path(shared_prep["execution_workspace_state"]["path"])
    (shared_exec / "serial_a.txt").write_text("serial a\n")
    git(shared_exec, "add", "serial_a.txt")
    git(shared_exec, "commit", "-qm", "serial a commit")
    head_a = git(shared_exec, "rev-parse", "HEAD")
    ec.create_or_load_task_execution_binding(
        control_root=root, plan_id=PLAN, task_id=TASK, workspace_id="wb-test",
        execution_id="shared-checkout", repository_id="repo-main", runtime_root=case["runtime"],
        write_scope=SCOPE,
    )
    ew.register_existing(
        shared_exec, workspace_id="wb-test", execution_id="shared-checkout-b", repository_id="repo-main",
        created_for="task-sibling", owner="user", runtime_root=case["runtime"],
    )
    loaded_b = ew.load_state(case["runtime"], "wb-test", "shared-checkout-b", "repo-main")
    b_b_owner = cp.FailureOwnershipV1.create(
        store, cp.execution_binding_id(PLAN, "task-sibling", "shared-checkout-b"), "git_backed", "task-sibling",
    ).to_dict()
    ec._persist_binding({
        "plan_id": PLAN, "task_id": "task-sibling", "control_root": str(root),
        "workspace_id": "wb-test", "execution_id": "shared-checkout-b", "repository_id": "repo-main",
        "runtime_root": str(case["runtime"]), "execution_path": str(shared_exec.resolve()),
        "state_path": loaded_b["state_path"], "git_identity": loaded_b["git_identity"],
        "write_scope": ["repo-main/src/sibling.py"], "forbidden_scope": [], "mutating": True,
        "baseline": None, "ownership": b_b_owner,
    }, root)

    shared_kwargs = dict(
        workspace_root=root, source_repository=source, target_repository=source,
        expected_source_head=head_a, expected_target_head=git(source, "rev-parse", "HEAD"),
    )
    # Without task-sibling in accepted_task_ids, same-path active sibling blocks!
    with pytest.raises(ew.ExecutionWorkspaceError, match="WB_EXECUTION_BINDING_RETAINED"):
        ew.integrate_working(
            case["runtime"], "wb-test", "shared-checkout", "repo-main",
            **shared_kwargs, finalizing_plan_id=PLAN, accepted_task_ids={TASK},
        )
    # With both TASK and task-sibling verified accepted in finalizing_plan_id, succeeds!
    res_shared = ew.integrate_working(
        case["runtime"], "wb-test", "shared-checkout", "repo-main",
        **shared_kwargs, finalizing_plan_id=PLAN, accepted_task_ids={TASK, "task-sibling"},
    )
    assert res_shared["status"] == "integrated"
    assert (source / "serial_a.txt").read_text() == "serial a\n"


def test_bound_brief_normalizes_paths_preserves_cross_repo_reads_and_validates_v2(case):
    root = case["root"]
    # Materialize and register a second member repository for cross-repo read check.
    other = root / "repo-other"
    (other / "contracts").mkdir(parents=True, exist_ok=True)
    git(other, "init", "-q", "-b", "main")
    git(other, "config", "user.name", "Renewal")
    git(other, "config", "user.email", "renewal@example.invalid")
    (other / "contracts/frozen.schema.json").write_text("{}\n", encoding="utf-8")
    git(other, "add", ".")
    git(other, "commit", "-qm", "base")
    other_head = git(other, "rev-parse", "HEAD")

    meta_path = root / ".work-bundle/project.yaml"
    meta = yaml.safe_load(meta_path.read_text(encoding="utf-8"))
    meta["source_repositories"].append({
        "id": "repo-other",
        "role": "source",
        "remote": {"canonical": "https://example.invalid/repo-other.git"},
        "default_branch": "main",
        "workspace_binding": {"type": "member", "name": "repo-other"},
        "materialization": {"required": True},
        "operation_policy": "inherit",
    })
    meta_path.write_text(yaml.safe_dump(meta), encoding="utf-8")
    registry_path = case["registry"]
    reg = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    reg["device_bindings"]["wb-test"]["repositories"]["repo-other"] = {
        "project_root": str(other),
        "checkout_kind": "managed-worktree",
        "git_common_dir": str(other / ".git"),
        "observed_branch": "main",
        "observed_head": other_head,
        "observed_at": "2026-09-20T00:00:00Z",
    }
    registry_path.write_text(yaml.safe_dump(reg), encoding="utf-8")

    task_path = root / f".work-bundle/orchestration/plan/active/{PLAN}/{PHASE}/{TASK}.task.yaml"
    task = read_artifact(CATALOG, "task", {"workspace_root": root}, identity=TASK,
                         state="active", bindings={"plan": PLAN, "phase": PHASE})["data"]
    task["source_files"] = ["repo-main/src/current.py", "repo-other/contracts/frozen.schema.json"]
    task["forbidden_files"] = ["repo-main/src/frozen.py"]
    write_artifact(CATALOG, "task", {"workspace_root": root}, task,
                   state="active", bindings={"plan": PLAN, "phase": PHASE})

    # Unbound static brief uses workspace_root and keeps member prefixes.
    unbound = ec.static_task_brief(root, task_path)
    assert unbound["files"]["path_base"] == "workspace_root"
    assert "repository_id" not in unbound["workspace"]
    assert unbound["files"]["write"] == ["repo-main/src/current.py"]
    assert unbound["files"]["read"] == ["repo-main/src/current.py", "repo-other/contracts/frozen.schema.json"]
    assert unbound["files"]["forbidden"] == ["repo-main/src/frozen.py", "repo-main/src/sibling.py"]

    # Bound build_task_brief normalizes execution-root paths while preserving cross-repo reads cleanly.
    brief_path = ec.build_task_brief(argparse.Namespace(
        workspace_root=str(root),
        _resolved_root=str(root),
        task=str(task_path),
        workspace_id="wb-test",
        execution_id="old",
        repository_id="repo-main",
        execution_runtime_root=str(case["runtime"]),
    ))
    assert not any("metrics" in p.name for p in brief_path.parent.iterdir())
    loaded = yaml.safe_load(brief_path.read_text(encoding="utf-8"))
    schema = json.loads(ec.BRIEF_V2_SCHEMA_PATH.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema).validate(loaded)
    tb = loaded["task_brief"]
    assert tb["schema_version"] == 2
    assert tb["phase_id"] == PHASE
    assert tb["workspace"]["repository_id"] == "repo-main"
    assert tb["files"] == {
        "path_base": "execution_root",
        "read": ["src/current.py", "repo-other/contracts/frozen.schema.json"],
        "write": ["src/current.py"],
        "forbidden": ["src/frozen.py", "src/sibling.py"],
    }


def test_renewal_normalizes_prefixed_and_relative_scopes_and_reconciles_sibling_fences(case):
    root = case["root"]
    # Add an explicit static forbidden fence onto TASK while task-sibling provides dynamic sibling fencing.
    task = read_artifact(CATALOG, "task", {"workspace_root": root}, identity=TASK,
                         state="active", bindings={"plan": PLAN, "phase": PHASE})["data"]
    task["forbidden_files"] = ["repo-main/src/frozen.py"]
    write_artifact(CATALOG, "task", {"workspace_root": root}, task,
                   state="active", bindings={"plan": PLAN, "phase": PHASE})

    release(case)
    case["prepare"]("fresh")
    base_args = renewal_args(case)
    binding_path = ec._binding_path(root, PLAN, TASK)
    before = binding_path.read_bytes()

    # Mismatched static forbidden_scope (omits explicit static fence) is rejected before mutation.
    with pytest.raises(SystemExit, match="approved scope"):
        ec.renew_task_execution_binding(**{**base_args, "write_scope": ["src/current.py"], "forbidden_scope": []})
    assert binding_path.read_bytes() == before

    # Explicit wrong forbidden_scope is rejected before mutation.
    with pytest.raises(SystemExit, match="approved scope"):
        ec.renew_task_execution_binding(**{**base_args, "write_scope": ["src/current.py"], "forbidden_scope": ["src/wrong.py"]})
    assert binding_path.read_bytes() == before

    # Explicit write/forbidden overlap is rejected before mutation.
    with pytest.raises(SystemExit, match="overlaps forbidden scope"):
        ec.renew_task_execution_binding(**{**base_args, "write_scope": ["src/current.py"], "forbidden_scope": ["src/current.py"]})
    assert binding_path.read_bytes() == before

    # Execution-root-relative write_scope + static forbidden_scope reconciles dynamic sibling fence cleanly.
    fresh = ec.renew_task_execution_binding(**{
        **base_args,
        "write_scope": ["src/current.py"],
        "forbidden_scope": ["src/frozen.py"],
    })
    assert fresh["phase_id"] == PHASE
    assert fresh["write_scope"] == ["src/current.py"]
    assert fresh["forbidden_scope"] == ["src/frozen.py", "src/sibling.py"]

    # Idempotent retries with omitted forbidden_scope OR member-prefixed scopes match identically.
    assert ec.renew_task_execution_binding(**{
        **base_args,
        "write_scope": ["repo-main/src/current.py"],
        "forbidden_scope": None,
    }) == fresh
    assert ec.renew_task_execution_binding(**{
        **base_args,
        "write_scope": ["repo-main/src/current.py"],
        "forbidden_scope": ["repo-main/src/frozen.py", "repo-main/src/sibling.py"],
    }) == fresh
