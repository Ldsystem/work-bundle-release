"""Rebuildable task incidence; selected reads never construct a root task map."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from artifact_store import ArtifactError, artifact_locations, family_policy, load_catalog
from planning import located
from semantic_models import CATALOG
from semantic_index import _json, spec_source_id


def stamp(path: Path):
    try:
        value = path.stat()
        return [value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns]
    except OSError:
        return None


def task_inputs_current(connection, root: Path, spec_id: str) -> bool:
    """Stream contributor observations; never decode a complete input inventory."""
    from semantic_queries import work_budget
    with work_budget(connection):
        for row in connection.execute("SELECT path,fingerprint FROM task_inputs WHERE spec_id=? ORDER BY path", (spec_id,)):
            if stamp(root / row["path"]) != json.loads(row["fingerprint"]):
                return False
    return True


def ensure_task_index(connection, root: Path, spec_id: str) -> dict:
    row = connection.execute("SELECT generation,coverage FROM task_sources WHERE spec_id=?", (spec_id,)).fetchone()
    if row and task_inputs_current(connection, root, spec_id):
        return dict(row)
    inputs, references = {}, []
    problems, available = False, False
    def track(path):
        nonlocal problems
        if path.resolve() != path.absolute():
            problems = True
            return False
        inputs[str(path.relative_to(root))] = stamp(path)
        return True
    def index(family):
        nonlocal problems, available
        policy = family_policy(load_catalog(CATALOG), family)
        path = root / policy["index"]["path"]
        if not track(path) or inputs[str(path.relative_to(root))] is None:
            problems = True
            return
        try:
            # Index rebuilding is the declared inventory operation. No task bodies
            # outside this specification's indexed admission are opened.
            with path.open(encoding="utf-8") as stream:
                for line in stream:
                    if line.strip():
                        value = json.loads(line)
                        if not isinstance(value, dict):
                            raise ValueError()
                        if value.get("source_spec_id") == spec_id:
                            yield value
            available = True
        except (OSError, ValueError, UnicodeError):
            problems = True
    def exact(family, identity, bindings=None):
        nonlocal problems
        policy = family_policy(load_catalog(CATALOG), family)
        try:
            for entry in artifact_locations(policy, {"workspace_root": root}, identity=identity, bindings=bindings):
                if not track(entry["path"]):
                    return None
            record = located(root, family, identity, catalog=CATALOG, bindings=bindings)
            if record is None:
                problems = True
            return record
        except (ArtifactError, OSError, ValueError):
            problems = True
    def add(node_ids, reference):
        nonlocal problems
        if not node_ids:
            problems = True
        for node in node_ids:
            found = connection.execute("SELECT 1 FROM nodes WHERE source_id IN (?,?) AND id=? LIMIT 1",
                (spec_source_id(spec_id, "business"), spec_source_id(spec_id, "implementation"), node)).fetchone()
            if found is None:
                problems = True
            else:
                link_id = hashlib.sha256(_json({"node": node, "reference": reference}).encode()).hexdigest()
                references.append((spec_id, node, link_id, _json(reference)))
    # Pin the specification as well as every admitting index/plan/phase/task/light.
    from semantic_index import specification_path
    track(specification_path(root, spec_id))
    for row in index("root-plan"):
        plan = exact("root-plan", str(row.get("id") or ""), {"source_spec": spec_id})
        if plan is None:
            continue
        for phase_ref in plan["data"]["phase_index"]:
            phase = exact("phase", phase_ref["id"], {"plan": plan["identity"]})
            if phase is None:
                continue
            for task_ref in phase["data"]["task_index"]:
                task = exact("task", task_ref["id"], {"plan": plan["identity"], "phase": phase["identity"]})
                if task is not None:
                    add(task["data"].get("source_node_ids", []), {"artifact": {"type": "task", "id": task["identity"],
                        "bindings": {"plan": plan["identity"], "phase": phase["identity"]}}})
    for row in index("task-plan"):
        light = exact("task-plan", str(row.get("id") or ""), {"source_spec": spec_id})
        if light is None:
            continue
        tp_version = light["data"].get("schema_version")
        if type(tp_version) is not int or tp_version < 2:
            problems = True
            continue
        for step in light["data"].get("steps", []):
            add(step.get("source_node_ids", []), {"artifact": {"type": "task-plan", "id": light["identity"]}, "step_id": step["id"]})
    if any(stamp(root / path) != previous for path, previous in inputs.items()):
        from artifact_store import _fail
        _fail("Task inputs changed during projection rebuild", code="semantic.source-changed")
    coverage = "partial" if problems and available else "unavailable" if problems else "complete"
    generation = hashlib.sha256(_json(inputs).encode()).hexdigest()
    with connection:
        connection.execute("DELETE FROM task_links WHERE spec_id=?", (spec_id,))
        connection.execute("DELETE FROM task_link_scopes WHERE spec_id=?", (spec_id,))
        connection.executemany("INSERT OR IGNORE INTO task_links VALUES(?,?,?,?)", references)
        for _, node, link_id, _ in references:
            for view in ("business", "implementation"):
                source = spec_source_id(spec_id, view)
                connection.execute("""INSERT OR IGNORE INTO task_link_scopes
                    SELECT ?,source_id,ancestor_id,CASE WHEN depth=0 THEN 'direct' ELSE 'descendant' END,?,?
                    FROM ancestors WHERE source_id=? AND node_id=?""", (spec_id, link_id, node, source, node))
        connection.execute("DELETE FROM task_inputs WHERE spec_id=?", (spec_id,))
        connection.executemany("INSERT INTO task_inputs VALUES(?,?,?)", ((spec_id, path, _json(observation)) for path, observation in inputs.items()))
        connection.execute("INSERT OR REPLACE INTO task_sources VALUES(?,?,?)", (spec_id, generation, coverage))
    return {"generation": generation, "coverage": coverage}
