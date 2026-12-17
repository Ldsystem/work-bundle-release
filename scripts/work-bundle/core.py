from __future__ import annotations

import argparse
import os
import importlib.util
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from invocation_observation import observation_active, report_failure
from script_guide import render_help_epilog

from infrastructure import (
    WBArgumentParser,
    atomic_write_text,
    load_bootstrap,
    parse_yaml_mapping,
    resolve_config_root,
    resolve_project_registry_path as infrastructure_registry_path,
)


CUSTOMIZED_SKILL_ROOT = Path(__file__).resolve().parents[2] / 'skills'
WORK_BUNDLE_CONFIG_ROOT_ENV = 'WB_CONFIG_ROOT'
WORK_BUNDLE_ROOT_ENV = 'WB_WORK_BUNDLE_ROOT'
GLOBAL_BOOTSTRAP_FILE_NAME = 'bootstrap.yaml'
LEGACY_ROOT_POINTER_FILE_NAME = 'work-bundle-root.yaml'
DIAG_PROJECT_METADATA_MISSING = 'WB_PROJECT_METADATA_MISSING'
DIAG_PROJECT_METADATA_INVALID = 'WB_PROJECT_METADATA_INVALID'
DIAG_LEGACY_COMMAND_REMOVED = 'WB_LEGACY_COMMAND_REMOVED'
DIAG_WORKSPACE_MODE_INVALID = 'WB_WORKSPACE_MODE_INVALID'
DIAG_GIT_CONTROL_SCOPE_EXTERNAL = 'WB_GIT_CONTROL_SCOPE_EXTERNAL'
LEGACY_COMMAND_MIGRATIONS = {
    'inspect-repository-model': 'inspect-project-initialization',
    'repository-model': 'initialize-project',
    'validate-repository-model': 'validate-project',
    'generate-domain-profile': 'generate-project-metadata-profile',
    'merge-domain-profile': 'merge-project-metadata-profile',
    'validate-domain-profile': 'validate-project-metadata-profile',
}
ROLE_NAMES = ['project-manager', 'solution-architect', 'domain-analyst', 'ui-designer', 'frontend-developer', 'backend-developer', 'database-engineer', 'qa-reviewer', 'devops-engineer']

CLI_HELP_EPILOG = render_help_epilog("wb")


