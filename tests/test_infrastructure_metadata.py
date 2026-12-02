from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = REPO_ROOT / "scripts/work-bundle/infrastructure.py"


def load_infrastructure():
    spec = importlib.util.spec_from_file_location("wb_infrastructure_test", MODULE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def portable_metadata(*, workspace_id: str = "wb-example", mode: str = "multi-repository") -> dict[str, object]:
    binding: dict[str, object] = {"type": "root" if mode == "single-repository" else "member"}
    if mode != "single-repository":
        binding["name"] = "source"
    return {
        "metadata_version": 4,
        "authority": "canonical",
        "workspace": {"id": workspace_id, "slug": "example", "mode": mode},
        "control_plane": {
            "schema_version": 1,
            "repository": {"remote": ""},
            "sync_policy": {"mode": "manual"},
        },
        "source_repositories": [
            {
                "id": "source",
                "role": "source",
                "remote": {"canonical": "ssh://git@example.test/source", "aliases": []},
                "default_branch": "main",
                "workspace_binding": binding,
                "materialization": {"required": True},
                "operation_policy": "inherit",
            }
        ],
    }


def registry_document(workspace: Path, member: Path, *, workspace_id: str = "wb-example") -> dict[str, object]:
    branch = subprocess.run(
        ["git", "-C", str(member), "branch", "--show-current"], check=True, capture_output=True, text=True
    ).stdout.strip()
    head = subprocess.run(
        ["git", "-C", str(member), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    common = subprocess.run(
        ["git", "-C", str(member), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    return {
        "registry_schema_version": 1,
        "projects": [
            {
                "slug": "example",
                "name": "example",
                "workspace_root": str(workspace),
                "work_bundle_root": str(workspace / ".work-bundle"),
                "knowledge_root": str(workspace / ".work-bundle/knowledge"),
                "aliases": [],
                "status": "active",
            }
        ],
        "device_bindings": {
            workspace_id: {
                "slug": "example",
                "workspace_root": str(workspace),
                "control_plane_path": str(workspace / ".work-bundle"),
                "control_plane_remote": "",
                "observed_control_plane_head": "",
                "repositories": {
                    "source": {
                        "project_root": str(member),
                        "checkout_kind": "managed-worktree",
                        "observed_branch": branch,
                        "observed_head": head,
                        "observed_at": "2026-09-19T00:00:00Z",
                        "git_common_dir": common,
                    }
                },
            }
        },
    }


def write_context(tmp_path: Path, *, member_count: int = 1) -> tuple[Path, Path, Path]:
    workspace = tmp_path / "workspace"
    config = tmp_path / "config"
    registry = config / "registry/projects.yaml"
    workspace.joinpath(".work-bundle").mkdir(parents=True)
    members = [workspace / ("source" if index == 0 else f"source-{index + 1}") for index in range(member_count)]
    for member in members:
        member.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(member)], check=True)
        subprocess.run(["git", "-C", str(member), "config", "user.email", "test@example.com"], check=True)
        subprocess.run(["git", "-C", str(member), "config", "user.name", "Test"], check=True)
        member.joinpath("README.md").write_text("fixture\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(member), "add", "README.md"], check=True)
        subprocess.run(["git", "-C", str(member), "commit", "-q", "-m", "fixture"], check=True)
    metadata = portable_metadata()
    if member_count > 1:
        repositories = metadata["source_repositories"]
        assert isinstance(repositories, list)
        repositories.append(
            {
                "id": "source-2",
                "role": "source",
                "remote": {"canonical": "ssh://git@example.test/source-2", "aliases": []},
                "default_branch": "main",
                "workspace_binding": {"type": "member", "name": "source-2"},
                "materialization": {"required": True},
                "operation_policy": "inherit",
            }
        )
    workspace.joinpath(".work-bundle/project.yaml").write_text(yaml.safe_dump(metadata, sort_keys=False))
    registry.parent.mkdir(parents=True)
    registry_data = registry_document(workspace, members[0])
    if member_count > 1:
        bindings = registry_data["device_bindings"]
        assert isinstance(bindings, dict)
        repositories = bindings["wb-example"]["repositories"]
        repositories["source-2"] = registry_document(
            workspace, members[1], workspace_id="unused"
        )["device_bindings"]["unused"]["repositories"]["source"]
    registry.write_text(yaml.safe_dump(registry_data, sort_keys=False))
    config.joinpath("bootstrap.yaml").write_text(
        "\n".join(
            [
                "bootstrap_version: v1",
                "authority: canonical",
                f"work_bundle_root: {REPO_ROOT}",
                'project_registry: "$work_bundle_config_root/registry/projects.yaml"',
                'skill_registry: "$work_bundle_config_root/registry/skill-registry.yaml"',
                "",
            ]
        )
    )
    return config, workspace, members[0]


def test_catalog_has_separate_immutable_infrastructure_families() -> None:
    infrastructure = load_infrastructure()
    catalog = infrastructure.load_schema_catalog(toolkit_root=REPO_ROOT)
    assert set(catalog["families"]) == {
        "bootstrap-config",
        "workspace-project-metadata",
        "repository-branch-policy",
        "repository-remote-execution",
        "project-registry",
        "perspective-catalog",
        "perspective-registry",
        "perspective-discovery",
        "perspective-selection",
        "sprint-settings",
        "knowledge-settings",
    }
    assert all(item["version"] == 1 for item in catalog["families"].values())


def test_invalid_optional_sprint_block_is_not_a_base_metadata_gate() -> None:
    infrastructure = load_infrastructure()
    metadata = portable_metadata()
    metadata['sprint'] = {'schema_version': 99, 'enabled': 'invalid'}
    assert infrastructure.validate_infrastructure_document(
        metadata, family='workspace-project-metadata')['sprint']['schema_version'] == 99
    bootstrap = {'bootstrap_version': 'v1', 'authority': 'canonical', 'work_bundle_root': '/toolkit',
                 'project_registry': 'registry/projects.yaml', 'skill_registry': 'registry/skills.yaml',
                 'sprint': metadata['sprint']}
    assert infrastructure.validate_infrastructure_document(
        bootstrap, family='bootstrap-config')['sprint'] == metadata['sprint']


def test_invalid_optional_knowledge_block_is_not_a_base_metadata_gate() -> None:
    infrastructure = load_infrastructure()
    metadata = portable_metadata()
    metadata['knowledge'] = {'schema_version': 99, 'language': 'INVALID'}
    assert infrastructure.validate_infrastructure_document(
        metadata, family='workspace-project-metadata')['knowledge']['schema_version'] == 99
    bootstrap = {'bootstrap_version': 'v1', 'authority': 'canonical', 'work_bundle_root': '/toolkit',
                 'project_registry': 'registry/projects.yaml', 'skill_registry': 'registry/skills.yaml',
                 'knowledge': metadata['knowledge']}
    assert infrastructure.validate_infrastructure_document(
        bootstrap, family='bootstrap-config')['knowledge'] == metadata['knowledge']


def test_branch_policy_extension_preserves_legacy_reads_and_unknown_metadata() -> None:
    infrastructure = load_infrastructure()
    metadata = portable_metadata()
    repository = metadata["source_repositories"][0]
    repository["custom_observation"] = {"unchanged": True}
    assert infrastructure.validate_infrastructure_document(
        metadata, family="workspace-project-metadata"
    ) == metadata
    repository["branch_policy"] = {
        "schema_version": 1, "release_branch": "main", "protected_patterns": ["deploy/**"]
    }
    validated = infrastructure.validate_infrastructure_document(
        metadata, family="workspace-project-metadata"
    )
    assert validated == metadata
    assert validated["source_repositories"][0]["default_branch"] == "main"
    validated["source_repositories"][0]["branch_policy"]["protected_patterns"].append("other")
    assert repository["branch_policy"]["protected_patterns"] == ["deploy/**"]


@pytest.mark.parametrize("policy", [
    {},
    {"baseline_commit": "a" * 40, "baseline_tag": "smart-brew-baseline-2026-10-12",
     "development_branch": "dev/smart-brew", "initial_base_branch": "dev/dtm-rpg",
     "initial_base_commit": "b" * 40, "initial_base_workspace": "DataWarehouse",
     "merge_back_to_initial_base": False, "upstream": "origin/dev/smart-brew"},
])
def test_nonversioned_descriptive_branch_policy_remains_unknown_metadata(policy: dict) -> None:
    infrastructure = load_infrastructure()
    metadata = portable_metadata()
    metadata["source_repositories"][0]["branch_policy"] = policy
    validated = infrastructure.validate_infrastructure_document(metadata, family="workspace-project-metadata")
    assert validated == metadata
    retained = validated["source_repositories"][0]["branch_policy"]
    assert retained is not policy
    retained["new_unknown_field"] = "copy only"
    assert "new_unknown_field" not in policy


@pytest.mark.parametrize("policy", [
    None,
    [],
    "descriptive text",
    {"release_branch": "main"},
    {"protected_patterns": []},
    {"release_branch": "main", "protected_patterns": []},
    {"schema_version": None},
    {"schema_version": 2, "release_branch": "main", "protected_patterns": []},
    {"schema_version": 1, "release_branch": "", "protected_patterns": []},
    {"schema_version": 1, "release_branch": "  ", "protected_patterns": []},
    {"schema_version": 1, "release_branch": "main", "protected_patterns": [""]},
    {"schema_version": 1, "release_branch": "main", "protected_patterns": "deploy/*"},
    {"schema_version": 1, "release_branch": "main", "protected_patterns": [12]},
    {"schema_version": 1, "release_branch": "main", "protected_patterns": [], "working_branch": "wb"},
])
def test_declared_or_attempted_branch_policy_is_validated_by_the_extension_family(policy: object) -> None:
    infrastructure = load_infrastructure()
    metadata = portable_metadata()
    metadata["source_repositories"][0]["branch_policy"] = policy
    with pytest.raises(infrastructure.InfrastructureError) as invalid:
        infrastructure.validate_infrastructure_document(metadata, family="workspace-project-metadata")
    assert invalid.value.code == "WB_INFRASTRUCTURE_SCHEMA_INVALID"
    assert invalid.value.details["family"] == "repository-branch-policy"


def test_branch_policy_uses_the_selected_toolkit_catalog(tmp_path: Path) -> None:
    infrastructure = load_infrastructure()

    contract = tmp_path / infrastructure.CATALOG_RELATIVE_PATH.parent
    shutil.copytree(REPO_ROOT / infrastructure.CATALOG_RELATIVE_PATH.parent, contract)
    schema_path = contract / "repository-branch-policy-v1.schema.json"
    # A selected catalog schema change must affect extension validation, rather
    # than an embedded parallel validator silently accepting the old shape.
    schema = json.loads(schema_path.read_text())
    schema["properties"]["release_branch"] = {"const": "selected-target"}
    schema_path.write_text(json.dumps(schema))
    metadata = portable_metadata()
    metadata["source_repositories"][0]["branch_policy"] = {
        "schema_version": 1, "release_branch": "main", "protected_patterns": []
    }
    with pytest.raises(infrastructure.InfrastructureError) as invalid:
        infrastructure.validate_infrastructure_document(
            metadata, family="workspace-project-metadata", toolkit_root=tmp_path
        )
    assert invalid.value.code == "WB_INFRASTRUCTURE_SCHEMA_INVALID"
    metadata["source_repositories"][0]["branch_policy"]["release_branch"] = "selected-target"
    assert infrastructure.validate_infrastructure_document(
        metadata, family="workspace-project-metadata", toolkit_root=tmp_path
    ) == metadata


@pytest.mark.parametrize("layout", ["root", "composite", "grouped", "escape", "overlap"])
def test_current_layout_rejects_retired_bindings_but_historical_schema_remains_readable(layout: str) -> None:
    infrastructure = load_infrastructure()
    metadata = portable_metadata()
    binding = metadata["source_repositories"][0]["workspace_binding"]
    if layout == "root":
        metadata = portable_metadata(mode="single-repository")
    elif layout == "composite":
        metadata["workspace"]["mode"] = "composite"
        root = portable_metadata(mode="single-repository")["source_repositories"][0]
        root["id"] = "root"
        metadata["source_repositories"].append(root)
        binding["path"] = "source"
    else:
        binding["path"] = {"grouped": "sources/source", "escape": "../source", "overlap": ".work-bundle"}[layout]
    if layout != "escape":
        infrastructure.validate_infrastructure_document(metadata, family="workspace-project-metadata")
    with pytest.raises(infrastructure.InfrastructureError, match="current workspace layout") as failure:
        infrastructure.validate_current_workspace_layout(metadata)
    assert failure.value.code == "WB_WORKSPACE_LAYOUT_NONCANONICAL"


def test_current_layout_allows_direct_sources_and_ignores_internal_and_runtime_trees(tmp_path: Path) -> None:
    infrastructure = load_infrastructure()
    config, workspace, member = write_context(tmp_path)
    (member / "packages/nested").mkdir(parents=True)
    (workspace / ".work-bundle/runtime/worktrees/execution/source").mkdir(parents=True)
    infrastructure.resolve_anchor_context(workspace_root=workspace, project_root=member, config_root=config)


@pytest.mark.parametrize("actual", ["container-git", "member-link", "control-link", "member-inherited-git", "control-source-common"])
def test_current_layout_checks_actual_container_and_source_identity(tmp_path: Path, actual: str) -> None:
    infrastructure = load_infrastructure()
    config, workspace, member = write_context(tmp_path)
    if actual == "container-git":
        subprocess.run(["git", "init", "-q", str(workspace)], check=True)
    elif actual == "member-link":
        original = workspace / "elsewhere"
        member.rename(original)
        member.symlink_to(original, target_is_directory=True)
    elif actual == "control-link":
        control = workspace / ".work-bundle"
        original = workspace / "control-original"
        control.rename(original)
        control.symlink_to(original, target_is_directory=True)
    elif actual == "member-inherited-git":
        member.joinpath(".git").rename(workspace / "hidden-source-git")
        subprocess.run(["git", "init", "-q", str(workspace.parent)], check=True)
    else:
        control = workspace / ".work-bundle"
        control.joinpath(".git").write_text(f"gitdir: {member / '.git'}\n")
    with pytest.raises(infrastructure.InfrastructureError) as failure:
        infrastructure.resolve_anchor_context(workspace_root=workspace, config_root=config)
    assert failure.value.code == "WB_WORKSPACE_LAYOUT_NONCANONICAL"


def test_maintained_yaml_equivalence_and_canonical_dump() -> None:
    infrastructure = load_infrastructure()
    inline = infrastructure.parse_yaml_mapping(
        "metadata_version: 4\nauthority: canonical\nworkspace: {id: wb-example, slug: example, mode: multi-repository}\n",
        source="inline",
    )
    block = infrastructure.parse_yaml_mapping(
        "# comment\nmetadata_version: 4\nauthority: 'canonical'\nworkspace:\n  id: wb-example\n  slug: example\n  mode: multi-repository\n",
        source="block",
    )
    assert inline == block
    assert infrastructure.parse_yaml_mapping(
        infrastructure.dump_canonical_yaml(inline), source="round-trip"
    ) == inline


def test_schema_rejects_local_portable_fields_and_duplicate_repository_ids(tmp_path: Path) -> None:
    infrastructure = load_infrastructure()
    invalid = portable_metadata()
    invalid["workspace_root"] = str(tmp_path)
    with pytest.raises(infrastructure.InfrastructureError) as local:
        infrastructure.validate_infrastructure_document(
            invalid, family="workspace-project-metadata", toolkit_root=REPO_ROOT
        )
    assert local.value.code == "WB_INFRASTRUCTURE_SCHEMA_INVALID"

    duplicate = portable_metadata()
    repositories = duplicate["source_repositories"]
    assert isinstance(repositories, list)
    repositories.append(dict(repositories[0]))
    with pytest.raises(infrastructure.InfrastructureError) as repeated:
        infrastructure.validate_infrastructure_document(
            duplicate, family="workspace-project-metadata", toolkit_root=REPO_ROOT
        )
    assert repeated.value.code == "WB_INFRASTRUCTURE_ID_DUPLICATE"


def test_schema_accepts_extensible_bootstrap_and_manual_repository_locator() -> None:
    infrastructure = load_infrastructure()
    bootstrap = {
        "bootstrap_version": "v1",
        "authority": "canonical",
        "work_bundle_root": "/toolkit",
        "project_registry": "$work_bundle_config_root/registry/projects.yaml",
        "skill_registry": "$work_bundle_config_root/registry/skill-registry.yaml",
        "prefer_subagent": False,
    }
    assert infrastructure.validate_infrastructure_document(
        bootstrap, family="bootstrap-config", toolkit_root=REPO_ROOT
    )["prefer_subagent"] is False

    metadata = portable_metadata()
    repository = metadata["source_repositories"][0]
    del repository["remote"]
    repository["locator"] = {"type": "manual", "value": "source"}
    infrastructure.validate_infrastructure_document(
        metadata, family="workspace-project-metadata", toolkit_root=REPO_ROOT
    )


def test_join_and_anchor_matrix_keep_workspace_and_member_distinct(tmp_path: Path) -> None:
    infrastructure = load_infrastructure()
    config, workspace, member = write_context(tmp_path)
    nested = member / "nested"
    nested.mkdir()

    workspace_only = infrastructure.resolve_anchor_context(
        cwd=workspace, config_root=config, toolkit_root=REPO_ROOT
    )
    assert workspace_only.workspace_root == workspace.resolve()
    assert workspace_only.project_root is None

    from_member = infrastructure.resolve_anchor_context(
        cwd=nested, config_root=config, toolkit_root=REPO_ROOT
    )
    assert from_member.workspace_root == workspace.resolve()
    assert from_member.project_root == member.resolve()
    assert from_member.repository_id == "source"

    explicit = infrastructure.resolve_anchor_context(
        workspace_root=workspace,
        project_root=member,
        cwd=tmp_path,
        config_root=config,
        toolkit_root=REPO_ROOT,
    )
    assert explicit.workspace_root != explicit.project_root


def test_member_required_is_ambiguous_and_never_selects_first(tmp_path: Path) -> None:
    infrastructure = load_infrastructure()
    config, workspace, _ = write_context(tmp_path, member_count=2)
    with pytest.raises(infrastructure.InfrastructureError) as failure:
        infrastructure.resolve_anchor_context(
            workspace_root=workspace,
            config_root=config,
            toolkit_root=REPO_ROOT,
            member_required=True,
        )
    assert failure.value.code == "WB_INFRASTRUCTURE_MEMBER_AMBIGUOUS"


def test_missing_binding_and_path_escape_fail_without_locator_fallback(tmp_path: Path) -> None:
    infrastructure = load_infrastructure()
    metadata = portable_metadata()
    with pytest.raises(infrastructure.InfrastructureError) as missing:
        infrastructure.join_workspace_binding(metadata, {"projects": [], "device_bindings": {}})
    assert missing.value.code == "WB_INFRASTRUCTURE_WORKSPACE_BINDING_MISSING"

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    registry = {
        "projects": [{"slug": "example", "aliases": []}],
        "device_bindings": {"wb-example": {
            "slug": "example",
            "workspace_root": str(workspace),
            "repositories": {"source": {
                "project_root": str(outside),
                "checkout_kind": "managed-worktree",
                "observed_branch": "main",
                "observed_head": "0" * 40,
                "observed_at": "2026-09-19T00:00:00Z",
                "git_common_dir": str(outside / ".git"),
            }},
        }},
    }
    with pytest.raises(infrastructure.InfrastructureError) as escaped:
        infrastructure.join_workspace_binding(
            metadata, registry, expected_workspace_root=workspace
        )
    assert escaped.value.code == "WB_INFRASTRUCTURE_PROJECT_ROOT_ESCAPE"


def test_materialized_binding_requires_complete_observation_evidence(tmp_path: Path) -> None:
    infrastructure = load_infrastructure()
    config, _, _ = write_context(tmp_path)
    registry = yaml.safe_load((config / "registry/projects.yaml").read_text(encoding="utf-8"))
    local = registry["device_bindings"]["wb-example"]["repositories"]["source"]
    local.pop("observed_head")
    with pytest.raises(infrastructure.InfrastructureError) as invalid:
        infrastructure.validate_infrastructure_document(
            registry, family="project-registry", toolkit_root=REPO_ROOT
        )
    assert invalid.value.code == "WB_INFRASTRUCTURE_SCHEMA_INVALID"


def test_workspace_context_does_not_require_source_observation_fields(tmp_path: Path) -> None:
    infrastructure = load_infrastructure()
    config, workspace, member = write_context(tmp_path)
    registry_path = config / "registry/projects.yaml"
    registry = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    registry["device_bindings"]["wb-example"]["repositories"]["source"].pop("observed_head")
    registry_path.write_text(yaml.safe_dump(registry, sort_keys=False), encoding="utf-8")

    context = infrastructure.resolve_workspace_context(
        cwd=member,
        config_root=config,
        toolkit_root=REPO_ROOT,
    )
    assert context.workspace_root == workspace.resolve()
    assert context.workspace_id == "wb-example"

    with pytest.raises(infrastructure.InfrastructureError) as source_context:
        infrastructure.resolve_anchor_context(
            cwd=member,
            config_root=config,
            toolkit_root=REPO_ROOT,
        )
    assert source_context.value.code == "WB_INFRASTRUCTURE_SCHEMA_INVALID"


def test_explicitly_unmaterialized_binding_carries_no_invented_observations(tmp_path: Path) -> None:
    infrastructure = load_infrastructure()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    metadata = portable_metadata()
    repository = metadata["source_repositories"][0]
    repository["materialization"]["required"] = False
    registry = {
        "registry_schema_version": 1,
        "projects": [{"slug": "example", "aliases": []}],
        "device_bindings": {"wb-example": {
            "slug": "example",
            "workspace_root": str(workspace),
            "repositories": {"source": {
                "project_root": str(workspace / "source"),
                "checkout_kind": "unmaterialized-member",
                "observed_branch": "",
                "observed_head": "",
                "observed_at": "2026-09-19T00:00:00Z",
                "git_common_dir": "",
            }},
        }},
    }
    local = registry["device_bindings"]["wb-example"]["repositories"]["source"]
    local.update({
        "checkout_kind": "unmaterialized-member",
        "observed_branch": "",
        "observed_head": "",
        "git_common_dir": "",
    })
    joined = infrastructure.join_workspace_binding(
        metadata, registry, expected_workspace_root=workspace
    )
    assert joined["repositories"]["source"]["checkout_kind"] == "unmaterialized-member"

    repository["materialization"]["required"] = True
    joined_required = infrastructure.join_workspace_binding(
        metadata, registry, expected_workspace_root=workspace
    )
    assert joined_required["repositories"]["source"]["checkout_kind"] == "unmaterialized-member"


def test_atomic_write_preserves_old_bytes_when_replace_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    infrastructure = load_infrastructure()
    target = tmp_path / "metadata.yaml"
    target.write_bytes(b"before\n")

    def fail_replace(_source: object, _target: object) -> None:
        raise OSError("injected")

    monkeypatch.setattr(infrastructure.os, "replace", fail_replace)
    with pytest.raises(infrastructure.InfrastructureError) as failure:
        infrastructure.atomic_write_text(target, "after\n")
    assert failure.value.code == "WB_INFRASTRUCTURE_ATOMIC_WRITE_FAILED"
    assert target.read_bytes() == b"before\n"


def test_remote_execution_extension_validates_redacts_and_uses_selected_catalog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    infrastructure = load_infrastructure()
    metadata = portable_metadata()
    marker = {
        "schema_version": 1,
        "mode": "required",
        "default_environment": "linux-amd64",
        "environments": {
            "linux-amd64": {
                "os_family": "linux",
                "arch": "amd64",
                "purpose": "Linux integration builds",
                "preferred_sync": "auto",
                "sync_excludes": ["build/"],
            }
        },
    }
    metadata["source_repositories"][0]["remote_execution"] = marker
    validated = infrastructure.validate_infrastructure_document(
        metadata, family="workspace-project-metadata", toolkit_root=REPO_ROOT
    )
    assert validated == metadata

    # Unknown host/alias key is rejected AND redacted without echoing the offending value
    canary = "private-ssh-host-canary.internal"
    bad_extra = portable_metadata()
    bad_extra["source_repositories"][0]["remote_execution"] = {**marker, "hostname": canary}
    with pytest.raises(infrastructure.InfrastructureError) as invalid:
        infrastructure.validate_infrastructure_document(
            bad_extra, family="workspace-project-metadata", toolkit_root=REPO_ROOT
        )
    assert invalid.value.code == "WB_INFRASTRUCTURE_SCHEMA_INVALID"
    assert invalid.value.details["family"] == "repository-remote-execution"
    assert canary not in str(invalid.value)
    assert canary not in json.dumps(invalid.value.details)

    # default_environment must exist in environments
    bad_default = portable_metadata()
    bad_default["source_repositories"][0]["remote_execution"] = {
        **marker,
        "default_environment": "win-x64",
    }
    with pytest.raises(infrastructure.InfrastructureError) as missing_default:
        infrastructure.validate_infrastructure_document(
            bad_default, family="workspace-project-metadata", toolkit_root=REPO_ROOT
        )
    assert missing_default.value.code == "WB_INFRASTRUCTURE_SCHEMA_INVALID"
    assert missing_default.value.details["family"] == "repository-remote-execution"

    # Selected toolkit_root catalog controls validation
    contract = tmp_path / infrastructure.CATALOG_RELATIVE_PATH.parent
    shutil.copytree(REPO_ROOT / infrastructure.CATALOG_RELATIVE_PATH.parent, contract)
    schema_path = contract / "repository-remote-execution-v1.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    schema["properties"]["mode"] = {"const": "preferred"}
    schema_path.write_text(json.dumps(schema), encoding="utf-8")
    with pytest.raises(infrastructure.InfrastructureError) as selected_err:
        infrastructure.validate_infrastructure_document(
            metadata, family="workspace-project-metadata", toolkit_root=tmp_path
        )
    assert selected_err.value.code == "WB_INFRASTRUCTURE_SCHEMA_INVALID"
    assert selected_err.value.details["family"] == "repository-remote-execution"

    # resolve_config_root aligns explicit > $WB_CONFIG_ROOT > ~/.work-bundle
    home_dir = tmp_path / "home"
    env_cfg = tmp_path / "env-cfg"
    monkeypatch.setenv("HOME", str(home_dir))
    monkeypatch.setenv("USERPROFILE", str(home_dir))
    monkeypatch.setenv("WB_CONFIG_ROOT", str(env_cfg))
    assert infrastructure.resolve_config_root() == env_cfg.resolve()
    assert infrastructure.resolve_config_root(tmp_path / "explicit") == (tmp_path / "explicit").resolve()
    monkeypatch.delenv("WB_CONFIG_ROOT", raising=False)
    assert infrastructure.resolve_config_root() == (home_dir / ".work-bundle").resolve()
