"""Selected-root CodeGraph mechanics; observations are not product verdicts.

Only the certified public SDK entrypoint is invoked. No CLI initializer,
watcher, hook, private lock/DB manipulation, installer or index transfer.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[2]
PROTECTED = frozenset({".work-bundle", "credentials", "credential", "secrets", "secret",
                       "node_modules", "vendor", "dist", "build", ".venv", "__pycache__"})


def is_generated_graph_path(value: str | Path) -> bool:
    return any(part == ".codegraph" or part.startswith(".codegraph-") for part in Path(value).parts)


def _protected(value: str) -> bool:
    path = Path(value)
    return (is_generated_graph_path(path) or any(part.lower() in PROTECTED for part in path.parts)
            or path.name == ".env" or path.name.startswith(".env.")
            or path.suffix.lower() in {".pem", ".key", ".secret", ".p12", ".pfx"})


_COMPAT_PROFILE_CACHE: tuple[tuple[int, int], tuple[int, int], dict] | None = None


def compatibility_profile() -> dict:
    global _COMPAT_PROFILE_CACHE
    profile_path = (ROOT / "references/codegraph-compatibility-v1.yaml").resolve()
    schema_path = (ROOT / "references/codegraph-compatibility-v1.schema.json").resolve()
    st_p = profile_path.stat()
    st_s = schema_path.stat()
    sig_p = (st_p.st_mtime_ns, st_p.st_size)
    sig_s = (st_s.st_mtime_ns, st_s.st_size)
    cached = _COMPAT_PROFILE_CACHE
    if cached is not None and cached[0] == sig_p and cached[1] == sig_s:
        return deepcopy(cached[2])
    import jsonschema
    import yaml
    profile = yaml.safe_load(profile_path.read_text())
    schema = json.loads(schema_path.read_text())
    jsonschema.Draft202012Validator(schema).validate(profile)
    _COMPAT_PROFILE_CACHE = (sig_p, sig_s, profile)
    return deepcopy(profile)


def _git(root: Path, *args: str) -> str:
    run = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=15)
    if run.returncode:
        raise ValueError("git-identity-unavailable")
    return run.stdout.strip()


def installed_distribution() -> dict:
    """Recognize bundled launcher or package bin symlink; unknown forms fall back.

    Do not execute arbitrary launchers to infer a package. Resolve the package's
    declared public main and its bundled Node, or PATH Node for package bins.
    """
    command = shutil.which("codegraph")
    if not command:
        return {"verified": False, "reason": "cli-unavailable"}
    binary = Path(command).resolve()
    candidates = [(binary.parent / "lib", binary.parent / "node")]
    if binary.name == "codegraph":
        candidates.append((binary.parent.parent / "lib", binary.parent.parent / "node"))
    if binary.name in {"codegraph.js", "codegraph"}:
        candidates.extend((parent, Path(shutil.which("node") or "")) for parent in list(binary.parents)[:4])
    for package, node in candidates:
        try:
            metadata = json.loads((package / "package.json").read_text())
        except (OSError, ValueError):
            continue
        if metadata.get("name") != "@colbymchenry/codegraph":
            continue
        result = {"distribution": metadata["name"], "version": metadata.get("version"),
                  "package_root": str(package), "node": str(node), "verified": False}
        profile = compatibility_profile()
        if metadata.get("version") != profile["version"]:
            return {**result, "reason": "version-unverified"}
        main = Path(str(metadata.get("main") or ""))
        if (main.is_absolute() or ".." in main.parts or not main.parts
                or not (package / main).is_file() or not node.is_file()):
            return {**result, "reason": "installation-unverified"}
        try:
            version = subprocess.run([str(node), "--version"], capture_output=True, text=True, timeout=5)
            major = int(version.stdout.strip().lstrip("v").split(".")[0])
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return {**result, "reason": "runtime-unavailable"}
        result["node_major"] = major
        runtime = profile['node_major']
        if version.returncode or not runtime['minimum'] <= major < runtime['maximum_exclusive']:
            return {**result, "reason": "runtime-unverified"}
        return {**result, "verified": True, "reason": ""}
    return {"verified": False, "reason": "installation-unverified"}


def inspect_codegraph(project_root: Path) -> dict:
    """Passive capability observation from bounded Git-visible names, not a marker."""
    root = project_root.expanduser().resolve()
    distribution = installed_distribution()
    marker = (root / ".codegraph").is_dir()
    profile = compatibility_profile()
    result = {"root": str(root), "supported": False, "index_present": marker,
              "status": "unknown" if marker else "not-indexed", "reason": "no-index" if not marker else "",
              "distribution": distribution.get("distribution", ""), "version": distribution.get("version", ""),
              "node_major": distribution.get('node_major'),
              "compatibility": "verified" if distribution["verified"] else "unverified",
              "coverage": {"native": [], "specialized": [], "file_only": [], "uncovered_extensions": []}}
    try:
        names = _git(root, "ls-files", "-z", "-c", "-o", "--exclude-standard").split("\0")
    except (ValueError, subprocess.TimeoutExpired):
        return {**result, "reason": "git-identity-unavailable"}
    config_path = root / "codegraph.json"
    try:
        config = json.loads(config_path.read_text()) if config_path.is_file() and not config_path.is_symlink() else {}
        if not isinstance(config, dict) or config.get("extensions") or config.get("includeIgnored"):
            return {**result, "compatibility": "unverified", "reason": "project-config-unverified"}
        if config_path.is_symlink():
            return {**result, "reason": "linked-project-config"}
    except (OSError, ValueError):
        return {**result, "reason": "project-config-unverified", "compatibility": "unverified"}
    extensions = {Path(name).suffix.lower() for name in names[:4096] if name and not _protected(name)}
    covered = set()
    for kind in ("native", "specialized", "file_only"):
        for language, suffixes in profile[kind].items():
            if extensions.intersection(suffixes):
                result["coverage"][kind].append(language)
            covered.update(suffixes)
    # .m alone cannot distinguish Objective-C from MATLAB.
    meaningful = extensions.intersection(covered - {".m"})
    result["coverage"]["uncovered_extensions"] = sorted(extensions - covered - {".md", ".txt", ".json", ""})
    result["coverage"]["bounded"] = len(names) <= 4096
    source_extensions = {suffix for kind in ("native", "specialized") for group in profile[kind].values() for suffix in group}
    result["coverage"]['uncovered_unknown'] = len(names) > 4096
    result["supported"] = distribution["verified"] and bool(meaningful.intersection(source_extensions))
    if not distribution["verified"]:
        result["reason"] = distribution["reason"]
    elif not result["supported"]:
        result["reason"] = "no-meaningful-source-coverage"
    return result


def _authorize_root(root: Path, execution: dict | None) -> object:
    if execution is not None:
        import execution_workspace as ew
        loaded = ew.load_state(**execution)
        state, identity = loaded["execution_workspace_state"], loaded["git_identity"]
        if (Path(str(state["path"])).resolve() != root or state.get("lifecycle_status", "active") != "active"
                or state["id"] != execution["execution_id"] or state["repository_id"] != execution["repository_id"]
                or not ew._identity_matches(state, identity)):
            raise ValueError("execution-provenance-mismatch")
        return execution
    from infrastructure import resolve_anchor_context
    return resolve_anchor_context(project_root=root, member_required=True)


def _scope_check(root: Path) -> None:
    if Path(_git(root, "rev-parse", "--show-toplevel")).resolve() != root:
        raise ValueError("not-exact-git-root")
    if os.environ.get("CODEGRAPH_DIR", ".codegraph") != ".codegraph":
        raise ValueError("generated-directory-override-unverified")
    names = _git(root, "ls-files", "-z", "-c", "-o", "--exclude-standard").split("\0")
    tracked = set(_git(root, 'ls-files', '-z').split('\0'))
    config_path = root / 'codegraph.json'
    if config_path.is_symlink():
        raise ValueError('linked-project-config')
    config = json.loads(config_path.read_text()) if config_path.is_file() else {}
    if not isinstance(config, dict):
        raise ValueError('project-config-unverified')
    exclusions = config.get('exclude', [])
    if not isinstance(exclusions, list) or any(not isinstance(pattern, str) or not pattern.strip() for pattern in exclusions):
        raise ValueError('project-config-unverified')
    if any(pattern.strip().startswith('!') for pattern in exclusions):
        # A later upstream negation can undo a previously matched positive
        # exclude. No partial matcher supplies a protection proof in that case.
        raise ValueError('exclusion-semantics-unverified')
    def explicitly_excluded(name):
        # Recognize a bounded subset of the certified upstream gitignore syntax,
        # not a competing glob engine. Other patterns confer no safety proof.
        for pattern in exclusions:
            pattern = pattern.strip().removeprefix('/')
            prefix = pattern.removesuffix('/**') if pattern.endswith('/**') else pattern.rstrip('/')
            if not any(char in prefix for char in '*?![\\') and (
                name == pattern or ((pattern.endswith('/**') or pattern.endswith('/')) and name.startswith(prefix + '/'))):
                return True
        return False
    submodules = _git(root, 'ls-files', '-s')
    if any(line.startswith('160000 ') and not explicitly_excluded(line.split('\t', 1)[-1]) for line in submodules.splitlines()):
        raise ValueError('nested-repository-scope')
    for name in names:
        if not name:
            continue
        if is_generated_graph_path(name):
            if name in tracked:
                raise ValueError('tracked-generated-index-conflict')
            # Safe local cache is validated below, then excluded before sync.
            if Path(name).parts[0] == '.codegraph':
                continue
            raise ValueError('generated-directory-override-unverified')
        if explicitly_excluded(name):
            continue
        if _protected(name):
            raise ValueError("protected-or-generated-git-visible-path")
        path = root / name
        for parent in [path, *path.parents]:
            if parent == root:
                break
            if parent.is_symlink():
                raise ValueError("linked-source-path")
            if parent.is_dir() and (parent / ".git").exists():
                raise ValueError("nested-repository-scope")
    marker = root / ".codegraph"
    if marker.is_symlink():
        raise ValueError('linked-index-path')
    if marker.exists():
        if not marker.is_dir() or not (marker / "codegraph.db").is_file():
            raise ValueError("index-path-collision")
        for base, dirs, files in os.walk(marker, followlinks=False):
            if any((Path(base) / name).is_symlink() for name in [*dirs, *files]):
                raise ValueError("linked-index-path")


SDK_SCRIPT = r'''
const {CodeGraph, setLogger, silentLogger} = require(process.argv[1]);
setLogger(silentLogger);
(async () => {
  let graph;
  const root = process.argv[2], operation = process.argv[3];
  try {
    graph = operation === 'init' ? await CodeGraph.init(root, {index:false}) : await CodeGraph.open(root);
    const toolResult = operation === 'init' ? await graph.indexAll() : await graph.sync();
    console.log(JSON.stringify({root:graph.getProjectRoot(), tool_result:toolResult,
      stats:await graph.getStats(), index_build:await graph.getIndexBuildInfo(),
      index_stale:await graph.isIndexStale(), remaining_changes:await graph.getChangedFiles(),
      last_indexed_at:await graph.getLastIndexedAt()}));
  } catch (error) {
    console.log(JSON.stringify({error:String(error.message || error)}));
    process.exitCode = 1;
  } finally { if (graph) await graph.close(); }
})();
'''


def _run_sdk(root: Path, distribution: dict, operation: str, timeout: int) -> dict:
    environment = {**os.environ, "CODEGRAPH_NO_WATCH": "1", "CODEGRAPH_TELEMETRY": "0", "DO_NOT_TRACK": "1"}
    run = subprocess.run([distribution["node"], "--liftoff-only", "-e", SDK_SCRIPT,
                          distribution["package_root"], str(root), operation],
                         cwd=root, env=environment, capture_output=True, text=True, timeout=timeout)
    try:
        result = json.loads(run.stdout)
    except ValueError:
        return {"error": "tool-output-invalid", "exit_code": run.returncode}
    if not isinstance(result, dict):
        return {"error": "tool-output-invalid", "exit_code": run.returncode}
    return {**result, "exit_code": run.returncode}


def _publish_observation(context: object, execution: dict | None, result: dict) -> None:
    if execution is not None:
        import execution_workspace as ew
        ew.record_codegraph_observation(**execution, observation=result)
    else:
        from project import record_codegraph_observation
        record_codegraph_observation(context, result)


def _tool_shape(tool: object, operation: str) -> bool:
    if not isinstance(tool, dict):
        return False
    if operation == 'init':
        return isinstance(tool.get('success'), bool) and isinstance(tool.get('errors'), list)
    return all(isinstance(tool.get(key), (int, float)) and not isinstance(tool.get(key), bool) and tool[key] >= 0
               for key in ('filesChecked', 'durationMs', 'filesAdded', 'filesModified', 'filesRemoved', 'nodesUpdated'))


def prepare_codegraph(project_root: Path, *, execution: dict | None = None, timeout: int = 120) -> dict:
    raw = project_root.expanduser().absolute()
    result = {"root": str(raw), "operation": "skipped", "effects": {}, "reason": ""}
    marker = raw / ".codegraph"
    context = None
    try:
        if any(path.is_symlink() for path in [raw, *raw.parents]):
            raise ValueError("linked-root")
        root = raw.resolve()
        context = _authorize_root(root, execution)
        observation = inspect_codegraph(root)
        result.update(observation)
        _scope_check(root)
        if not observation["supported"]:
            _publish_observation(context, execution, result)
            return result
        distribution = installed_distribution()
        operation = "sync" if marker.exists() else "init"
        # Exclusion is local Git state, not an authored source/config mutation.
        from project import ensure_codegraph_excluded
        result["effects"]["git_exclude_changed"] = ensure_codegraph_excluded(root)
        result["attempted_operation"] = operation
        measured = _run_sdk(root, distribution, operation, timeout)
        result["tool_result"] = measured
        result["index_present"] = marker.is_dir()
        result["effects"]["index_path_present"] = marker.exists()
        tool = measured.get("tool_result")
        if measured.get("error") or measured.get("exit_code") or not _tool_shape(tool, operation):
            result.update(operation="failed", reason=measured.get("error") or "tool-failed", status="not-ready")
        elif measured.get("root") != str(root):
            result.update(operation="failed", reason="tool-root-mismatch", status="not-ready")
        elif operation == "sync" and all(tool.get(key) == value for key, value in compatibility_profile()['sync_lock_refusal'].items()):
            result.update(operation="failed", reason="index-lock-unavailable", status="not-ready")
        elif operation == "init" and (tool.get("success") is not True or any(error.get("severity") == "error" for error in tool.get("errors", []) if isinstance(error, dict))):
            result.update(operation="failed", reason="indexing-errors", status="not-ready")
        else:
            unchanged = operation == "sync" and all(tool.get(key) == 0 for key in ("filesAdded", "filesModified", "filesRemoved", "nodesUpdated"))
            result.update(operation="unchanged" if unchanged else operation, reason="", status="ready",
                          observed_at=datetime.now(timezone.utc).isoformat())
        _publish_observation(context, execution, result)
        return result
    except subprocess.TimeoutExpired:
        result.update(operation="failed", reason="tool-timeout", status="not-ready")
    except (OSError, ValueError, RuntimeError) as error:
        result.update(operation="failed" if result.get("attempted_operation") else "skipped", reason=getattr(error, "code", str(error)), status="not-ready")
    result["effects"]["index_path_present"] = marker.exists()
    result["index_present"] = marker.is_dir()
    if context is not None and result.get('attempted_operation'):
        try:
            _publish_observation(context, execution, result)
        except (OSError, ValueError, RuntimeError) as error:
            result['publication_error'] = getattr(error, 'code', str(error))
    return result


def cmd_prepare_codegraph(argv: list[str]) -> int:
    # Path-based core loading avoids the sibling orchestration core in mixed harnesses.
    spec = importlib.util.spec_from_file_location("_codegraph_core", Path(__file__).with_name("core.py"))
    core = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(core)
    parser = core.WBArgumentParser(prog="wb.py prepare-codegraph")
    parser.add_argument("--project-root", type=Path, required=True)
    parser.add_argument("--runtime-root", type=Path)
    for field in ("workspace-id", "execution-id", "repository-id"):
        parser.add_argument("--" + field)
    parser.add_argument("--timeout", type=int, default=120)
    args = parser.parse_args(argv)
    selectors = [args.runtime_root, args.workspace_id, args.execution_id, args.repository_id]
    if any(selectors) and not all(selectors):
        parser.error("local execution preparation requires all runtime/identity selectors")
    if not 1 <= args.timeout <= 300:
        parser.error("timeout must be between 1 and 300 seconds")
    execution = dict(zip(("runtime_root", "workspace_id", "execution_id", "repository_id"), selectors)) if all(selectors) else None
    result = prepare_codegraph(args.project_root, execution=execution, timeout=args.timeout)
    core.out(result)
    return 1 if result["operation"] == "failed" else 0
