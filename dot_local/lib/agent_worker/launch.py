"""Queue, start, retry and resume workers."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from .common import WorkerError, git, now, require_resources, run
from .herdr import (
    agent_identity,
    herdr_json,
    live_agent,
    require_herdr_context,
    result_payload,
    workspace_identity,
    workspace_path,
)
from .state import (
    find_task,
    goal_command,
    goal_status,
    lock,
    manifest_path,
    read_manifest,
    require_identity,
    task_state,
    update_task,
    validate_name,
    write_manifest,
)
from .tasks import (
    base_file,
    check_dependencies,
    git_status,
    main_checkout,
    policy_arguments,
    prepare_task,
    repo_root,
    repository_id,
    validate_worktree,
    worktree_directory,
)


def worker_prompt(task: dict[str, Any]) -> str:
    prompt = (
        f"Implement only the task in .agent/GOAL.md for worker {task['name']}. "
        "Read .agent/PROGRESS.md, follow the selected verifier, update progress, "
        "and run `agent-goal complete` only after it passes. Do not discover or adopt "
        "sibling goals or tasks, and do not delegate recursively. Inspect Git status and stage only task-owned "
        "files. Do not push, create a PR, or deploy. Commit only if the task contract explicitly authorizes it."
    )
    return "/goal " + prompt if task["continuation"] == "native" else prompt


def first_launch_base(task: dict[str, Any]) -> str:
    if task.get("launch_base_resolved_at") or task.get("create_attempted_at"):
        return task["base_commit"]
    root = Path(task["repo"])
    if git_status(root):
        raise WorkerError("Queued task source checkout must be clean before first launch.")
    base = git(root, "rev-parse", "--verify", f"{task['base_ref']}^{{commit}}")
    if run(["git", "-C", str(root), "merge-base", "--is-ancestor",
            task["initial_base_commit"], base], check=False).returncode:
        raise WorkerError("Queued base no longer descends from its recorded initial base.")
    if task["verifier_content"] is None:
        selected = base_file(root, base, task["verifier"])
        if selected["mode"] != 0o755 or selected["sha256"] != task["verifier_sha256"]:
            raise WorkerError("Queued verifier bytes no longer match the contract.")
    for item in task.get("verify_inputs", []):
        if base_file(root, base, item["path"]) != item:
            raise WorkerError(f"Queued verifier input no longer matches contract: {item['path']}")
    return base


def launch_task(path: Path, name: str, *, resume: bool = False) -> dict[str, Any]:
    manifest = read_manifest(path)
    task = manifest["tasks"][name]
    # Global launch lock is held by the caller, including recovery.
    require_identity(task)
    if task.get("agent_arguments") != policy_arguments(task["kind"], task["permission_profile"]):
        raise WorkerError("Recorded permission arguments differ from the explicit policy.")
    if task.get("cleaned_at") or task.get("status") in {"integrated", "collected"}:
        raise WorkerError("Cannot relaunch a collected, integrated, or cleaned task.")
    if task.get("status") == "prompt_submitted" and not resume:
        workspace_identity(task)
        validate_worktree(task)
        if live_agent(task) is None:
            raise WorkerError("Recorded worker session is absent; use resume explicitly.")
        if goal_status(task).get("status") == "invalid":
            raise WorkerError("Recorded goal identity is invalid; recovery refused.")
        return task
    base = first_launch_base(task)
    check_dependencies(manifest, task["dependencies"], Path(task["repo"]), base)
    occupied = sum(1 for item in manifest["tasks"].values() if item["name"] != name
                   and item.get("status") != "queued" and not item.get("cleaned_at")
                   and task_state(item) not in {"verified_complete", "cleaned"})
    if occupied >= 3:
        raise WorkerError("This run already has three active autonomous workers.")
    if not task.get("workspace_id") or live_agent(task) is None:
        require_resources(Path(task["worktree"]))
    if not task.get("launch_base_resolved_at"):
        task = update_task(path, name, base_commit=base, launch_base_resolved_at=now())
    try:
        worktree = Path(task["worktree"])
        if not task.get("workspace_id"):
            if worktree.exists():
                if not task.get("create_attempted_at"):
                    raise WorkerError("Unowned worktree appeared before launch; refusing recovery.")
                validate_worktree(task)
                # A lost create response may already have opened this path. Reconcile
                # against Herdr's inventory; never open a second workspace blindly.
                entries = result_payload(herdr_json("workspace", "list")).get("workspaces", [])
                matches = [item for item in entries if workspace_path(item)
                           and Path(workspace_path(item)).resolve() == worktree.resolve()]
                if len(matches) != 1:
                    raise WorkerError("Cannot uniquely recover Herdr workspace for existing worktree.")
                workspace = matches[0]
                workspace_id = workspace.get("workspace_id", workspace.get("id"))
                panes = result_payload(herdr_json("pane", "list", "--workspace", workspace_id)).get("panes", [])
                if len(panes) != 1:
                    raise WorkerError("Cannot uniquely recover worker root pane.")
                pane_id = panes[0].get("pane_id", panes[0].get("id"))
            else:
                if task.get("status") != "queued":
                    # No directory after an interrupted create is safe only if no branch was created.
                    if git(Path(task["repo"]), "show-ref", "--verify", f"refs/heads/{task['branch']}", check=False):
                        raise WorkerError("Partial launch branch exists without its worktree; manual recovery required.")
                task = update_task(path, name, status="preparing", create_attempted_at=now())
                created = result_payload(herdr_json(
                    "worktree", "create", "--cwd", str(main_checkout(Path(task["repo"]))), "--branch", task["branch"],
                    "--base", task["base_commit"], "--path", task["worktree"],
                    "--label", task["herdr_name"], "--no-focus"))
                workspace = created.get("workspace", {})
                pane = created.get("root_pane", {})
                workspace_id = workspace.get("workspace_id", workspace.get("id"))
                pane_id = pane.get("pane_id", pane.get("id"))
            if not isinstance(workspace_id, str) or not isinstance(pane_id, str):
                raise WorkerError("Herdr did not return workspace and root pane IDs.")
            task = update_task(path, name, workspace_id=workspace_id, root_pane_id=pane_id, status="worktree_created")
        validate_worktree(task)
        workspace_identity(task)
        agent = live_agent(task)
        if agent is not None and agent.get("agent_status") != "working":
            raise WorkerError(
                "Cannot attest effective permission policy of an already-live idle/blocked session. "
                "Exit the owned agent, then retry/resume to launch a fresh process with recorded flags."
            )
        state = worktree / ".agent"
        if not task.get("goal_activated_at"):
            state.mkdir(exist_ok=True)
            verifier = worktree / task["verifier"]
            if not (state / "ACTIVE").exists():
                if any((state / marker).exists() for marker in ("COMPLETE", "PAUSE", "BLOCKED.md")):
                    raise WorkerError("Unexpected lifecycle state in new worktree.")
                if task["verifier_content"] is not None:
                    verifier.parent.mkdir(parents=True, exist_ok=True)
                    verifier.write_text(task["verifier_content"])
                    verifier.chmod(0o755)
                if hashlib.sha256(verifier.read_bytes()).hexdigest() != task["verifier_sha256"]:
                    raise WorkerError("Verifier differs from queued contract.")
                (state / "GOAL.md").write_text(task["goal_text"])
                (state / "PROGRESS.md").write_text("# Current\n\nWorker launched; implement only the assigned contract.\n")
                input_args = []
                for item in task.get("verify_inputs", []):
                    source = worktree / item["path"]
                    if source.is_symlink() or hashlib.sha256(source.read_bytes()).hexdigest() != item["sha256"]:
                        raise WorkerError("Verifier input changed before goal activation.")
                    # Git applies the process umask on checkout (for example,
                    # 0755 becomes 0775 under 0002). Pin the recorded base mode
                    # before activation; never normalize an active goal.
                    source.chmod(item["mode"])
                    input_args.extend(["--verify-input", item["path"]])
                for option in ("max_turns", "max_minutes"):
                    if task.get(option):
                        input_args.extend([f"--{option.replace('_', '-')}", str(task[option])])
                goal_command(worktree, "start", "--verify", task["verifier"],
                             "--continuation", task["continuation"], *input_args)
            status = goal_status(task)
            if (status.get("status") != "active" or status.get("verifier") != task["verifier"]
                    or status.get("verifier_sha256") != task["verifier_sha256"]):
                raise WorkerError("Goal activation identity mismatch.")
            task = update_task(path, name, goal_activated_at=now(), goal_id=status["goal_id"], status="goal_activated")
        status = goal_status(task)
        if status["status"] in {"paused", "blocked"} and resume:
            goal_command(worktree, "resume")
        elif status["status"] != "active":
            raise WorkerError(f"Cannot launch goal in state {status['status']}.")
        if agent is None:
            if task.get("prompt_attempted_at") and not resume:
                raise WorkerError("Prior prompt may have run; use resume explicitly after inspection.")
            if task["continuation"] == "hook":
                goal_command(worktree, "claim", "--release")  # The new process is a new session.
            task = update_task(path, name, start_attempted_at=now(), agent_identity=None)
            run(["herdr", "agent", "start", task["herdr_name"], "--kind", task["kind"],
                 "--pane", task["root_pane_id"], "--", *task["agent_arguments"]])
            agent = live_agent(task)
            if agent is None:
                raise WorkerError("Started agent is missing from Herdr inventory.")
            task = update_task(path, name, status="agent_started", agent_identity=agent_identity(agent))
        if task.get("prompt_attempted_at"):
            if agent.get("agent_status") == "working":
                return update_task(path, name, status="prompt_submitted")
            if not resume:
                raise WorkerError("Prompt delivery is uncertain; inspect then explicitly resume.")
        if agent.get("agent_status") not in {"idle", "done"}:
            raise WorkerError("Worker is not ready for a prompt; inspect its session before retry.")
        task = update_task(path, name, prompt_attempted_at=now())
        run(["herdr", "agent", "prompt", task["herdr_name"], worker_prompt(task)])
        current = live_agent(task)
        return update_task(path, name, status="prompt_submitted", launched_at=now(), error=None,
                           agent_identity=agent_identity(current) if current else task.get("agent_identity"))
    except Exception as error:
        update_task(path, name, status="launch_failed", error=str(error))
        raise


def command_spawn(args: argparse.Namespace) -> int:
    require_herdr_context()
    path = manifest_path(args.run_id)
    with lock(path.parent / "spawn.lock"):
        with lock(path.with_suffix(".lock")):
            manifest = read_manifest(path, repo=repo_root(args.repo))
            task = prepare_task(args, manifest)
            check_dependencies(manifest, task["dependencies"], Path(task["repo"]), task["base_commit"])
            manifest["tasks"][args.name] = task
            write_manifest(path, manifest)
        task = launch_task(path, args.name)
    print(json.dumps(task, indent=2))
    return 0


def command_retry(args: argparse.Namespace) -> int:
    require_herdr_context()
    path, _, _ = find_task(args.name, args.run_id)
    with lock(path.parent / "spawn.lock"):
        task = launch_task(path, args.name, resume=args.command == "resume")
    print(json.dumps(task, indent=2))
    return 0


def command_discover(args: argparse.Namespace) -> int:
    parent = Path(args.parent).expanduser().resolve()
    records = {}
    # Deliberately bounded: only the supplied parent and its immediate children.
    for candidate in [parent, *sorted(parent.iterdir())]:
        if not candidate.is_dir():
            continue
        probe = run(["git", "-C", str(candidate), "rev-parse", "--show-toplevel"], check=False)
        if probe.returncode or Path(probe.stdout.strip()).resolve() != candidate:
            continue
        root = repo_root(str(candidate))
        records.setdefault(repository_id(root), {"repo": str(root), "repository_id": repository_id(root)})
    print(json.dumps(list(records.values()), indent=2))
    return 0


def validate_plan_task(entry: Any) -> None:
    strings = {"name", "repo", "goal", "base", "kind", "permission_profile", "verify"}
    budgets = {"max_turns", "max_minutes"}
    allowed = strings | budgets | {"depends_on", "verify_input", "worktree_root"}
    if not isinstance(entry, dict):
        raise WorkerError("Every plan task must be an object.")
    unknown = set(entry) - allowed
    if unknown:
        raise WorkerError(f"Unknown plan task keys: {', '.join(sorted(unknown))}")
    if not {"name", "goal"} <= set(entry):
        raise WorkerError("Every plan task requires name and goal.")
    for key in strings & set(entry):
        if not isinstance(entry[key], str) or not entry[key].strip():
            raise WorkerError(f"Plan task {key} must be a nonempty string.")
    for key in ("depends_on", "verify_input"):
        value = entry.get(key, [])
        if not isinstance(value, list) or not all(isinstance(item, str) and item.strip() for item in value):
            raise WorkerError(f"Plan task {key} must be a list of nonempty strings.")
    for key in budgets & set(entry):
        if type(entry[key]) is not int or entry[key] < 1:
            raise WorkerError(f"Plan task {key} must be a positive integer.")
    if entry.get("permission_profile", "full-access") not in {"full-access", "workspace-write", "read-only"}:
        raise WorkerError("Unknown permission_profile; choose full-access, workspace-write, or read-only.")
    if "worktree_root" in entry and entry["worktree_root"] is not None:
        worktree_directory(entry["worktree_root"])
    validate_name(entry["name"])
    for name in entry.get("depends_on", []):
        validate_name(name)


def command_plan(args: argparse.Namespace) -> int:
    path = manifest_path(args.run_id)
    specification = json.loads(Path(args.file).read_text())
    if not isinstance(specification, dict) or not isinstance(specification.get("tasks"), list) or not specification["tasks"]:
        raise WorkerError("Plan must contain a nonempty tasks list.")
    entries = specification["tasks"]
    for entry in entries:
        validate_plan_task(entry)
    with lock(path.parent / "spawn.lock"), lock(path.with_suffix(".lock")):
        manifest = read_manifest(path, repo=repo_root(entries[0].get("repo", ".")))
        for entry in entries:
            options = dict(repo=".", base="HEAD", kind="codex", permission_profile="full-access",
                           verify="scripts/verify", verify_input=[], depends_on=[], worktree_root=None,
                           max_turns=None, max_minutes=None)
            options.update(entry)
            options["run_id"] = args.run_id
            task = prepare_task(argparse.Namespace(**options), manifest)
            manifest["tasks"][task["name"]] = task
        def visit(name: str, stack: set[str]) -> None:
            if name in stack:
                raise WorkerError("Plan contains a dependency cycle.")
            if name not in manifest["tasks"]:
                raise WorkerError(f"Unknown dependency: {name}")
            for dependency in manifest["tasks"][name]["dependencies"]:
                visit(dependency, stack | {name})
        for name in manifest["tasks"]:
            visit(name, set())
        write_manifest(path, manifest)
    print(json.dumps(manifest, indent=2))
    return 0


def command_launch(args: argparse.Namespace) -> int:
    require_herdr_context()
    path = manifest_path(args.run_id)
    launched = []
    with lock(path.parent / "spawn.lock"):
        manifest = read_manifest(path)
        occupied = sum(1 for task in manifest["tasks"].values() if task.get("status") != "queued"
                       and not task.get("cleaned_at") and task_state(task) != "verified_complete")
        for task in manifest["tasks"].values():
            if occupied >= args.jobs:
                break
            if task["status"] != "queued":
                continue
            try:
                check_dependencies(manifest, task["dependencies"], Path(task["repo"]), first_launch_base(task))
            except WorkerError as error:
                update_task(path, task["name"], queue_error=str(error))
                continue
            update_task(path, task["name"], queue_error=None)
            launched.append(launch_task(path, task["name"]))
            occupied += 1
    print(json.dumps(launched, indent=2))
    return 0
