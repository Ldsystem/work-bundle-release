"""Declarative CLI command registry, Contract/Schema AST compiler, and pre-strict error diagnostics.

Single deterministic mechanical owner for:
- Categorized command discovery across wb.py, orch.py, and ks.py (Level 0 / Level 1 / Level 2)
- Live parser introspection (zero hand-duplicated CLI flag tables)
- Bounded, cycle-safe $ref-resolving JSON Schema & contract AST compilation
- Actionable CLI stderr hints and safe v1 SQLite failure diagnostics (never retaining caller tokens)

Pure deterministic mechanics only: never emits semantic verdicts, applicability scores,
or workflow gating decisions.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import difflib
import importlib.util
import json
from pathlib import Path
import re
import sys
from typing import Any, Callable, Iterable, Mapping, Sequence

import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_ROOT = Path(__file__).resolve().parent
ORCH_CONTRACT_DIR = REPO_ROOT / "references" / "assets" / "orchestration" / "contract"
INFRA_CONTRACT_DIR = REPO_ROOT / "references" / "assets" / "infrastructure" / "contract"
INFRA_CATALOG_PATH = INFRA_CONTRACT_DIR / "infrastructure-schema-catalog-v2.yaml"
KS_CONTRACT_DIR = REPO_ROOT / "references" / "assets" / "keep-summarizing" / "contract"
REMOTE_CONTRACT_DIR = REPO_ROOT / "references" / "assets" / "remote" / "contract"
WB_ASSETS_DIR = REPO_ROOT / "references" / "assets" / "work-bundle"


def _load_orch_artifact_store():
    """Load scripts/orchestration/artifact_store.py without cross-surface core.py collisions."""
    expected = (SCRIPTS_ROOT / "orchestration" / "artifact_store.py").resolve()
    existing = sys.modules.get("artifact_store")
    if existing is not None and Path(str(getattr(existing, "__file__", ""))).resolve() == expected:
        return existing
    spec = importlib.util.spec_from_file_location("_script_guide_artifact_store", expected)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load orchestration artifact_store: {expected}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_ORCH_ARTIFACT_STORE = _load_orch_artifact_store()
ORCH_CATALOG_PATH: Path = _ORCH_ARTIFACT_STORE.CURRENT_CATALOG_PATH

SURFACE_SCRIPTS: dict[str, str] = {
    "wb": "wb.py",
    "orch": "orch.py",
    "ks": "ks.py",
    "remote": "remote.py",
}

SURFACES: tuple[str, ...] = tuple(SURFACE_SCRIPTS.keys())

WORKSPACE_RESOLUTION_FLAG_NAMES = frozenset({
    "--workspace-root",
    "--project-root",
    "--config-root",
    "--knowledge-root",
    "--cwd",
    "--runtime-root",
    "--execution-runtime-root",
    "--workspace-id",
    "--execution-id",
    "--repository-id",
    "--repo",
})

WORKSPACE_RESOLUTION_POSITIONAL_NAMES = frozenset({
    "workspace_root",
    "project_root",
})

MAX_AST_DEPTH = 5
MAX_EXAMPLE_DEPTH = 6

PAYLOAD_FILE_FLAGS = frozenset({
    "--content-file",
    "--request-file",
    "--input-file",
    "--payload-file",
})

# Closed deterministic synonym map for high-frequency agent mistakes that difflib misses.
# Keys are matched strictly against closed constants; raw caller tokens are never echoed.
_COMMON_TARGET_HINTS: dict[tuple[str, str], tuple[str, str]] = {
    # (requested_surface, raw_token) -> (target_surface, canonical_target)
    ("ks", "search"): ("ks", "query"),
    ("ks", "find"): ("ks", "query"),
    ("ks", "list"): ("ks", "list-projects"),
    ("ks", "list-notes"): ("ks", "query"),
    ("ks", "notes"): ("ks", "query"),
    ("ks", "reindex"): ("ks", "index"),
    ("ks", "perspectives"): ("wb", "perspectives"),
    ("ks", "perspective-list"): ("wb", "perspective-list"),
    ("ks", "perspective-query"): ("wb", "perspective-query"),
    ("ks", "knowledge-registry"): ("ks", "knowledge-maintenance"),
    ("wb", "execution-workspace-list"): ("wb", "execution-workspace-status"),
    ("wb", "list-workspaces"): ("wb", "show-project"),
    ("wb", "status"): ("wb", "doctor-workspace"),
    ("wb", "rules"): ("wb", "rules-and-audit"),
    ("wb", "skill-registry"): ("wb", "rules-and-audit"),
    ("wb", "diagnostics-and-events"): ("wb", "workspace-setup"),
    ("orch", "write-final-review"): ("orch", "write-final-workflow-review"),
    ("orch", "write-result"): ("orch", "write-executor-result"),
    ("orch", "write-review"): ("orch", "write-implementation-review"),
    ("orch", "write-accepted"): ("orch", "write-accepted-task-result"),
    ("orch", "read-model"): ("orch", "read-semantic-model"),
    ("orch", "semantic-flow"): ("orch", "specifications-and-outlines"),
    ("orch", "semantic-flows"): ("orch", "specifications-and-outlines"),
    ("orch", "specs"): ("orch", "specifications-and-outlines"),
    ("orch", "plans"): ("orch", "plans-and-tasks"),
    ("orch", "planning"): ("orch", "planning-and-sprints"),
    ("orch", "execution"): ("orch", "execution-and-review"),
    ("orch", "force-retire"): ("orch", "force-retire-task-binding"),
    ("orch", "catalog"): ("orch", "catalog-info"),
    ("remote", "machines"): ("remote", "setup-and-targets"),
    ("remote", "repositories"): ("remote", "setup-and-targets"),
    ("remote", "execution"): ("remote", "execution-and-jobs"),
    ("remote", "jobs-and-tunnels"): ("remote", "execution-and-jobs"),
    ("remote", "list-machines"): ("remote", "machine-list"),
    ("remote", "add-machine"): ("remote", "machine-add"),
    ("remote", "show-machine"): ("remote", "machine-show"),
    ("remote", "probe-machine"): ("remote", "machine-probe"),
    ("remote", "list-tunnels"): ("remote", "tunnel-list"),
    ("remote", "open-tunnel"): ("remote", "tunnel-open"),
    ("remote", "close-tunnel"): ("remote", "tunnel-close"),
    ("remote", "list-jobs"): ("remote", "job-list"),
    ("remote", "start-job"): ("remote", "job-start"),
    ("remote", "stop-job"): ("remote", "job-stop"),
}


@dataclass(frozen=True)
class CategorySpec:
    surface: str
    slug: str
    summary: str


@dataclass(frozen=True)
class ContractBinding:
    kind: str  # orchestration-catalog | semantic-model-amendment | orchestration-standalone | ks-mutation | infrastructure-catalog | work-bundle-schema | scaffold-index | none
    family: str | None = None
    schema_id: str | None = None
    schema_relpath: str | None = None
    anchor: str | None = None
    write_effect: str = "read_only"
    index_effect: str = "none"
    structural_source: str | None = None
    preconditions: tuple[str, ...] = ()
    error_codes: tuple[str, ...] = ()
    variant_index: int | None = None


@dataclass(frozen=True)
class CommandSpec:
    surface: str
    category: str
    command: str
    summary: str
    effect_kind: str  # read | write | lifecycle | diagnostic
    contract: ContractBinding = ContractBinding(kind="none")
    no_parser: bool = False


@dataclass(frozen=True)
class AliasSpec:
    surface: str
    alias: str
    canonical: str


@dataclass(frozen=True)
class RetiredSpec:
    surface: str
    command: str
    replacement: str
    error_code: str
    note: str


# ---------------------------------------------------------------------------
# Declarative Category Catalog (exact required slugs, strictly disjoint from commands)
# ---------------------------------------------------------------------------

CATEGORIES: tuple[CategorySpec, ...] = (
    # wb
    CategorySpec("wb", "workspace-setup", "Initialize, attach, configure, diagnose, register, and migrate workspaces and members"),
    CategorySpec("wb", "execution-workspaces", "Prepare, integrate, clean up isolated execution workspaces, evaluation identities, and stage events"),
    CategorySpec("wb", "rules-and-audit", "Create, migrate, and validate runtime rules, audit instructions, and manage external skill registry"),
    CategorySpec("wb", "credentials-and-defects", "Inspect/authorize workspace credential metadata and manage defect evidence stores"),
    CategorySpec("wb", "perspectives", "List, query, write, update, adopt, replace, and export perspective catalogs"),
    # orch
    CategorySpec("orch", "specifications-and-outlines", "Author, project, qualify, convert, and finalize specifications, outlines, semantic models, and docs"),
    CategorySpec("orch", "plans-and-tasks", "Author, scaffold, validate, amend, index, archive, and migrate plans, phases, tasks, and task plans"),
    CategorySpec("orch", "execution-and-review", "Schedule waves, build briefs/review candidates, recover bindings, and record results, reviews, and acceptances"),
    CategorySpec("orch", "planning-and-sprints", "Manage optional agendas, sprints, sprint history entries, and watchpoint migrations"),
    CategorySpec("orch", "diagnostics-and-state", "Browse CLI guide, inspect active catalog metadata, initialize orchestration, and run doctor/state/preflight"),
    # ks
    CategorySpec("ks", "knowledge-retrieval", "Query durable notes, inspect/match open questions, decompose designs, and resolve roots"),
    CategorySpec("ks", "knowledge-mutation", "Create/update/transition notes, migrate references, and relocate perspectives"),
    CategorySpec("ks", "knowledge-maintenance", "Browse CLI guide, initialize stores, rebuild indexes, run doctor/scoped git, and manage project registry"),
    # remote
    CategorySpec("remote", "setup-and-targets", "Register/probe SSH machines, mark repository remote_execution environments, and manage local bindings"),
    CategorySpec("remote", "execution-and-jobs", "Sync checkouts unilaterally, run remote commands/scripts, and manage detached jobs and SSH tunnels"),
    CategorySpec("remote", "lifecycle", "Clean mirrors, diagnose readiness, finalize resources, prune tombstones, migrate bindings, and inspect redacted status"),
)


# ---------------------------------------------------------------------------
# Reusable Contract Bindings
# ---------------------------------------------------------------------------

def _orch_family(
    family: str,
    *,
    write_effect: str,
    index_effect: str = "none",
    structural_source: str | None = None,
    preconditions: tuple[str, ...] = (),
    error_codes: tuple[str, ...] = (),
    variant_index: int | None = None,
) -> ContractBinding:
    return ContractBinding(
        kind="orchestration-catalog",
        family=family,
        write_effect=write_effect,
        index_effect=index_effect,
        structural_source=structural_source,
        preconditions=preconditions,
        error_codes=error_codes,
        variant_index=variant_index,
    )


def _infra_family(
    family: str,
    *,
    write_effect: str,
    index_effect: str = "none",
    anchor: str = "workspace_root",
    preconditions: tuple[str, ...] = (),
    error_codes: tuple[str, ...] = (),
) -> ContractBinding:
    return ContractBinding(
        kind="infrastructure-catalog",
        family=family,
        anchor=anchor,
        write_effect=write_effect,
        index_effect=index_effect,
        preconditions=preconditions,
        error_codes=error_codes,
    )


def _remote_schema(
    family: str,
    schema_name: str,
    *,
    write_effect: str,
    anchor: str = "work_bundle_config_root",
    preconditions: tuple[str, ...] = (),
    error_codes: tuple[str, ...] = (),
) -> ContractBinding:
    return ContractBinding(
        kind="work-bundle-schema",
        family=family,
        schema_id=f"https://work-bundle.dev/schemas/remote/{schema_name}",
        schema_relpath=f"references/assets/remote/contract/{schema_name}.schema.json",
        anchor=anchor,
        write_effect=write_effect,
        index_effect="none",
        preconditions=preconditions,
        error_codes=error_codes,
    )


# ---------------------------------------------------------------------------
# Unified Declarative Command Registry (100% of canonical commands across wb, orch, ks, remote)
# ---------------------------------------------------------------------------

COMMANDS: tuple[CommandSpec, ...] = (
    # ==================== wb: workspace-setup ====================
    CommandSpec(
        "wb", "workspace-setup", "init-workspace",
        "Create a canonical v4 workspace container and control plane", "write",
        _infra_family(
            "workspace-project-metadata",
            write_effect="creates_workspace_control_plane_and_metadata",
            index_effect="registers_workspace_in_project_registry",
            preconditions=("Requires --dry-run or --apply", "Target workspace root must not already contain conflicting metadata"),
            error_codes=("WB_CONTROL_PLANE_ALREADY_INITIALIZED", "WB_CONTROL_PLANE_REPOSITORIES_MISSING", "WB_CONTROL_PLANE_REPOSITORY_SPEC_INVALID"),
        ),
    ),
    CommandSpec(
        "wb", "workspace-setup", "attach-workspace",
        "Attach an existing workspace container to local device bindings", "lifecycle",
        _infra_family(
            "workspace-project-metadata",
            write_effect="updates_device_binding_and_optional_member_materialization",
            index_effect="updates_project_registry",
            preconditions=(
                "Requires --dry-run or --apply",
                "Pass <workspace_root> positionally (do not use --workspace-root)",
                "Workspace must contain valid portable v4 .work-bundle/project.yaml",
            ),
            error_codes=("WB_INFRASTRUCTURE_READ_FAILED", "WB_INFRASTRUCTURE_SCHEMA_INVALID"),
        ),
    ),
    CommandSpec(
        "wb", "workspace-setup", "detach-workspace",
        "Remove local device bindings for a workspace without deleting source repositories", "lifecycle",
        _infra_family(
            "workspace-project-metadata",
            write_effect="removes_device_binding",
            index_effect="updates_project_registry",
            preconditions=(
                "Requires --apply and at least one of workspace_root or --workspace-id",
                "Orphan fallback runs only when <workspace_root>/.work-bundle/project.yaml does not exist and is not a symlink",
            ),
            error_codes=(
                "WB_INFRASTRUCTURE_WORKSPACE_BINDING_MISSING",
                "WB_INFRASTRUCTURE_WORKSPACE_BINDING_CONTRADICTORY",
                "WB_INFRASTRUCTURE_READ_FAILED",
                "WB_INFRASTRUCTURE_SCHEMA_INVALID",
                "WB_INFRASTRUCTURE_YAML_INVALID",
                "WB_INFRASTRUCTURE_MAPPING_REQUIRED",
            ),
        ),
    ),
    CommandSpec(
        "wb", "workspace-setup", "doctor-workspace",
        "Diagnose or repair workspace v4 metadata, bindings, and member checkouts", "diagnostic",
        _infra_family(
            "workspace-project-metadata",
            write_effect="read_only_unless_repair",
            index_effect="none",
            error_codes=("WB_INFRASTRUCTURE_READ_FAILED", "WB_INFRASTRUCTURE_SCHEMA_INVALID", "WB_INFRASTRUCTURE_WORKSPACE_BINDING_CONTRADICTORY"),
        ),
    ),
    CommandSpec(
        "wb", "workspace-setup", "publish-control-plane",
        "Initialize or publish the workspace .work-bundle control-plane repository", "write",
        _infra_family(
            "workspace-project-metadata",
            write_effect="updates_control_plane_git_remote_and_metadata",
            index_effect="updates_project_registry",
            preconditions=("Requires --dry-run or --apply", "Control plane must not track protected runtime or credential files"),
            error_codes=("WB_GIT_CONTROL_SCOPE_EXTERNAL", "WB_INFRASTRUCTURE_READ_FAILED"),
        ),
    ),
    CommandSpec(
        "wb", "workspace-setup", "migrate-control-plane",
        "Upgrade historical workspace metadata or legacy single layout to canonical v4", "lifecycle",
        _infra_family(
            "workspace-project-metadata",
            write_effect="migrates_workspace_metadata_to_v4",
            index_effect="updates_project_registry",
            preconditions=("Requires --dry-run or (--apply with --accepted-proposal-id)",),
            error_codes=("WB_METADATA_MIGRATION_REQUIRED", "WB_INFRASTRUCTURE_SCHEMA_INVALID"),
        ),
    ),
    CommandSpec(
        "wb", "workspace-setup", "migrate-registered-projects",
        "Inspect or migrate registered projects to canonical v1 registry layout", "lifecycle",
        _infra_family(
            "project-registry",
            anchor="work_bundle_config_root",
            write_effect="migrates_project_registry_entries",
            index_effect="updates_project_registry",
            preconditions=("Requires --dry-run or (--apply with --accepted-plan-id)",),
            error_codes=("WB_INFRASTRUCTURE_SCHEMA_INVALID",),
        ),
    ),
    CommandSpec(
        "wb", "workspace-setup", "migrate-work-bundle-config",
        "Migrate global ~/.work-bundle bootstrap configuration to canonical v1 schema", "lifecycle",
        _infra_family(
            "bootstrap-config",
            anchor="work_bundle_config_root",
            write_effect="migrates_global_bootstrap_config",
            index_effect="none",
            error_codes=("WB_INFRASTRUCTURE_SCHEMA_INVALID",),
        ),
    ),
    CommandSpec(
        "wb", "workspace-setup", "add-workspace-member",
        "Add a direct named source repository member to a v4 workspace", "write",
        _infra_family(
            "workspace-project-metadata",
            write_effect="adds_source_repository_member_and_binding",
            index_effect="updates_project_registry",
            preconditions=("Requires --dry-run or (--apply with --accepted-proposal-id)",),
            error_codes=("WB_INFRASTRUCTURE_SCHEMA_INVALID", "WB_CONTROL_PLANE_REPOSITORY_SPEC_INVALID"),
        ),
    ),
    CommandSpec(
        "wb", "workspace-setup", "defer-workspace-member",
        "Record a deferred-remote workspace member before remote attachment", "lifecycle",
        ContractBinding(
            kind="work-bundle-schema",
            family="deferred-remote",
            schema_id="urn:work-bundle:deferred-remote-member:v1",
            schema_relpath="references/assets/work-bundle/deferred-remote-v1.schema.json",
            anchor="workspace_root",
            write_effect="records_deferred_workspace_member",
            index_effect="updates_project_registry",
            preconditions=("Requires --dry-run or (--apply with --accepted-proposal-id)",),
            error_codes=("WB_INFRASTRUCTURE_SCHEMA_INVALID",),
        ),
    ),
    CommandSpec(
        "wb", "workspace-setup", "attach-deferred-remote",
        "Attach a concrete remote URL to a deferred workspace member", "lifecycle",
        ContractBinding(
            kind="work-bundle-schema",
            family="deferred-remote",
            schema_id="urn:work-bundle:deferred-remote-member:v1",
            schema_relpath="references/assets/work-bundle/deferred-remote-v1.schema.json",
            anchor="workspace_root",
            write_effect="attaches_remote_to_deferred_member",
            index_effect="updates_project_registry",
            preconditions=("Requires --dry-run or (--apply with --accepted-proposal-id)",),
            error_codes=("WB_INFRASTRUCTURE_SCHEMA_INVALID",),
        ),
    ),
    CommandSpec(
        "wb", "workspace-setup", "set-repository-branch-policy",
        "Update working, release, and protected branch policy for a workspace repository", "write",
        _infra_family(
            "repository-branch-policy",
            write_effect="updates_repository_branch_policy",
            index_effect="none",
            preconditions=("Requires --dry-run or (--apply with --accepted-proposal-id)",),
            error_codes=("WB_INFRASTRUCTURE_SCHEMA_INVALID",),
        ),
    ),
    CommandSpec(
        "wb", "workspace-setup", "set-sprint-enabled",
        "Explicitly enable or disable optional sprint planning availability for a workspace", "write",
        _infra_family(
            "sprint-settings",
            write_effect="updates_sprint_settings",
            index_effect="none",
            error_codes=("WB_INFRASTRUCTURE_SCHEMA_INVALID",),
        ),
    ),
    CommandSpec(
        "wb", "workspace-setup", "set-knowledge-language",
        "Set global or workspace knowledge language policy (or clear workspace override)", "write",
        _infra_family(
            "knowledge-settings",
            write_effect="updates_knowledge_settings",
            index_effect="none",
            error_codes=(
                "WB_INFRASTRUCTURE_SCHEMA_INVALID",
                "WB_KNOWLEDGE_SETTINGS_INVALID_SCOPE",
                "WB_KNOWLEDGE_SETTINGS_CHANGED",
            ),
        ),
    ),
    CommandSpec(
        "wb", "workspace-setup", "register-project",
        "Upsert a workspace into the global project registry", "write",
        _infra_family(
            "project-registry",
            anchor="work_bundle_config_root",
            write_effect="upserts_project_registry_entry",
            index_effect="updates_project_registry",
            error_codes=("WB_WORKSPACE_LAYOUT_NONCANONICAL", "WB_INFRASTRUCTURE_READ_FAILED"),
        ),
    ),
    CommandSpec(
        "wb", "workspace-setup", "show-project",
        "Inspect resolved workspace metadata and device bindings", "read",
        _infra_family(
            "workspace-project-metadata",
            write_effect="read_only",
            index_effect="none",
            error_codes=("WB_INFRASTRUCTURE_READ_FAILED", "WB_METADATA_MIGRATION_REQUIRED"),
        ),
    ),
    CommandSpec(
        "wb", "workspace-setup", "validate-project",
        "Validate workspace metadata, registry binding, and member layout", "diagnostic",
        _infra_family(
            "workspace-project-metadata",
            write_effect="read_only",
            index_effect="none",
            error_codes=("WB_INFRASTRUCTURE_READ_FAILED", "WB_METADATA_MIGRATION_REQUIRED"),
        ),
    ),
    CommandSpec(
        "wb", "workspace-setup", "doctor-project",
        "Diagnose or repair a project workspace anchor and bindings", "diagnostic",
        _infra_family(
            "workspace-project-metadata",
            write_effect="read_only_unless_repair",
            index_effect="none",
            error_codes=("WB_INFRASTRUCTURE_READ_FAILED", "WB_METADATA_MIGRATION_REQUIRED"),
        ),
    ),
    CommandSpec(
        "wb", "workspace-setup", "inspect-project-initialization",
        "Inspect workspace initialization state for a target project root", "read",
        _infra_family(
            "workspace-project-metadata",
            write_effect="read_only",
            index_effect="none",
            error_codes=("WB_INFRASTRUCTURE_READ_FAILED", "WB_METADATA_MIGRATION_REQUIRED"),
        ),
    ),
    CommandSpec(
        "wb", "workspace-setup", "generate-project-metadata-profile",
        "Generate a project metadata profile from authority context", "write",
        ContractBinding(kind="none", anchor="workspace_root", write_effect="writes_profile_file"),
    ),
    CommandSpec(
        "wb", "workspace-setup", "merge-project-metadata-profile",
        "Merge an incoming metadata profile into an existing profile", "write",
        ContractBinding(kind="none", anchor="workspace_root", write_effect="writes_merged_profile_file"),
    ),
    CommandSpec(
        "wb", "workspace-setup", "validate-project-metadata-profile",
        "Validate a project metadata profile file", "diagnostic",
        ContractBinding(kind="none", anchor="workspace_root", write_effect="read_only"),
    ),
    CommandSpec(
        "wb", "workspace-setup", "prepare-codegraph",
        "Inspect or prepare CodeGraph index state for a source repository root", "write",
        ContractBinding(kind="none", anchor="project_root", write_effect="updates_codegraph_index"),
    ),

    # ==================== wb: execution-workspaces ====================
    CommandSpec(
        "wb", "execution-workspaces", "execution-workspace-prepare",
        "Create and bind an isolated Git worktree for task execution", "lifecycle",
        ContractBinding(kind="none", anchor="workspace_root", write_effect="creates_isolated_worktree_and_binding",
                        error_codes=("WB_EXECUTION_PROVENANCE_MISSING",)),
    ),
    CommandSpec(
        "wb", "execution-workspaces", "execution-workspace-status",
        "Inspect provenance and Git state of a bound execution workspace", "read",
        ContractBinding(kind="none", anchor="runtime_root", write_effect="read_only",
                        error_codes=("WB_EXECUTION_PROVENANCE_MISSING",)),
    ),
    CommandSpec(
        "wb", "execution-workspaces", "execution-workspace-integrate",
        "Integrate accepted commits from an execution workspace into a persistent member", "lifecycle",
        ContractBinding(
            kind="none",
            anchor="workspace_root",
            write_effect="integrates_execution_commits",
            preconditions=(
                "Pass the originating persistent member checkout recorded in execution provenance to --source-repository (not the execution worktree path)",
                "Pass the committed HEAD of the execution worktree to --expected-source-head and the current HEAD of --target-repository to --expected-target-head",
            ),
            error_codes=("WB_EXECUTION_GIT_IDENTITY_MISMATCH", "WB_EXECUTION_PROVENANCE_MISSING"),
        ),
    ),
    CommandSpec(
        "wb", "execution-workspaces", "execution-workspace-mark-terminal",
        "Mark an execution workspace binding as integrated, discarded, or retired", "lifecycle",
        ContractBinding(kind="none", anchor="runtime_root", write_effect="updates_execution_binding_status"),
    ),
    CommandSpec(
        "wb", "execution-workspaces", "execution-workspace-cleanup-owned",
        "Remove eligible terminal execution worktrees and owned branches (supports gated --discard-dirty)", "lifecycle",
        ContractBinding(
            kind="none",
            anchor="runtime_root",
            write_effect="removes_owned_execution_worktree",
            preconditions=(
                "--discard-dirty is strictly gated to lifecycle_status=='discarded' with released ownership; default dirty-worktree refusal stays enforced otherwise",
            ),
        ),
    ),
    CommandSpec(
        "wb", "execution-workspaces", "execution-workspace-doctor-stale",
        "Detect and optionally clean up stale execution workspaces", "diagnostic",
        ContractBinding(kind="none", anchor="runtime_root", write_effect="read_only_unless_cleanup"),
    ),
    CommandSpec(
        "wb", "execution-workspaces", "evaluation-identity-freeze",
        "Freeze canonical evaluation identity over an execution product tree", "lifecycle",
        ContractBinding(
            kind="work-bundle-schema",
            family="evaluation-result",
            schema_id="evaluation-result-v1",
            schema_relpath="references/assets/orchestration/contract/evaluation-result-v1.schema.json",
            anchor="workspace_root",
            write_effect="creates_frozen_evaluation_identity",
        ),
    ),
    CommandSpec(
        "wb", "execution-workspaces", "evaluation-identity-complete",
        "Record completed validation suite evidence for a frozen evaluation identity", "lifecycle",
        ContractBinding(
            kind="work-bundle-schema",
            family="evaluation-result",
            schema_id="evaluation-result-v1",
            schema_relpath="references/assets/orchestration/contract/evaluation-result-v1.schema.json",
            anchor="workspace_root",
            write_effect="updates_evaluation_identity_result",
        ),
    ),
    CommandSpec(
        "wb", "execution-workspaces", "evaluation-identity-transition",
        "Transition a frozen evaluation identity lifecycle state", "lifecycle",
        ContractBinding(
            kind="work-bundle-schema",
            family="evaluation-result",
            schema_id="evaluation-result-v1",
            schema_relpath="references/assets/orchestration/contract/evaluation-result-v1.schema.json",
            anchor="workspace_root",
            write_effect="transitions_evaluation_identity",
        ),
    ),

    # ==================== wb: rules-and-audit ====================
    CommandSpec(
        "wb", "rules-and-audit", "create-rules",
        "Create or sync indexed runtime rule files in toolkit, global, or project scope (blocks if legacy must/should rules need migration)", "write",
        ContractBinding(
            kind="none",
            anchor="selected_rule_store",
            write_effect="writes_rule_files_and_index",
            index_effect="updates_rule_index",
            preconditions=(
                "Pass positional <rules_root> OR --scope <toolkit|global|project> (never both)",
                "For --scope project, pass --workspace-root or --project-root pointing to the workspace container",
                "Migrate any legacy must/should rules with wb.py migrate-rules before syncing index.yaml",
            ),
            error_codes=("WB_RULES_LEGACY_MIGRATION_REQUIRED",),
        ),
    ),
    CommandSpec(
        "wb", "rules-and-audit", "migrate-rules",
        "Preview (--dry-run) or apply (--apply) rule vocabulary migration (must/should to mandatory/advisory) and index sync", "write",
        ContractBinding(
            kind="none",
            anchor="selected_rule_store",
            write_effect="read_only_unless_apply",
            index_effect="updates_rule_index_on_apply",
            preconditions=(
                "Pass positional <rules_root> OR --scope <toolkit|global|project> (never both)",
                "Defaults to read-only --dry-run preview; pass --apply to rewrite files and sync index.yaml",
                "For --scope project, pass --workspace-root or --project-root pointing to the workspace container",
            ),
        ),
    ),
    CommandSpec(
        "wb", "rules-and-audit", "validate-rules",
        "Validate rule indexes, front matter, required sections, and dependency closure", "diagnostic",
        ContractBinding(
            kind="none",
            anchor="selected_rule_store",
            write_effect="read_only",
            preconditions=(
                "Pass positional <rules_root> OR --scope <toolkit|global|project> (never both)",
                "For --scope project, pass --workspace-root or --project-root pointing to the workspace container",
            ),
        ),
    ),
    CommandSpec(
        "wb", "rules-and-audit", "instruction-audit",
        "Audit toolkit rules, skills, and references for word budgets, broken links, and discovery fixtures", "diagnostic",
        ContractBinding(kind="none", anchor="toolkit_root", write_effect="read_only"),
    ),

    # ==================== wb: credentials-and-defects ====================
    CommandSpec(
        "wb", "credentials-and-defects", "credential-list",
        "List non-secret workspace credential metadata or export optional metadata index", "read",
        ContractBinding(kind="none", anchor="workspace_root", write_effect="read_only_unless_export_index"),
    ),
    CommandSpec(
        "wb", "credentials-and-defects", "credential-set-operation",
        "Check and record authorized operation scope for a named workspace credential", "write",
        ContractBinding(kind="none", anchor="workspace_root", write_effect="updates_credential_operation_audit"),
    ),
    CommandSpec(
        "wb", "credentials-and-defects", "defect-ensure-store",
        "Ensure global ~/.work-bundle/defect store directories exist", "write",
        ContractBinding(kind="none", anchor="work_bundle_config_root", write_effect="ensures_defect_store_dirs"),
    ),
    CommandSpec(
        "wb", "credentials-and-defects", "defect-create-evidence",
        "Create a structured defect evidence record in the global defect store", "write",
        ContractBinding(kind="none", anchor="work_bundle_config_root", write_effect="creates_defect_evidence", index_effect="updates_defect_index"),
    ),
    CommandSpec(
        "wb", "credentials-and-defects", "defect-build-index",
        "Compute the derived defect evidence index without writing", "read",
        ContractBinding(kind="none", anchor="work_bundle_config_root", write_effect="read_only"),
    ),
    CommandSpec(
        "wb", "credentials-and-defects", "defect-write-index",
        "Rebuild and write the derived defect evidence index", "write",
        ContractBinding(kind="none", anchor="work_bundle_config_root", write_effect="writes_defect_index", index_effect="rebuilds_defect_index"),
    ),
    CommandSpec(
        "wb", "credentials-and-defects", "defect-archive-evidence",
        "Move a resolved defect evidence record to the archived store", "lifecycle",
        ContractBinding(kind="none", anchor="work_bundle_config_root", write_effect="archives_defect_evidence", index_effect="updates_defect_index"),
    ),
    CommandSpec(
        "wb", "credentials-and-defects", "defect-migrate-store",
        "Migrate legacy violation store layout into canonical defect store", "lifecycle",
        ContractBinding(kind="none", anchor="work_bundle_config_root", write_effect="migrates_defect_store", index_effect="rebuilds_defect_index"),
    ),

    # ==================== wb: perspectives ====================
    CommandSpec(
        "wb", "perspectives", "perspective-list",
        "List available bundled, user, and project perspective catalogs", "read",
        _infra_family("perspective-discovery", write_effect="read_only"),
    ),
    CommandSpec(
        "wb", "perspectives", "perspective-query",
        "Query perspective catalog leaves and metadata", "read",
        _infra_family("perspective-registry", write_effect="read_only"),
    ),
    CommandSpec(
        "wb", "perspectives", "perspective-write",
        "Write a validated perspective catalog document", "write",
        _infra_family("perspective-catalog", write_effect="writes_perspective_catalog"),
    ),
    CommandSpec(
        "wb", "perspectives", "perspective-update",
        "Update an existing perspective catalog document", "write",
        _infra_family("perspective-catalog", write_effect="updates_perspective_catalog"),
    ),
    CommandSpec(
        "wb", "perspectives", "perspective-adopt",
        "Adopt a perspective catalog selection for a workspace", "write",
        _infra_family("perspective-selection", write_effect="writes_perspective_selection"),
    ),
    CommandSpec(
        "wb", "perspectives", "perspective-replace",
        "Replace a workspace perspective catalog with a validated catalog", "write",
        _infra_family("perspective-catalog", write_effect="replaces_perspective_catalog"),
    ),
    CommandSpec(
        "wb", "perspectives", "perspective-export",
        "Export a perspective catalog to a target file", "write",
        _infra_family("perspective-catalog", write_effect="exports_perspective_catalog"),
    ),

    # ==================== wb: rules-and-audit (includes skill registry) ====================
    CommandSpec(
        "wb", "rules-and-audit", "inspect-skill",
        "Inspect an external SKILL.md file and summarize its front matter", "read",
        ContractBinding(kind="none", anchor="external_skill_path", write_effect="read_only"),
    ),
    CommandSpec(
        "wb", "rules-and-audit", "validate-registry-entry",
        "Validate an external skill registry entry snippet", "diagnostic",
        ContractBinding(kind="none", anchor="work_bundle_config_root", write_effect="read_only"),
    ),
    CommandSpec(
        "wb", "rules-and-audit", "register-skill",
        "Append a validated and confirmed external skill entry to the skill registry", "write",
        ContractBinding(kind="none", anchor="work_bundle_config_root", write_effect="updates_skill_registry",
                        preconditions=("Requires --confirmed", "Built-in WorkBundle skills are forbidden")),
    ),
    CommandSpec(
        "wb", "rules-and-audit", "merge-skill-hints",
        "Return merged external skill hints for the current workspace", "read",
        ContractBinding(kind="none", anchor="workspace_root", write_effect="read_only"),
        no_parser=True,
    ),

    # ==================== wb: workspace-setup (guide & doctor) / execution-workspaces (stage events) ====================
    CommandSpec(
        "wb", "workspace-setup", "guide",
        "Browse categorized CLI commands and deterministic contract/schema ASTs (supports --all and multiple targets)", "read",
        ContractBinding(kind="none", anchor="toolkit_root", write_effect="read_only"),
    ),
    CommandSpec(
        "wb", "workspace-setup", "doctor",
        "Run workspace structural health diagnostics (delegates v4 workspaces to doctor-workspace)", "diagnostic",
        ContractBinding(
            kind="none",
            anchor="workspace_root",
            write_effect="read_only",
            preconditions=("Pass positional <project_root> OR --workspace-root / --project-root",),
        ),
    ),
    CommandSpec(
        "wb", "workspace-setup", "render-doctor-report",
        "Render a Markdown workspace doctor diagnostic report", "diagnostic",
        ContractBinding(kind="none", anchor="project_root", write_effect="read_only"),
    ),
    CommandSpec(
        "wb", "execution-workspaces", "stage-event-append",
        "Append a schema-validated stage event record to the workspace event log", "write",
        ContractBinding(
            kind="work-bundle-schema",
            family="stage-event",
            schema_id="urn:work-bundle:orchestration:stage-event:v1",
            schema_relpath="references/assets/orchestration/contract/stage-event-v1.schema.json",
            anchor="workspace_root",
            write_effect="appends_stage_event",
        ),
    ),
    CommandSpec(
        "wb", "execution-workspaces", "stage-event-query",
        "Query recorded workspace stage events", "read",
        ContractBinding(
            kind="work-bundle-schema",
            family="stage-event",
            schema_id="urn:work-bundle:orchestration:stage-event:v1",
            schema_relpath="references/assets/orchestration/contract/stage-event-v1.schema.json",
            anchor="workspace_root",
            write_effect="read_only",
        ),
    ),
    CommandSpec(
        "wb", "execution-workspaces", "stage-event-export",
        "Export recorded workspace stage events", "write",
        ContractBinding(
            kind="work-bundle-schema",
            family="stage-event",
            schema_id="urn:work-bundle:orchestration:stage-event:v1",
            schema_relpath="references/assets/orchestration/contract/stage-event-v1.schema.json",
            anchor="workspace_root",
            write_effect="exports_stage_events",
        ),
    ),

    # ==================== orch: specifications-and-outlines ====================
    CommandSpec(
        "orch", "specifications-and-outlines", "write-spec",
        "Write or update a canonical specification artifact (specification-v4)", "write",
        _orch_family(
            "specification",
            write_effect="writes_canonical_specification",
            index_effect="updates_spec_index",
            structural_source="scaffolds:specification",
            preconditions=("--content-file (or '-' for stdin) must be valid YAML/JSON matching specification-v4 caller fields", "Must not supply script-owned structural fields"),
        ),
    ),
    CommandSpec(
        "orch", "specifications-and-outlines", "list-specs",
        "List indexed specifications with optional status filter", "read",
        _orch_family("specification", write_effect="read_only"),
    ),
    CommandSpec(
        "orch", "specifications-and-outlines", "set-spec-status",
        "Update specification qualification or archive status", "lifecycle",
        _orch_family("specification", write_effect="updates_specification_status", index_effect="updates_spec_index"),
    ),
    CommandSpec(
        "orch", "specifications-and-outlines", "index-specs",
        "Rebuild derived specification index from canonical files", "write",
        _orch_family("specification", write_effect="rebuilds_derived_index", index_effect="rebuilds_spec_index"),
    ),
    CommandSpec(
        "orch", "specifications-and-outlines", "write-outline",
        "Write or update an outline specification (outline-specification-v4)", "write",
        _orch_family(
            "outline-specification",
            write_effect="writes_canonical_outline",
            index_effect="updates_outline_index",
            structural_source="scaffolds:outline-specification",
            preconditions=("--content-file (or '-' for stdin) must supply canonical YAML outline semantic input without script-owned fields",),
        ),
    ),
    CommandSpec(
        "orch", "specifications-and-outlines", "read-outline",
        "Read a canonical outline specification by ID", "read",
        _orch_family("outline-specification", write_effect="read_only"),
    ),
    CommandSpec(
        "orch", "specifications-and-outlines", "list-outlines",
        "List indexed outline specifications", "read",
        _orch_family("outline-specification", write_effect="read_only"),
    ),
    CommandSpec(
        "orch", "specifications-and-outlines", "set-outline-status",
        "Update outline specification qualification status", "lifecycle",
        _orch_family("outline-specification", write_effect="updates_outline_status", index_effect="updates_outline_index"),
    ),
    CommandSpec(
        "orch", "specifications-and-outlines", "index-outlines",
        "Rebuild derived outline specification index", "write",
        _orch_family("outline-specification", write_effect="rebuilds_derived_index", index_effect="rebuilds_outline_index"),
    ),
    CommandSpec(
        "orch", "specifications-and-outlines", "settle-lightweight-stage",
        "Record a settled lightweight stage outcome in its outline row", "lifecycle",
        _orch_family(
            "outline-specification",
            write_effect="updates_outline_stage_outcome",
            index_effect="updates_outline_index",
            preconditions=(
                "--content-file accepts ONLY {outcome: accepted|stopped, reason: null|<string>, closure: {summary, delivery, validation_outcomes, knowledge_disposition}}",
                "When outcome=accepted, reason must be null; when outcome=stopped, reason must be a non-empty string",
            ),
        ),
    ),
    CommandSpec(
        "orch", "specifications-and-outlines", "finalize-outline",
        "Archive the exact descendants of a controller-closed outline", "lifecycle",
        _orch_family("outline-specification", write_effect="archives_outline_and_descendants", index_effect="updates_orchestration_indexes"),
    ),
    CommandSpec(
        "orch", "specifications-and-outlines", "write-doc",
        "Write a reader-facing document under .work-bundle/orchestration/docs/", "write",
        ContractBinding(kind="none", anchor="workspace_root", write_effect="writes_orchestration_document"),
    ),

    # ==================== orch: plans-and-tasks ====================
    CommandSpec(
        "orch", "plans-and-tasks", "write-plan",
        "Write or update a canonical root implementation plan (plan-v2)", "write",
        _orch_family(
            "root-plan",
            write_effect="writes_canonical_root_plan",
            index_effect="updates_plan_index",
            structural_source="scaffolds:root-plan",
            preconditions=("--source-spec-id must reference an active verified specification", "Must not supply script-owned structural fields"),
        ),
    ),
    CommandSpec(
        "orch", "plans-and-tasks", "list-plans",
        "List indexed plans, phases, and tasks", "read",
        _orch_family("root-plan", write_effect="read_only"),
    ),
    CommandSpec(
        "orch", "plans-and-tasks", "set-plan-status",
        "Update qualification status or archive an explicitly superseded plan", "lifecycle",
        _orch_family("root-plan", write_effect="updates_plan_status", index_effect="updates_plan_index"),
    ),
    CommandSpec(
        "orch", "plans-and-tasks", "index-plans",
        "Rebuild derived root-plan, phase, and task indexes", "write",
        _orch_family("root-plan", write_effect="rebuilds_derived_index", index_effect="rebuilds_plan_phase_task_indexes"),
    ),
    CommandSpec(
        "orch", "plans-and-tasks", "write-phase",
        "Write or update a canonical phase record under an active plan (phase-v4)", "write",
        _orch_family(
            "phase",
            write_effect="writes_canonical_phase",
            index_effect="updates_phase_index",
            structural_source="scaffolds:phase",
            preconditions=("--plan-id must reference an active root plan", "Must not supply script-owned structural fields"),
        ),
    ),
    CommandSpec(
        "orch", "plans-and-tasks", "write-task",
        "Write a canonical task record under an active phase (task-v6)", "write",
        _orch_family(
            "task",
            write_effect="writes_canonical_task",
            index_effect="updates_task_index",
            structural_source="scaffolds:task",
            preconditions=("--plan-id and --phase-id must reference active canonical parents", "Must not supply script-owned structural fields"),
        ),
    ),
    CommandSpec(
        "orch", "plans-and-tasks", "amend-task",
        "Amend an existing canonical task record in place (task-v6)", "write",
        _orch_family(
            "task",
            write_effect="amends_canonical_task",
            index_effect="updates_task_index",
            structural_source="scaffolds:task",
            preconditions=("Target task must already exist under active plan/phase", "Must not supply script-owned structural fields"),
        ),
    ),
    CommandSpec(
        "orch", "plans-and-tasks", "validate-plan",
        "Run read-only draft-usable static admission and bounded advisory observations for an active plan", "diagnostic",
        _orch_family(
            "root-plan",
            write_effect="read_only",
            preconditions=(
                "--plan-id must reference an active canonical root plan (draft or verified)",
                "Exits non-zero on hard admission errors; exits 0 with advisory observations only",
                "Portable target_files validation reads .work-bundle/project.yaml only (zero device_bindings or CodeGraph reads)",
            ),
        ),
    ),
    CommandSpec(
        "orch", "plans-and-tasks", "write-task-plan",
        "Write or repair a retained lightweight task plan (task-plan-v4)", "write",
        _orch_family(
            "task-plan",
            write_effect="writes_canonical_task_plan",
            index_effect="updates_task_plan_index",
            structural_source="scaffolds:task-plan",
            preconditions=("Must not supply script-owned structural fields",),
        ),
    ),
    CommandSpec(
        "orch", "plans-and-tasks", "read-task-plan",
        "Read one canonical lightweight task plan across active/archived locations", "read",
        _orch_family("task-plan", write_effect="read_only"),
    ),
    CommandSpec(
        "orch", "plans-and-tasks", "list-task-plans",
        "List canonical lightweight task plans", "read",
        _orch_family("task-plan", write_effect="read_only"),
    ),
    CommandSpec(
        "orch", "plans-and-tasks", "archive-task-plan",
        "Archive an exact terminal canonical lightweight task plan", "lifecycle",
        _orch_family("task-plan", write_effect="archives_task_plan", index_effect="updates_task_plan_index"),
    ),
    CommandSpec(
        "orch", "plans-and-tasks", "migrate-task-plans",
        "Preview or apply a caller-classified registered-fleet task-plan migration batch (task-plan-migration-v2)", "lifecycle",
        ContractBinding(
            kind="orchestration-standalone",
            family="task-plan-migration",
            schema_id="task-plan-migration-v2",
            schema_relpath="references/assets/orchestration/contract/task-plan-migration-v2.schema.json",
            anchor="workspace_root",
            write_effect="migrates_task_plan_records",
            index_effect="updates_task_plan_index",
            preconditions=("Requires --all-registered and (--dry-run or --apply)",),
        ),
    ),
    CommandSpec(
        "orch", "plans-and-tasks", "scaffold",
        "Print read-only semantic input shell and resolved authority context for a supported family", "read",
        ContractBinding(
            kind="scaffold-index",
            family="scaffold",
            anchor="workspace_root",
            write_effect="read_only",
            index_effect="none",
            preconditions=(
                "--family must be one of scaffolds.SUPPORTED_FAMILIES (including semantic-model-v2)",
                "Use --phase-id / --task-id (NOT --id) for phase-* and task-* families",
                "Pass --outline-id and --stage-id for specification-v4 or task-plan-v4 outline stage hydration",
                "Pass --source-spec-id for plan-*, --plan-id for phase/task/result/review families, and repeatable --source-node-id for task-v6 flowchart derivation",
                "Never mutates workspace files",
            ),
        ),
    ),

    # ==================== orch: execution-and-review ====================
    CommandSpec(
        "orch", "execution-and-review", "ready-wave",
        "Emit read-only advisory ready-wave scheduling observations for an active plan", "read",
        _orch_family(
            "root-plan",
            write_effect="read_only",
            preconditions=(
                "--plan-id must reference an active canonical root plan",
                "Advisory only: emits ready, blocked, accepted, and write-scope-conflict observations without mutating workspace state or vetoing dispatch",
            ),
        ),
    ),
    CommandSpec(
        "orch", "execution-and-review", "build-task-brief",
        "Compile a deterministic execution brief for an active task", "read",
        _orch_family(
            "task",
            write_effect="read_only",
            preconditions=(
                "Pass --task <path-to-canonical-task.yaml> OR both --plan-id <plan-id> and --task-id <task-id>",
            ),
        ),
    ),
    CommandSpec(
        "orch", "execution-and-review", "set-task-progress",
        "Record advisory runtime task progress (in-progress, completed, blocked, planned) without mutating canonical task files", "write",
        ContractBinding(
            kind="none",
            anchor="workspace_root",
            write_effect="updates_runtime_task_progress",
            index_effect="none",
            preconditions=(
                "Requires active --plan-id, --task-id, and --state (planned|in-progress|completed|blocked)",
                "Writes gitignored runtime task-progress.json only; advisory progress signal and never an acceptance gate",
            ),
        ),
    ),
    CommandSpec(
        "orch", "execution-and-review", "renew-task-execution-binding",
        "Renew controller-authorized task execution ownership binding", "lifecycle",
        _orch_family("task", write_effect="updates_task_execution_binding",
                     preconditions=("Requires --controller-authorized and explicit --write-scope",)),
    ),
    CommandSpec(
        "orch", "execution-and-review", "force-retire-task-binding",
        "Controller-authorized force-retire of a crashed task execution binding", "lifecycle",
        _orch_family(
            "task",
            write_effect="force_retires_task_execution_binding",
            preconditions=(
                "Requires --controller-authorized and a non-empty --reason",
                "Syncs completion-provenance-v1.json and execution-binding.json to state='released' with an audit entry in ownership.history",
            ),
        ),
    ),
    CommandSpec(
        "orch", "execution-and-review", "write-executor-result",
        "Record a factual executor result for a task (executor-result-v2)", "write",
        _orch_family(
            "executor-result",
            write_effect="writes_canonical_executor_result",
            index_effect="updates_executor_result_index",
            structural_source="scaffolds:executor-result",
            preconditions=("--id must match ^result-[a-z0-9][a-z0-9-]*$", "Must not supply script-owned structural fields"),
        ),
    ),
    CommandSpec(
        "orch", "execution-and-review", "list-executor-results",
        "List indexed executor results", "read",
        _orch_family("executor-result", write_effect="read_only"),
    ),
    CommandSpec(
        "orch", "execution-and-review", "transition-executor-result",
        "Move an executor result across lifecycle states (active -> reviewed/superseded/archived)", "lifecycle",
        _orch_family("executor-result", write_effect="transitions_executor_result", index_effect="updates_executor_result_index"),
    ),
    CommandSpec(
        "orch", "execution-and-review", "index-executor-results",
        "Rebuild derived executor-result index", "write",
        _orch_family("executor-result", write_effect="rebuilds_derived_index", index_effect="rebuilds_executor_result_index"),
    ),
    CommandSpec(
        "orch", "execution-and-review", "build-implementation-review-candidate",
        "Compute deterministic commit or worktree review target manifest and sha256", "read",
        _orch_family(
            "implementation-review",
            write_effect="read_only",
            preconditions=(
                "Use --candidate-commit with --kind commit or --base-commit with --kind worktree",
                "In commit mode, deleted paths are verified only against the immediate parent(s) of --candidate-commit; pass --diff-filter=ACMR to git diff when collecting --changed-path entries for multi-commit integrated manifests (or per-task worktree manifests for earlier deletions)",
            ),
        ),
    ),
    CommandSpec(
        "orch", "execution-and-review", "write-implementation-review",
        "Record an independent implementation review (implementation-review-v4)", "write",
        _orch_family(
            "implementation-review",
            write_effect="writes_canonical_implementation_review",
            index_effect="updates_implementation_review_index",
            structural_source="scaffolds:implementation-review",
            preconditions=("--id must match ^review-[a-z0-9][a-z0-9-]*$", "--source-root must point to reviewed repository checkout"),
        ),
    ),
    CommandSpec(
        "orch", "execution-and-review", "list-implementation-reviews",
        "List indexed implementation reviews", "read",
        _orch_family("implementation-review", write_effect="read_only"),
    ),
    CommandSpec(
        "orch", "execution-and-review", "transition-implementation-review",
        "Supersede a stale implementation review (active -> superseded; direct archival refused)", "lifecycle",
        _orch_family("implementation-review", write_effect="transitions_implementation_review", index_effect="updates_implementation_review_index"),
    ),
    CommandSpec(
        "orch", "execution-and-review", "write-accepted-task-result",
        "Record controller acceptance for a reviewed task (accepted-task-result-v4)", "write",
        _orch_family(
            "accepted-task-result",
            write_effect="writes_canonical_accepted_task_result",
            index_effect="updates_accepted_task_result_index",
            structural_source="scaffolds:accepted-task-result",
            preconditions=("--id must match ^accepted-[a-z0-9][a-z0-9-]*$", "Must not supply script-owned structural fields"),
        ),
    ),
    CommandSpec(
        "orch", "execution-and-review", "list-accepted-task-results",
        "List indexed accepted task results", "read",
        _orch_family("accepted-task-result", write_effect="read_only"),
    ),
    CommandSpec(
        "orch", "execution-and-review", "transition-accepted-task-result",
        "Supersede an obsolete accepted task result (active -> superseded; direct archival refused)", "lifecycle",
        _orch_family("accepted-task-result", write_effect="transitions_accepted_task_result", index_effect="updates_accepted_task_result_index"),
    ),
    CommandSpec(
        "orch", "execution-and-review", "write-final-workflow-review",
        "Record final workflow review before plan closure (final-workflow-review-v3)", "write",
        _orch_family(
            "final-workflow-review",
            write_effect="writes_canonical_final_workflow_review",
            index_effect="updates_final_workflow_review_index",
            structural_source="scaffolds:final-workflow-review",
            preconditions=("--id must match ^final-[a-z0-9][a-z0-9-]*$", "Must not supply script-owned structural fields"),
        ),
    ),
    CommandSpec(
        "orch", "execution-and-review", "list-final-workflow-reviews",
        "List indexed final workflow reviews", "read",
        _orch_family("final-workflow-review", write_effect="read_only"),
    ),
    CommandSpec(
        "orch", "execution-and-review", "finalize-reviewed-plan",
        "Release a settled stage or archive an eligible standalone specification, plan, and evidence", "lifecycle",
        _orch_family("final-workflow-review", write_effect="finalizes_and_archives_plan_tree", index_effect="updates_orchestration_indexes"),
    ),

    # ==================== orch: specifications-and-outlines (semantic models & flows) ====================
    CommandSpec(
        "orch", "specifications-and-outlines", "write-semantic-model",
        "Write a canonical semantic model artifact (semantic-model-v2)", "write",
        _orch_family(
            "semantic-model",
            write_effect="writes_canonical_semantic_model",
            index_effect="updates_semantic_model_index",
            structural_source="semantic_models",
            preconditions=(
                "Must not supply script-owned structural fields",
                "Workspace semantic models describe current authored architecture; semantic_state=proposed is forbidden (use specification business_flow for proposed overlays)",
            ),
        ),
    ),
    CommandSpec(
        "orch", "specifications-and-outlines", "list-semantic-models",
        "List indexed workspace semantic models", "read",
        _orch_family("semantic-model", write_effect="read_only"),
    ),
    CommandSpec(
        "orch", "specifications-and-outlines", "amend-semantic-model",
        "Apply a partial amendment to a semantic-model-v2 artifact guarded by --expected-digest", "write",
        ContractBinding(
            kind="semantic-model-amendment",
            family="semantic-model",
            anchor="workspace_root",
            write_effect="amends_canonical_semantic_model",
            index_effect="updates_semantic_model_index",
            structural_source="semantic_models",
            preconditions=(
                "Requires --expected-digest matching current canonical bytes",
                "Pass only partial amendment keys (nodes, relations, remove_node_ids, remove_relation_ids, title, summary, basis, context); partitions and relations_present are rejected with semantic.structural-override",
                "Workspace semantic models describe current authored architecture; semantic_state=proposed is forbidden (use specification business_flow for proposed overlays)",
            ),
            error_codes=(
                "semantic.structural-override",
                "semantic.scope",
                "semantic.not-found",
                "semantic.source-changed",
                "semantic.duplicate-id",
            ),
        ),
    ),
    CommandSpec(
        "orch", "specifications-and-outlines", "migrate-semantic-model",
        "Preview or migrate a v1 semantic model to semantic-model-v2", "lifecycle",
        _orch_family("semantic-model", write_effect="migrates_semantic_model_v2", index_effect="updates_semantic_model_index",
                     preconditions=("Requires --dry-run or --apply",)),
    ),
    CommandSpec(
        "orch", "specifications-and-outlines", "index-semantic-model",
        "Build or rebuild the graph index for a semantic model", "write",
        _orch_family("semantic-model", write_effect="rebuilds_derived_index", index_effect="updates_semantic_model_index"),
    ),
    CommandSpec(
        "orch", "specifications-and-outlines", "read-semantic-model",
        "Read a bounded semantic projection of a semantic model", "read",
        ContractBinding(
            kind="orchestration-standalone",
            family="semantic-projection",
            schema_id="semantic-projection-v2",
            schema_relpath="references/assets/orchestration/contract/semantic-projection-v2.schema.json",
            anchor="workspace_root",
            write_effect="read_only",
            preconditions=(
                "Use --scope (NOT --operation): roots, children, neighbors, detail, or subtree",
                "--node-id is required for children/neighbors/detail/subtree and forbidden for roots",
            ),
        ),
    ),
    CommandSpec(
        "orch", "specifications-and-outlines", "read-spec-flow",
        "Read a bounded business/implementation flow projection of a specification", "read",
        ContractBinding(
            kind="orchestration-standalone",
            family="semantic-projection",
            schema_id="semantic-projection-v2",
            schema_relpath="references/assets/orchestration/contract/semantic-projection-v2.schema.json",
            anchor="workspace_root",
            write_effect="read_only",
            preconditions=(
                "--view (business|implementation) is REQUIRED for all scopes except --scope node-view",
                "Use --scope (NOT --operation): roots, children, neighbors, detail, subtree, task-links, resolve-link, node-view",
                "--node-id is required for all scopes except roots (and forbidden for roots); --link-id is required only for resolve-link",
            ),
        ),
    ),
    CommandSpec(
        "orch", "specifications-and-outlines", "convert-flow-artifacts",
        "Convert explicitly selected legacy records using caller-authored semantic mappings", "lifecycle",
        ContractBinding(kind="none", anchor="workspace_root", write_effect="converts_selected_flow_artifacts",
                        index_effect="updates_orchestration_indexes",
                        preconditions=("Requires --dry-run or --apply",)),
    ),

    # ==================== orch: planning-and-sprints ====================
    CommandSpec(
        "orch", "planning-and-sprints", "write-agenda",
        "Write or update an agenda record (agenda-v1)", "write",
        _orch_family("agenda", write_effect="writes_canonical_agenda", index_effect="updates_agenda_index", structural_source="scaffolds:agenda"),
    ),
    CommandSpec(
        "orch", "planning-and-sprints", "get-agenda",
        "Read one agenda record by ID", "read",
        _orch_family("agenda", write_effect="read_only"),
    ),
    CommandSpec(
        "orch", "planning-and-sprints", "list-agendas",
        "List agenda records with optional filters", "read",
        _orch_family("agenda", write_effect="read_only"),
    ),
    CommandSpec(
        "orch", "planning-and-sprints", "archive-agenda",
        "Archive an agenda record guarded by --expected-digest", "lifecycle",
        _orch_family("agenda", write_effect="archives_agenda", index_effect="updates_agenda_index"),
    ),
    CommandSpec(
        "orch", "planning-and-sprints", "index-agendas",
        "Rebuild derived agenda index", "write",
        _orch_family("agenda", write_effect="rebuilds_derived_index", index_effect="rebuilds_agenda_index"),
    ),
    CommandSpec(
        "orch", "planning-and-sprints", "write-sprint",
        "Write or update a sprint record (sprint-v1)", "write",
        _orch_family("sprint", write_effect="writes_canonical_sprint", index_effect="updates_sprint_index", structural_source="scaffolds:sprint"),
    ),
    CommandSpec(
        "orch", "planning-and-sprints", "get-sprint",
        "Read one sprint record by ID", "read",
        _orch_family("sprint", write_effect="read_only"),
    ),
    CommandSpec(
        "orch", "planning-and-sprints", "list-sprints",
        "List sprint records with optional filters", "read",
        _orch_family("sprint", write_effect="read_only"),
    ),
    CommandSpec(
        "orch", "planning-and-sprints", "archive-sprint",
        "Archive a sprint record guarded by --expected-digest", "lifecycle",
        _orch_family("sprint", write_effect="archives_sprint", index_effect="updates_sprint_index"),
    ),
    CommandSpec(
        "orch", "planning-and-sprints", "index-sprints",
        "Rebuild derived sprint index", "write",
        _orch_family("sprint", write_effect="rebuilds_derived_index", index_effect="rebuilds_sprint_index"),
    ),
    CommandSpec(
        "orch", "planning-and-sprints", "sprint-policy",
        "Read effective optional sprint availability without opening history", "read",
        _infra_family("sprint-settings", write_effect="read_only"),
    ),
    CommandSpec(
        "orch", "planning-and-sprints", "append-sprint-entry",
        "Append an authored sprint-history annotation entry (sprint-entry-v1)", "write",
        ContractBinding(
            kind="orchestration-standalone",
            family="sprint-entry",
            schema_id="sprint-entry-v1",
            schema_relpath="references/assets/orchestration/contract/sprint-entry-v1.schema.json",
            anchor="workspace_root",
            write_effect="appends_disposable_sprint_history_entry",
            structural_source="sprint_history",
            preconditions=("--content-file must omit script-owned fields (id, recorded_at, schema_version, workspace_id)",),
            error_codes=("sprint-history.input", "sprint-history.limit"),
        ),
    ),
    CommandSpec(
        "orch", "planning-and-sprints", "list-sprint-entries",
        "Read bounded retained sprint history entries", "read",
        ContractBinding(
            kind="orchestration-standalone",
            family="sprint-entry",
            schema_id="sprint-entry-v1",
            schema_relpath="references/assets/orchestration/contract/sprint-entry-v1.schema.json",
            anchor="workspace_root",
            write_effect="read_only",
        ),
    ),
    CommandSpec(
        "orch", "planning-and-sprints", "clear-sprint-history",
        "Preview or explicitly clear selected disposable sprint history", "lifecycle",
        ContractBinding(kind="none", anchor="workspace_root", write_effect="clears_selected_sprint_history",
                        preconditions=("Requires exactly one of --sprint-id, --target-file, or --workspace",)),
    ),
    CommandSpec(
        "orch", "planning-and-sprints", "migrate-watchpoints",
        "Preview or apply an explicitly selected watchpoint-to-agenda migration request", "lifecycle",
        ContractBinding(
            kind="orchestration-standalone",
            family="watchpoint-migration-request",
            schema_id="watchpoint-migration-request-v1",
            schema_relpath="references/assets/orchestration/contract/watchpoint-migration-request-v1.schema.json",
            anchor="workspace_root",
            write_effect="migrates_selected_watchpoints_to_agendas",
            index_effect="updates_agenda_index",
            preconditions=("--request-file must satisfy watchpoint-migration-request-v1",),
        ),
    ),

    # ==================== orch: diagnostics-and-state ====================
    CommandSpec(
        "orch", "diagnostics-and-state", "guide",
        "Browse categorized orchestration CLI commands and deterministic contract/schema ASTs", "read",
        ContractBinding(kind="none", anchor="toolkit_root", write_effect="read_only"),
    ),
    CommandSpec(
        "orch", "diagnostics-and-state", "init",
        "Ensure orchestration workspace store directories exist", "write",
        ContractBinding(kind="none", anchor="workspace_root", write_effect="ensures_orchestration_directories"),
    ),
    CommandSpec(
        "orch", "diagnostics-and-state", "catalog-info",
        "Emit active orchestration catalog pointer, schema version, and family summary from active-catalog.json", "read",
        ContractBinding(kind="none", anchor="toolkit_root", write_effect="read_only"),
    ),
    CommandSpec(
        "orch", "diagnostics-and-state", "doctor",
        "Audit static toolkit contracts and strictly read-only workspace orchestration health (supports --json)", "diagnostic",
        ContractBinding(
            kind="none",
            anchor="workspace_root",
            write_effect="read_only",
            preconditions=(
                "Runs static toolkit checks always; when a workspace resolves via args or cwd, runs strictly read-only schema, index-parity, canonical_graph, empty-active-dir, and terminal-active-agenda checks",
            ),
        ),
    ),
    CommandSpec(
        "orch", "diagnostics-and-state", "state",
        "Summarize active and archived orchestration artifacts", "read",
        ContractBinding(kind="none", anchor="workspace_root", write_effect="read_only"),
    ),
    CommandSpec(
        "orch", "diagnostics-and-state", "next-action-candidates",
        "List deterministic factual workflow state candidates without choosing next work", "read",
        ContractBinding(kind="none", anchor="workspace_root", write_effect="read_only"),
    ),
    CommandSpec(
        "orch", "diagnostics-and-state", "git-status",
        "Inspect Git working tree status of the workspace and source members", "read",
        ContractBinding(kind="none", anchor="workspace_root", write_effect="read_only"),
    ),
    CommandSpec(
        "orch", "diagnostics-and-state", "repository-preflight",
        "Observe repository branches, HEAD commits, dirty files, and baseline drift", "diagnostic",
        ContractBinding(kind="none", anchor="workspace_root", write_effect="read_only"),
    ),
    CommandSpec(
        "orch", "diagnostics-and-state", "related",
        "Read exact canonical artifact relationships, lifecycle state, and unresolved references", "read",
        ContractBinding(kind="none", anchor="workspace_root", write_effect="read_only"),
    ),
    CommandSpec(
        "orch", "diagnostics-and-state", "execution-inventory",
        "Observe selected native execution records without changing workspace state", "read",
        ContractBinding(kind="none", anchor="workspace_root", write_effect="read_only"),
    ),
    CommandSpec(
        "orch", "diagnostics-and-state", "plan-execution-status",
        "Observe bounded plan and task lifecycle/execution status without mutating workspace state", "read",
        ContractBinding(
            kind="work-bundle-schema",
            family="plan-execution-status",
            schema_id="urn:work-bundle:plan-execution-status:v1",
            schema_relpath="references/plan-execution-status-v1.schema.json",
            anchor="workspace_root",
            write_effect="read_only",
        ),
    ),

    # ==================== ks: knowledge-retrieval ====================
    CommandSpec(
        "ks", "knowledge-retrieval", "query",
        "Retrieve candidate durable project notes using hybrid lexical/vector search", "read",
        ContractBinding(
            kind="none",
            anchor="knowledge_root",
            write_effect="read_only",
            preconditions=(
                "--project is optional when --workspace-root, --project-root, --knowledge-root, or cwd resolves a canonical workspace",
                "Use --limit <N> (NOT --top-k) to bound candidate count",
            ),
        ),
    ),
    CommandSpec(
        "ks", "knowledge-retrieval", "list-questions",
        "List open questions in the knowledge store", "read",
        ContractBinding(kind="none", anchor="knowledge_root", write_effect="read_only"),
    ),
    CommandSpec(
        "ks", "knowledge-retrieval", "match-questions",
        "Match text against open-question trigger terms", "read",
        ContractBinding(kind="none", anchor="knowledge_root", write_effect="read_only"),
    ),
    CommandSpec(
        "ks", "knowledge-retrieval", "breakdown-design",
        "Extract deterministic heading/bullet points mapped to perspective catalog leaves", "read",
        ContractBinding(kind="none", anchor="knowledge_root", write_effect="read_only"),
    ),
    CommandSpec(
        "ks", "knowledge-retrieval", "resolve",
        "Resolve the active project slug and workspace anchor from selectors or cwd", "read",
        ContractBinding(kind="none", anchor="workspace_root", write_effect="read_only"),
    ),
    CommandSpec(
        "ks", "knowledge-retrieval", "language-policy",
        "Read effective knowledge language policy and index compatibility without mutating files", "read",
        _infra_family("knowledge-settings", write_effect="read_only"),
    ),

    # ==================== ks: knowledge-mutation ====================
    CommandSpec(
        "ks", "knowledge-mutation", "write-note",
        "Apply one declared durable note create/update/lifecycle request file (note-contract-v3)", "write",
        ContractBinding(
            kind="ks-mutation",
            family="note-contract-v3",
            schema_id="note-contract-v3",
            schema_relpath="references/assets/keep-summarizing/contract/note-contract-v3.schema.json",
            anchor="knowledge_root",
            write_effect="mutates_canonical_knowledge_note",
            index_effect="rebuilds_knowledge_indexes_and_vectors",
            preconditions=(
                "--request-file must be YAML/JSON containing exact REQUEST_FIELDS",
                "expected_digest must be null for effect=create, or sha256:<hex> of canonical bytes otherwise",
                "record must satisfy note-contract-v3 with schema_version=3",
            ),
            error_codes=(
                "KS_INVALID_REQUEST", "KS_INVALID_PATH", "KS_INVALID_RECORD",
                "KS_INVALID_LINK", "KS_INVALID_TRANSITION", "KS_IDENTITY_CONFLICT",
                "KS_COLLISION", "KS_RECORD_NOT_FOUND", "KS_STALE_DIGEST", "KS_PROJECTION_STALE",
            ),
        ),
    ),
    CommandSpec(
        "ks", "knowledge-mutation", "mutate-knowledge",
        "Execute one declared knowledge record transaction from --request-file (note-contract-v3)", "write",
        ContractBinding(
            kind="ks-mutation",
            family="note-contract-v3",
            schema_id="note-contract-v3",
            schema_relpath="references/assets/keep-summarizing/contract/note-contract-v3.schema.json",
            anchor="knowledge_root",
            write_effect="mutates_canonical_knowledge_note",
            index_effect="rebuilds_knowledge_indexes_and_vectors",
            preconditions=(
                "--request-file must be YAML/JSON containing exact REQUEST_FIELDS",
                "expected_digest must be null for effect=create, or sha256:<hex> of canonical bytes otherwise",
                "record must satisfy note-contract-v3 with schema_version=3",
            ),
            error_codes=(
                "KS_INVALID_REQUEST", "KS_INVALID_PATH", "KS_INVALID_RECORD",
                "KS_INVALID_LINK", "KS_INVALID_TRANSITION", "KS_IDENTITY_CONFLICT",
                "KS_COLLISION", "KS_RECORD_NOT_FOUND", "KS_STALE_DIGEST", "KS_PROJECTION_STALE",
            ),
        ),
    ),
    CommandSpec(
        "ks", "knowledge-mutation", "migrate-references",
        "Convert legacy evidence references in explicitly selected canonical note(s) to v3", "lifecycle",
        ContractBinding(
            kind="ks-mutation",
            family="note-contract-v3",
            schema_id="note-contract-v3",
            schema_relpath="references/assets/keep-summarizing/contract/note-contract-v3.schema.json",
            anchor="knowledge_root",
            write_effect="migrates_note_references_to_v3",
            index_effect="rebuilds_knowledge_indexes_and_vectors",
            preconditions=(
                "Select one note with --note <path> --expected-digest <sha256>, or batch via --notes <path>... or --all",
                "Strict fail-closed per note by default; pass --allow-partial to convert resolvable entries while reporting unresolved diagnostics",
            ),
            error_codes=(
                "KS_INVALID_PATH", "KS_STALE_DIGEST", "KS_INVALID_RECORD",
                "KS_REFERENCE_SHAPE", "KS_REFERENCE_EXTERNAL_URL", "KS_REFERENCE_UNRESOLVED",
            ),
        ),
    ),
    CommandSpec(
        "ks", "knowledge-mutation", "relocate-perspectives",
        "Apply explicitly selected note perspective moves and declared reference updates", "lifecycle",
        ContractBinding(
            kind="none",
            anchor="knowledge_root",
            write_effect="relocates_notes_and_updates_references",
            index_effect="rebuilds_knowledge_indexes_and_vectors",
            preconditions=("--request-file must declare exact moves and expected digests",),
        ),
    ),

    # ==================== ks: knowledge-maintenance ====================
    CommandSpec(
        "ks", "knowledge-maintenance", "guide",
        "Browse categorized knowledge CLI commands and deterministic contract/schema ASTs", "read",
        ContractBinding(kind="none", anchor="toolkit_root", write_effect="read_only"),
    ),
    CommandSpec(
        "ks", "knowledge-maintenance", "init",
        "Initialize a project knowledge store under .work-bundle/knowledge", "write",
        ContractBinding(kind="none", anchor="knowledge_root", write_effect="initializes_knowledge_store"),
    ),
    CommandSpec(
        "ks", "knowledge-maintenance", "index",
        "Rebuild derived lexical and vector knowledge indexes from canonical notes", "write",
        ContractBinding(kind="none", anchor="knowledge_root", write_effect="rebuilds_derived_index", index_effect="rebuilds_knowledge_indexes_and_vectors"),
    ),
    CommandSpec(
        "ks", "knowledge-maintenance", "index-open-questions",
        "Rebuild derived open-questions index from canonical question files", "write",
        ContractBinding(kind="none", anchor="knowledge_root", write_effect="rebuilds_derived_index", index_effect="rebuilds_open_questions_index"),
    ),
    CommandSpec(
        "ks", "knowledge-maintenance", "doctor",
        "Run read-only knowledge store boundary, schema, and reference diagnostics", "diagnostic",
        ContractBinding(kind="none", anchor="knowledge_root", write_effect="read_only"),
    ),
    CommandSpec(
        "ks", "knowledge-maintenance", "git",
        "Run a scoped Git command inside the standalone knowledge repository", "write",
        ContractBinding(kind="none", anchor="knowledge_root", write_effect="scoped_knowledge_git_operation"),
    ),

    # ==================== ks: knowledge-maintenance (includes project registry) ====================
    CommandSpec(
        "ks", "knowledge-maintenance", "register-project",
        "Register a project slug and knowledge root in the global registry", "write",
        _infra_family("project-registry", anchor="work_bundle_config_root", write_effect="upserts_project_registry_entry", index_effect="updates_project_registry"),
    ),
    CommandSpec(
        "ks", "knowledge-maintenance", "unregister-project",
        "Remove a project slug from the global registry", "lifecycle",
        _infra_family("project-registry", anchor="work_bundle_config_root", write_effect="removes_project_registry_entry", index_effect="updates_project_registry"),
    ),
    CommandSpec(
        "ks", "knowledge-maintenance", "list-projects",
        "List registered projects in the global project registry", "read",
        _infra_family("project-registry", anchor="work_bundle_config_root", write_effect="read_only"),
    ),
    CommandSpec(
        "ks", "knowledge-maintenance", "registry-doctor",
        "Diagnose global project registry health and binding consistency", "diagnostic",
        _infra_family("project-registry", anchor="work_bundle_config_root", write_effect="read_only"),
    ),

    # ==================== remote: setup-and-targets ====================
    CommandSpec(
        "remote", "setup-and-targets", "machine-add",
        "Register or update a reusable SSH machine definition in machines.yaml", "write",
        _remote_schema(
            "remote-machines",
            "machines-v1",
            write_effect="writes_remote_machines_registry",
            error_codes=("INVALID_MACHINE_SPEC", "INVALID_SSH_ALIAS", "MACHINE_EXISTS"),
        ),
    ),
    CommandSpec(
        "remote", "setup-and-targets", "machine-list",
        "List registered SSH machines from device-local machines.yaml", "read",
        _remote_schema("remote-machines", "machines-v1", write_effect="read_only"),
    ),
    CommandSpec(
        "remote", "setup-and-targets", "machine-show",
        "Inspect one registered SSH machine entry and cached probe metadata", "read",
        _remote_schema(
            "remote-machines",
            "machines-v1",
            write_effect="read_only",
            error_codes=("MACHINE_NOT_FOUND",),
        ),
    ),
    CommandSpec(
        "remote", "setup-and-targets", "machine-probe",
        "Probe remote machine OS/tool capabilities over SSH and cache in machines.yaml", "diagnostic",
        _remote_schema(
            "remote-machines",
            "machines-v1",
            write_effect="updates_machine_probe_cache",
            error_codes=("MACHINE_NOT_FOUND", "SSH_KEYCHAIN_LOAD_FAILED", "SSH_EXEC_FAILED"),
        ),
    ),
    CommandSpec(
        "remote", "setup-and-targets", "machine-remove",
        "Remove a registered SSH machine from device-local machines.yaml", "lifecycle",
        _remote_schema(
            "remote-machines",
            "machines-v1",
            write_effect="removes_remote_machine",
            error_codes=("MACHINE_NOT_FOUND",),
        ),
    ),

    CommandSpec(
        "remote", "setup-and-targets", "repo-mark",
        "Mark or update portable source_repositories[].remote_execution in .work-bundle/project.yaml", "write",
        _infra_family(
            "repository-remote-execution",
            anchor="workspace_root",
            write_effect="updates_workspace_repository_remote_execution_marker",
            preconditions=(
                "Portable only: zero hostnames, IP addresses, SSH aliases, or device-local paths",
                "Environment keys must match ^[a-z0-9][a-z0-9_-]*$ and default_environment must be declared",
            ),
            error_codes=("INVALID_REMOTE_EXECUTION_MARKER", "REPOSITORY_NOT_FOUND", "WORKSPACE_NOT_FOUND"),
        ),
    ),
    CommandSpec(
        "remote", "setup-and-targets", "repo-unmark",
        "Remove one environment or the full remote_execution marker from .work-bundle/project.yaml", "lifecycle",
        _infra_family(
            "repository-remote-execution",
            anchor="workspace_root",
            write_effect="removes_workspace_repository_remote_execution_marker",
            error_codes=("ENVIRONMENT_NOT_FOUND", "REPOSITORY_NOT_FOUND", "WORKSPACE_NOT_FOUND"),
        ),
    ),
    CommandSpec(
        "remote", "setup-and-targets", "repo-bind",
        "Bind (workspace_id, repository_id, env) to a registered machine in device-local bindings.yaml", "write",
        _remote_schema(
            "remote-bindings",
            "bindings-v1",
            write_effect="writes_remote_repository_binding",
            error_codes=("MACHINE_NOT_FOUND", "OS_MISMATCH", "ENVIRONMENT_REQUIRED", "WORKSPACE_NOT_FOUND"),
        ),
    ),
    CommandSpec(
        "remote", "setup-and-targets", "repo-unbind",
        "Remove one environment binding or all device-local bindings for a repository", "lifecycle",
        _remote_schema(
            "remote-bindings",
            "bindings-v1",
            write_effect="removes_remote_repository_binding",
            error_codes=("WORKSPACE_NOT_FOUND",),
        ),
    ),
    CommandSpec(
        "remote", "setup-and-targets", "repo-list",
        "List workspace repositories with portable remote_execution markers and local bindings", "read",
        _remote_schema("remote-bindings", "bindings-v1", write_effect="read_only"),
    ),
    CommandSpec(
        "remote", "setup-and-targets", "repo-show",
        "Resolve and display the effective local checkout/worktree and remote mirror target", "read",
        _remote_schema(
            "remote-bindings",
            "bindings-v1",
            write_effect="read_only",
            error_codes=("BINDING_NOT_FOUND", "MACHINE_NOT_FOUND", "OS_MISMATCH"),
        ),
    ),

    # ==================== remote: execution-and-jobs ====================
    CommandSpec(
        "remote", "execution-and-jobs", "sync",
        "Unilaterally sync a canonical member checkout or isolated execution worktree to its remote mirror", "write",
        _remote_schema(
            "remote-resource-ledger",
            "resource-ledger-v1",
            write_effect="syncs_remote_mirror_and_records_ledger",
            error_codes=("BINDING_NOT_FOUND", "MIRROR_DRIFT_DETECTED", "SSH_EXEC_FAILED"),
        ),
    ),
    CommandSpec(
        "remote", "execution-and-jobs", "exec",
        "Evaluate 3-factor dangerous-command ACL, sync unilaterally, and run a command remotely or locally", "write",
        _remote_schema(
            "remote-acl",
            "acl-v1",
            anchor="workspace_root",
            write_effect="executes_remote_command_and_tracks_connection",
            error_codes=("ACL_DENIED", "CWD_OUTSIDE_CHECKOUT", "EMPTY_COMMAND", "SSH_EXEC_FAILED"),
        ),
    ),
    CommandSpec(
        "remote", "execution-and-jobs", "run-script",
        "Run a synced in-repo script or pre-recorded staged external script on the resolved remote target", "write",
        _remote_schema(
            "remote-acl",
            "acl-v1",
            anchor="workspace_root",
            write_effect="stages_and_executes_remote_script_with_ledger_tracking",
            error_codes=("ACL_DENIED", "SCRIPT_NOT_FOUND", "CWD_OUTSIDE_CHECKOUT", "SSH_EXEC_FAILED"),
        ),
    ),

    CommandSpec(
        "remote", "execution-and-jobs", "job-start",
        "Start an attributed detached remote job after pre-sync ACL evaluation and record it in the ledger", "lifecycle",
        _remote_schema(
            "remote-acl",
            "acl-v1",
            anchor="workspace_root",
            write_effect="starts_detached_remote_job_and_records_ledger",
            error_codes=("ACL_DENIED", "INVALID_COMMAND", "SSH_EXEC_FAILED"),
        ),
    ),
    CommandSpec(
        "remote", "execution-and-jobs", "job-list",
        "List tracked detached remote jobs from the device-local resource ledger", "read",
        _remote_schema("remote-resource-ledger", "resource-ledger-v1", write_effect="read_only"),
    ),
    CommandSpec(
        "remote", "execution-and-jobs", "job-status",
        "Observe truthful remote detached job liveness (reports unknown when host is unreachable)", "read",
        _remote_schema(
            "remote-resource-ledger",
            "resource-ledger-v1",
            write_effect="updates_observed_job_status",
            error_codes=("JOB_NOT_FOUND",),
        ),
    ),
    CommandSpec(
        "remote", "execution-and-jobs", "job-logs",
        "Fetch trailing log lines and observed log_bytes for a tracked detached remote job", "read",
        _remote_schema(
            "remote-resource-ledger",
            "resource-ledger-v1",
            write_effect="updates_observed_job_log_bytes",
            error_codes=("JOB_NOT_FOUND",),
        ),
    ),
    CommandSpec(
        "remote", "execution-and-jobs", "job-stop",
        "Stop a tracked detached remote job after verifying PID and process start time", "lifecycle",
        _remote_schema(
            "remote-resource-ledger",
            "resource-ledger-v1",
            write_effect="stops_remote_job_and_updates_ledger",
            error_codes=("JOB_NOT_FOUND",),
        ),
    ),
    CommandSpec(
        "remote", "execution-and-jobs", "tunnel-open",
        "Open a Windows-portable SSH local port-forwarding tunnel and record it in the ledger", "lifecycle",
        _remote_schema(
            "remote-resource-ledger",
            "resource-ledger-v1",
            write_effect="opens_ssh_tunnel_and_records_ledger",
            error_codes=("MACHINE_NOT_FOUND", "TUNNEL_OPEN_FAILED"),
        ),
    ),
    CommandSpec(
        "remote", "execution-and-jobs", "tunnel-list",
        "List tracked SSH port-forwarding tunnels from the device-local ledger", "read",
        _remote_schema("remote-resource-ledger", "resource-ledger-v1", write_effect="read_only"),
    ),
    CommandSpec(
        "remote", "execution-and-jobs", "tunnel-close",
        "Terminate a tracked SSH port-forwarding tunnel and update the ledger", "lifecycle",
        _remote_schema(
            "remote-resource-ledger",
            "resource-ledger-v1",
            write_effect="closes_ssh_tunnel_and_updates_ledger",
            error_codes=("TUNNEL_NOT_FOUND",),
        ),
    ),

    # ==================== remote: lifecycle ====================
    CommandSpec(
        "remote", "lifecycle", "mirror-clean",
        "Clean a tracked or resolved remote mirror with offline pending-cleanup tombstone fallback", "lifecycle",
        _remote_schema(
            "remote-resource-ledger",
            "resource-ledger-v1",
            write_effect="cleans_remote_mirror_or_records_tombstone",
            error_codes=("MIRROR_NOT_FOUND", "MIRROR_CLEAN_FAILED"),
        ),
    ),
    CommandSpec(
        "remote", "lifecycle", "doctor",
        "Diagnose SSH tools, schemas, bindings, ControlMaster sockets, pending cleanups, and readiness", "diagnostic",
        ContractBinding(
            kind="none",
            anchor="work_bundle_config_root",
            write_effect="read_only",
            error_codes=("SSH_BINARY_MISSING", "MACHINE_NOT_FOUND"),
        ),
    ),
    CommandSpec(
        "remote", "lifecycle", "finalize",
        "Finalize tracked temp files, finished jobs, tunnels, execution mirrors, and ControlMaster sockets", "lifecycle",
        _remote_schema(
            "remote-resource-ledger",
            "resource-ledger-v1",
            write_effect="finalizes_remote_resources_and_queues_offline_tombstones",
            preconditions=("Requires at least one scope selector (--workspace-id, --repo, --execution-id, --machine, or --all)",),
            error_codes=("FINALIZE_SCOPE_REQUIRED",),
        ),
    ),
    CommandSpec(
        "remote", "lifecycle", "prune",
        "Sweep offline pending-cleanup tombstones once hosts are reachable and reconcile stale sockets/tunnels", "lifecycle",
        _remote_schema(
            "remote-resource-ledger",
            "resource-ledger-v1",
            write_effect="sweeps_pending_cleanup_tombstones_and_updates_ledger",
        ),
    ),
    CommandSpec(
        "remote", "lifecycle", "migrate-bindings",
        "Upgrade legacy workspace_root-keyed bindings.yaml entries to canonical (workspace_id, repository_id, env)", "lifecycle",
        _remote_schema(
            "remote-bindings",
            "bindings-v1",
            write_effect="migrates_legacy_remote_bindings",
        ),
    ),
    CommandSpec(
        "remote", "lifecycle", "status",
        "Emit strictly read-only, offline, closed-allowlist redacted remote-status-v1 JSON (zero SSH, zero writes)", "read",
        _remote_schema(
            "remote-status",
            "remote-status-v1",
            write_effect="read_only",
            error_codes=("INVALID_SCOPE", "WORKSPACE_ID_REQUIRED"),
        ),
    ),
    CommandSpec(
        "remote", "lifecycle", "guide",
        "Browse categorized remote CLI commands and deterministic contract/schema ASTs", "read",
        ContractBinding(kind="none", anchor="toolkit_root", write_effect="read_only"),
    ),
)


# ---------------------------------------------------------------------------
# Compatibility Aliases & Retired Routes (hidden from Level 0/1; resolved at Level 2)
# ---------------------------------------------------------------------------

ALIASES: tuple[AliasSpec, ...] = (
    AliasSpec("wb", "extract-domain-profile", "generate-project-metadata-profile"),
    AliasSpec("wb", "merge-registry-entry", "register-skill"),
    AliasSpec("wb", "validate-project-initialization", "validate-project"),
    AliasSpec("wb", "validate-runtime-artifacts", "doctor"),
    AliasSpec("wb", "validate-repository-health", "doctor"),
    AliasSpec("wb", "repository-health", "doctor"),
    AliasSpec("wb", "validate-directive-wiring", "doctor"),
    AliasSpec("wb", "validate-skill-registry", "doctor"),
    AliasSpec("wb", "validate-work-bundle-rules", "doctor"),
)

RETIRED: tuple[RetiredSpec, ...] = (
    # Legacy violation-* defect commands
    RetiredSpec("wb", "violation-ensure-store", "defect-ensure-store", "WB_LEGACY_COMMAND_REMOVED",
                "Hard-removed legacy defect command; use 'wb.py defect-ensure-store'."),
    RetiredSpec("wb", "violation-create-evidence", "defect-create-evidence", "WB_LEGACY_COMMAND_REMOVED",
                "Hard-removed legacy defect command; use 'wb.py defect-create-evidence'."),
    RetiredSpec("wb", "violation-build-index", "defect-build-index", "WB_LEGACY_COMMAND_REMOVED",
                "Hard-removed legacy defect command; use 'wb.py defect-build-index'."),
    RetiredSpec("wb", "violation-write-index", "defect-write-index", "WB_LEGACY_COMMAND_REMOVED",
                "Hard-removed legacy defect command; use 'wb.py defect-write-index'."),
    RetiredSpec("wb", "violation-archive-evidence", "defect-archive-evidence", "WB_LEGACY_COMMAND_REMOVED",
                "Hard-removed legacy defect command; use 'wb.py defect-archive-evidence'."),
    # Legacy domain/repository-model commands
    RetiredSpec("wb", "inspect-repository-model", "inspect-project-initialization", "WB_LEGACY_COMMAND_REMOVED",
                "Hard-removed legacy command; use 'wb.py inspect-project-initialization' or 'wb.py show-project'."),
    RetiredSpec("wb", "repository-model", "init-workspace", "WB_LEGACY_COMMAND_REMOVED",
                "Hard-removed legacy command; use 'wb.py init-workspace' for current workspaces."),
    RetiredSpec("wb", "validate-repository-model", "validate-project", "WB_LEGACY_COMMAND_REMOVED",
                "Hard-removed legacy command; use 'wb.py validate-project'."),
    RetiredSpec("wb", "generate-domain-profile", "generate-project-metadata-profile", "WB_LEGACY_COMMAND_REMOVED",
                "Hard-removed legacy command; use 'wb.py generate-project-metadata-profile'."),
    RetiredSpec("wb", "merge-domain-profile", "merge-project-metadata-profile", "WB_LEGACY_COMMAND_REMOVED",
                "Hard-removed legacy command; use 'wb.py merge-project-metadata-profile'."),
    RetiredSpec("wb", "validate-domain-profile", "validate-project-metadata-profile", "WB_LEGACY_COMMAND_REMOVED",
                "Hard-removed legacy command; use 'wb.py validate-project-metadata-profile'."),
    # Retired v3 metadata commands and their legacy aliases
    RetiredSpec("wb", "init-project", "init-workspace", "WB_CURRENT_INIT_COMMAND_RETIRED",
                "Retired v3 workspace init; use 'wb.py init-workspace' or 'wb.py migrate-control-plane'."),
    RetiredSpec("wb", "initialize-project", "init-workspace", "WB_CURRENT_INIT_COMMAND_RETIRED",
                "Retired v3 workspace init; use 'wb.py init-workspace' or 'wb.py migrate-control-plane'."),
    RetiredSpec("wb", "apply-project-initialization", "init-workspace", "WB_CURRENT_INIT_COMMAND_RETIRED",
                "Alias of retired init-project; use 'wb.py init-workspace'."),
    RetiredSpec("wb", "apply-repository-model", "init-workspace", "WB_CURRENT_INIT_COMMAND_RETIRED",
                "Alias of retired initialize-project; use 'wb.py init-workspace'."),
    RetiredSpec("wb", "migrate-project", "migrate-control-plane", "WB_METADATA_MIGRATION_COMMAND_RETIRED",
                "Retired single-project migration; use 'wb.py migrate-control-plane' or 'wb.py migrate-registered-projects'."),
    RetiredSpec("wb", "migrate-to-multi-repository", "init-workspace", "WB_TOPOLOGY_MIGRATION_COMMAND_RETIRED",
                "Retired v3 producer; use 'wb.py init-workspace' or 'wb.py migrate-control-plane'."),
    RetiredSpec("wb", "provision-member", "add-workspace-member", "WB_V3_MEMBER_COMMAND_RETIRED",
                "Retired v3 member command; use 'wb.py add-workspace-member'."),
    RetiredSpec("wb", "cleanup-member", "doctor-workspace", "WB_V3_MEMBER_COMMAND_RETIRED",
                "Retired v3 member command; use 'wb.py doctor-workspace' or 'wb.py attach-workspace'."),
)


# ---------------------------------------------------------------------------
# Indexed Registry Lookups
# ---------------------------------------------------------------------------

_CATEGORIES_BY_SURFACE: dict[str, tuple[CategorySpec, ...]] = {
    surface: tuple(cat for cat in CATEGORIES if cat.surface == surface)
    for surface in SURFACE_SCRIPTS
}
_CATEGORY_MAP: dict[tuple[str, str], CategorySpec] = {
    (cat.surface, cat.slug): cat for cat in CATEGORIES
}
_COMMANDS_BY_SURFACE: dict[str, tuple[CommandSpec, ...]] = {
    surface: tuple(cmd for cmd in COMMANDS if cmd.surface == surface)
    for surface in SURFACE_SCRIPTS
}
_COMMAND_MAP: dict[tuple[str, str], CommandSpec] = {
    (cmd.surface, cmd.command): cmd for cmd in COMMANDS
}
_ALIAS_MAP: dict[tuple[str, str], AliasSpec] = {
    (a.surface, a.alias): a for a in ALIASES
}
_RETIRED_MAP: dict[tuple[str, str], RetiredSpec] = {
    (r.surface, r.command): r for r in RETIRED
}


def categories_for_surface(surface: str) -> tuple[CategorySpec, ...]:
    return _CATEGORIES_BY_SURFACE[surface]


def commands_for_surface(surface: str) -> tuple[CommandSpec, ...]:
    return _COMMANDS_BY_SURFACE[surface]


def canonical_command_names(surface: str) -> tuple[str, ...]:
    return tuple(cmd.command for cmd in _COMMANDS_BY_SURFACE[surface])


def alias_specs(surface: str) -> tuple[AliasSpec, ...]:
    return tuple(a for a in ALIASES if a.surface == surface)


def retired_specs(surface: str) -> tuple[RetiredSpec, ...]:
    return tuple(r for r in RETIRED if r.surface == surface)


def canonicalize_command_name(surface: str, name: str) -> str | None:
    """Resolve canonical, alias, or retired command name to its canonical target if known."""
    if (surface, name) in _COMMAND_MAP:
        return name
    if (surface, name) in _ALIAS_MAP:
        return _ALIAS_MAP[(surface, name)].canonical
    if (surface, name) in _RETIRED_MAP:
        replacement = _RETIRED_MAP[(surface, name)].replacement
        return replacement if (surface, replacement) in _COMMAND_MAP else None
    return None


def command_summary(surface: str, command: str) -> str | None:
    spec = _COMMAND_MAP.get((surface, command))
    return spec.summary if spec else None


def surface_from_prog(prog: str | None) -> str | None:
    if not prog:
        return None
    head = Path(prog.split()[0]).name
    for surface, script in SURFACE_SCRIPTS.items():
        if head == script:
            return surface
    return None


# ---------------------------------------------------------------------------
# Isolated Cross-Surface Module Loader (prevents core/dispatcher/doctor collisions)
# ---------------------------------------------------------------------------

_SURFACE_DIRS: dict[str, Path] = {
    "wb": SCRIPTS_ROOT / "work-bundle",
    "orch": SCRIPTS_ROOT / "orchestration",
    "ks": SCRIPTS_ROOT / "keep-summarizing",
    "remote": SCRIPTS_ROOT / "remote",
}

_ALL_SURFACE_DIR_RESOLVED = tuple(p.resolve() for p in _SURFACE_DIRS.values())


@contextmanager
def _isolated_surface(surface: str):
    """Run a callback with clean sys.path/sys.modules for the target surface."""
    target_dir = _SURFACE_DIRS[surface].resolve()
    saved_modules: dict[str, Any] = {}
    for mod_name, mod in list(sys.modules.items()):
        mod_file = getattr(mod, "__file__", None)
        if not mod_file:
            continue
        try:
            resolved = Path(mod_file).resolve()
        except OSError:
            continue
        if any(resolved.is_relative_to(sdir) and sdir != target_dir for sdir in _ALL_SURFACE_DIR_RESOLVED):
            if "." not in mod_name:
                saved_modules[mod_name] = sys.modules.pop(mod_name)

    prior_module_names = set(sys.modules)
    saved_path = list(sys.path)
    target_str = str(target_dir)
    scripts_str = str(SCRIPTS_ROOT.resolve())
    cleaned_path = [p for p in sys.path if Path(p).resolve() not in _ALL_SURFACE_DIR_RESOLVED or Path(p).resolve() == target_dir]
    if scripts_str not in cleaned_path:
        cleaned_path.insert(0, scripts_str)
    if target_str not in cleaned_path:
        cleaned_path.insert(0, target_str)
    else:
        cleaned_path.remove(target_str)
        cleaned_path.insert(0, target_str)
    sys.path[:] = cleaned_path
    try:
        yield target_dir
    finally:
        for mod_name in list(sys.modules):
            if mod_name in prior_module_names:
                continue
            mod = sys.modules.get(mod_name)
            mod_file = getattr(mod, "__file__", None)
            if mod_file:
                try:
                    resolved = Path(mod_file).resolve()
                    if any(resolved.is_relative_to(sdir) for sdir in _ALL_SURFACE_DIR_RESOLVED) and "." not in mod_name:
                        sys.modules.pop(mod_name, None)
                except OSError:
                    pass
        for mod_name in list(saved_modules):
            sys.modules.pop(mod_name, None)
        sys.modules.update(saved_modules)
        sys.path[:] = saved_path


def _load_module_file(module_name: str, path: Path):
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load module {path}")
    module = importlib.util.module_from_spec(spec)
    prior = sys.modules.get(module_name)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        if prior is None:
            sys.modules.pop(module_name, None)
        else:
            sys.modules[module_name] = prior
        raise
    return module


# ---------------------------------------------------------------------------
# Live CLI Parser Introspection (zero hand-maintained duplicate flag lists)
# ---------------------------------------------------------------------------

def _action_type_name(action: argparse.Action) -> str:
    if isinstance(action, (argparse._StoreTrueAction, argparse._StoreFalseAction)):
        return "boolean"
    scalar = "string"
    if action.type is int:
        scalar = "integer"
    elif action.type is float:
        scalar = "number"
    elif action.type is Path:
        scalar = "path"
    if isinstance(action, argparse._AppendAction):
        return f"array[{scalar}]"
    if action.nargs == argparse.REMAINDER:
        return "remainder"
    if action.nargs in ("+", "*"):
        return f"array[{scalar}]"
    return scalar


def _json_safe_default(value: Any) -> Any:
    if value is None or value is argparse.SUPPRESS:
        return None
    if isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (list, tuple)):
        return [_json_safe_default(item) for item in value]
    return None


def introspect_parser_args(parser: argparse.ArgumentParser | None) -> tuple[list[dict[str, Any]], list[str]]:
    """Extract normalized cli_args list and workspace_resolution_flags from a live ArgumentParser."""
    if parser is None:
        return [], []
    mutex_map: dict[int, str] = {}
    for index, group in enumerate(getattr(parser, "_mutually_exclusive_groups", ()), start=1):
        label = f"mutex-{index}:{'required' if group.required else 'optional'}"
        for group_action in group._group_actions:
            mutex_map[id(group_action)] = label

    cli_args: list[dict[str, Any]] = []
    resolution_flags: list[str] = []
    seen_dests: set[str] = set()

    for action in parser._actions:
        if isinstance(action, (argparse._HelpAction, argparse._SubParsersAction)):
            continue
        if action.dest == argparse.SUPPRESS:
            continue
        # Deduplicate inherited parent flags if argparse kept one
        key = f"{action.dest}:{','.join(action.option_strings)}"
        if key in seen_dests:
            continue
        seen_dests.add(key)

        flags = list(action.option_strings)
        is_positional = not flags
        if is_positional:
            required = action.nargs not in ("?", "*", argparse.REMAINDER)
        else:
            required = bool(action.required)

        choices = list(action.choices) if action.choices is not None else None
        help_text = action.help if isinstance(action.help, str) and action.help is not argparse.SUPPRESS else None
        entry = {
            "name": action.dest,
            "flags": flags,
            "type": _action_type_name(action),
            "required": required,
            "choices": choices,
            "default": _json_safe_default(action.default),
            "mutex_group": mutex_map.get(id(action)),
            "help": help_text,
        }
        cli_args.append(entry)

        for flag in flags:
            if flag in WORKSPACE_RESOLUTION_FLAG_NAMES and flag not in resolution_flags:
                resolution_flags.append(flag)
        if is_positional and action.dest in WORKSPACE_RESOLUTION_POSITIONAL_NAMES and action.dest not in resolution_flags:
            resolution_flags.append(action.dest)

    return cli_args, resolution_flags


def _get_live_subparser(
    surface: str,
    command: str,
    *,
    active_parser: argparse.ArgumentParser | None = None,
    active_routes: Mapping[str, Callable[[list[str]], int]] | None = None,
) -> argparse.ArgumentParser | None:
    """Introspect the live ArgumentParser for a canonical command on any surface."""
    spec = _COMMAND_MAP.get((surface, command))
    if spec is not None and spec.no_parser:
        return None

    if surface in ("orch", "ks", "remote"):
        root_parser = active_parser
        if root_parser is None:
            with _isolated_surface(surface) as surface_dir:
                disp = _load_module_file(f"_script_guide_{surface}_dispatcher", surface_dir / "dispatcher.py")
                root_parser = disp.build_parser()
        for action in root_parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                return action.choices.get(command)
        return None

    if surface == "wb":
        from invocation_observation import capture_parser_from

        if command == "guide":
            return build_guide_parser("wb")

        routes = active_routes
        if routes is None:
            with _isolated_surface("wb") as surface_dir:
                disp = _load_module_file("_script_guide_wb_dispatcher", surface_dir / "dispatcher.py")
                routes = disp.command_routes()
                route = routes.get(command)
                if route is None:
                    return None
                return capture_parser_from(lambda: route([]))
        route = routes.get(command)
        if route is None:
            return None
        return capture_parser_from(lambda: route([]))

    return None


# ---------------------------------------------------------------------------
# Bounded, Cycle-Safe $ref-Resolving JSON Schema Compiler
# ---------------------------------------------------------------------------

class _SchemaCompiler:
    def __init__(self) -> None:
        self._cache: dict[Path, dict[str, Any]] = {}

    def load_schema(self, path: Path) -> dict[str, Any]:
        resolved = path.resolve()
        if resolved not in self._cache:
            self._cache[resolved] = json.loads(resolved.read_text(encoding="utf-8"))
        return self._cache[resolved]

    def resolve_pointer(self, document: dict[str, Any], pointer: str) -> Any:
        if not pointer or pointer == "#":
            return document
        fragment = pointer.lstrip("#")
        if fragment.startswith("/"):
            fragment = fragment[1:]
        current: Any = document
        for raw_token in fragment.split("/"):
            token = raw_token.replace("~1", "/").replace("~0", "~")
            if isinstance(current, dict) and token in current:
                current = current[token]
            elif isinstance(current, list):
                current = current[int(token)]
            else:
                raise KeyError(f"Unresolved JSON pointer {pointer!r}")
        return current

    def resolve_ref(self, ref: str, base_path: Path) -> tuple[dict[str, Any], Path, str]:
        if "#" in ref:
            file_part, fragment = ref.split("#", 1)
            pointer = "#" + fragment
        else:
            file_part, pointer = ref, "#"
        target_path = (base_path.parent / file_part).resolve() if file_part else base_path.resolve()
        target_doc = self.load_schema(target_path)
        resolved_node = self.resolve_pointer(target_doc, pointer)
        if not isinstance(resolved_node, dict):
            resolved_node = {}
        canonical_key = f"{target_path}:{pointer}"
        return resolved_node, target_path, canonical_key

    def _deref_shallow(
        self,
        node: Mapping[str, Any],
        base_path: Path,
        seen: frozenset[str],
    ) -> tuple[dict[str, Any], Path, frozenset[str], str | None]:
        """Follow chains of $ref at the current node without losing sibling keywords."""
        current = dict(node)
        cur_path = base_path
        cur_seen = seen
        while "$ref" in current:
            ref = str(current["$ref"])
            siblings = {k: v for k, v in current.items() if k != "$ref"}
            target, next_path, key = self.resolve_ref(ref, cur_path)
            if key in cur_seen:
                return siblings, cur_path, cur_seen, ref
            cur_seen = cur_seen | {key}
            merged = dict(target)
            merged.update(siblings)
            current = merged
            cur_path = next_path
        return current, cur_path, cur_seen, None

    def compile_node(
        self,
        node: Mapping[str, Any],
        base_path: Path,
        *,
        depth: int = 0,
        seen: frozenset[str] = frozenset(),
        exclude_fields: frozenset[str] = frozenset(),
    ) -> dict[str, Any]:
        resolved, cur_path, cur_seen, cycle_ref = self._deref_shallow(node, base_path, seen)
        if cycle_ref is not None:
            return {"ref_cycle": cycle_ref}
        is_scalar_leaf = (
            not any(k in resolved for k in ("properties", "items", "oneOf", "anyOf", "allOf"))
            and not isinstance(resolved.get("additionalProperties"), dict)
        )
        if depth > MAX_AST_DEPTH and not is_scalar_leaf:
            summary_type = resolved.get("type", "object" if "properties" in resolved else "any")
            return {"type": summary_type, "truncated": True}

        # Merge allOf branches (properties + required + conditionals)
        merged = dict(resolved)
        prop_paths: dict[str, Path] = {}
        prop_seen: dict[str, frozenset[str]] = {}
        conditionals: list[dict[str, Any]] = []
        if "if" in merged and ("then" in merged or "else" in merged):
            conditionals.append(self._summarize_conditional(merged))
        if isinstance(merged.get("allOf"), list):
            combined_props = dict(merged.get("properties") or {})
            combined_req = list(merged.get("required") or [])
            for branch in merged["allOf"]:
                if not isinstance(branch, dict):
                    continue
                b_res, b_path, b_seen, b_cycle = self._deref_shallow(branch, cur_path, cur_seen)
                if b_cycle is not None:
                    continue
                if "if" in b_res and ("then" in b_res or "else" in b_res):
                    conditionals.append(self._summarize_conditional(b_res))
                if isinstance(b_res.get("properties"), dict):
                    for k, v in b_res["properties"].items():
                        if k in combined_props and isinstance(combined_props[k], dict) and isinstance(v, dict):
                            combined_props[k] = {**combined_props[k], **v}
                            if "$ref" in v or k not in prop_paths:
                                prop_paths[k] = b_path
                                prop_seen[k] = b_seen
                        else:
                            combined_props[k] = v
                            prop_paths[k] = b_path
                            prop_seen[k] = b_seen
                if isinstance(b_res.get("required"), list):
                    for r in b_res["required"]:
                        if r not in combined_req:
                            combined_req.append(r)
                for scalar_key in (
                    "type", "const", "enum", "pattern", "format", "additionalProperties",
                    "minLength", "maxLength", "minItems", "maxItems", "minProperties", "maxProperties", "uniqueItems",
                ):
                    if scalar_key in b_res and scalar_key not in merged:
                        merged[scalar_key] = b_res[scalar_key]
            if combined_props:
                merged["properties"] = combined_props
            if combined_req:
                merged["required"] = combined_req

        ast: dict[str, Any] = {}

        # Handle oneOf / anyOf cleanly (collapsing [T, null] into nullable: true)
        for combinator in ("oneOf", "anyOf"):
            if isinstance(merged.get(combinator), list):
                raw_branches = [b for b in merged[combinator] if isinstance(b, dict)]
                non_null = []
                has_null = False
                for b in raw_branches:
                    b_res, b_path, b_seen, _ = self._deref_shallow(b, cur_path, cur_seen)
                    if b_res.get("type") == "null" and len(b_res) == 1:
                        has_null = True
                    else:
                        non_null.append((b, b_path, b_seen))
                if has_null and len(non_null) == 1:
                    inner = self.compile_node(
                        non_null[0][0], cur_path, depth=depth, seen=cur_seen, exclude_fields=exclude_fields
                    )
                    inner["nullable"] = True
                    return inner
                variants = [
                    self.compile_node(
                        b, cur_path, depth=depth, seen=cur_seen,
                        exclude_fields=exclude_fields if "properties" not in merged else frozenset(),
                    )
                    for b, _, _ in non_null
                ]
                ast["combinator"] = combinator
                ast["variants"] = variants
                if has_null:
                    ast["nullable"] = True

        # Scalar type handling
        raw_type = merged.get("type")
        if isinstance(raw_type, list):
            if "null" in raw_type:
                ast["nullable"] = True
            non_null_types = [t for t in raw_type if t != "null"]
            ast["type"] = non_null_types[0] if len(non_null_types) == 1 else non_null_types
        elif isinstance(raw_type, str):
            ast["type"] = raw_type
        elif "const" in merged:
            val = merged["const"]
            ast["type"] = "boolean" if isinstance(val, bool) else "integer" if isinstance(val, int) else "string" if isinstance(val, str) else "null" if val is None else type(val).__name__
        elif "enum" in merged and merged["enum"]:
            sample = merged["enum"][0]
            ast["type"] = "boolean" if isinstance(sample, bool) else "integer" if isinstance(sample, int) else "string" if isinstance(sample, str) else type(sample).__name__
        elif "properties" in merged:
            ast["type"] = "object"
        elif "items" in merged:
            ast["type"] = "array"

        if "const" in merged:
            ast["const"] = merged["const"]
        if "enum" in merged:
            ast["enum"] = list(merged["enum"])
        for src_key, dst_key in (
            ("pattern", "pattern"),
            ("format", "format"),
            ("minLength", "min_length"),
            ("maxLength", "max_length"),
            ("minItems", "min_items"),
            ("maxItems", "max_items"),
            ("minProperties", "min_properties"),
            ("maxProperties", "max_properties"),
            ("minimum", "minimum"),
            ("maximum", "maximum"),
            ("uniqueItems", "unique_items"),
        ):
            if src_key in merged:
                ast[dst_key] = merged[src_key]

        if isinstance(merged.get("required"), list):
            req_fields = [r for r in merged["required"] if r not in exclude_fields]
            if req_fields and not isinstance(merged.get("properties"), dict):
                ast["required_fields"] = req_fields
            elif req_fields and isinstance(merged.get("properties"), dict):
                # Preserve required names referencing parent-defined properties (e.g., implementation-review-v3 oneOf).
                extra_req = [r for r in req_fields if r not in merged["properties"]]
                if extra_req:
                    ast["required_fields"] = extra_req

        # Object properties
        if isinstance(merged.get("properties"), dict):
            req_set = set(merged.get("required") or [])
            fields: dict[str, Any] = {}
            for prop_name, prop_schema in merged["properties"].items():
                if prop_name in exclude_fields:
                    continue
                if isinstance(prop_schema, dict):
                    compiled_prop = self.compile_node(
                        prop_schema,
                        prop_paths.get(prop_name, cur_path),
                        depth=depth + 1,
                        seen=prop_seen.get(prop_name, cur_seen),
                    )
                else:
                    compiled_prop = {"type": "any"}
                compiled_prop["required"] = prop_name in req_set
                fields[prop_name] = compiled_prop
            ast["fields"] = fields
            if merged.get("additionalProperties") is False:
                ast["additional_properties"] = False
            elif isinstance(merged.get("additionalProperties"), dict):
                ast["additional_properties"] = self.compile_node(
                    merged["additionalProperties"], cur_path, depth=depth + 1, seen=cur_seen
                )
        elif isinstance(merged.get("additionalProperties"), dict):
            ast["additional_properties"] = self.compile_node(
                merged["additionalProperties"], cur_path, depth=depth + 1, seen=cur_seen
            )

        # Array items
        if isinstance(merged.get("items"), dict):
            ast["items"] = self.compile_node(merged["items"], cur_path, depth=depth + 1, seen=cur_seen)

        if conditionals:
            ast["conditional_constraints"] = conditionals

        return ast

    def _summarize_conditional(self, node: Mapping[str, Any]) -> dict[str, Any]:
        summary: dict[str, Any] = {}
        if_clause = node.get("if")
        if isinstance(if_clause, dict):
            props = if_clause.get("properties")
            if isinstance(props, dict):
                conds = {}
                for k, v in props.items():
                    if isinstance(v, dict):
                        if "const" in v:
                            conds[k] = v["const"]
                        elif "enum" in v:
                            conds[k] = v["enum"]
                if conds:
                    summary["when"] = conds
        then_clause = node.get("then")
        if isinstance(then_clause, dict):
            if isinstance(then_clause.get("required"), list):
                summary["then_required"] = list(then_clause["required"])
            if isinstance(then_clause.get("properties"), dict):
                summary["then_properties"] = sorted(then_clause["properties"].keys())
                null_fields = [
                    k for k, v in then_clause["properties"].items()
                    if isinstance(v, dict) and v.get("type") == "null"
                ]
                if null_fields:
                    summary["then_null_fields"] = sorted(null_fields)
        else_clause = node.get("else")
        if isinstance(else_clause, dict):
            if isinstance(else_clause.get("required"), list):
                summary["else_required"] = list(else_clause["required"])
            if isinstance(else_clause.get("properties"), dict):
                null_fields = [
                    k for k, v in else_clause["properties"].items()
                    if isinstance(v, dict) and v.get("type") == "null"
                ]
                if null_fields:
                    summary["else_null_fields"] = sorted(null_fields)
            elif "not" in else_clause:
                summary["else_forbids"] = True
        return summary


_COMPILER = _SchemaCompiler()


def _extract_root_fields(
    compiled: Mapping[str, Any],
    *,
    variant_index: int | None = None,
) -> dict[str, Any]:
    """Extract caller_fields from a compiled root schema, selecting the current branch for top-level oneOf/anyOf."""
    variants = compiled.get("variants")
    if isinstance(compiled.get("fields"), dict) and compiled["fields"]:
        fields = dict(compiled["fields"])
        # Schemas like implementation-review-v3 define top-level properties AND version-gated oneOf required fields.
        if isinstance(variants, list) and variants:
            selected: Mapping[str, Any] | None = None
            if variant_index is not None and 0 <= variant_index < len(variants) and isinstance(variants[variant_index], Mapping):
                selected = variants[variant_index]
            else:
                for variant in reversed(variants):
                    if isinstance(variant, Mapping) and (variant.get("required_fields") or variant.get("fields")):
                        selected = variant
                        break
            if selected is not None:
                for req_field in selected.get("required_fields") or ():
                    if req_field in fields and isinstance(fields[req_field], dict):
                        fields[req_field] = {**fields[req_field], "required": True}
        return fields
    if isinstance(variants, list) and variants:
        if variant_index is not None and 0 <= variant_index < len(variants) and isinstance(variants[variant_index], Mapping):
            extracted = _extract_root_fields(variants[variant_index])
            if extracted:
                return extracted
        # Orchestration versioned schemas order [legacy, ..., current]; prefer the last variant with fields.
        for variant in reversed(variants):
            if isinstance(variant, Mapping):
                extracted = _extract_root_fields(variant)
                if extracted:
                    return extracted
    return {}


def _extract_root_conditionals(
    compiled: Mapping[str, Any],
    *,
    variant_index: int | None = None,
) -> list[dict[str, Any]]:
    conds = list(compiled.get("conditional_constraints") or ())
    variants = compiled.get("variants")
    if isinstance(variants, list) and variants:
        selected: Mapping[str, Any] | None = None
        if variant_index is not None and 0 <= variant_index < len(variants) and isinstance(variants[variant_index], Mapping):
            selected = variants[variant_index]
        else:
            for variant in reversed(variants):
                if isinstance(variant, Mapping) and (variant.get("fields") or variant.get("conditional_constraints")):
                    selected = variant
                    break
        if selected is not None:
            conds.extend(selected.get("conditional_constraints") or ())
    return conds


# ---------------------------------------------------------------------------
# Minimal Valid Example Synthesis (pure deterministic mechanics)
# ---------------------------------------------------------------------------

def _example_for_pattern(pattern: str) -> str:
    prefix_map = (
        (r"^\^spec-", "spec-example"),
        (r"^\^plan-", "plan-example"),
        (r"^\^phase-", "phase-1"),
        (r"^\^task-plan-", "task-plan-example"),
        (r"^\^task-", "task-1"),
        (r"^\^result-", "result-example"),
        (r"^\^review-", "review-example"),
        (r"^\^accepted-", "accepted-example"),
        (r"^\^final-", "final-example"),
        (r"^\^outline-", "outline-example"),
        (r"^\^agenda-", "agenda-example"),
        (r"^\^sprint-", "sprint-example"),
        (r"^\^model-", "model-example"),
        (r"^\^wb-", "wb-example"),
        (r"^\^oq-", "oq-example"),
        (r"^\^entry-", "entry-" + "0" * 32),
        (r"^\^stage-", "stage-1"),
        (r"^\^VAL-", "VAL-001"),
        (r"^\^\(OUT\|CON\)-", "OUT-example"),
        (r"^\^AUTH-", "AUTH-001"),
        (r"^\^\[A-Z\]\[A-Z0-9_-\]\*-\[0-9\]\+", "REQ-001"),
        (r"^\^\[0-9\]\{4\}-\[0-9\]\{2\}-\[0-9\]\{2\}\$", "2026-01-01"),
        (r"semantic/parts/model-", ".work-bundle/semantic/parts/model-example/" + "0" * 64 + ".yaml"),
        (r"^\^sha256:", "sha256:" + "0" * 64),
        (r"^\^path-sha256:", "path-sha256:" + "0" * 64),
        (r"^\^\[0-9a-f\]\{64\}\$", "0" * 64),
        (r"^\^\[0-9a-f\]\{40\}\$", "0" * 40),
        (r"^\^\(agenda-", "agenda-example"),
    )
    for regex, sample in prefix_map:
        if re.search(regex, pattern):
            return sample
    return "example-id"


def _cond_matches(result: Mapping[str, Any], when: Mapping[str, Any]) -> bool:
    for key, expected in when.items():
        if key not in result:
            return False
        actual = result[key]
        if isinstance(expected, list):
            if actual not in expected:
                return False
        elif actual != expected:
            return False
    return True


def synthesize_example_from_ast(
    ast: Mapping[str, Any],
    *,
    depth: int = 0,
    context_defaults: Mapping[str, Any] | None = None,
) -> Any:
    if depth > MAX_EXAMPLE_DEPTH:
        return {} if ast.get("type") == "object" else [] if ast.get("type") == "array" else "<value>"
    if "const" in ast:
        return ast["const"]
    if "enum" in ast and ast["enum"]:
        non_null = [v for v in ast["enum"] if v is not None]
        return non_null[0] if non_null else None

    has_fields = isinstance(ast.get("fields"), dict) and bool(ast["fields"])
    if "variants" in ast and ast["variants"] and not has_fields:
        if ast.get("nullable"):
            return None
        return synthesize_example_from_ast(ast["variants"][0], depth=depth + 1)

    t = ast.get("type")
    if isinstance(t, list):
        t = t[0] if t else "string"

    if t == "object" or has_fields:
        result: dict[str, Any] = {}
        fields = ast.get("fields") or {}
        extra_required: set[str] = set(ast.get("required_fields") or ())
        if isinstance(ast.get("variants"), list) and ast["variants"]:
            first_var = ast["variants"][0]
            if isinstance(first_var, Mapping):
                extra_required.update(first_var.get("required_fields") or ())
        for name, f_ast in fields.items():
            if f_ast.get("required") or name in extra_required:
                result[name] = synthesize_example_from_ast(f_ast, depth=depth + 1)
        for name in sorted(extra_required):
            if name not in result:
                result[name] = "<string>"
        eval_ctx = {**(context_defaults or {}), **result}
        for cond in ast.get("conditional_constraints") or ():
            when = cond.get("when")
            if isinstance(when, Mapping):
                if _cond_matches(eval_ctx, when):
                    for nf in cond.get("then_null_fields") or ():
                        result[nf] = None
                    for rf in cond.get("then_required") or ():
                        if rf not in result and rf in fields:
                            result[rf] = synthesize_example_from_ast(fields[rf], depth=depth + 1)
                elif all(k in eval_ctx for k in when):
                    for nf in cond.get("else_null_fields") or ():
                        result[nf] = None
                    for rf in cond.get("else_required") or ():
                        if rf not in result and rf in fields:
                            result[rf] = synthesize_example_from_ast(fields[rf], depth=depth + 1)
        min_props = int(ast.get("min_properties") or 0)
        if min_props > len(result):
            addl = ast.get("additional_properties")
            sample_val = synthesize_example_from_ast(addl, depth=depth + 1) if isinstance(addl, Mapping) else "<string>"
            idx = 1
            while len(result) < min_props:
                key = "example_key" if idx == 1 else f"example_key_{idx}"
                if key not in result:
                    result[key] = sample_val
                idx += 1
        return result

    if t == "array":
        min_items = int(ast.get("min_items") or 0)
        if min_items > 0:
            if isinstance(ast.get("items"), dict):
                return [synthesize_example_from_ast(ast["items"], depth=depth + 1) for _ in range(min_items)]
            return ["<string>" for _ in range(min_items)]
        return []

    if t == "boolean":
        return False
    if t == "integer":
        return int(ast["minimum"]) if "minimum" in ast else 0
    if t == "number":
        return ast["minimum"] if "minimum" in ast else 0
    if t == "null":
        return None

    fmt = ast.get("format")
    if fmt == "date":
        return "2026-01-01"
    if fmt == "date-time":
        return "2026-01-01T00:00:00Z"
    if fmt == "uri-reference":
        return "https://example.invalid/repo.git"
    if "pattern" in ast:
        return _example_for_pattern(str(ast["pattern"]))
    return "<string>"


def _command_accepts_payload_file(command: str, cli_args: Iterable[Mapping[str, Any]]) -> bool:
    if command == "settle-lightweight-stage":
        return False
    if command == "stage-event-append":
        return True
    for arg in cli_args:
        for flag in arg.get("flags") or ():
            if flag in PAYLOAD_FILE_FLAGS:
                return True
    return False


def _build_cli_skeleton(surface: str, command: str, cli_args: list[dict[str, Any]]) -> str:
    script = SURFACE_SCRIPTS[surface]
    if surface == "orch" and command == "read-spec-flow":
        return f"{script} read-spec-flow --id <id> --view business"
    if surface == "orch" and command == "build-task-brief":
        return f"{script} build-task-brief --task <path-to-task.yaml>  # or --plan-id <plan-id> --task-id <task-id>"
    if surface == "wb" and command in ("validate-rules", "create-rules", "migrate-rules"):
        if command == "migrate-rules":
            return f"{script} {command} --scope project --workspace-root <workspace-root> --dry-run"
        return f"{script} {command} --scope project --workspace-root <workspace-root>"
    if surface == "wb" and command in ("doctor", "render-doctor-report"):
        return f"{script} {command} <workspace-or-project-root>"
    if surface == "wb" and command == "detach-workspace":
        return f"{script} detach-workspace <workspace-root> --apply  # or --workspace-id <workspace-id>"
    parts = [script, command]
    seen_mutex: set[str] = set()
    for arg in cli_args:
        mutex = arg.get("mutex_group")
        is_req_mutex = isinstance(mutex, str) and mutex.endswith(":required")
        if is_req_mutex:
            if mutex in seen_mutex:
                continue
            seen_mutex.add(mutex)
        elif not arg.get("required"):
            continue
        flags = arg.get("flags") or []
        if not flags:
            parts.append(f"<{arg['name']}>")
        else:
            flag = flags[0]
            if arg["type"] == "boolean":
                parts.append(flag)
            elif arg.get("choices"):
                parts.append(f"{flag} {arg['choices'][0]}")
            else:
                parts.append(f"{flag} <{arg['name'].replace('_', '-')}>")
    return " ".join(parts)


# ---------------------------------------------------------------------------
# Authoritative Contract & Structural Field Resolution
# ---------------------------------------------------------------------------

def _load_orch_catalog() -> dict[str, Any]:
    return yaml.safe_load(ORCH_CATALOG_PATH.read_text(encoding="utf-8"))


def _load_infra_catalog() -> dict[str, Any]:
    return yaml.safe_load(INFRA_CATALOG_PATH.read_text(encoding="utf-8"))


def _resolve_structural_fields(source: str | None) -> list[str]:
    if not source:
        return []
    if source.startswith("scaffolds:"):
        family = source.split(":", 1)[1]
        with _isolated_surface("orch") as surface_dir:
            scaffolds = _load_module_file("_script_guide_scaffolds", surface_dir / "scaffolds.py")
            return sorted(scaffolds._structural_fields(family))
    if source == "semantic_models":
        with _isolated_surface("orch") as surface_dir:
            sm = _load_module_file("_script_guide_semantic_models", surface_dir / "semantic_models.py")
            return sorted(sm.STRUCTURAL_FIELDS)
    if source == "sprint_history":
        with _isolated_surface("orch") as surface_dir:
            sh = _load_module_file("_script_guide_sprint_history", surface_dir / "sprint_history.py")
            return sorted(sh.OWNED)
    return []


def _resolve_reader_compatible_schemas(family: str) -> list[str]:
    """Read compatible schema aliases from scaffolds.reader_schemas()."""
    with _isolated_surface("orch") as surface_dir:
        scaffolds = _load_module_file("_script_guide_scaffolds", surface_dir / "scaffolds.py")
        compatible: set[str] = set()
        for requested, (fam, _) in scaffolds.SUPPORTED_FAMILIES.items():
            if fam == family:
                compatible.update(scaffolds.reader_schemas(requested))
        return sorted(compatible)


def _load_ks_transaction_constants() -> tuple[list[str], list[str]]:
    with _isolated_surface("ks") as surface_dir:
        tx = _load_module_file("_script_guide_ks_tx", surface_dir / "transactions.py")
        return sorted(tx.REQUEST_FIELDS), sorted(tx.EFFECTS)


def _compile_payload_contract(
    spec: CommandSpec,
    *,
    accepts_payload: bool = False,
    cli_defaults: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, Any]:
    """Compile payload_contract AST and optional minimal payload skeleton."""
    binding = spec.contract
    if binding.kind == "none":
        if binding.preconditions:
            return {
                "family": None,
                "schema_id": None,
                "schema_path": None,
                "anchor": binding.anchor,
                "accepts_payload_file": False,
                "request_envelope": None,
                "caller_fields": {},
                "script_owned_fields": [],
                "preconditions": list(binding.preconditions),
            }, None
        return None, None

    if binding.kind == "scaffold-index":
        with _isolated_surface("orch") as surface_dir:
            scaffolds = _load_module_file("_script_guide_scaffolds", surface_dir / "scaffolds.py")
            family_map = {}
            for req_name, (fam, writer) in sorted(scaffolds.SUPPORTED_FAMILIES.items()):
                family_map[req_name] = {
                    "family": fam,
                    "writer_command": writer,
                    "reader_schemas": sorted(scaffolds.reader_schemas(req_name)),
                }
        manifest = _ORCH_ARTIFACT_STORE.load_active_catalog_manifest()
        return {
            "family": "scaffold",
            "schema_id": manifest["catalog_id"],
            "schema_path": manifest["active_catalog_path"],
            "anchor": "workspace_root",
            "accepts_payload_file": False,
            "request_envelope": None,
            "supported_families": family_map,
            "caller_fields": {},
            "script_owned_fields": [],
            "preconditions": list(binding.preconditions),
        }, None

    if binding.kind == "semantic-model-amendment":
        catalog = _load_orch_catalog()
        policy = next((item for item in catalog.get("families", []) if item.get("name") == binding.family), None)
        if policy is None:
            raise KeyError(f"Unknown orchestration catalog family: {binding.family}")
        model_v1_path = ORCH_CONTRACT_DIR / "semantic-model-v1.schema.json"
        model_v1_doc = _COMPILER.load_schema(model_v1_path)
        script_owned = sorted({*_resolve_structural_fields(binding.structural_source), "partitions", "relations_present"})
        compiled_v1 = _COMPILER.compile_node(model_v1_doc, model_v1_path, exclude_fields=frozenset(script_owned))
        v1_fields = _extract_root_fields(compiled_v1)
        caller_fields: dict[str, Any] = {}
        for field_name in ("title", "summary", "basis", "nodes", "relations", "context"):
            if field_name in v1_fields:
                field_ast = dict(v1_fields[field_name])
                field_ast["required"] = False
                if field_name == "nodes":
                    field_ast.pop("min_items", None)
                caller_fields[field_name] = field_ast
        for remove_field in ("remove_node_ids", "remove_relation_ids"):
            caller_fields[remove_field] = {
                "type": "array",
                "required": False,
                "items": {"type": "string", "min_length": 1},
            }
        reader_compat = sorted({policy["schema"]["id"], *set(_resolve_reader_compatible_schemas(str(binding.family)))})
        payload_contract = {
            "family": binding.family,
            "schema_id": "semantic-model-amendment",
            "schema_path": None,
            "representation": "yaml-or-json",
            "anchor": policy.get("anchor"),
            "accepts_payload_file": accepts_payload,
            "locator_template": (policy.get("locator") or {}).get("template"),
            "identity": policy.get("identity"),
            "lifecycle": policy.get("lifecycle"),
            "bindings": (policy.get("relationships") or {}).get("bindings", []),
            "reader_compatible_schemas": reader_compat,
            "request_envelope": None,
            "caller_fields": caller_fields,
            "script_owned_fields": script_owned,
            "preconditions": list(binding.preconditions),
        }
        payload_example = {"summary": "<updated-summary>"} if accepts_payload else None
        return payload_contract, payload_example

    if binding.kind == "orchestration-catalog":
        catalog = _load_orch_catalog()
        policy = next((item for item in catalog.get("families", []) if item.get("name") == binding.family), None)
        if policy is None:
            raise KeyError(f"Unknown orchestration catalog family: {binding.family}")
        schema_info = policy["schema"]
        schema_path = ORCH_CONTRACT_DIR / schema_info["path"]
        schema_doc = _COMPILER.load_schema(schema_path)
        script_owned = _resolve_structural_fields(binding.structural_source)
        compiled_root = _COMPILER.compile_node(
            schema_doc, schema_path, exclude_fields=frozenset(script_owned)
        )
        caller_fields = _extract_root_fields(compiled_root, variant_index=binding.variant_index)
        root_conditionals = _extract_root_conditionals(compiled_root, variant_index=binding.variant_index)
        catalog_schemas = {schema_info["id"]} | {
            variant["schema"]["id"]
            for variant in policy.get("read_variants", [])
            if isinstance(variant, Mapping) and isinstance(variant.get("schema"), Mapping)
        }
        reader_compat = sorted(catalog_schemas | set(_resolve_reader_compatible_schemas(str(binding.family))))
        payload_contract = {
            "family": binding.family,
            "schema_id": schema_info["id"],
            "schema_path": schema_path.relative_to(REPO_ROOT).as_posix(),
            "representation": policy.get("representation"),
            "anchor": policy.get("anchor"),
            "accepts_payload_file": accepts_payload,
            "locator_template": (policy.get("locator") or {}).get("template"),
            "identity": policy.get("identity"),
            "lifecycle": policy.get("lifecycle"),
            "bindings": (policy.get("relationships") or {}).get("bindings", []),
            "reader_compatible_schemas": reader_compat or [schema_info["id"]],
            "request_envelope": None,
            "caller_fields": caller_fields,
            "script_owned_fields": script_owned,
            "preconditions": list(binding.preconditions),
        }
        if root_conditionals:
            payload_contract["conditional_constraints"] = root_conditionals
        payload_example = None
        if accepts_payload and caller_fields:
            root_ast: dict[str, Any] = {"type": "object", "fields": caller_fields}
            if root_conditionals:
                root_ast["conditional_constraints"] = root_conditionals
            payload_example = synthesize_example_from_ast(root_ast, context_defaults=cli_defaults)
        return payload_contract, payload_example

    if binding.kind == "orchestration-standalone":
        assert binding.schema_relpath is not None
        schema_path = REPO_ROOT / binding.schema_relpath
        schema_doc = _COMPILER.load_schema(schema_path)
        script_owned = _resolve_structural_fields(binding.structural_source)
        compiled_root = _COMPILER.compile_node(
            schema_doc, schema_path, exclude_fields=frozenset(script_owned)
        )
        caller_fields = _extract_root_fields(compiled_root, variant_index=binding.variant_index)
        root_conditionals = _extract_root_conditionals(compiled_root, variant_index=binding.variant_index)
        payload_contract = {
            "family": binding.family,
            "schema_id": binding.schema_id or schema_doc.get("$id"),
            "schema_path": binding.schema_relpath,
            "representation": "yaml-or-json",
            "anchor": binding.anchor or "workspace_root",
            "accepts_payload_file": accepts_payload,
            "request_envelope": None,
            "caller_fields": caller_fields,
            "script_owned_fields": script_owned,
            "preconditions": list(binding.preconditions),
        }
        if root_conditionals:
            payload_contract["conditional_constraints"] = root_conditionals
        payload_example = None
        if accepts_payload and caller_fields:
            root_ast = {"type": "object", "fields": caller_fields}
            if root_conditionals:
                root_ast["conditional_constraints"] = root_conditionals
            payload_example = synthesize_example_from_ast(root_ast, context_defaults=cli_defaults)
        return payload_contract, payload_example

    if binding.kind == "ks-mutation":
        assert binding.schema_relpath is not None
        schema_path = REPO_ROOT / binding.schema_relpath
        schema_doc = _COMPILER.load_schema(schema_path)
        compiled_record = _COMPILER.compile_node(schema_doc, schema_path)
        record_fields = compiled_record.get("fields", {})
        request_fields, effects = _load_ks_transaction_constants()
        envelope_fields: dict[str, Any] = {}
        for field in request_fields:
            if field == "effect":
                envelope_fields[field] = {"type": "string", "required": True, "enum": effects}
            elif field == "kind":
                envelope_fields[field] = {"type": "string", "required": True, "const": "note"}
            elif field == "path":
                envelope_fields[field] = {
                    "type": "string", "required": True,
                    "pattern": r"^notes/[a-z0-9/_-]+/[a-z0-9][a-z0-9._-]*\.md$",
                }
            elif field == "expected_digest":
                envelope_fields[field] = {
                    "type": "string", "nullable": True, "required": True,
                    "pattern": r"^sha256:[0-9a-f]{64}$",
                }
            elif field == "record":
                envelope_fields[field] = {
                    "type": "object", "required": True,
                    "additional_properties": False,
                    "fields": record_fields,
                }
            elif field == "body":
                envelope_fields[field] = {"type": "string", "required": True, "min_length": 1}
            else:
                envelope_fields[field] = {"type": "any", "required": True}

        payload_contract = {
            "family": binding.family,
            "schema_id": binding.schema_id or schema_doc.get("$id"),
            "schema_path": binding.schema_relpath,
            "representation": "yaml-or-json-request-envelope",
            "anchor": binding.anchor or "knowledge_root",
            "accepts_payload_file": accepts_payload,
            "request_envelope": {
                "required_fields": request_fields,
                "effects": effects,
                "fields": envelope_fields,
            },
            "caller_fields": record_fields,
            "script_owned_fields": [],
            "preconditions": list(binding.preconditions),
        }
        payload_example = None
        if accepts_payload and spec.command in ("write-note", "mutate-knowledge"):
            rec_example = synthesize_example_from_ast({"type": "object", "fields": record_fields})
            rec_example["schema_version"] = 3
            rec_example["perspective"] = "<leaf-perspective>"
            rec_example["status"] = "draft"
            payload_example = {
                "effect": "create",
                "kind": "note",
                "path": "notes/<leaf-perspective>/example-note.md",
                "expected_digest": None,
                "record": rec_example,
                "body": "# Title\n\nConcise note body.\n",
            }
        return payload_contract, payload_example

    if binding.kind == "infrastructure-catalog":
        catalog = _load_infra_catalog()
        fam_entry = (catalog.get("families") or {}).get(binding.family)
        if not fam_entry:
            raise KeyError(f"Unknown infrastructure catalog family: {binding.family}")
        schema_path = INFRA_CONTRACT_DIR / fam_entry["schema"]
        schema_doc = _COMPILER.load_schema(schema_path)
        compiled_root = _COMPILER.compile_node(schema_doc, schema_path)
        caller_fields = _extract_root_fields(compiled_root, variant_index=binding.variant_index)
        payload_contract = {
            "family": binding.family,
            "schema_id": schema_doc.get("$id") or binding.family,
            "schema_path": schema_path.relative_to(REPO_ROOT).as_posix(),
            "representation": fam_entry.get("representation", "yaml"),
            "anchor": binding.anchor or "workspace_root",
            "accepts_payload_file": accepts_payload,
            "request_envelope": None,
            "caller_fields": caller_fields,
            "script_owned_fields": [],
            "preconditions": list(binding.preconditions),
        }
        payload_example = None
        if accepts_payload and caller_fields:
            payload_example = synthesize_example_from_ast(
                {"type": "object", "fields": caller_fields},
                context_defaults=cli_defaults,
            )
        return payload_contract, payload_example

    if binding.kind == "work-bundle-schema":
        assert binding.schema_relpath is not None
        schema_path = REPO_ROOT / binding.schema_relpath
        schema_doc = _COMPILER.load_schema(schema_path)
        compiled_root = _COMPILER.compile_node(schema_doc, schema_path)
        caller_fields = _extract_root_fields(compiled_root, variant_index=binding.variant_index)
        payload_contract = {
            "family": binding.family,
            "schema_id": binding.schema_id or schema_doc.get("$id"),
            "schema_path": binding.schema_relpath,
            "representation": "json-or-yaml",
            "anchor": binding.anchor or "workspace_root",
            "accepts_payload_file": accepts_payload,
            "request_envelope": None,
            "caller_fields": caller_fields,
            "script_owned_fields": [],
            "preconditions": list(binding.preconditions),
        }
        payload_example = None
        if accepts_payload and spec.command == "stage-event-append" and caller_fields:
            payload_example = synthesize_example_from_ast({"type": "object", "fields": caller_fields})
        return payload_contract, payload_example

    return None, None


# ---------------------------------------------------------------------------
# Guide Data Builders (Level 0, Cross-Surface Level 0, Level 1, Level 2)
# ---------------------------------------------------------------------------

def build_level0(surface: str) -> dict[str, Any]:
    script = SURFACE_SCRIPTS[surface]
    cats = []
    total = 0
    for cat in _CATEGORIES_BY_SURFACE[surface]:
        count = sum(1 for cmd in _COMMANDS_BY_SURFACE[surface] if cmd.category == cat.slug)
        total += count
        cats.append({"slug": cat.slug, "summary": cat.summary, "command_count": count})
    return {
        "level": 0,
        "surface": surface,
        "script": script,
        "canonical_command_count": total,
        "categories": cats,
        "next": f"Run '{script} guide <category>' for commands or '{script} guide <command>' for contract AST.",
    }


def build_level0_all() -> dict[str, Any]:
    surfaces = [build_level0(s) for s in SURFACES]
    return {
        "level": 0,
        "scope": "all",
        "total_canonical_commands": sum(item["canonical_command_count"] for item in surfaces),
        "surfaces": surfaces,
        "next": "Run '<script> guide <category>' for commands or '<script> guide <command>' for contract AST.",
    }


def build_level1(
    surface: str,
    category_slug: str,
    *,
    active_parser: argparse.ArgumentParser | None = None,
    active_routes: Mapping[str, Callable[[list[str]], int]] | None = None,
) -> dict[str, Any]:
    cat = _CATEGORY_MAP[(surface, category_slug)]
    script = SURFACE_SCRIPTS[surface]
    items = []
    # Load surface dispatcher once if needed for introspecting required inputs
    loaded_parser = active_parser
    loaded_routes = active_routes
    if surface in ("orch", "ks", "remote") and loaded_parser is None:
        with _isolated_surface(surface) as surface_dir:
            disp = _load_module_file(f"_script_guide_{surface}_dispatcher", surface_dir / "dispatcher.py")
            loaded_parser = disp.build_parser()

    for spec in _COMMANDS_BY_SURFACE[surface]:
        if spec.category != category_slug:
            continue
        subparser = _get_live_subparser(surface, spec.command, active_parser=loaded_parser, active_routes=loaded_routes)
        cli_args, _ = introspect_parser_args(subparser)
        req_inputs = [
            (arg["flags"][0] if arg["flags"] else f"<{arg['name']}>")
            for arg in cli_args
            if arg["required"]
        ]
        items.append({
            "command": spec.command,
            "effect_kind": spec.effect_kind,
            "summary": spec.summary,
            "required_inputs": req_inputs,
            "contract_family": spec.contract.family,
        })

    return {
        "level": 1,
        "surface": surface,
        "script": script,
        "category": cat.slug,
        "summary": cat.summary,
        "command_count": len(items),
        "commands": items,
        "next": f"Run '{script} guide <command>' for full flags and payload AST.",
    }


def build_level2(
    surface: str,
    target: str,
    *,
    active_parser: argparse.ArgumentParser | None = None,
    active_routes: Mapping[str, Callable[[list[str]], int]] | None = None,
) -> dict[str, Any]:
    script = SURFACE_SCRIPTS[surface]

    # Retired route -> typed migration pointer
    if (surface, target) in _RETIRED_MAP:
        retired = _RETIRED_MAP[(surface, target)]
        return {
            "level": 2,
            "status": "retired",
            "surface": surface,
            "script": script,
            "category": None,
            "command": retired.command,
            "alias_of": None,
            "retired_replacement": retired.replacement,
            "error_code": retired.error_code,
            "summary": retired.note,
            "next": f"Run '{script} guide {retired.replacement}' for current usage.",
        }

    # Alias -> resolve to canonical AST with alias_of notice
    alias_of: str | None = None
    canonical_name = target
    if (surface, target) in _ALIAS_MAP:
        canonical_name = _ALIAS_MAP[(surface, target)].canonical
        alias_of = canonical_name

    spec = _COMMAND_MAP.get((surface, canonical_name))
    if spec is None:
        raise KeyError(target)

    subparser = _get_live_subparser(surface, spec.command, active_parser=active_parser, active_routes=active_routes)
    cli_args, resolution_flags = introspect_parser_args(subparser)
    accepts_payload = _command_accepts_payload_file(spec.command, cli_args)
    cli_defaults = {arg["name"]: arg["default"] for arg in cli_args if arg.get("default") is not None}
    payload_contract, payload_example = _compile_payload_contract(
        spec, accepts_payload=accepts_payload, cli_defaults=cli_defaults
    )

    minimal_example: dict[str, Any] = {
        "cli": _build_cli_skeleton(surface, spec.command, cli_args),
    }
    if payload_example is not None:
        minimal_example["payload"] = payload_example

    ast = {
        "level": 2,
        "status": "alias" if alias_of else "canonical",
        "surface": surface,
        "script": script,
        "category": spec.category,
        "command": spec.command,
        "alias_of": alias_of,
        "retired_replacement": None,
        "summary": spec.summary,
        "effect_kind": spec.effect_kind,
        "workspace_resolution_flags": resolution_flags,
        "cli_args": cli_args,
        "payload_contract": payload_contract,
        "output_contract": {
            "write_effect": spec.contract.write_effect,
            "index_effect": spec.contract.index_effect,
        },
        "error_codes": list(spec.contract.error_codes),
        "minimal_example": minimal_example,
    }
    if alias_of:
        ast["requested_alias"] = target
    return ast


# ---------------------------------------------------------------------------
# Compact Text Renderers (Default Output & Top-Level --help Epilog)
# ---------------------------------------------------------------------------

def render_help_epilog(surface: str) -> str:
    data = build_level0(surface)
    script = data["script"]
    width = max(len(c["slug"]) for c in data["categories"])
    lines = [f"Command categories ({data['canonical_command_count']} canonical commands):"]
    for cat in data["categories"]:
        lines.append(f"  {cat['slug']:<{width}}  ({cat['command_count']:>2})  {cat['summary']}")
    lines.append("")
    if surface == "wb":
        lines.append("Config root: pass --config-root <path> (before or after the subcommand, before --) or set WB_CONFIG_ROOT (default: ~/.work-bundle; WORK_BUNDLE_CONFIG_ROOT is rejected).")
    lines.append(f"Run '{script} guide <category|command>' for categorized usage and contract AST.")
    if surface == "wb":
        lines.append("Run 'wb.py guide --all' to list categories across wb.py, orch.py, ks.py, and remote.py.")
    return "\n".join(lines)


def _format_scalar_extras(node: Mapping[str, Any]) -> list[str]:
    extras: list[str] = []
    if "const" in node:
        extras.append(f"const={node['const']!r}")
    if "enum" in node:
        vals = node["enum"]
        shown = ", ".join("null" if v is None else str(v) for v in vals[:12])
        if len(vals) > 12:
            shown += ", ..."
        extras.append(f"enum=[{shown}]")
    if "pattern" in node:
        extras.append(f"pattern={node['pattern']}")
    if "format" in node:
        extras.append(f"format={node['format']}")
    if "min_items" in node:
        extras.append(f"minItems={node['min_items']}")
    if "min_properties" in node:
        extras.append(f"minProperties={node['min_properties']}")
    if node.get("additional_properties") is False:
        extras.append("closed")
    return extras


def _format_variants(
    variants: list[Any],
    combinator: str,
    indent: int,
    max_depth: int,
) -> list[str]:
    lines: list[str] = []
    prefix = " " * indent
    for idx, var in enumerate(variants, start=1):
        if not isinstance(var, dict):
            continue
        if "ref_cycle" in var:
            lines.append(f"{prefix}[{combinator} #{idx}]: $ref cycle ({var['ref_cycle']})")
            continue
        vt = var.get("type") or ("object" if var.get("fields") else "constraint")
        if var.get("nullable"):
            vt = f"{vt}|null"
        extras = _format_scalar_extras(var)
        if var.get("required_fields") and not var.get("fields"):
            extras.append("requires=[" + ", ".join(var["required_fields"]) + "]")
        extra_str = ("  " + "; ".join(extras)) if extras else ""
        lines.append(f"{prefix}[{combinator} #{idx}]: {vt}{extra_str}")
        if max_depth > 0 and isinstance(var.get("fields"), dict) and var["fields"]:
            lines.extend(_format_field_tree(var["fields"], indent=indent + 2, max_depth=max_depth - 1))
    return lines


def _format_field_tree(fields: Mapping[str, Any], indent: int = 2, max_depth: int = 4) -> list[str]:
    lines: list[str] = []
    prefix = " " * indent
    for name, node in fields.items():
        if not isinstance(node, dict):
            continue
        req = "required" if node.get("required") else "optional"
        t = node.get("type")
        items = node.get("items") if isinstance(node.get("items"), dict) else None
        if t == "array" and items is not None:
            it_type = items.get("type")
            if isinstance(it_type, str):
                t = f"array[{it_type}]"
            elif items.get("combinator"):
                t = f"array[{items['combinator']}]"
            elif items.get("fields"):
                t = "array[object]"
        if not t and node.get("variants"):
            t = node.get("combinator", "oneOf")
        if node.get("nullable"):
            t = f"{t}|null"
        extras = _format_scalar_extras(node)
        if items is not None and not items.get("fields") and not items.get("variants"):
            for item_extra in _format_scalar_extras(items):
                extras.append(f"item:{item_extra}")
        extra_str = ("  " + "; ".join(extras)) if extras else ""
        lines.append(f"{prefix}{name}: {t} ({req}){extra_str}")
        if max_depth > 0:
            if isinstance(node.get("fields"), dict) and node["fields"]:
                lines.extend(_format_field_tree(node["fields"], indent=indent + 2, max_depth=max_depth - 1))
            if isinstance(node.get("variants"), list) and node["variants"]:
                lines.extend(_format_variants(node["variants"], str(node.get("combinator") or "oneOf"), indent=indent + 2, max_depth=max_depth - 1))
            if items is not None:
                if isinstance(items.get("fields"), dict) and items["fields"]:
                    lines.append(f"{prefix}  [item]:")
                    lines.extend(_format_field_tree(items["fields"], indent=indent + 4, max_depth=max_depth - 1))
                if isinstance(items.get("variants"), list) and items["variants"]:
                    lines.extend(_format_variants(items["variants"], str(items.get("combinator") or "oneOf"), indent=indent + 2, max_depth=max_depth - 1))
    return lines


def render_compact(data: Mapping[str, Any]) -> str:
    level = data.get("level")
    if level == "multi":
        blocks = [render_compact(item) for item in data.get("items") or ()]
        return "\n\n---\n\n".join(blocks)

    if level == 0 and data.get("scope") == "all":
        lines = [f"WorkBundle CLI Surfaces ({data['total_canonical_commands']} canonical commands):"]
        for surf in data["surfaces"]:
            lines.append("")
            lines.append(f"[{surf['script']}] ({surf['canonical_command_count']} canonical commands)")
            width = max(len(c["slug"]) for c in surf["categories"])
            for cat in surf["categories"]:
                lines.append(f"  {cat['slug']:<{width}}  ({cat['command_count']:>2})  {cat['summary']}")
        lines.append("")
        lines.append(data["next"])
        return "\n".join(lines)

    if level == 0:
        width = max(len(c["slug"]) for c in data["categories"])
        lines = [f"{data['script']} categories ({data['canonical_command_count']} canonical commands):"]
        for cat in data["categories"]:
            lines.append(f"  {cat['slug']:<{width}}  ({cat['command_count']:>2})  {cat['summary']}")
        lines.append("")
        if data.get("surface") == "wb":
            lines.append("Config root: --config-root <path> (before or after the subcommand, before --) > WB_CONFIG_ROOT > ~/.work-bundle (WORK_BUNDLE_CONFIG_ROOT is not supported).")
        lines.append(data["next"])
        return "\n".join(lines)

    if level == 1:
        width = max((len(c["command"]) for c in data["commands"]), default=10)
        lines = [f"{data['script']} :: {data['category']} ({data['command_count']} commands)"]
        lines.append(f"  {data['summary']}")
        lines.append("")
        for cmd in data["commands"]:
            req = f"  req: {', '.join(cmd['required_inputs'])}" if cmd["required_inputs"] else ""
            fam = f"  [{cmd['contract_family']}]" if cmd["contract_family"] else ""
            lines.append(f"  {cmd['command']:<{width}}  ({cmd['effect_kind']:<10})  {cmd['summary']}{fam}{req}")
        lines.append("")
        lines.append(data["next"])
        return "\n".join(lines)

    # Level 2
    if data.get("status") == "retired":
        lines = [
            f"{data['script']} {data['command']} [RETIRED]",
            f"  Replacement: {data['retired_replacement']}",
            f"  Error code:  {data['error_code']}",
            f"  Note:        {data['summary']}",
            f"  {data['next']}",
        ]
        return "\n".join(lines)

    header = f"{data['script']} {data['command']} [{data['category']} | {data['effect_kind']}]"
    lines = [header, f"  {data['summary']}"]
    if data.get("alias_of"):
        lines.append(f"  Alias: '{data.get('requested_alias')}' -> canonical '{data['alias_of']}'")

    if data.get("cli_args"):
        lines.append("")
        lines.append("CLI Arguments:")
        for arg in data["cli_args"]:
            label = "/".join(arg["flags"]) if arg["flags"] else f"<{arg['name']}>"
            req = "required" if arg["required"] else "optional"
            meta = [arg["type"], req]
            if arg.get("choices"):
                meta.append("choices=" + "|".join(str(c) for c in arg["choices"]))
            if arg.get("mutex_group"):
                meta.append(arg["mutex_group"])
            if arg.get("default") not in (None, False, []):
                meta.append(f"default={arg['default']!r}")
            help_part = f" — {arg['help']}" if arg.get("help") else ""
            lines.append(f"  {label} ({', '.join(meta)}){help_part}")

    if data.get("workspace_resolution_flags"):
        lines.append(f"  Workspace resolution: {', '.join(data['workspace_resolution_flags'])}")

    pc = data.get("payload_contract")
    if isinstance(pc, dict):
        accepts_payload = bool(pc.get("accepts_payload_file"))
        lines.append("")
        if pc.get("family"):
            if accepts_payload:
                lines.append(f"Payload Contract: {pc.get('family')} ({pc.get('schema_id')})")
            else:
                lines.append(f"Referenced Schema: {pc.get('family')} ({pc.get('schema_id')}) [no payload file input]")
        if pc.get("schema_path"):
            lines.append(f"  Schema: {pc['schema_path']}")
        if pc.get("locator_template"):
            lines.append(f"  Locator: {pc['locator_template']} (anchor: {pc.get('anchor')})")
        if pc.get("identity"):
            ident = pc["identity"]
            lines.append(f"  Identity: {ident.get('field')} matches {ident.get('pattern')}")
        if pc.get("script_owned_fields"):
            lines.append(f"  Script-owned (DO NOT supply): {', '.join(pc['script_owned_fields'])}")
        if pc.get("preconditions"):
            lines.append("  Preconditions:")
            for pre in pc["preconditions"]:
                lines.append(f"    - {pre}")
        if accepts_payload and isinstance(pc.get("request_envelope"), dict):
            lines.append("  Request Envelope:")
            lines.extend(_format_field_tree(pc["request_envelope"].get("fields", {}), indent=4, max_depth=3))
        elif accepts_payload and isinstance(pc.get("caller_fields"), dict) and pc["caller_fields"]:
            lines.append("  Caller Fields:")
            lines.extend(_format_field_tree(pc["caller_fields"], indent=4, max_depth=4))
        elif isinstance(pc.get("supported_families"), dict):
            lines.append("  Supported Scaffold Families:")
            for k, v in pc["supported_families"].items():
                lines.append(f"    {k} -> {v['writer_command']} (schemas: {', '.join(v['reader_schemas'])})")
        elif not accepts_payload and pc.get("caller_fields"):
            lines.append(f"  Note: Pass '--format json' to inspect the full referenced schema AST ({len(pc['caller_fields'])} top-level fields).")

    oc = data.get("output_contract") or {}
    lines.append("")
    lines.append(f"Effects: write={oc.get('write_effect')} | index={oc.get('index_effect')}")
    if data.get("error_codes"):
        lines.append(f"Error codes: {', '.join(data['error_codes'])}")
    example = data.get("minimal_example") or {}
    if example.get("cli"):
        lines.append(f"Example CLI: {example['cli']}")
    if "payload" in example:
        lines.append("Example Payload:")
        payload_text = yaml.safe_dump(example["payload"], sort_keys=False, allow_unicode=True).rstrip()
        for pline in payload_text.splitlines():
            lines.append("  " + pline)
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Uniform `guide` Subcommand Parser & Executor
# ---------------------------------------------------------------------------

def build_guide_parser(surface: str) -> argparse.ArgumentParser:
    from invocation_observation import ObservedArgumentParser

    script = SURFACE_SCRIPTS[surface]
    parser = ObservedArgumentParser(
        prog=f"{script} guide",
        description=f"Progressive categorized CLI guide and contract AST for {script}.",
    )
    add_guide_arguments(parser, surface)
    return parser


def add_guide_arguments(parser: argparse.ArgumentParser, surface: str) -> None:
    parser.add_argument(
        "target",
        nargs="*",
        help="Optional category slug(s) or command name(s) (omit for Level 0 categories).",
    )
    parser.add_argument(
        "--format",
        choices=("compact", "json"),
        default="compact",
        help="Output format (default: compact).",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        dest="all_surfaces",
        help="List Level 0 categories across wb.py, orch.py, ks.py, and remote.py.",
    )
    # Accept and ignore common workspace resolution flags on `guide` so agents copying
    # a standard invocation template do not hit CLI_ARGUMENT_ERROR.
    existing_flags = {opt for action in parser._actions for opt in action.option_strings}
    for flag in ("--workspace-root", "--project-root", "--config-root", "--cwd"):
        if flag not in existing_flags:
            parser.add_argument(flag, default=None, help=argparse.SUPPRESS)


def _resolve_single_guide_target(
    surface: str,
    target: str,
    *,
    active_parser: argparse.ArgumentParser | None = None,
    active_routes: Mapping[str, Callable[[list[str]], int]] | None = None,
) -> dict[str, Any] | None:
    if (surface, target) in _CATEGORY_MAP:
        return build_level1(surface, target, active_parser=active_parser, active_routes=active_routes)
    if (surface, target) in _COMMAND_MAP or (surface, target) in _ALIAS_MAP or (surface, target) in _RETIRED_MAP:
        return build_level2(surface, target, active_parser=active_parser, active_routes=active_routes)
    return None


def run_guide(
    surface: str,
    target: str | Sequence[str] | None,
    *,
    fmt: str = "compact",
    all_surfaces: bool = False,
    active_parser: argparse.ArgumentParser | None = None,
    active_routes: Mapping[str, Callable[[list[str]], int]] | None = None,
) -> int:
    from invocation_observation import report_failure

    script = SURFACE_SCRIPTS[surface]
    if target is None:
        targets: list[str] = []
    elif isinstance(target, str):
        targets = [target]
    else:
        targets = [str(item) for item in target if str(item)]

    if all_surfaces:
        if targets:
            report_failure(
                code="CLI_ARGUMENT_ERROR",
                message=f"Use '{script} guide --all' without a target, or '{script} guide <category|command>'.",
                code_safe=True,
                message_safe=True,
            )
            print("error: --all cannot be combined with a category or command target.", file=sys.stderr)
            print(f"Hint: Run '{script} guide --all' or '{script} guide <category|command>'.", file=sys.stderr)
            return 2
        data: dict[str, Any] = build_level0_all()
    elif not targets:
        data = build_level0(surface)
    elif len(targets) == 1:
        resolved = _resolve_single_guide_target(
            surface, targets[0], active_parser=active_parser, active_routes=active_routes
        )
        if resolved is None:
            safe_msg, hint = _unknown_guide_target_messages(surface, targets[0])
            report_failure(code="CLI_GUIDE_UNKNOWN_TARGET", message=safe_msg, code_safe=True, message_safe=True)
            print(f"{script} guide: error: unknown category or command.", file=sys.stderr)
            print(hint, file=sys.stderr)
            return 2
        data = resolved
    else:
        items: list[dict[str, Any]] = []
        for single in targets:
            resolved = _resolve_single_guide_target(
                surface, single, active_parser=active_parser, active_routes=active_routes
            )
            if resolved is None:
                safe_msg, hint = _unknown_guide_target_messages(surface, single)
                report_failure(code="CLI_GUIDE_UNKNOWN_TARGET", message=safe_msg, code_safe=True, message_safe=True)
                print(f"{script} guide: error: unknown category or command.", file=sys.stderr)
                print(hint, file=sys.stderr)
                return 2
            items.append(resolved)
        data = {"level": "multi", "surface": surface, "script": script, "items": items}

    if fmt == "json":
        print(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(render_compact(data))
    return 0


# ---------------------------------------------------------------------------
# Pre-Strict CLI Error Diagnostics (CLI stderr hints + safe v1 SQLite JSON)
# ---------------------------------------------------------------------------

def _suggest_target(
    surface: str,
    raw_token: str | None,
    *,
    allow_categories: bool,
) -> tuple[str, str] | None:
    """Resolve closed synonym, cross-surface exact match, or close match without echoing raw_token."""
    if not raw_token or raw_token.startswith("-"):
        return None
    hint = _COMMON_TARGET_HINTS.get((surface, raw_token))
    if hint is not None:
        h_surf, h_target = hint
        if allow_categories or (h_surf, h_target) in _COMMAND_MAP:
            return h_surf, h_target
    # Check exact match on sibling surfaces (e.g. wb.py guide write-spec -> orch.py guide write-spec)
    for other in SURFACES:
        if other == surface:
            continue
        if (other, raw_token) in _COMMAND_MAP:
            return other, raw_token
        if (other, raw_token) in _ALIAS_MAP:
            return other, _ALIAS_MAP[(other, raw_token)].canonical
        if (other, raw_token) in _RETIRED_MAP:
            return other, _RETIRED_MAP[(other, raw_token)].replacement
        if allow_categories and (other, raw_token) in _CATEGORY_MAP:
            return other, raw_token
    # Close match on current surface
    candidates = canonical_command_names(surface)
    if allow_categories:
        candidates = tuple(c.slug for c in _CATEGORIES_BY_SURFACE[surface]) + candidates
    matches = difflib.get_close_matches(raw_token, candidates, n=1, cutoff=0.6)
    if matches:
        return surface, matches[0]
    return None


def _unknown_guide_target_messages(surface: str, raw_token: str | None) -> tuple[str, str]:
    script = SURFACE_SCRIPTS[surface]
    suggestion = _suggest_target(surface, raw_token, allow_categories=True)
    if suggestion is not None:
        s_surf, s_target = suggestion
        s_script = SURFACE_SCRIPTS[s_surf]
        if s_surf != surface:
            safe_msg = f"Unknown guide target on '{script}'. Found on '{s_script}': run '{s_script} guide {s_target}'."
            hint = f"Hint: Found on '{s_script}'. Run '{s_script} guide {s_target}' or '{script} guide'."
        else:
            safe_msg = f"Unknown guide target. Closest match: {s_target}. Run '{script} guide {s_target}'."
            hint = f"Hint: Did you mean '{s_target}'? Run '{script} guide {s_target}' or '{script} guide'."
        return safe_msg, hint
    return (
        f"Unknown guide target. Run '{script} guide' for categorized commands.",
        f"Hint: Run '{script} guide' to list categories, or '{script} guide --all' for all surfaces.",
    )


def closest_canonical_command(surface: str, raw_token: str | None) -> str | None:
    if not raw_token or raw_token.startswith("-"):
        return None
    hint = _COMMON_TARGET_HINTS.get((surface, raw_token))
    if hint is not None and hint[0] == surface and (surface, hint[1]) in _COMMAND_MAP:
        return hint[1]
    canonical = canonical_command_names(surface)
    matches = difflib.get_close_matches(raw_token, canonical, n=1, cutoff=0.6)
    return matches[0] if matches else None


def closest_guide_target(surface: str, raw_token: str | None) -> str | None:
    suggestion = _suggest_target(surface, raw_token, allow_categories=True)
    if suggestion is not None and suggestion[0] == surface:
        return suggestion[1]
    return None


def _known_parser_tokens(parser: argparse.ArgumentParser) -> set[str]:
    tokens: set[str] = set()
    for action in getattr(parser, "_actions", ()):
        for opt in action.option_strings:
            tokens.add(opt)
        if not action.option_strings and action.dest != argparse.SUPPRESS:
            tokens.add(action.dest)
            if isinstance(action.metavar, str):
                tokens.add(action.metavar)
    return tokens


def _extract_safe_flag_detail(parser: argparse.ArgumentParser, message: str) -> str:
    known = _known_parser_tokens(parser)
    if message.startswith("the following arguments are required: "):
        raw_items = [item.strip() for item in message.split(": ", 1)[1].split(",")]
        safe_items = [item for item in raw_items if item in known]
        if safe_items:
            return f"Missing required arguments: {', '.join(safe_items)}."
        return "Missing required arguments."
    if message.startswith("argument ") and ":" in message:
        header = message[len("argument "):message.index(":")]
        safe_flags = [tok.strip() for tok in header.split("/") if tok.strip() in known]
        if safe_flags:
            return f"Invalid argument {'/'.join(safe_flags)}."
        return "Invalid argument value."
    if message.startswith("unrecognized arguments:"):
        return "Unrecognized arguments."
    if "not allowed with argument " in message or "one of the arguments " in message:
        safe_flags = [tok for tok in re.findall(r"--[a-zA-Z0-9_-]+|-[a-zA-Z0-9]", message) if tok in known]
        if safe_flags:
            return f"Mutually exclusive arguments: {', '.join(dict.fromkeys(safe_flags))}."
        return "Mutually exclusive argument constraint."
    return "Invalid CLI arguments."


def diagnose_unknown_command(surface: str, raw_token: str | None = None) -> tuple[str, str, str]:
    """Return (safe_code, safe_sqlite_message, stderr_hint) without retaining raw_token."""
    script = SURFACE_SCRIPTS[surface]
    suggestion = _suggest_target(surface, raw_token, allow_categories=False)
    if suggestion is not None:
        s_surf, s_cmd = suggestion
        s_script = SURFACE_SCRIPTS[s_surf]
        if s_surf != surface:
            safe_msg = f"Command belongs to '{s_script}': {s_cmd}. Run '{s_script} guide {s_cmd}'."
            hint = f"Hint: '{s_cmd}' belongs to '{s_script}'. Run '{s_script} guide {s_cmd}' or '{script} guide'."
        else:
            safe_msg = f"Closest command: {s_cmd}. Run '{script} guide {s_cmd}'."
            hint = f"Hint: Did you mean '{s_cmd}'? Run '{script} guide {s_cmd}' for usage and contract AST, or '{script} guide' for categories."
        return "CLI_UNKNOWN_COMMAND", safe_msg, hint
    safe_msg = f"Run '{script} guide' for categorized commands."
    hint = f"Hint: Run '{script} guide' to browse command categories, or '{script} --help' for an overview."
    return "CLI_UNKNOWN_COMMAND", safe_msg, hint


def diagnose_parser_error(
    parser: argparse.ArgumentParser,
    message: str,
    *,
    session_command: str | None = None,
    command_absent: bool = False,
    unknown_command: bool = False,
) -> tuple[str, str, str | None]:
    """Classify an argparse error into (safe_code, safe_sqlite_message, stderr_hint).

    Guaranteed never to echo or persist unknown caller tokens or canary strings.
    """
    surface = getattr(parser, "guide_surface", None) or surface_from_prog(getattr(parser, "prog", None))
    script = SURFACE_SCRIPTS.get(surface, "") if surface else ""

    if command_absent:
        if surface:
            return (
                "CLI_COMMAND_REQUIRED",
                f"Run '{script} guide' for categorized commands.",
                f"Hint: Run '{script} guide' to browse command categories, or '{script} --help' for an overview.",
            )
        return "CLI_COMMAND_REQUIRED", "A subcommand is required.", None

    if unknown_command:
        raw_choice = None
        choice_match = re.search(r"invalid choice: '([^']+)'", message)
        if choice_match:
            raw_choice = choice_match.group(1)
        elif message.startswith("unknown command: "):
            raw_choice = message[len("unknown command: "):].strip()
        if surface:
            return diagnose_unknown_command(surface, raw_choice)
        return "CLI_UNKNOWN_COMMAND", "Unknown command.", None

    detail = _extract_safe_flag_detail(parser, message)
    canonical_cmd: str | None = None
    if surface:
        prog_parts = str(getattr(parser, "prog", "")).split()
        if len(prog_parts) >= 2:
            canonical_cmd = canonicalize_command_name(surface, prog_parts[1])
        if canonical_cmd is None and session_command:
            canonical_cmd = canonicalize_command_name(surface, session_command)

    if surface and canonical_cmd == "guide":
        guide_cmd = f"{script} guide"
        return (
            "CLI_ARGUMENT_ERROR",
            f"{detail} Run '{guide_cmd}'.",
            f"Hint: Run '{guide_cmd} [category|command ...]' or '{guide_cmd} --all'.",
        )
    if surface and canonical_cmd:
        guide_cmd = f"{script} guide {canonical_cmd}"
        return (
            "CLI_ARGUMENT_ERROR",
            f"{detail} Run '{guide_cmd}'.",
            f"Hint: Run '{guide_cmd}' for flags, schema AST, and minimal example.",
        )
    if surface:
        return (
            "CLI_ARGUMENT_ERROR",
            f"{detail} Run '{script} guide'.",
            f"Hint: Run '{script} guide' to browse command categories.",
        )
    return "CLI_ARGUMENT_ERROR", detail, None


# ---------------------------------------------------------------------------
# Registry Integrity Verification Helper (used by parity tests)
# ---------------------------------------------------------------------------

def validate_registry_invariants() -> list[str]:
    """Verify static structural invariants (disjoint slugs, valid categories, valid alias/retired targets)."""
    errors: list[str] = []
    for surface in SURFACE_SCRIPTS:
        cat_slugs = {c.slug for c in _CATEGORIES_BY_SURFACE[surface]}
        canon_names = {c.command for c in _COMMANDS_BY_SURFACE[surface]}
        alias_names = {a.alias for a in ALIASES if a.surface == surface}
        retired_names = {r.command for r in RETIRED if r.surface == surface}

        all_cmd_names = canon_names | alias_names | retired_names
        overlap = cat_slugs & all_cmd_names
        if overlap:
            errors.append(f"{surface}: category/command overlap: {sorted(overlap)}")

        for cmd in _COMMANDS_BY_SURFACE[surface]:
            if cmd.category not in cat_slugs:
                errors.append(f"{surface}: command {cmd.command} references unknown category {cmd.category}")
            if cmd.effect_kind not in {"read", "write", "lifecycle", "diagnostic"}:
                errors.append(f"{surface}: command {cmd.command} has invalid effect_kind {cmd.effect_kind}")

        for alias in (a for a in ALIASES if a.surface == surface):
            if alias.canonical not in canon_names:
                errors.append(f"{surface}: alias {alias.alias} targets unknown canonical {alias.canonical}")
            if alias.alias in canon_names or alias.alias in retired_names:
                errors.append(f"{surface}: alias {alias.alias} collides with canonical or retired name")

        for ret in (r for r in RETIRED if r.surface == surface):
            if ret.replacement not in canon_names:
                errors.append(f"{surface}: retired {ret.command} replacement {ret.replacement} is not canonical")
            if ret.command in canon_names or ret.command in alias_names:
                errors.append(f"{surface}: retired {ret.command} collides with canonical or alias name")

    return errors
