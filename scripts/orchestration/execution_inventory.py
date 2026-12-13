"""Bounded, non-mutating observations of selected execution resources and records."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time
from typing import Any

import yaml

import artifact_store as store
from completion_provenance import (
    CompletionProvenanceError, ID_RE,
    matches_execution_binding_id, open_record_snapshot, read_provenance_snapshot, validate_ownership_shape,
)
from core import _infrastructure as infra
from invocation_observation import report_workspace
from platform_runtime import contains_link_like_component


ROOT = Path(__file__).resolve().parents[2]
CATALOG = store.CURRENT_CATALOG_PATH
LIMIT = 8 * 1024 * 1024
MAX_FILES = 1024
PREFIX = "WB_EXECUTION_INVENTORY_"


class ObservationError(ValueError):
    def __init__(self, code: str, *, field: str | None = None):
        self.code = code
        self.field = field
        super().__init__(code)


def known(value: Any) -> dict:
    return {"state": "known", "value": value}


def unknown(reason: str = "UNAVAILABLE") -> dict:
    return {"state": "unknown", "reason": PREFIX + reason}


def coverage(state: str = "complete", reason: str | None = None) -> dict:
    return {"state": state, "reason": PREFIX + reason if reason else None}


def collection(items: list | None = None, state: str = "complete", reason: str | None = None) -> dict:
    return {"items": items or [], "coverage": coverage(state, reason)}


def _text(value: Any) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 4096 and not any(ord(c) < 32 for c in value)


def _instant(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
            return None
        return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except ValueError:
        return None


def _path(value: Any) -> Path:
    if not _text(value) or not Path(value).is_absolute():
        raise ObservationError("IDENTITY_MISMATCH")
    return Path(value)


def _git_identity(source: Path) -> dict[str, str]:
    # Identity commands need neither credentials, user Git overrides nor helpers.
    permitted = {"PATH", "SystemRoot", "WINDIR", "COMSPEC", "PATHEXT", "TMP", "TEMP", "TMPDIR"}
    env = {key: value for key, value in os.environ.items() if key in permitted}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1")
    argv = ["git", "-c", "core.fsmonitor=false", "-C", str(source), "rev-parse",
            "--show-toplevel", "--path-format=absolute", "--git-common-dir", "--git-dir"]
    try:
        with subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, env=env) as process:
            def read(stream):
                value = stream.read(16385)
                if len(value) > 16384:
                    process.kill()
                return value
            with ThreadPoolExecutor(max_workers=2) as pool:
                output = pool.submit(read, process.stdout)
                error = pool.submit(read, process.stderr)
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                    raise ObservationError("UNAVAILABLE") from None
                raw, err = output.result(), error.result()
        if process.returncode or len(raw) > 16384 or len(err) > 16384:
            raise ObservationError("UNAVAILABLE")
        parts = raw.decode("utf-8").splitlines()
        if len(parts) != 3 or _path(parts[0]).resolve() != source:
            raise ObservationError("IDENTITY_MISMATCH")
        return {"top": str(source), "common": str(_path(parts[1]).resolve()),
                "dir": str(_path(parts[2]).resolve())}
    except (OSError, UnicodeError):
        raise ObservationError("UNAVAILABLE") from None


class ReadContext:
    def __init__(self, root: Path):
        self.root = root
        self.remaining = LIMIT
        self.files = 0
        self.deadline = time.monotonic() + 15
        self.cache: dict[tuple, list[dict]] = {}
        self.cache_complete: dict[tuple, bool] = {}
        self.snapshot_loaded = False
        self.snapshot: dict | None = None
        self.diagnostics: list[dict] = []

    def provenance(self) -> dict | None:
        if not self.snapshot_loaded:
            self.snapshot_loaded = True
            path = self.root / ".work-bundle/runtime/completion-provenance/completion-provenance-v1.json"
            try:
                if self.remaining <= 0 or self.files >= MAX_FILES or time.monotonic() > self.deadline:
                    raise ObservationError("LIMIT_EXCEEDED")
                if contains_link_like_component(path, anchor=self.root):
                    raise ObservationError("IDENTITY_MISMATCH")
                size = path.stat().st_size
                self.files += 1
                self.snapshot = read_provenance_snapshot(path.parent, max_bytes=self.remaining)
                self.remaining -= size
                if size != path.stat().st_size:
                    self.snapshot = None
                    raise ObservationError("OBSERVATION_CHANGED")
            except FileNotFoundError:
                pass
            except (OSError, CompletionProvenanceError, ObservationError) as error:
                self.issue(error.code if isinstance(error, ObservationError) else "OWNERSHIP_UNAVAILABLE", path=path)
        return self.snapshot

    def complete(self, family: str, *, identity: str | None = None, bindings: dict | None = None) -> bool:
        return self.cache_complete.get((family, identity, tuple(sorted((bindings or {}).items()))), False)

    def issue(self, code: str, execution_id: str | None = None, *, path: Path | None = None,
              root: Path | None = None, field: str | None = None) -> None:
        row = {"code": PREFIX + code, "execution_id": execution_id}
        if path is not None:
            anchor = root or self.root
            try:
                relative = path.relative_to(anchor).as_posix()
            except ValueError:
                relative = ''
            if (relative and len(relative) <= 4096
                    and not any(part in {'.', '..'} for part in relative.split('/'))
                    and not re.search(r'[\\:\x00-\x1f\x7f]', relative)):
                row['source'] = {'root': 'workspace' if anchor == self.root else 'runtime', 'path': relative}
        if field is not None:
            row['field'] = field
        if row not in self.diagnostics and len(self.diagnostics) < 128:
            self.diagnostics.append(row)

    def read(self, path: Path, anchor: Path) -> bytes:
        if self.files >= MAX_FILES or time.monotonic() > self.deadline or self.remaining <= 0:
            raise ObservationError("LIMIT_EXCEEDED")
        self.files += 1
        try:
            with open_record_snapshot(path, anchor=anchor) as stream:
                raw = stream.read(self.remaining + 1)
        except CompletionProvenanceError:
            raise ObservationError("RECORD_INVALID") from None
        if len(raw) > self.remaining:
            raise ObservationError("LIMIT_EXCEEDED")
        self.remaining -= len(raw)
        return raw

    def artifacts(self, family: str, *, identity: str | None = None, bindings: dict | None = None) -> list[dict]:
        key = (family, identity, tuple(sorted((bindings or {}).items())))
        if key in self.cache:
            return self.cache[key]
        policy = store.family_policy(store.load_catalog(CATALOG), family)
        rows = []
        complete = True
        seen_paths: set[tuple[str, Path]] = set()
        for selected in store.family_variants(policy):
            template = selected["locator"]["template"]
            for state in selected["lifecycle"]["states"]:
                if self.files >= MAX_FILES or time.monotonic() > self.deadline or self.remaining <= 0:
                    complete = False
                    self.issue("LIMIT_EXCEEDED")
                    break
                values = {"state": state, "id": identity or "*", **(bindings or {})}
                pattern = re.sub(r"\{([^}]+)\}", lambda m: str(values.get(m[1], "*")), template)
                for path in self.root.glob(pattern):
                    dedup_key = (state, path)
                    if dedup_key in seen_paths:
                        continue
                    seen_paths.add(dedup_key)
                    try:
                        raw = self.read(path, self.root)
                        if selected["representation"] == "yaml":
                            data = yaml.safe_load(raw)
                        else:
                            data, _body = store.parse_markdown_artifact(raw.decode("utf-8"))
                        matched = store.select_artifact_policy(
                            policy, data, catalog_path=CATALOG, representation=selected["representation"]
                        )
                        linked = store.validate_artifact(matched, data, catalog_path=CATALOG,
                                                        bindings=bindings, derive_bindings=True)
                        if identity is not None and data.get("id") != identity:
                            raise ObservationError("IDENTITY_MISMATCH")
                        expected = store.canonical_artifact_path(matched, {"workspace_root": self.root},
                            identity=data["id"], state=state, bindings=linked)
                        semantic_label = family in {"specification", "outline-specification", "task-plan"}
                        if path != expected or (not semantic_label and data.get("project", "") not in {"", self.project}):
                            raise ObservationError("IDENTITY_MISMATCH")
                        reference = {"type": family, "id": data["id"], "state": state,
                                     "plan_id": data.get("plan_id"), "phase_id": data.get("phase_id"),
                                     "path": path.relative_to(self.root).as_posix()}
                        rows.append({"data": data, "reference": reference,
                                     "digest": hashlib.sha256(raw).hexdigest()})
                    except (OSError, ValueError, TypeError, KeyError, SystemExit, yaml.YAMLError) as exc:
                        complete = False
                        self.issue(exc.code if isinstance(exc, ObservationError) else "RECORD_INVALID",
                                   path=path, field=exc.field if isinstance(exc, ObservationError) else None)
                        if isinstance(exc, ObservationError) and exc.code == "LIMIT_EXCEEDED":
                            break
        self.cache[key] = rows
        self.cache_complete[key] = complete
        return rows

    def find(self, family: str, identity: str, bindings: dict | None = None) -> dict:
        rows = self.artifacts(family, identity=identity, bindings=bindings)
        if len(rows) != 1:
            raise ObservationError("REFERENCE_AMBIGUOUS" if rows else "REFERENCE_MISSING")
        return rows[0]


def _admit(ctx: ReadContext, metadata: dict, repository_id: str, config_root: str | Path | None) -> tuple[dict, Path, dict]:
    root = ctx.root
    if metadata.get("metadata_version") != 4 or (root / ".git").exists():
        raise ObservationError("IDENTITY_MISMATCH")
    infra.validate_current_workspace_layout(metadata)  # Pure portable topology, no all-member Git probes.
    registry_path = infra.resolve_project_registry_path(config_root=config_root, toolkit_root=ROOT)
    registry = infra.validate_infrastructure_document(
        infra.parse_yaml_mapping(ctx.read(Path(registry_path), Path(registry_path).parent).decode("utf-8"), source=str(registry_path)),
        family="project-registry", toolkit_root=ROOT)
    wid = metadata["workspace"]["id"]
    ctx.project = metadata["workspace"]["slug"]
    binding = registry.get("device_bindings", {}).get(wid, {})
    if binding.get("slug") != ctx.project or _path(binding.get("workspace_root")).resolve() != root:
        raise ObservationError("IDENTITY_MISMATCH")
    matches = [r for r in metadata["source_repositories"] if r["id"] == repository_id]
    if len(matches) != 1:
        raise ObservationError("IDENTITY_MISMATCH")
    local = binding.get("repositories", {}).get(repository_id, {})
    member = matches[0]["workspace_binding"]
    source = root / str(member.get("path") or member["name"])
    if contains_link_like_component(source, anchor=root) or _path(local.get("project_root")).resolve() != source:
        raise ObservationError("IDENTITY_MISMATCH")
    identity = _git_identity(source)
    if _path(local.get("git_common_dir")).resolve() != Path(identity["common"]):
        raise ObservationError("IDENTITY_MISMATCH")
    return metadata, source, identity


def _valid_binding(ctx: ReadContext, path: Path, data: dict, wid: str, rid: str, source: Path, identity: dict) -> dict:
    if not isinstance(data, dict) or data.get("workspace_id") != wid or data.get("repository_id") != rid:
        raise ObservationError("IDENTITY_MISMATCH")
    for key in ("execution_id", "plan_id", "task_id"):
        if not isinstance(data.get(key), str) or not ID_RE.fullmatch(data[key]):
            raise ObservationError("RECORD_INVALID", field=key)
    if path != ctx.root / ".work-bundle/runtime/execution" / data["plan_id"] / data["task_id"] / "execution-binding.json":
        raise ObservationError("IDENTITY_MISMATCH")
    if _path(data.get("control_root")).resolve() != ctx.root:
        raise ObservationError("IDENTITY_MISMATCH")
    _validate_identity(data.get("git_identity"), source, identity)
    runtime = _path(data.get("runtime_root"))
    expected = runtime / wid / data["execution_id"] / ".state" / (rid + ".json")
    if _path(data.get("state_path")) != expected or contains_link_like_component(expected, anchor=runtime):
        raise ObservationError("IDENTITY_MISMATCH")
    validate_ownership_shape(data.get("ownership"))
    if (not matches_execution_binding_id(
            data["ownership"]["binding_id"],
            plan_id=data["plan_id"],
            task_id=data["task_id"],
            execution_id=data["execution_id"],
        )
            or data["ownership"]["original_owner"] != data["task_id"]):
        raise ObservationError("IDENTITY_MISMATCH")
    execution_path = _path(data.get("execution_path"))
    if (contains_link_like_component(execution_path, anchor=Path(execution_path.anchor))
            or data["ownership"]["target_kind"] == "isolated_worktree"
            and execution_path != runtime / wid / data["execution_id"] / rid):
        raise ObservationError("IDENTITY_MISMATCH")
    return data


def _validate_identity(recorded: Any, source: Path, identity: dict) -> None:
    if not isinstance(recorded, dict):
        raise ObservationError("IDENTITY_MISMATCH", field='git_identity')
    if (_path(recorded.get("source_repository")).resolve() != source
            or _path(recorded.get("git_common_dir")).resolve() != Path(identity["common"])):
        raise ObservationError("IDENTITY_MISMATCH")
    directory = _path(recorded.get("git_dir"))
    common = Path(identity["common"])
    if (directory != common and directory.parent != common / "worktrees") or contains_link_like_component(directory, anchor=common):
        raise ObservationError("IDENTITY_MISMATCH")


def _owner_chains(ctx: ReadContext, bindings: list[dict]) -> dict:
    from completion_provenance import _utc
    chains = []
    partial = False
    snapshot = ctx.provenance()
    for binding in bindings:
        plan_id, task_id = binding["plan_id"], binding["task_id"]
        chain = {key: unknown("REFERENCE_MISSING") for key in ("outline", "specification", "plan", "phase", "task")}
        chain.update(ownership=unknown("OWNERSHIP_UNAVAILABLE"), activity_at=unknown("TIMESTAMP_UNAVAILABLE"),
                     executor_results=collection([], "unavailable", "REFERENCE_MISSING"),
                     accepted_results=collection([], "unavailable", "REFERENCE_MISSING"))
        activities = []
        own = binding["ownership"]
        if (snapshot is not None and isinstance(snapshot.get("bindings"), dict)
                and snapshot["bindings"].get(own["binding_id"]) == own):
            chain["ownership"] = known({key: own[key] for key in
                ("state", "original_owner", "current_owner", "repair_owner", "rereview_owner")})
            for transition in own["history"]:
                stamp = _instant(transition.get("timestamp"))
                if stamp:
                    activities.append({"at": stamp, "source": "binding-transition",
                        "binding_id": own["binding_id"], "transition_id": transition["transition_id"]})
        try:
            plan = ctx.find("root-plan", plan_id)
            chain["plan"] = known(plan["reference"])
            task = ctx.find("task", task_id, {"plan": plan_id})
            chain["task"] = known(task["reference"])
            phase = ctx.find("phase", task["data"]["phase_id"], {"plan": plan_id})
            chain["phase"] = known(phase["reference"])
            spec = ctx.find("specification", plan["data"]["source_spec_id"])
            chain["specification"] = known(spec["reference"])
            outlines = [r for r in ctx.artifacts("outline-specification") if any(
                s.get("specification_id") == spec["data"]["id"] for s in r["data"]["stages"])]
            if len(outlines) > 1:
                raise ObservationError("REFERENCE_AMBIGUOUS")
            chain["outline"] = known(outlines[0]["reference"] if outlines else None) if ctx.complete("outline-specification") else unknown("REFERENCE_MISSING")
            scope = {"plan": plan_id, "task": task_id}
            executors = ctx.artifacts("executor-result", bindings=scope)
            accepted = ctx.artifacts("accepted-task-result", bindings=scope)
            complete = ctx.complete("executor-result", bindings=scope) and ctx.complete("accepted-task-result", bindings=scope)
            state, reason = ("complete", None) if complete else ("partial", "RECORD_INVALID")
            chain["executor_results"] = collection([r["reference"] for r in executors], state, reason)
            results = []
            for record in accepted:
                data = record["data"]
                ref = data.get("executor_result")
                executor = ctx.find("executor-result", ref["id"], scope)
                if executor["digest"] != ref["sha256"]:
                    ctx.issue("REFERENCE_MISSING", binding["execution_id"])
                    complete = False
                    continue
                stamp = _instant(data.get("accepted_at"))
                result = {"reference": record["reference"], "accepted_at": known(stamp) if stamp else unknown("TIMESTAMP_UNAVAILABLE"),
                          "recorded_date": data.get("date_created"), "acceptance_commit": unknown("ACCEPTANCE_COMMIT_UNAVAILABLE")}
                if stamp:
                    activities.append({"at": stamp, "source": "accepted-result", "reference": record["reference"]})
                review_ref = data.get("implementation_review")
                if isinstance(review_ref, dict):
                    try:
                        review = ctx.find("implementation-review", review_ref["id"], scope)
                        target = review["data"].get("target", {})
                        product = data.get("product_identity")
                        product_sha = (
                            product.get("sha256")
                            if isinstance(product, dict) and product.get("sha256") is not None
                            else data.get("product_sha256")
                        )
                        flat_product_sha = data.get("product_sha256")
                        if (review["data"].get("task_id") == task_id
                                and review["digest"] == review_ref["sha256"] and target.get("kind") == "commit"
                                and isinstance(product, dict) and product.get("kind") == "commit"
                                and product_sha == target.get("sha256")
                                and (flat_product_sha is None or flat_product_sha == target.get("sha256"))):
                            result["acceptance_commit"] = known({"id": target["base_commit"],
                                "provenance": "implementation-review-commit", "review": review["reference"]})
                    except (ObservationError, KeyError, TypeError):
                        pass
                results.append(result)
            chain["accepted_results"] = collection(results, "complete" if complete else "partial", None if complete else "REFERENCE_MISSING")
        except (ObservationError, KeyError, TypeError) as error:
            ctx.issue(error.code if isinstance(error, ObservationError) else "RECORD_INVALID", binding["execution_id"])
            partial = True
        if activities:
            chain["activity_at"] = known(max(activities, key=lambda item: _utc(item["at"], "activity")))
        if chain["ownership"]["state"] == "unknown" or any(v.get("state") == "unknown" for v in chain.values()):
            partial = True
        if any(chain[field]["coverage"]["state"] != "complete" for field in ("executor_results", "accepted_results")):
            partial = True
        chains.append(chain)
    return collection(chains, "partial" if partial else "complete", "REFERENCE_MISSING" if partial else None)


def read_execution_inventory(workspace_root: Path, repository_id: str, *, detail: str = "summary",
                             execution_id: str | None = None, config_root: str | Path | None = None) -> dict:
    if (detail not in {"summary", "owners"} or not isinstance(repository_id, str)
            or len(repository_id) > 256 or not ID_RE.fullmatch(repository_id) or execution_id is not None
            and (not isinstance(execution_id, str) or len(execution_id) > 256 or not ID_RE.fullmatch(execution_id))):
        raise ObservationError("RECORD_INVALID")
    root = Path(workspace_root).expanduser().absolute()
    if root.is_symlink() or (root / ".work-bundle").is_symlink():
        raise ObservationError("IDENTITY_MISMATCH")
    root = root.resolve()
    ctx = ReadContext(root)
    unavailable = coverage("unavailable", "UNAVAILABLE")
    result = {"schema_version": 2, "workspace_id": "unavailable", "repository_id": repository_id,
        "observed_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"), "detail": detail,
        "repository_git_common_dir": unknown(), "coverage": {key: unavailable.copy() for key in
        ("runtime_records", "bindings", "owner_chains", "accepted_results")}, "records": [],
        "counts": {"observed_records": 0, "observed_missing": 0, "observed_retired": 0, "invalid_candidates": 0, "coverage": unavailable.copy()},
        "diagnostics": ctx.diagnostics}
    if detail == "summary":
        for key in ("owner_chains", "accepted_results"):
            result["coverage"][key] = coverage("not-loaded", "NOT_REQUESTED")
    try:
        # Portable identity remains available when live Git admission is unavailable.
        portable = infra.validate_infrastructure_document(
            infra.parse_yaml_mapping(ctx.read(root / ".work-bundle/project.yaml", root).decode("utf-8"), source="project.yaml"),
            family="workspace-project-metadata", toolkit_root=ROOT)
        result["workspace_id"] = portable["workspace"]["id"]
        metadata, source, identity = _admit(ctx, portable, repository_id, config_root)
    except (OSError, ValueError, KeyError, TypeError, infra.InfrastructureError, yaml.YAMLError) as error:
        ctx.issue(error.code if isinstance(error, ObservationError) else "UNAVAILABLE")
        return result
    result["repository_git_common_dir"] = known(identity["common"])
    wid = metadata["workspace"]["id"]
    default_root = infra.resolve_config_root(config_root) / "worktrees"
    roots = {default_root}
    bindings: list[dict] = []
    binding_partial = False
    binding_invalid = 0
    for path in (root / ".work-bundle/runtime/execution").glob("*/*/execution-binding.json"):
        try:
            data = json.loads(ctx.read(path, root))
            if not isinstance(data, dict) or not all(
                    _text(data.get(field)) and ID_RE.fullmatch(data[field])
                    for field in ("workspace_id", "repository_id")):
                raise ObservationError("RECORD_INVALID")
            if data["workspace_id"] != wid or data["repository_id"] != repository_id:
                continue
            raw_execution = data.get('execution_id')
            if isinstance(raw_execution, str) and len(raw_execution) <= 256 and ID_RE.fullmatch(raw_execution):
                if execution_id is not None and raw_execution != execution_id:
                    continue
            binding = _valid_binding(ctx, path, data, wid, repository_id, source, identity)
            if execution_id is not None and binding["execution_id"] != execution_id:
                continue
            bindings.append(binding)
            roots.add(Path(binding["runtime_root"]))
        except (OSError, ValueError, KeyError, TypeError, CompletionProvenanceError) as error:
            ctx.issue(error.code if isinstance(error, ObservationError) else "RECORD_INVALID",
                      execution_id, path=path,
                      field=error.field if isinstance(error, ObservationError) else None)
            binding_partial = True
            binding_invalid += 1
            if isinstance(error, ObservationError) and error.code == "LIMIT_EXCEEDED":
                break
    groups: dict[tuple, dict] = {}
    for binding in bindings:
        key = (binding["execution_id"], binding["execution_path"], binding["git_identity"]["git_dir"])
        group = groups.setdefault(key, {"bindings": [], "state": None, "identity": binding["git_identity"], "path": binding["execution_path"]})
        if group["identity"] != binding["git_identity"]:
            ctx.issue("IDENTITY_AMBIGUOUS", binding["execution_id"])
            group["conflict"] = True
            binding_partial = True
        group["bindings"].append(binding)
    invalid = 0
    for runtime in sorted(roots):
        if ctx.files >= MAX_FILES or time.monotonic() > ctx.deadline or ctx.remaining <= 0:
            ctx.issue("LIMIT_EXCEEDED")
            invalid += 1
            break
        directory = runtime / wid
        if contains_link_like_component(directory, anchor=runtime):
            ctx.issue("IDENTITY_MISMATCH")
            invalid += 1
            continue
        pattern = f"{execution_id if execution_id is not None else '*'}/.state/{repository_id}.json"
        for path in directory.glob(pattern):
            try:
                document = json.loads(ctx.read(path, runtime))
                state, recorded = document["execution_workspace_state"], document["git_identity"]
                if (not isinstance(state, dict) or not isinstance(state.get("id"), str)
                        or not ID_RE.fullmatch(state["id"]) or state.get("repository_id") != repository_id
                        or state.get("kind") not in {"existing", "worktree"}
                        or state.get("owner") not in {"work-bundle", "harness", "user"}):
                    raise ObservationError("RECORD_INVALID")
                expected = runtime / wid / state["id"] / ".state" / (repository_id + ".json")
                if path != expected:
                    raise ObservationError("IDENTITY_MISMATCH")
                _validate_identity(recorded, source, identity)
                checkout = _path(state.get("path"))
                if state["kind"] == "worktree" and checkout != path.parent.parent / repository_id:
                    raise ObservationError("IDENTITY_MISMATCH")
                key = (state["id"], str(checkout), recorded["git_dir"])
                group = groups.setdefault(key, {"bindings": [], "state": None, "identity": recorded, "path": str(checkout)})
                if group["state"] is not None or group["identity"] != recorded:
                    group["conflict"] = True
                    raise ObservationError("IDENTITY_AMBIGUOUS")
                group["state"] = state
            except (OSError, ValueError, KeyError, TypeError) as error:
                ctx.issue(error.code if isinstance(error, ObservationError) else "RECORD_INVALID",
                          execution_id, path=path, root=runtime,
                          field=error.field if isinstance(error, ObservationError) else None)
                invalid += 1
                if isinstance(error, ObservationError) and error.code == "LIMIT_EXCEEDED":
                    break
    for key, group in sorted(groups.items()):
        eid, path, _directory = key
        state, recorded, matched = group["state"], group["identity"], group["bindings"]
        kind = known(state["kind"]) if state else (known("worktree") if all(b["ownership"]["target_kind"] == "isolated_worktree" for b in matched) else unknown())
        record = {"execution_id": eid, "repository_id": repository_id,
            "record_sources": (["sidecar"] if state else []) + (["binding"] if matched else []),
            "kind": kind, "owner": known(state["owner"]) if state else unknown(),
            "lifecycle_status": known(state["lifecycle_status"]) if state and state.get("lifecycle_status") in {"active", "integrated", "discarded", "retired"} else unknown(),
            "checkout_path": path, "checkout_presence": unknown(), "recorded_identity": {},
            "observed_binding_count": len(matched), "binding_coverage": coverage("partial", "RECORD_INVALID") if binding_partial else coverage(),
            "owner_chains": collection([], "not-loaded", "NOT_REQUESTED")}
        for field in ("source_repository", "git_common_dir", "git_dir"):
            record["recorded_identity"][field] = known(recorded[field])
        branch = recorded.get("branch_ref")
        record["recorded_identity"]["branch_ref"] = known(branch or None) if isinstance(branch, str) and (not branch or re.fullmatch(r"refs/heads/[^\x00-\x20]+", branch)) else unknown()
        head = recorded.get("head")
        record["recorded_identity"]["creation_head"] = known(head) if isinstance(head, str) and re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", head) else unknown()
        if group.get("conflict"):
            for field in ("branch_ref", "creation_head"):
                record["recorded_identity"][field] = unknown("IDENTITY_AMBIGUOUS")
            record["binding_coverage"] = coverage("partial", "IDENTITY_AMBIGUOUS")
        try:
            target = Path(path)
            if contains_link_like_component(target, anchor=Path(target.anchor)):
                raise ObservationError("IDENTITY_MISMATCH")
            record["checkout_presence"] = known("present" if target.is_dir() else "missing")
        except (OSError, ObservationError):
            ctx.issue("IDENTITY_MISMATCH", eid)
        if detail == "owners":
            record["owner_chains"] = _owner_chains(ctx, matched)
            if group.get("conflict"):
                record["owner_chains"]["coverage"] = coverage("partial", "IDENTITY_AMBIGUOUS")
        result["records"].append(record)
    runtime_partial = bool(invalid)
    result["coverage"]["runtime_records"] = coverage("partial", "RECORD_INVALID") if runtime_partial else coverage()
    result["coverage"]["bindings"] = coverage("partial", "RECORD_INVALID") if binding_partial else coverage()
    if detail == "owners":
        partial = binding_partial or runtime_partial or any(r["owner_chains"]["coverage"]["state"] != "complete" for r in result["records"])
        for field in ("owner_chains", "accepted_results"):
            result["coverage"][field] = coverage("partial", "REFERENCE_MISSING") if partial else coverage()
    result["counts"] = {"observed_records": len(result["records"]),
        "observed_missing": sum(r["checkout_presence"] == known("missing") for r in result["records"]),
        "observed_retired": sum(r["lifecycle_status"] == known("retired") for r in result["records"]),
        "invalid_candidates": invalid + binding_invalid, "coverage": coverage("partial", "RECORD_INVALID")
        if binding_partial or runtime_partial else coverage()}
    if len(json.dumps(result).encode()) > LIMIT:
        result["records"] = []
        ctx.issue("LIMIT_EXCEEDED")
        for field in result["coverage"]:
            if result["coverage"][field]["state"] == "not-loaded":
                continue
            result["coverage"][field] = coverage("partial", "LIMIT_EXCEEDED")
        for field in ("observed_records", "observed_missing", "observed_retired"):
            result["counts"][field] = 0
        result["counts"]["coverage"] = coverage("partial", "LIMIT_EXCEEDED")
    return result


def cmd_execution_inventory(args: argparse.Namespace) -> None:
    if not args.workspace_root:
        raise SystemExit(PREFIX + 'RECORD_INVALID: --workspace-root is required')
    if (not isinstance(args.repository_id, str) or len(args.repository_id) > 256
            or not ID_RE.fullmatch(args.repository_id)):
        raise SystemExit(PREFIX + 'RECORD_INVALID: --repository-id is required and must be a valid ID')
    if getattr(args, "execution_runtime_root", None):
        raise SystemExit(PREFIX + 'RECORD_INVALID: --execution-runtime-root is not supported')
    try:
        result = read_execution_inventory(Path(args.workspace_root), args.repository_id,
            detail=args.detail, execution_id=getattr(args, "execution_id", None),
            config_root=getattr(args, "config_root", None))
    except ObservationError as error:
        raise SystemExit(PREFIX + error.code) from None
    if getattr(args, 'response_version', 1) == 1:
        result['schema_version'] = 1
        result['diagnostics'] = [{key: row[key] for key in ('code', 'execution_id')}
                                 for row in result['diagnostics']]
    report_workspace(Path(args.workspace_root))
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
