"""Run manifests, locks and each task's goal state."""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any, Iterator

from .common import WorkerError, now, run, sibling_command


NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
RUN_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,47}$")


def state_root() -> Path:
    configured = os.environ.get("AGENT_RUNS_DIR")
    if configured:
        return Path(configured).expanduser().resolve()
    base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")).expanduser()
    return (base / "agent-runs").resolve()


@contextlib.contextmanager
def lock(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield


def manifest_path(run_id: str) -> Path:
    validate_run_id(run_id)
    return state_root() / f"{run_id}.json"


def validate_name(name: str) -> None:
    if not NAME_RE.fullmatch(name):
        raise WorkerError("Task names must match [a-z][a-z0-9_-]{0,31}.")


def validate_run_id(run_id: str) -> None:
    if not RUN_ID_RE.fullmatch(run_id):
        raise WorkerError("Run IDs must match [a-z][a-z0-9_-]{0,47}.")


def read_manifest(path: Path, *, repo: Path | None = None) -> dict[str, Any]:
    if path.exists():
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise WorkerError(f"Run manifest is invalid: {path}") from error
        if not isinstance(manifest, dict) or manifest.get("version") != 1 or not isinstance(manifest.get("tasks"), dict):
            raise WorkerError(f"Unsupported run manifest: {path}")
        return manifest
    if repo is None:
        raise WorkerError(f"Run manifest not found: {path}")
    return {
        "version": 1,
        "run_id": path.stem,
        "repo": str(repo),
        "created_at": now(),
        "updated_at": now(),
        "tasks": {},
    }


def write_manifest(path: Path, manifest: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    manifest["updated_at"] = now()
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(manifest, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        Path(temporary).unlink(missing_ok=True)


def goal_status(task: dict[str, Any]) -> dict[str, Any]:
    if task.get("cleaned_at"):
        return {"status": "cleaned", "continue": False}
    if not Path(task["worktree"]).is_dir():
        return {"status": task.get("status", "missing"), "continue": False}
    result = run([resolve_agent_goal(), "status", "--json"], cwd=Path(task["worktree"]), check=False)
    try:
        data = json.loads(result.stdout)
    except ValueError as error:
        raise WorkerError("agent-goal status --json is unavailable or invalid; refusing lifecycle inference.") from error
    if not isinstance(data, dict) or not isinstance(data.get("continue"), bool):
        raise WorkerError("Invalid agent-goal status response.")
    if result.returncode or data.get("error"):
        return {**data, "status": "invalid"}
    if data.get("status") in {"active", "paused", "blocked", "complete", "stale", "verified_complete"}:
        if not task.get("goal_sha256") or data.get("goal_sha256") != task["goal_sha256"]:
            return {**data, "status": "invalid", "continue": False, "error": "Original task goal digest mismatch."}
        if task.get("goal_activated_at") and not task.get("goal_id"):
            return {**data, "status": "invalid", "continue": False, "error": "Original activation identity is missing."}
        if task.get("goal_id") and data.get("goal_id") != task["goal_id"]:
            return {**data, "status": "invalid", "continue": False, "error": "Original task activation identity mismatch."}
        if (data.get("continuation") != task.get("continuation")
                or data.get("verify_inputs") != task.get("verify_inputs", [])):
            return {**data, "status": "invalid", "continue": False, "error": "Original continuation or verifier inventory mismatch."}
    return data


def task_state(task: dict[str, Any], data: dict[str, Any] | None = None) -> str:
    data = data or goal_status(task)
    # Later edits make a receipt stale. Collection reruns the verifier and cleanup
    # compares the exact patch, so neither trusts the receipt for file contents.
    if data["status"] in {"complete", "stale", "verified_complete"}:
        if (not data.get("verifier_sha256") or data.get("verifier") != task.get("verifier")
                or data["verifier_sha256"] != task.get("verifier_sha256")):
            return "invalid"
        return "verified_complete"
    return str(data["status"])


def update_task(path: Path, name: str, **changes: Any) -> dict[str, Any]:
    with lock(path.with_suffix(".lock")):
        manifest = read_manifest(path)
        task = manifest["tasks"][name]
        task.update(changes)
        write_manifest(path, manifest)
        return task


def resolve_agent_goal() -> str:
    override = os.environ.get("AGENT_GOAL_BIN")
    if override:
        return str(Path(override).expanduser().resolve())
    sibling = sibling_command("agent-goal")
    if sibling:
        return sibling
    installed = shutil.which("agent-goal")
    if installed:
        return installed
    raise WorkerError("agent-goal is missing from PATH and the dotfiles source directory.")


def goal_command(worktree: Path, *args: str) -> None:
    # The coordinator's own Claude session must not become the worker goal's owner.
    env = {key: value for key, value in os.environ.items() if key != "CLAUDE_CODE_SESSION_ID"}
    run([resolve_agent_goal(), *args], cwd=worktree, env=env)


def require_identity(task: dict[str, Any]) -> None:
    if not all(task.get(key) for key in ("repository_id", "herdr_name", "repo", "branch", "worktree", "goal_sha256")):
        raise WorkerError("Legacy manifest lacks repository/resource identity proof; inspect only, no automatic recovery.")


def find_task(name: str, run_id: str | None) -> tuple[Path, dict[str, Any], dict[str, Any]]:
    validate_name(name)
    candidates = [manifest_path(run_id)] if run_id else sorted(state_root().glob("*.json"))
    found: list[tuple[Path, dict[str, Any], dict[str, Any]]] = []
    for path in candidates:
        if not path.exists():
            continue
        manifest = read_manifest(path)
        task = manifest["tasks"].get(name)
        if task is not None:
            found.append((path, manifest, task))
    if not found:
        raise WorkerError(f"Worker task not found: {name}")
    if len(found) > 1:
        raise WorkerError(f"Task name {name} occurs in multiple runs; pass --run-id.")
    return found[0]
