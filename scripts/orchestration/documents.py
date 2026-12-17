from collections.abc import Collection
import hashlib
from core import *
from artifact_store import (
    CURRENT_CATALOG_PATH as CATALOG, _load_catalog_readonly, _scan_candidates,
    extract_index_field, family_policy, load_catalog, read_artifact, read_text_input,
)

BINDING_FAMILIES = {"source_spec": "specification", "plan": "root-plan", "phase": "phase", "task": "task"}


def canonical_graph(
    args: argparse.Namespace, *, root: Path | None = None,
    families: Collection[str] | None = None,
) -> dict:
    """Read the catalog's candidates; only exact validated relationships are edges.

    This disposable envelope never reads or writes a projection and does not
    validate live product bytes or infer a controller decision.
    """
    anchors = {"workspace_root": root if root is not None else resolve_workspace_root(args)}
    records, diagnostics, duplicate_namespaces = [], [], set()
    all_policies = [policy for policy in _load_catalog_readonly(CATALOG)["families"] if policy["anchor"] == "workspace_root"]
    policy_by_family = {policy["name"]: policy for policy in all_policies}
    included_families = set(families) if families is not None else None
    policies = (
        all_policies
        if included_families is None
        else [policy for policy in all_policies if policy["name"] in included_families]
    )

    def namespace(policy, data):
        bindings = {item["name"]: data.get(item["field"]) for item in policy["relationships"]["bindings"]}
        return (policy["name"], data.get(policy["identity"]["field"]), *(bindings.get(name)
                for name in policy["locator"]["variables"] if name not in {"state", "id"}))

    for policy in policies:
        observations = _scan_candidates(CATALOG, policy, anchors, policy["lifecycle"]["states"], readonly=True)
        for observation in observations:
            if "diagnostic" in observation:
                diagnostic = dict(observation["diagnostic"])
                # Partial structured IDs only help surface a relevant invalid
                # candidate. They never establish an edge or membership.
                data = observation.get("data") or {}
                related_ids = [(data.get(policy["identity"]["field"]), policy)]
                related_ids += [(data.get(item["field"]), policy_by_family[BINDING_FAMILIES[item["name"]]])
                                for item in policy["relationships"]["bindings"]]
                if policy["name"] == "outline-specification" and isinstance(data.get("stages"), list):
                    related_ids += [(stage.get("specification_id"), policy_by_family["specification"])
                                    for stage in data["stages"] if isinstance(stage, dict)]
                    related_ids += [(stage.get("task_plan_id"), policy_by_family["task-plan"])
                                    for stage in data["stages"] if isinstance(stage, dict)]
                diagnostic["related_ids"] = sorted({value for value, target_policy in related_ids
                                                   if isinstance(value, str) and re.fullmatch(target_policy["identity"]["pattern"], value)})
                diagnostics.append(diagnostic)
                if observation["diagnostic"]["code"] == "identity.duplicate":
                    duplicate_namespaces.add(namespace(policy, observation["data"]))
                continue
            obs_data = observation["data"]
            obs_path = observation["path"].resolve()
            obs_digest = observation.get("digest")
            if obs_digest is None:
                obs_digest = hashlib.sha256(obs_path.read_bytes()).hexdigest()
            record = {
                "family": policy["name"],
                "identity": obs_data[policy["identity"]["field"]],
                "path": str(obs_path),
                "schema": observation["schema"],
                "representation": observation["representation"],
                "state": observation["state"],
                "digest": obs_digest,
                "validated_bindings": dict(observation["bindings"]),
                "index_effect": "none",
                "partial_effect": False,
                "data": obs_data,
                "body": observation.get("body", ""),
            }
            records.append(record)

    # A duplicate identity across lifecycle locations has no chosen winner.
    namespaces = {}
    for record in records:
        key = namespace(policy_by_family[record["family"]], record["data"])
        namespaces.setdefault(key, []).append(record)
    records = [group[0] for key, group in namespaces.items() if len(group) == 1 and key not in duplicate_namespaces]
    for group in namespaces.values():
        if len(group) > 1:
            diagnostics.extend({"code": "identity.duplicate", "family": record["family"],
                                "path": record["path"], "id": record["identity"]} for record in group)
    by_key = {record["path"]: record for record in records}
    records_by_family_id = {}
    for record in records:
        records_by_family_id.setdefault((record["family"], record["identity"]), []).append(record)
    edges, unresolved, invalid_parents = [], [], set()

    def find(family, identity, bindings=None):
        bucket = records_by_family_id.get((family, identity))
        if not bucket:
            return None
        if not bindings:
            return bucket[0] if len(bucket) == 1 else None
        matches = [record for record in bucket
                   if all(record["validated_bindings"].get(name) == value for name, value in bindings.items())]
        return matches[0] if len(matches) == 1 else None

    def relation(source, family, identity, field, bindings=None, digest=None, **details):
        if included_families is not None and family not in included_families:
            return None
        target = find(family, identity, bindings)
        if target is None or (digest is not None and target["digest"] != digest):
            unresolved.append({"code": "relationship.unresolved", "source": source["path"], "field": field,
                               "target_family": family, "target_id": identity, "bindings": bindings or {}, **details})
            return None
        edge = {"source": source["path"], "target": target["path"], "field": field, **details}
        edges.append(edge)
        return target

    # Catalog parent bindings are the owning chain, independent of prose hits.
    for record in records:
        before = len(unresolved)
        start = len(edges)
        policy = policy_by_family[record["family"]]
        for binding in policy["relationships"]["bindings"]:
            name = binding["name"]
            identity = record["validated_bindings"].get(name)
            if identity is None:
                continue
            scope = {"plan": record["data"]["plan_id"]} if name in {"phase", "task"} else {}
            target = relation(record, BINDING_FAMILIES[name], identity, binding["field"], scope)
            if target is not None and name == "task" and record["data"].get("phase_id") is not None:
                if target["data"]["phase_id"] != record["data"]["phase_id"]:
                    unresolved.append({"code": "relationship.phase-mismatch", "source": record["path"],
                                       "field": "task_id", "target_family": "task", "target_id": identity})
        if len(unresolved) != before:
            invalid_parents.add(record["path"])
            del edges[start:]
    associations, tp_associations, roadmap = {}, {}, {}
    for outline in [record for record in records if record["family"] == "outline-specification"]:
        from outlines import execution_path
        rows = []
        for stage in outline["data"]["stages"]:
            row = {**stage, "lifecycle_state": "unsettled", "specification_path": None, "schema": None,
                   "specification_qualification": None, "specification_state": None,
                   "task_plan_path": None, "task_plan_status": None, "task_plan_state": None,
                   "execution_path": execution_path(outline["data"], stage)}
            rows.append(row)
            spec_id = stage["specification_id"]
            tp_id = stage.get("task_plan_id")
            spec_ok = False
            tp_ok = False
            if spec_id is not None:
                spec = relation(outline, "specification", spec_id, "stages.specification_id", stage_id=stage["id"])
                if spec is None:
                    # A proposed reservation is intent and still has no child edge.
                    row["lifecycle_state"] = "reserved" if stage["disposition"] == "proposed" else "unresolved"
                else:
                    row["specification_path"] = spec["path"]
                    row["schema"] = spec["schema"]
                    row["specification_qualification"] = spec["data"]["status"]
                    row["specification_state"] = spec["state"]
                    if spec["data"]["project"] != outline["data"]["project"]:
                        unresolved.append({"code": "relationship.project-mismatch", "source": outline["path"],
                                           "field": "stages.specification_id", "target_family": "specification", "target_id": spec_id})
                        edges.pop()
                        row["lifecycle_state"] = "unresolved"
                    else:
                        associations.setdefault(spec["path"], []).append((outline, row))
                        spec_ok = True
            if tp_id is not None:
                tp = relation(outline, "task-plan", tp_id, "stages.task_plan_id", stage_id=stage["id"])
                if tp is None:
                    if row["lifecycle_state"] != "unresolved":
                        row["lifecycle_state"] = "reserved" if stage["disposition"] == "proposed" else "unresolved"
                else:
                    row["task_plan_path"] = tp["path"]
                    row["task_plan_status"] = tp["data"]["status"]
                    row["task_plan_state"] = tp["state"]
                    if row["execution_path"] == "full":
                        unresolved.append({"code": "relationship.execution-path-mismatch", "source": outline["path"],
                                           "field": "stages.task_plan_id", "target_family": "task-plan", "target_id": tp_id})
                        edges.pop()
                        row["lifecycle_state"] = "unresolved"
                    elif tp["data"]["project"] != outline["data"]["project"]:
                        unresolved.append({"code": "relationship.project-mismatch", "source": outline["path"],
                                           "field": "stages.task_plan_id", "target_family": "task-plan", "target_id": tp_id})
                        edges.pop()
                        row["lifecycle_state"] = "unresolved"
                    elif spec_id is not None and tp["data"].get("source_spec_id") != spec_id:
                        unresolved.append({"code": "relationship.specification-mismatch", "source": outline["path"],
                                           "field": "stages.task_plan_id", "target_family": "task-plan", "target_id": tp_id})
                        edges.pop()
                        row["lifecycle_state"] = "unresolved"
                    else:
                        tp_associations.setdefault(tp["path"], []).append((outline, row))
                        tp_ok = True
            closure = stage["closure"]
            if closure is not None and row["lifecycle_state"] != "unresolved":
                if row["execution_path"] == "lightweight":
                    if spec_ok or tp_ok:
                        row["lifecycle_state"] = "archived" if outline["state"] == "archived" else "settled-retained"
                    else:
                        row["lifecycle_state"] = "unresolved"
                    continue
                if spec_id is None or not spec_ok:
                    row["lifecycle_state"] = "unresolved"
                    continue
                plan = relation(outline, "root-plan", closure["plan_id"], "stages.closure.plan_id",
                                {"source_spec": spec_id}, stage_id=stage["id"])
                final = relation(outline, "final-workflow-review", closure["final_review"]["id"],
                                 "stages.closure.final_review", {"plan": closure["plan_id"]},
                                 closure["final_review"]["sha256"], stage_id=stage["id"])
                outcome = "accepted" if stage["disposition"] == "accepted" else "stopped"
                if (plan is not None and final is not None
                        and final["data"].get("stage_binding") == {"outline_id": outline["identity"], "stage_id": stage["id"]}
                        and final["data"]["specification_id"] == spec_id
                        and final["data"]["plan_identity"]["id"] == plan["identity"]
                        and final["data"].get("stage_outcome") == outcome):
                    row["lifecycle_state"] = "archived" if outline["state"] == "archived" else "settled-retained"
                else:
                    row["lifecycle_state"] = "unresolved"
                    unresolved.append({"code": "relationship.closure-mismatch", "source": outline["path"],
                                       "field": "stages.closure", "target_family": "final-workflow-review",
                                       "target_id": closure["final_review"]["id"], "stage_id": stage["id"]})
        roadmap[outline["path"]] = rows

    grouping = {}
    for path, associations_for_spec in associations.items():
        if len(associations_for_spec) != 1:
            for outline, stage in associations_for_spec:
                stage["lifecycle_state"] = "unresolved"
                unresolved.append({"code": "relationship.association-duplicate", "source": outline["path"],
                                   "field": "stages.specification_id", "target_family": "specification",
                                   "target_id": by_key[path]["identity"]})
            edges = [edge for edge in edges if not (edge["target"] == path and edge["field"] == "stages.specification_id")]
            invalid_parents.add(path)
            continue
        outline, stage = associations_for_spec[0]
        grouping[path] = {"outline_id": outline["identity"], "stage_id": stage["id"],
                          "disposition": stage["disposition"], "closure": stage["closure"],
                          "execution_path": stage["execution_path"],
                          "lifecycle_state": stage["lifecycle_state"]}
    for path, associations_for_tp in tp_associations.items():
        if len(associations_for_tp) != 1:
            for outline, stage in associations_for_tp:
                stage["lifecycle_state"] = "unresolved"
                unresolved.append({"code": "relationship.association-duplicate", "source": outline["path"],
                                   "field": "stages.task_plan_id", "target_family": "task-plan",
                                   "target_id": by_key[path]["identity"]})
            edges = [edge for edge in edges if not (edge["target"] == path and edge["field"] == "stages.task_plan_id")]
            invalid_parents.add(path)
            continue
        outline, stage = associations_for_tp[0]
        grouping[path] = {"outline_id": outline["identity"], "stage_id": stage["id"],
                          "disposition": stage["disposition"], "closure": stage["closure"],
                          "execution_path": stage["execution_path"],
                          "lifecycle_state": stage["lifecycle_state"]}
    while True:
        affected = invalid_parents | {edge["source"] for edge in edges if edge["target"] in invalid_parents}
        if affected == invalid_parents:
            break
        invalid_parents = affected
    for record in records:
        if record["family"] in {"root-plan", "task-plan"} and record["path"] not in invalid_parents:
            source_spec_id = record["data"].get("source_spec_id")
            spec = find("specification", source_spec_id) if source_spec_id is not None else None
            if record["path"] in grouping:
                if record["family"] == "task-plan" and spec and spec["path"] in grouping:
                    direct_group = grouping[record["path"]]
                    spec_group = grouping[spec["path"]]
                    if (
                        direct_group["outline_id"] != spec_group["outline_id"]
                        or direct_group["stage_id"] != spec_group["stage_id"]
                    ):
                        unresolved.append({
                            "code": "relationship.association-duplicate",
                            "source": record["path"],
                            "field": "source_spec_id",
                            "target_family": "specification",
                            "target_id": source_spec_id,
                        })
                        invalid_parents.add(record["path"])
                        del grouping[record["path"]]
                        if record["path"] in tp_associations and len(tp_associations[record["path"]]) == 1:
                            tp_associations[record["path"]][0][1]["lifecycle_state"] = "unresolved"
                continue
            if spec and spec["path"] in grouping:
                group = dict(grouping[spec["path"]])
                if record["family"] == "root-plan" and group["closure"] is not None and (group["execution_path"] != "full"
                        or group["closure"]["plan_id"] != record["identity"]):
                    group["lifecycle_state"] = "unsettled"
                grouping[record["path"]] = group
    for record in records:
        plan_id = record["data"].get("plan_id")
        if plan_id and record["path"] not in invalid_parents:
            plan = find("root-plan", plan_id)
            if plan and plan["path"] in grouping:
                grouping[record["path"]] = grouping[plan["path"]]
        data = record["data"]
        if record["family"] in {"agenda", "sprint"}:
            from planning import observe_reference
            field = "links" if record["family"] == "agenda" else "members"
            for index, ref in enumerate(data[field]):
                observed = observe_reference(anchors["workspace_root"], ref)
                details = {"index": index}
                if "relation" in ref:
                    details["relation"] = ref["relation"]
                if observed["status"] == "resolved":
                    edges.append({"source": record["path"], "target": observed["resolved"]["path"],
                                  "field": field, **details})
                else:
                    unresolved.append({"code": observed["code"], "source": record["path"],
                                       "field": field, "target_family": ref["type"],
                                       "target_id": ref["id"], "bindings": ref.get("bindings", {}), **details})
        # Resolve explicit record references, never a newest review/result.
        refs = []
        if record["family"] == "accepted-task-result":
            refs = [("executor-result", "executor_result", data["executor_result"])]
            if data["implementation_review"] is not None:
                refs.append(("implementation-review", "implementation_review", data["implementation_review"]))
        elif record["family"] == "final-workflow-review":
            refs = [("accepted-task-result", "accepted_results", ref) for ref in data["accepted_results"]]
            refs += [("implementation-review", "accepted_reviews", ref) for ref in data["accepted_reviews"]]
            if data.get("stage_binding") is not None:
                binding = data["stage_binding"]
                edge_start = len(edges)
                outline = relation(record, "outline-specification", binding["outline_id"], "stage_binding.outline_id")
                if outline is not None and not any(stage["id"] == binding["stage_id"] and stage["specification_id"] == data["specification_id"]
                                                  for stage in outline["data"]["stages"]):
                    unresolved.append({"code": "relationship.stage-mismatch", "source": record["path"],
                                       "field": "stage_binding.stage_id", "target_family": "outline-specification",
                                       "target_id": binding["outline_id"]})
                    del edges[edge_start:]
        if record["family"] in {"implementation-review", "final-workflow-review"}:
            spec = relation(record, "specification", data["specification_id"], "specification_id")
            plan = find("root-plan", data["plan_id"])
            if spec and plan and plan["data"]["source_spec_id"] != spec["identity"]:
                unresolved.append({"code": "relationship.specification-mismatch", "source": record["path"],
                                   "field": "specification_id", "target_family": "specification", "target_id": spec["identity"]})
                edges.pop()
        for family, field, ref in refs:
            scope = {"plan": data["plan_id"]}
            if family in {"executor-result", "accepted-task-result"}:
                scope["task"] = ref.get("task_id", data.get("task_id"))
            elif record["family"] == "accepted-task-result":
                scope["task"] = data["task_id"]
            relation(record, family, ref["id"], field, scope, ref["sha256"])

    unresolved_sources = {item["source"] for item in unresolved}
    artifacts = []
    for record in records:
        data = record["data"]
        policy = policy_by_family[record["family"]]
        group = grouping.get(record["path"])
        artifacts.append({**{field: extract_index_field(data, field) for field in policy["index"]["projection"]},
                          "family": record["family"],
                          "schema": record["schema"],
                          "schema_version": data["schema_version"], "artifact_type": data["artifact_type"],
                          "reader_schema": record["schema"], "path": record["path"],
                          "state": record["state"], "qualification": data.get("status") if record["family"] in {"outline-specification", "specification", "root-plan"} else None,
                          "grouping": group, "lifecycle_state": "archived" if record["state"] == "archived" else
                          (group["lifecycle_state"] if group else record["state"]),
                          "relationship_state": "unresolved" if record["path"] in invalid_parents or record["path"] in unresolved_sources else "resolved",
                          **({"roadmap": roadmap[record["path"]]} if record["family"] == "outline-specification" else {})})
    return {"artifacts": sorted(artifacts, key=lambda row: row["path"]),
            "relationships": sorted(edges, key=lambda row: (row["source"], row["field"], row["target"])),
            "unresolved": unresolved, "diagnostics": diagnostics}

