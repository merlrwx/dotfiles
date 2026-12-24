"""Report on workers and wait for them to settle."""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .common import WorkerError, run
from .herdr import live_agent, require_herdr_context
from .state import find_task, goal_status, manifest_path, read_manifest, state_root, task_state
from .tasks import git_status


def command_status(args: argparse.Namespace) -> int:
    manifests = [manifest_path(args.run_id)] if args.run_id else sorted(state_root().glob("*.json"))
    records = []
    for path in manifests:
        if not path.exists():
            continue
        manifest = read_manifest(path)
        tasks = list(manifest["tasks"].values())
        # Each existing worktree costs an agent-goal process, so check them together.
        with ThreadPoolExecutor() as pool:
            lifecycles = list(pool.map(goal_status, tasks))
        for task, lifecycle in zip(tasks, lifecycles, strict=True):
            records.append(
                {
                    "run_id": manifest["run_id"],
                    "name": task["name"],
                    "goal": task_state(task, lifecycle),
                    "branch": task["branch"],
                    "worktree": task["worktree"],
                    "workspace_id": task.get("workspace_id"),
                    "dependencies": task.get("dependencies", []),
                    "integrated": task.get("status") == "integrated",
                    "queue_error": task.get("queue_error"),
                    "budget_exhausted": lifecycle.get("budget_exhausted"),
                    "stale": lifecycle["status"] == "stale",
                }
            )
    print(json.dumps(records, indent=2, sort_keys=True))
    return 0


def command_inspect(args: argparse.Namespace) -> int:
    require_herdr_context()
    _, manifest, task = find_task(args.name, args.run_id)
    root = Path(task["worktree"])
    try:
        lifecycle = goal_status(task)
    except WorkerError as error:
        lifecycle = {"status": "invalid", "continue": False, "error": str(error)}
    response: dict[str, Any] = {
        "run_id": manifest["run_id"],
        "task": task,
        "goal_state": lifecycle["status"],
        "lifecycle": lifecycle,
        "identity_proven": all(task.get(key) for key in ("repository_id", "herdr_name")),
        "progress": (root / ".agent/PROGRESS.md").read_text(encoding="utf-8")
        if (root / ".agent/PROGRESS.md").exists() else "",
        "git_status": git_status(root) if root.exists() else "worktree missing",
    }
    for command_name, command in (
        ("agent", ["herdr", "agent", "get", task.get("herdr_name", task["name"])]),
        ("output", ["herdr", "agent", "read", task.get("herdr_name", task["name"]), "--source", "recent-unwrapped", "--lines", "100"]),
    ):
        result = run(command, check=False)
        response[command_name] = result.stdout.strip() if result.returncode == 0 else result.stderr.strip()
    print(json.dumps(response, indent=2, sort_keys=True))
    return 0


def settled(task: dict[str, Any]) -> tuple[str, str] | None:
    """Return (outcome, detail) once a launched worker needs the coordinator."""
    if task.get("status") == "launch_failed":
        return "attention", f"launch failed: {task.get('error')}"
    lifecycle = goal_status(task)
    state = task_state(task, lifecycle)
    if state == "verified_complete":
        return "ready", "verifier passed; collect the patch"
    try:
        agent = live_agent(task)
    except WorkerError as error:
        return "attention", str(error)
    agent_state = agent.get("agent_status") if agent else None
    if agent_state == "working":
        return None  # A budget can run out while the final turn is still running.
    if state != "active":
        return "attention", str(lifecycle.get("budget_exhausted") or lifecycle.get("error") or f"goal is {state}")
    if agent is None:
        return "attention", "agent session is gone but the goal is still active"
    return "attention", f"agent is {agent_state} but the goal is still active"


def wait_for_agents(tasks: list[dict[str, Any]], seconds: float) -> None:
    """Block until one agent leaves the working state, or the time is up."""
    waits = [subprocess.Popen(["herdr", "agent", "wait", task["herdr_name"], "--timeout", str(max(1, int(seconds * 1000)))],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for task in tasks]
    deadline = time.monotonic() + seconds
    try:
        while time.monotonic() < deadline and all(process.poll() is None for process in waits):
            time.sleep(0.1)
    finally:
        for process in waits:
            if process.poll() is None:
                process.kill()
            process.wait()


def command_wait(args: argparse.Namespace) -> int:
    require_herdr_context()
    path = manifest_path(args.run_id)
    known = read_manifest(path)["tasks"]
    unknown = set(args.names) - set(known)
    if unknown:
        raise WorkerError(f"Worker task not found: {', '.join(sorted(unknown))}")
    names = args.names or [name for name, task in known.items()
                           if task.get("status") not in {"queued", "collected", "integrated"} and not task.get("cleaned_at")]
    if not names:
        raise WorkerError("This run has no launched, uncollected workers to wait for.")
    deadline = time.monotonic() + args.timeout if args.timeout else None
    suspected: dict[str, tuple[str, str]] = {}
    while True:
        tasks = read_manifest(path)["tasks"]
        observed = {name: outcome for name in names if (outcome := settled(tasks[name]))}
        # An agent is briefly idle between a stop and its next continuation, so
        # anything but a verified result must be seen twice.
        results = {name: outcome for name, outcome in observed.items()
                   if outcome[0] == "ready" or suspected.get(name) == outcome}
        waiting = [name for name in names if name not in results]
        timed_out = deadline is not None and time.monotonic() >= deadline
        if not waiting or timed_out or (results and not args.all):
            break
        unconfirmed = any(name in observed for name in waiting)
        suspected = observed
        remaining = deadline - time.monotonic() if deadline is not None else 30
        if unconfirmed:
            time.sleep(min(3, max(0, remaining)))
        else:
            # Wake periodically: a goal can complete while its agent keeps working.
            wait_for_agents([tasks[name] for name in waiting], min(30, max(0.1, remaining)))
    print(json.dumps({
        "run_id": args.run_id, "timed_out": timed_out and not results, "waiting": waiting,
        "settled": [{"name": name, "outcome": outcome, "detail": detail}
                    for name, (outcome, detail) in results.items()],
    }, indent=2))
    return 1 if timed_out and not results else 0