# This presenter approves only closed literal diagnostics; arbitrary payloads and
# composite/path-bearing codes remain unavailable to invocation evidence.
_SAFE_FAILURE_CODES = frozenset({
    DIAG_PROJECT_METADATA_MISSING, DIAG_PROJECT_METADATA_INVALID,
    DIAG_LEGACY_COMMAND_REMOVED, DIAG_WORKSPACE_MODE_INVALID,
    DIAG_GIT_CONTROL_SCOPE_EXTERNAL, 'WB_METADATA_MIGRATION_REQUIRED',
    'WB_V3_MEMBER_COMMAND_RETIRED', 'WB_CURRENT_INIT_COMMAND_RETIRED',
    'WB_TOPOLOGY_MIGRATION_COMMAND_RETIRED', 'WB_METADATA_MIGRATION_COMMAND_RETIRED',
    'WB_WORKSPACE_LAYOUT_NONCANONICAL',
    'WB_CONTROL_PLANE_ALREADY_INITIALIZED',
    'WB_CONTROL_PLANE_REPOSITORIES_MISSING', 'WB_CONTROL_PLANE_REPOSITORY_SPEC_INVALID',
    'WB_CONTROL_PLANE_SINGLE_REPOSITORY_TOPOLOGY_UNRESOLVED',
    'WB_CONTROL_PLANE_BINDING_MISSING', 'WB_CONTROL_PLANE_BINDING_ROOT_MISMATCH',
    'WB_MANAGED_SOURCE_CONVERSION_REQUIRED',
    'WB_INFRASTRUCTURE_READ_FAILED', 'WB_INFRASTRUCTURE_ANCHOR_CONFLICT',
    'WB_INFRASTRUCTURE_CONFIG_ROOT_ENV_UNSUPPORTED',
    'WB_INFRASTRUCTURE_WORKSPACE_NOT_FOUND', 'WB_INFRASTRUCTURE_MEMBER_AMBIGUOUS',
    'WB_INFRASTRUCTURE_SCHEMA_INVALID', 'WB_INFRASTRUCTURE_PROJECT_BINDING_MISSING',
    'WB_INFRASTRUCTURE_WORKSPACE_BINDING_MISSING',
    'WB_INFRASTRUCTURE_WORKSPACE_BINDING_CONTRADICTORY',
    'WB_INFRASTRUCTURE_REPOSITORY_BINDING_MISSING',
    'WB_INFRASTRUCTURE_REPOSITORY_BINDING_CONTRADICTORY',
    'WB_INFRASTRUCTURE_REPOSITORY_UNMATERIALIZED',
    'WB_INFRASTRUCTURE_OBSERVATION_STALE',
    'WB_KNOWLEDGE_SETTINGS_INVALID_SCOPE', 'WB_KNOWLEDGE_SETTINGS_CHANGED',
    # Closed execution-workspace failure codes
    'WB_EXECUTION_BINDING_OWNERSHIP_INVALID', 'WB_EXECUTION_BINDING_RETAINED',
    'WB_EXECUTION_BRANCH_CHECKED_OUT', 'WB_EXECUTION_BRANCH_CONFLICT',
    'WB_EXECUTION_BRANCH_NOT_INTEGRATED', 'WB_EXECUTION_BRANCH_REQUIRED',
    'WB_EXECUTION_BRANCH_SYMBOLIC_REF', 'WB_EXECUTION_CLEANUP_INCOMPLETE',
    'WB_EXECUTION_CLEANUP_PARTIAL_EFFECT', 'WB_EXECUTION_CLEANUP_POLICY_INVALID',
    'WB_EXECUTION_CODEGRAPH_SHARED_STATE_FORBIDDEN',
    'WB_EXECUTION_DEVICE_OBSERVATION_CHANGED', 'WB_EXECUTION_EXISTING_OWNER_INVALID',
    'WB_EXECUTION_EXPECTED_TIP_INVALID', 'WB_EXECUTION_GIT_FAILED',
    'WB_EXECUTION_GIT_IDENTITY_MISMATCH', 'WB_EXECUTION_GIT_OPERATION_ACTIVE',
    'WB_EXECUTION_HYDRATION_COLLISION', 'WB_EXECUTION_HYDRATION_ENTRY_INVALID',
    'WB_EXECUTION_HYDRATION_PATH_ESCAPE', 'WB_EXECUTION_HYDRATION_PATH_INVALID',
    'WB_EXECUTION_HYDRATION_PROFILE_INVALID', 'WB_EXECUTION_HYDRATION_PROFILE_MISSING',
    'WB_EXECUTION_HYDRATION_SECRET_COPY_FORBIDDEN', 'WB_EXECUTION_HYDRATION_SOURCE_INVALID',
    'WB_EXECUTION_HYDRATION_STRATEGY_INVALID', 'WB_EXECUTION_ID_INVALID',
    'WB_EXECUTION_INTEGRATION_PARTIAL_EFFECT', 'WB_EXECUTION_INTEGRATION_TARGET_MISMATCH',
    'WB_EXECUTION_INTEGRATION_TARGET_OWNED', 'WB_EXECUTION_LIFECYCLE_STATUS_INVALID',
    'WB_EXECUTION_MERGE_FAILED', 'WB_EXECUTION_MERGE_PREFLIGHT_FAILED',
    'WB_EXECUTION_OPERATION_POLICY_UNRESOLVED',
    'WB_EXECUTION_PROVENANCE_IDENTITY_MISMATCH', 'WB_EXECUTION_PROVENANCE_INVALID',
    'WB_EXECUTION_PROVENANCE_MISSING', 'WB_EXECUTION_PROVENANCE_PATH_MISMATCH',
    'WB_EXECUTION_REGISTRY_PATH_UNSAFE', 'WB_EXECUTION_REPOSITORY_MISMATCH',
    'WB_EXECUTION_RUNTIME_PATH_ESCAPE', 'WB_EXECUTION_SOURCE_ANCESTRY_MISMATCH',
    'WB_EXECUTION_SOURCE_MISSING', 'WB_EXECUTION_SOURCE_TIP_CHANGED',
    'WB_EXECUTION_STALE_AGE_INVALID', 'WB_EXECUTION_SYMLINK_SAFETY_UNPROVEN',
    'WB_EXECUTION_SYMLINK_SOURCE_WRITABLE', 'WB_EXECUTION_TARGET_TIP_CHANGED',
    'WB_EXECUTION_TERMINAL_EVIDENCE_REQUIRED', 'WB_EXECUTION_UNRELATED_HISTORIES',
    'WB_EXECUTION_WORKSPACE_COLLISION', 'WB_EXECUTION_WORKSPACE_DIRTY',
    'WB_EXECUTION_WORKSPACE_NOT_ACTIVE', 'WB_EXECUTION_WORKSPACE_NOT_OWNED',
    'WB_EXECUTION_WORKSPACE_NOT_TERMINAL', 'WB_EXECUTION_WORKSPACE_ROOT_REQUIRED',
    'WB_EXECUTION_WORKTREE_OWNER_INVALID', 'WB_EXECUTION_WORKTREE_STILL_REGISTERED',
})


