# WorkBundle

[![CI](https://github.com/Ldsystem/work-bundle/actions/workflows/ci.yml/badge.svg)](https://github.com/Ldsystem/work-bundle/actions/workflows/ci.yml)

WorkBundle helps coding agents understand why a change is needed, work in the right repository, and check the result. It provides skills for project knowledge, focused fixes, specifications, plans, and independent review. Your intent guides the work; agents judge the content, while tools handle repeatable structure and safety checks.

## Install

You need Git and Python 3.13 or newer. Clone this repository to a location you intend to keep, then run the installer from that checkout:

```bash
git clone https://github.com/Ldsystem/work-bundle.git
cd work-bundle
python3 bin/install.py
```

On Windows, use `py -3.13 bin\install.py` instead of the last command. The installer sets up WorkBundle's local configuration and makes its skills available to agents; it does not turn your projects into WorkBundle workspaces. The installed skills point to this checkout, so keep it in place. Rerun the installer when you want to activate newly added skills.

For Antigravity (or another explicit client skill root that uses regular file copies), pass `--skills-root` and `--skill-mode copy`:

```bash
python3 bin/install.py --skills-root ~/.gemini/config/skills --skill-mode copy
```

To install or refresh only the skills into an explicit target directory, run `python3 bin/work-bundle-skill --skills-root ~/.gemini/config/skills --mode copy enable-all --force` (add `--dry-run` to preview). Copy-mode `disable` removes only verified unmodified copies, and overlapping source/destination roots are refused.

Workspace awareness comes from the managed `AGENTS.md` entry point and indexed rules. WorkBundle works with clients that follow those instructions; native preflight and doctor maintain their freshness.

## Use it with an agent

Open your project in an agentic client that can use the installed skills. You can ask for the outcome in ordinary language, or name a skill when you want a particular workflow:

> “Set up this repository as a WorkBundle workspace. Use `wb-initialize-project` and show me what will change before applying it.”

> “Investigate this bug using the project’s accepted decisions and current code. Make a small fix with `dev-create-task-plan`, then check the affected behavior.”

> “This feature needs a specification and a staged implementation plan. Use `orch-create-specification` and `orch-create-implementation-plan`; have a different agent review the actual result.”

WorkBundle does not require a full orchestration plan for every change. A bounded repair can stay lightweight; larger work can use specification, planning, execution, and review stages. In either path, the agent remains responsible for meaning, scope, and acceptance.

## What it provides

- **Workspace awareness:** Supports a single repository or a workspace with multiple source repositories, so an agent can work in the right checkout without confusing project files with toolkit files.
- **Durable knowledge:** `ks-*` skills help retrieve and maintain project decisions worth carrying across tasks, without treating current code as proof that it is correct.
- **Right-sized workflows:** `dev-*` skills support focused changes; `orch-*` skills support specifications, dependent tasks, handoffs, and independent reviews for larger efforts (including opt-in `orch-design-architecture` for flow-first, contract-anchored multi-stage architecture).
- **SSH remote execution:** `scripts/remote.py` and the built-in `ssh-remote-dev` skill let agents mark repositories with portable remote environment metadata, bind them locally to Linux or Windows OpenSSH machines, sync local checkouts unilaterally, run guarded commands, scripts, detached jobs, and port-forwarding tunnels, and finalize tracked remote resources without altering local repository registration.
- **Agent-owned judgment:** Tools check necessary structure before writing and report mechanical facts. A reviewer advises; the agent leading the task decides what to repair and whether to accept it.

[Execution Flow](https://github.com/Ldsystem/execution-flow) is an optional, separate companion for executor selection and delegation. WorkBundle works without it.

> [!NOTE]
> WorkBundle's workspace files can include project knowledge and orchestration history. Keep credentials out of agent-visible files and use the dedicated credential workflow when a task requires them.
