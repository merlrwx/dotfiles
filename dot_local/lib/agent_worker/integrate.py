"""Collect a worker's patch and record its integration."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from .common import WorkerError, diff_bytes, git, now, run, run_verifier
from .state import find_task, lock, read_manifest, task_state, write_manifest
from .tasks import git_status, repo_root, repository_id, validate_worktree


def collect_patch(task: dict[str, Any], state_path: Path) -> tuple[bytes, list[str]]:
    worktree = Path(task["worktree"])
    current_state = task_state(task)
    if current_state == "verifier_changed":
        raise WorkerError("The task verifier changed after activation; collection refused.")
    if current_state != "verified_complete":
        raise WorkerError("Cannot collect a task until .agent/COMPLETE proves its verifier passed.")
    if not worktree.is_dir():
        raise WorkerError("Worker worktree is missing.")
    validate_worktree(task)
    verifier = worktree / task["verifier"]
    run_verifier(verifier, worktree)
    if task_state(task) != "verified_complete":
        raise WorkerError("Goal validation changed during collection.")
    with tempfile.TemporaryDirectory(prefix="agent-worker-index-") as temporary_dir:
        index_path = Path(temporary_dir) / "index"
        env = os.environ.copy()
        env["GIT_INDEX_FILE"] = str(index_path)
        run(["git", "-C", str(worktree), "read-tree", task["base_commit"]], env=env)
        run(["git", "-C", str(worktree), "add", "--all", "--"], env=env)
        patch = diff_bytes(worktree, task["base_commit"], env)
        paths = run(
            ["git", "-C", str(worktree), "diff", "--cached", "--name-status", task["base_commit"]],
            env=env,
        ).stdout.splitlines()
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_bytes(patch)
    return patch, paths


def command_collect(args: argparse.Namespace) -> int:
    path, manifest, task = find_task(args.name, args.run_id)
    with lock(path.with_suffix(".lock")):
        manifest = read_manifest(path)
        task = manifest["tasks"][args.name]
        if task.get("status") == "integrated" or task.get("cleanup_proof"):
            raise WorkerError("Cannot recollect an integrated task.")
        patch_path = path.parent / manifest["run_id"] / f"{args.name}.patch"
        patch, changed = collect_patch(task, patch_path)
        task["patch_path"] = str(patch_path)
        task["patch_sha256"] = hashlib.sha256(patch).hexdigest()
        task["changed_paths"] = changed
        task["collected_at"] = now()
        task["status"] = "collected"
        task.pop("error", None)
        write_manifest(path, manifest)
    print(json.dumps({
        "run_id": manifest["run_id"],
        "name": args.name,
        "goal_state": task_state(task),
        "changed_paths": changed,
        "patch_path": str(patch_path),
        "patch_sha256": task["patch_sha256"],
    }, indent=2, sort_keys=True))
    return 0


def command_integrated(args: argparse.Namespace) -> int:
    path, _, _ = find_task(args.name, args.run_id)
    with lock(path.with_suffix(".lock")):
        return integrate_locked(args, path)


def integrate_locked(args: argparse.Namespace, path: Path) -> int:
    manifest = read_manifest(path)
    task = manifest["tasks"][args.name]
    if task_state(task) != "verified_complete":
        raise WorkerError("A worker must pass agent-goal verification before integration.")
    patch_path = Path(task.get("patch_path", ""))
    if not patch_path.is_file():
        raise WorkerError("Collect the verified worker patch before marking it integrated.")
    project_root = Path(task["repo"])
    root = repo_root(args.checkout)
    if repository_id(root) != task["repository_id"]:
        raise WorkerError("Integration checkout does not belong to the worker's Git repository.")
    integration_commit = git(root, "rev-parse", "--verify", f"{args.at}^{{commit}}")
    if git(root, "rev-parse", "HEAD") != integration_commit:
        raise WorkerError("Integration checkout HEAD must be the commit being verified.")
    if git_status(root):
        raise WorkerError("Integration checkout must be clean before verification.")
    ancestor = run(
        ["git", "-C", str(project_root), "merge-base", "--is-ancestor", task["base_commit"], integration_commit],
        check=False,
    )
    if ancestor.returncode:
        raise WorkerError("The integration commit does not descend from the worker's recorded base.")
    patch_bytes = patch_path.read_bytes()
    if hashlib.sha256(patch_bytes).hexdigest() != task.get("patch_sha256"):
        raise WorkerError("Collected patch digest mismatch; integration refused.")
    superseded_by = None
    if args.superseded_by:
        # The coordinator attests that an amended form of the patch landed. Bound the
        # claim: that history must lead to --at and touch every collected path.
        superseded_by = git(root, "rev-parse", "--verify", f"{args.superseded_by}^{{commit}}")
        for older, newer in ((task["base_commit"], superseded_by), (superseded_by, integration_commit)):
            if run(["git", "-C", str(root), "merge-base", "--is-ancestor", older, newer], check=False).returncode:
                raise WorkerError("--superseded-by must descend from the worker base and be contained in --at.")
        touched = set(git(root, "diff", "--name-only", "--no-renames", task["base_commit"], superseded_by).splitlines())
        missing = sorted({name for line in task["changed_paths"] for name in line.split("\t")[1:]} - touched)
        if missing:
            raise WorkerError(f"--superseded-by does not change these collected paths: {', '.join(missing)}")
    elif patch_bytes:
        with tempfile.TemporaryDirectory(prefix="agent-worker-integrated-") as temporary_dir:
            snapshot = Path(temporary_dir) / "patch"
            snapshot.write_bytes(patch_bytes)
            index_path = Path(temporary_dir) / "index"
            env = os.environ.copy()
            env["GIT_INDEX_FILE"] = str(index_path)
            run(["git", "-C", str(root), "read-tree", integration_commit], env=env)
            checked = run(
                ["git", "-C", str(root), "apply", "--cached", "--reverse", "--check", str(snapshot)],
                env=env,
                check=False,
            )
            if checked.returncode:
                raise WorkerError(
                    "The collected task patch is not present in the integration commit. If it was amended "
                    "before committing, review the difference and pass --superseded-by COMMIT."
                )
    verify_path = Path(args.verify)
    verify_path = verify_path.resolve() if verify_path.is_absolute() else (root / verify_path).resolve()
    try:
        verify_relative = verify_path.relative_to(root)
    except ValueError as error:
        raise WorkerError("The integration verifier must be inside the integration checkout.") from error
    if not verify_path.is_file() or not os.access(verify_path, os.X_OK):
        raise WorkerError(f"Integration verifier is missing or not executable: {verify_relative}")
    run_verifier(verify_path, root)
    if git_status(root) or git(root, "rev-parse", "HEAD") != integration_commit:
        raise WorkerError("Integration verification changed checkout state; integration was not recorded.")
    verify_digest = hashlib.sha256(verify_path.read_bytes()).hexdigest()
    if patch_path.read_bytes() != patch_bytes:
        raise WorkerError("Collected patch changed during integration verification.")
    manifest = read_manifest(path)
    task = manifest["tasks"][args.name]
    task["status"] = "integrated"
    task["integration_commit"] = integration_commit
    task["integration_checkout"] = str(root)
    task["integration_verifier"] = str(verify_relative)
    task["integration_verifier_sha256"] = verify_digest
    task["integrated_at"] = now()
    task["superseded_by"] = superseded_by
    write_manifest(path, manifest)
    print(json.dumps({
        "name": args.name,
        "status": "integrated",
        "integration_commit": integration_commit,
        "superseded_by": superseded_by,
        "integration_verifier": str(verify_relative),
        "integration_verifier_sha256": verify_digest,
    }, indent=2))
    return 0
