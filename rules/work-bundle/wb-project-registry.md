---
id: wb-project-registry
applies_when:
  - user asks to initialize, register, locate, doctor, or migrate a WorkBundle workspace
  - a workflow creates or updates a workspace slug or repository origin locator
  - a workflow resolves workspace, project, or knowledge locations through the global project registry
enforcement: mandatory
load: conditional
requires: []
---

# Project Registry

## Purpose

Preserve the versioned authority split between portable metadata, device-local bindings, and registry locators across registration, lookup, and layout upgrades.

## Must

- Resolve `project_registry` from `$work_bundle_config_root/bootstrap.yaml` and use only that resolved path for workspace slugs, repository locators, and metadata-v4 `device_bindings`.
- Keep the three metadata-v4 authorities distinct:
  - Registry project entries own locator authority (workspace slug/root, knowledge root, aliases, stable repository origin `id`, `origin_path`, `remote`, Git capability).
  - Registry `device_bindings` own device-local authority (materialized workspace/control-plane paths, member `project_root` paths, checkout kinds, checkout/control-plane observations).
  - `$workspace_root/.work-bundle/project.yaml` owns portable project/topology authority and contains no device-local paths or observations.
- Admit metadata v2/v3 only through explicit migration commands (preserving locator entries and unknown portable fields and publishing validated v4 directly after target verification); ordinary registry consumers require metadata v4.
- Register every initialized canonical workspace container in `projects.yaml` under an explicit new or existing workspace slug with matching workspace metadata and one or more direct source members.
- Update durable authorities through atomic or recoverable workflows when portable topology changes; when attaching metadata v4, publish only the device-local binding after materializations validate.
- For layout upgrades, enumerate registered workspaces from bootstrap-resolved `project_registry`, classify each as current, migratable, unsupported, missing, or blocked, apply registered version-to-version steps deterministically, and publish `layout_version` only after target layout validation.

## Must Not

- Infer project locations from conversation memory when registry access is required, register without an explicit slug decision, or write to a hardcoded default when bootstrap declares another `project_registry`.
- Store registry state under `work_bundle_root` or `project_root`, or store metadata-v4 device-local paths/observations outside `device_bindings` or inside portable `project.yaml`.
- Require portable metadata mutation when refreshing only a device binding, or apply metadata-v3 local working-state ownership to metadata v4.
