# Registered Task Plan Migration v1

`task-plan-migration-v1.schema.json` defines ordinary operation input, not an artifact family, receipt, registry backup or migration ledger. One controller owns classification and one all-registered batch. Native scripts own current admission, source checks, safe structural effects and factual reporting.

```sh
scripts/orch.py --config-root <bootstrap-config-root> migrate-task-plans --all-registered --dry-run
scripts/orch.py --config-root <bootstrap-config-root> migrate-task-plans --all-registered --dry-run --input-file <batch.yaml>
scripts/orch.py --config-root <bootstrap-config-root> migrate-task-plans --all-registered --apply --input-file <batch.yaml>
```

Use the supported shared-cache public-script launcher. `config_root` selects the bootstrap-resolved current project registry. Workspace/project selectors do not narrow an explicitly all-registered batch. No per-workspace invocation or approval form is required. Source implementation tests use a temporary fleet; real cutover follows the controller's existing accepted readiness/authority, without a new script-issued product gate or installation permission.

Discovery accounts every `device_bindings` and legacy `projects` entry. A local v4 control plane must match its current device identity/root/slug. Exact identity/locator aliases share one scan; contradictory, unavailable or unbound entries remain blocked. Control-plane admission does not require a materialized source checkout, current source HEAD or clean Git. No registry repair, historical layout conversion or backup lookup occurs.

Candidate reads are direct `*.md` files under `.work-bundle/runtime/dev-plans/` and its `archived/` child, with linked/escaping paths refused. No recursive source, credential, cache, backup or unrelated runtime traversal occurs. Discovery emits paths, byte counts and SHA-256 currentness observations, never a semantic classifier. An unclassified candidate or unavailable registration prevents a complete result.

The caller supplies one versioned input. This example is a semantic-input shape; replace placeholders with exact observed values:

```yaml
schema_version: 1
items:
  - workspace_id: wb-example
    workspace_root: /workspaces/example
    path: .work-bundle/runtime/dev-plans/old.md
    expected_sha256: <exact lowercase SHA-256 of source bytes>
    classification: lightweight # or excluded / ambiguous
    reason: <agent's explicit classification reason>
    original_content: <exact UTF-8 source text, including its original identifiers>
    plan:
      id: task-plan-example
      title: <supplied title>
      source_spec_id: null # exact known spec ID when applicable
      status: stopped # draft / active / completed / stopped / superseded
      state: active # active / archived, explicitly supplied
      body: <complete meaningful account containing the exact original text>
      outcome:
        summary: <actual attempt and limitations>
        validation_outcomes: []
        controller_assessment: <supplied assessment>
        knowledge_disposition: <action and reason>
```

`excluded` and `ambiguous` entries supply the common fields/reason only; they have no plan/original-content fields and remain untouched. Ambiguity remains unresolved. Every present candidate needs an accounted disposition; omitted/new candidates remain blocked. Preserve a valid unambiguous explicit canonical legacy ID; otherwise supply one exact conforming ID per source and reuse it on retries. IDs are unique per workspace. Neither filename, old archive location, headings nor dates determine status, association or acceptance.

Confirmed imports carry the original UTF-8 text as historical body content, including old IDs and real attempts. Raw source bytes/content still determine SHA-256 currentness. Preflight models the existing native input reader's universal-newline behavior: CRLF and bare CR become LF, with no summarization or textual loss. The body must retain that text after native serialization; when necessary place meaningful text after the original so final whitespace is preserved. Already-canonical archive movement remains byte-preserving. Non-UTF-8/unknown content remains unresolved rather than being decoded lossily. Carry meaningful observations and actual advice; preserve existing referenced evidence in place. The operation never deletes other evidence, creates full results/reviews, guesses historical decisions or replays acceptance. Native creation/update dates describe the retained record, not invented execution/acceptance times. The existing `task-plan-v1` schema validates supplied status/outcome; optional `source_spec_id` resolves exactly and is not an identity namespace. Preflight consumes the native child project-context derivation: linked plans inherit the exact parent's semantic `project` label; unbound plans use the workspace slug. A differing label does not weaken exact same-workspace identity/association admission and does not authorize rewriting historical specifications.

All planned sources, associations, identities, destinations and archive policy are preflighted before authoritative effects. Unsafe mappings, changed sources and collisions refuse the batch without writes. Exact existing native records may be reused; differing records never become repair targets. Requested archive uses existing terminal/group retention policy: grouped accounts remain active for their existing group owner when ordinary per-record archive is disallowed. The batch does not finalize other artifact families or bypass group ownership.

Apply rechecks the bounded frontier, invokes native per-record writer/archive, reads back exact preservation, and only then retires that runtime source. It rechecks source bytes immediately before retirement. Unexpected IO or live-owner changes report per-item imported/already-migrated/excluded/blocked/failed status, applied operations and current failure observations; later items remain unapplied. There is no fleet rollback engine. Retry the same input only while current source/target facts still match. A missing source is already migrated only when the exact supplied native account exists; absence of both is blocked, never reconstructed. Final bounded observation detects new candidates/changed registrations and cannot declare their coverage complete.

Exit 0 means observed coverage is complete; 1 means incomplete/partial or stale projection; 2 means preflight/refused effects. Canonical effects and index effects are separate. A successful structural batch is no product acceptance, release, remote action or installation verdict.