def out(data: object) -> None:
    if observation_active() and isinstance(data, dict):
        try:
            code = data.get('failure_code', data.get('diagnostic'))
            if isinstance(code, str) and code in _SAFE_FAILURE_CODES:
                report_failure(code=code, code_safe=True)
        except Exception:
            pass
    print(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True))


def read(path: Path) -> str:
    return path.read_text(encoding='utf-8') if path.exists() else ''


def compact_yaml_map(text: str) -> dict[str, str]:
    """Compatibility view over the maintained YAML parser for scalar config fields."""
    document = parse_yaml_mapping(text, source='configuration')
    return {
        str(key): '' if value is None else str(value)
        for key, value in document.items()
        if not isinstance(value, (dict, list))
    }


def write(path: Path, data: str, overwrite: bool = True) -> bool:
    if path.exists() and not overwrite:
        return False
    if read(path) == data:
        return False
    atomic_write_text(path, data)
    return True


def first_match(pattern: str, text: str) -> str | None:
    match = re.search(pattern, text, re.MULTILINE)
    return match.group(1).strip() if match else None


def duty_items(text: str, key: str) -> list[str]:
    lines = text.splitlines()
    header = f'  {key}:'
    collecting = False
    values: list[str] = []
    for line in lines:
        if not collecting and line == header:
            collecting = True
            continue
        if collecting:
            if line.startswith('  ') and not line.startswith('    '):
                break
            if line.startswith('    - '):
                values.append(line[6:].strip())
    return values


def work_bundle_config_root() -> Path:
    return resolve_config_root()


def resolve_project_registry_path() -> Path:
    return infrastructure_registry_path()


def utc_now_rfc3339() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def resolve_work_bundle_root() -> Path | None:
    env_root = os.environ.get(WORK_BUNDLE_ROOT_ENV, '').strip()
    if env_root:
        candidate = Path(env_root).expanduser()
        if candidate.exists():
            return candidate.resolve()

    config_root = work_bundle_config_root()
    bootstrap_path = config_root / GLOBAL_BOOTSTRAP_FILE_NAME
    bootstrap = load_bootstrap() if bootstrap_path.is_file() else {}
    bootstrap_root_raw = bootstrap.get('work_bundle_root', '').strip()
    if bootstrap_root_raw:
        candidate = Path(bootstrap_root_raw).expanduser()
        if candidate.exists():
            return candidate.resolve()

    return None


def resolve_bootstrap_runtime() -> dict[str, object]:
    config_root = work_bundle_config_root()
    bootstrap_path = config_root / GLOBAL_BOOTSTRAP_FILE_NAME
    resolved = resolve_work_bundle_root()
    return {
        'work_bundle_config_root': str(config_root),
        'global_bootstrap_path': str(bootstrap_path),
        'global_bootstrap_exists': bootstrap_path.is_file(),
        'resolved_work_bundle_root': str(resolved) if resolved else None,
    }


def project_metadata_path(project_root: Path) -> Path:
    return project_root.expanduser().resolve() / '.work-bundle' / 'project.yaml'