def cmd_write_doc(args: argparse.Namespace) -> None:
    content = read_text_input(args.content_file)
    target = orchestration_root(args) / "docs" / f"{slugify(args.title)}.md"
    write_text_safely(target, content, args)
    print(rel(target, args))


def cmd_state(args: argparse.Namespace) -> None:
    graph = canonical_graph(args)
    rows = graph["artifacts"]
    state = {
        "specs": count_by_status([row for row in rows if row["family"] == "specification"]),
        "plans": count_by_status([row for row in rows if row["family"] in {"root-plan", "phase", "task"}]),
        "task_plans": count_by_status([row for row in rows if row["family"] == "task-plan"]),
        "executor_results": count_by_status([row for row in rows if row["family"] == "executor-result"], status_key="result_state"),
        "lifecycle": count_by_status(rows, status_key="lifecycle_state"),
        "docs": len(list((orchestration_root(args) / "docs").glob("*.md"))),
        **graph,
    }
    print(json.dumps(state, ensure_ascii=False))


def cmd_related(args: argparse.Namespace) -> None:
    graph = canonical_graph(args)
    selected = {row["path"] for row in graph["artifacts"] if row["id"] == args.id
                and (not getattr(args, "family", None) or row["family"] == args.family)
                and all(not getattr(args, key, None) or row.get(key) == getattr(args, key)
                        for key in ("plan_id", "phase_id"))}
    while True:
        expanded = selected | {edge[side] for edge in graph["relationships"]
                               if edge["source"] in selected or edge["target"] in selected
                               for side in ("source", "target")}
        if expanded == selected:
            break
        selected = expanded
    print(json.dumps({"artifacts": [row for row in graph["artifacts"] if row["path"] in selected],
                      "relationships": [edge for edge in graph["relationships"] if edge["source"] in selected and edge["target"] in selected],
                      "unresolved": [item for item in graph["unresolved"] if item["source"] in selected or item["target_id"] == args.id],
                      "diagnostics": [item for item in graph["diagnostics"] if args.id in item.get("related_ids", [])
                                      or any(row["id"] in item.get("related_ids", []) for row in graph["artifacts"] if row["path"] in selected)]}, ensure_ascii=False))


