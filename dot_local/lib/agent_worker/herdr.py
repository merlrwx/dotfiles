"""Herdr calls and the identity checks on its workspaces and agents."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

from .common import WorkerError, run


def require_herdr_context() -> None:
    if os.environ.get("HERDR_ENV") != "1":
        raise WorkerError("Run this command from a Herdr-managed pane (HERDR_ENV=1).")
    if not shutil.which("herdr"):
        raise WorkerError("Herdr is not installed or is missing from PATH.")


def herdr_json(*args: str) -> dict[str, Any]:
    result = run(["herdr", *args])
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise WorkerError(f"Herdr returned invalid JSON for {' '.join(args)}") from error
    if not isinstance(data, dict):
        raise WorkerError(f"Herdr returned an unexpected response for {' '.join(args)}")
    return data


def result_payload(data: dict[str, Any]) -> dict[str, Any]:
    payload = data.get("result", data)
    return payload if isinstance(payload, dict) else {}


def workspace_path(workspace: dict[str, Any]) -> str | None:
    return (workspace.get("worktree") or {}).get("checkout_path")


def workspace_identity(task: dict[str, Any], *, exclusive: bool = False) -> None:
    data = result_payload(herdr_json("workspace", "get", task["workspace_id"]))
    workspace = data.get("workspace", data)
    actual_id = workspace.get("workspace_id", workspace.get("id"))
    actual_path = workspace_path(workspace)
    if actual_id != task["workspace_id"] or not actual_path or Path(actual_path).resolve() != Path(task["worktree"]).resolve():
        raise WorkerError("Herdr workspace identity mismatch; refusing to operate.")
    panes = result_payload(herdr_json("pane", "list", "--workspace", task["workspace_id"])).get("panes", [])
    if not any(pane.get("pane_id") == task["root_pane_id"] for pane in panes):
        raise WorkerError("Recorded root pane does not belong to the worker workspace.")
    if exclusive:
        tabs = result_payload(herdr_json("tab", "list", "--workspace", task["workspace_id"])).get("tabs", [])
        if len(panes) != 1 or len(tabs) != 1:
            raise WorkerError("Refusing cleanup of a workspace with additional panes or tabs.")


def workspace_gone(task: dict[str, Any]) -> bool:
    result = run(["herdr", "workspace", "get", task["workspace_id"]], check=False)
    if not result.returncode:
        return False
    for stream in (result.stderr, result.stdout):
        try:
            if json.loads(stream)["error"]["code"] == "workspace_not_found":
                return True
        except (ValueError, KeyError, TypeError):
            continue
    return False  # Any other failure is reported by workspace_identity.


def require_no_session(task: dict[str, Any]) -> None:
    """Prove no Herdr workspace or agent still uses a worker without a recorded workspace."""
    worktree = Path(task["worktree"]).resolve()
    workspaces = result_payload(herdr_json("workspace", "list")).get("workspaces")
    agents = result_payload(herdr_json("agent", "list")).get("agents")
    if not isinstance(workspaces, list) or not isinstance(agents, list):
        raise WorkerError("Invalid Herdr workspace or agent list.")
    if any(item.get("label") == task["herdr_name"]
           or (workspace_path(item) and Path(workspace_path(item)).resolve() == worktree)
           for item in workspaces):
        raise WorkerError("Another Herdr workspace holds this worker; manual reconciliation required.")
    for agent in agents:
        directories = [agent.get("cwd"), agent.get("foreground_cwd")]
        if agent.get("name") == task["herdr_name"] or any(
                item and Path(item).resolve().is_relative_to(worktree) for item in directories):
            raise WorkerError("A Herdr agent still uses this worker; refusing cleanup.")


def require_never_created(task: dict[str, Any]) -> None:
    """A failed launch may be retired only if it left no worktree, branch or session."""
    if task.get("status") != "launch_failed" or task.get("goal_activated_at") or Path(task["worktree"]).exists():
        raise WorkerError("Task without a Herdr workspace is not a failed, uncreated launch; refusing cleanup.")
    branch = run(["git", f"--git-dir={task['repository_id']}", "show-ref", "--verify", "--quiet",
                  f"refs/heads/{task['branch']}"], check=False)
    if branch.returncode != 1:
        raise WorkerError("Cannot prove the failed launch created no branch; manual recovery required.")
    require_no_session(task)


def live_agent(task: dict[str, Any]) -> dict[str, Any] | None:
    data = result_payload(herdr_json("agent", "list"))
    agents = data.get("agents")
    if not isinstance(agents, list):
        raise WorkerError("Invalid Herdr agent list.")
    for agent in agents:
        if agent.get("name") == task["herdr_name"] or agent.get("pane_id") == task.get("root_pane_id"):
            if (agent.get("name") != task["herdr_name"] or agent.get("pane_id") != task.get("root_pane_id")
                    or agent.get("agent") != task["kind"] or agent.get("workspace_id") != task.get("workspace_id")
                    or not agent.get("cwd") or Path(agent["cwd"]).resolve() != Path(task["worktree"]).resolve()):
                raise WorkerError("Live-session identity mismatch; refusing to operate.")
            recorded = task.get("agent_identity")
            if recorded and (recorded.get("terminal_id") != agent.get("terminal_id")
                             or (recorded.get("agent_session") is not None
                                 and recorded["agent_session"] != agent.get("agent_session"))):
                raise WorkerError("Live-session identity mismatch; recorded worker process was replaced.")
            return agent
    return None


def agent_identity(agent: dict[str, Any]) -> dict[str, Any]:
    return {key: agent.get(key) for key in ("terminal_id", "agent_session")}