def cmd_next_action_candidates(args: argparse.Namespace) -> None:
    from artifact_store import ArtifactError
    from plans import compute_ready_wave

    root = resolve_workspace_root(args)
    rows = canonical_graph(args, root=root)["artifacts"]
    excluded_by_plan: dict[str, set[str]] = {}
    for row in rows:
        if row["state"] != "active" or row["lifecycle_state"] in {"settled-retained", "unresolved"} or row["relationship_state"] != "resolved":
            continue
        if row["family"] == "executor-result":
            print(json.dumps({"action": "review-executor-result", "executor_result_id": row.get("id"), "reason": "active executor result exists"}, ensure_ascii=False))
        if row["family"] == "task" and row.get("status") == "planned":
            plan_id = str(row["plan_id"])
            if plan_id not in excluded_by_plan:
                try:
                    wave = compute_ready_wave(root, plan_id)
                    blocked_ids = {
                        str(item["task_id"])
                        for item in wave.get("blocked_tasks", [])
                        if isinstance(item, dict) and item.get("task_id")
                    }
                    empty_scope_ids = {
                        str(obs["task_id"])
                        for obs in wave.get("observations", [])
                        if isinstance(obs, dict)
                        and obs.get("code") == "ready_wave.empty_write_scope"
                        and obs.get("task_id")
                    }
                    excluded_by_plan[plan_id] = blocked_ids | empty_scope_ids
                except (ArtifactError, SystemExit, OSError):
                    excluded_by_plan[plan_id] = set()
            if str(row["id"]) in excluded_by_plan[plan_id]:
                continue
            print(json.dumps({"action": "continue-task", "task_id": row["id"], "plan_id": row["plan_id"], "phase_id": row["phase_id"], "reason": "unsettled planned task; controller assesses admission"}, ensure_ascii=False))


def cmd_git_status(args: argparse.Namespace) -> None:
    root = resolve_workspace_root(args)
    git = root / ".git"
    if not git.exists():
        print(json.dumps({"git": "absent", "project_root": str(root)}, ensure_ascii=False))
        return
    print(json.dumps({"git": "present", "project_root": str(root)}, ensure_ascii=False))
