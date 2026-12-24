"""Archive and remove finished worktrees."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import stat
import tarfile
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Iterator

from .common import WorkerError, git, now, run
from .herdr import (
    herdr_json,
    live_agent,
    require_herdr_context,
    require_never_created,
    require_no_session,
    result_payload,
    workspace_gone,
    workspace_identity,
)
from .integrate import collect_patch
from .state import (
    find_task,
    lock,
    manifest_path,
    read_manifest,
    require_identity,
    state_root,
    task_state,
    write_manifest,
)
from .tasks import git_status, validate_worktree


def installed_dependencies(root: Path) -> set[Path]:
    """Ignored node_modules directories: a lockfile restores them, so they are not archived."""
    ignored = run(["git", "-C", str(root), "ls-files", "-z", "--others", "--ignored",
                   "--exclude-standard", "--directory"]).stdout.split("\0")
    return {root / name for name in ignored if name.endswith("/") and Path(name).name == "node_modules"}


def tree_files(root: Path, excluded: set[Path]) -> Iterator[Path]:
    for directory, directories, files in os.walk(root):
        parent = Path(directory)
        if parent == root:
            directories[:] = [name for name in directories if name != ".git"]
            files = [name for name in files if name != ".git"]
        directories[:] = [name for name in directories if parent / name not in excluded]
        yield from (parent / name for name in (*directories, *files))


def tree_fingerprint(root: Path, excluded: set[Path]) -> str:
    digest = hashlib.sha256()
    for path in sorted(tree_files(root, excluded)):
        relative = path.relative_to(root)
        mode = path.lstat().st_mode
        digest.update(str(relative).encode() + b"\0" + str(mode).encode() + b"\0")
        if stat.S_ISLNK(mode):
            digest.update(os.readlink(path).encode())
        elif stat.S_ISREG(mode):
            digest.update(path.read_bytes())
        elif not stat.S_ISDIR(mode):
            raise WorkerError(f"Cannot archive special file safely: {relative}")
    return digest.hexdigest()


def command_cleanup(args: argparse.Namespace) -> int:
    require_herdr_context()
    path, _, _ = find_task(args.name, args.run_id)
    with lock(path.parent / "spawn.lock"), lock(path.with_suffix(".lock")):
        manifest = read_manifest(path)
        task = manifest["tasks"][args.name]
        require_identity(task)
        if task.get("cleaned_at"):
            print(json.dumps({"name": args.name, "cleaned": True}))
            return 0
        worktree = Path(task["worktree"])
        proof = task.get("cleanup_proof")
        if not task.get("workspace_id") and args.abandon:
            require_never_created(task)
        elif not worktree.exists():
            if not proof or hashlib.sha256(Path(proof["archive"]).read_bytes()).hexdigest() != proof["archive_sha256"]:
                raise WorkerError("Missing worktree without durable pre-removal proof; refusing cleanup recovery.")
            # A prior removal may have succeeded before its response was recorded.
            # Never issue a second destructive call against a potentially reused workspace ID.
            entries = result_payload(herdr_json("workspace", "list")).get("workspaces", [])
            if any(item.get("workspace_id", item.get("id")) == task["workspace_id"] for item in entries):
                raise WorkerError("Worktree missing but workspace still present; manual reconciliation required.")
        else:
            validate_worktree(task)
            # A closed workspace has no panes left to protect; every Git, goal and
            # archive check below still applies.
            gone = workspace_gone(task)
            if gone:
                require_no_session(task)
            else:
                workspace_identity(task, exclusive=True)
                agent = live_agent(task)
                if agent and agent.get("agent_status") not in {"idle", "done"}:
                    raise WorkerError("Refusing cleanup of a live working or uncertain session.")
            state = task_state(task)
            if state in {"active", "paused", "blocked", "invalid"}:
                raise WorkerError("Refusing cleanup while the goal is active or unverified.")
            excluded = installed_dependencies(worktree)
            before = tree_fingerprint(worktree, excluded)
            if task.get("status") == "integrated":
                if state != "verified_complete":
                    raise WorkerError("Integrated cleanup requires verified completion.")
                with tempfile.TemporaryDirectory(prefix="agent-worker-cleanup-") as temporary:
                    patch, _ = collect_patch(task, Path(temporary) / "current.patch")
                if hashlib.sha256(patch).hexdigest() != task.get("patch_sha256"):
                    raise WorkerError("Current worker patch differs from the exact integrated patch.")
                if hashlib.sha256(Path(task["patch_path"]).read_bytes()).hexdigest() != task["patch_sha256"]:
                    raise WorkerError("Collected patch digest mismatch.")
            elif not args.abandon or git_status(worktree) or git(worktree, "diff", task["base_commit"], "HEAD"):
                raise WorkerError("Only an integrated worker or pristine --abandon worker can be cleaned.")
            # Preserve all other data, including ignored files and lifecycle evidence, before
            # using Herdr's force removal for an exactly integrated uncommitted patch.
            archive_dir = path.parent / manifest["run_id"] / "archives"
            archive_dir.mkdir(parents=True, exist_ok=True)
            descriptor, archive_name = tempfile.mkstemp(prefix=f"{args.name}-", suffix=".tar", dir=archive_dir)
            os.close(descriptor)
            archive = Path(archive_name)
            with tarfile.open(archive, "w", dereference=False) as output:
                for child in sorted(worktree.iterdir()):
                    if child.name != ".git":
                        output.add(child, arcname=child.name, filter=lambda member:
                                   None if worktree / member.name in excluded else member)
            with archive.open("rb") as handle:
                os.fsync(handle.fileno())
            archive_fd = os.open(archive_dir, os.O_RDONLY)
            try:
                os.fsync(archive_fd)
            finally:
                os.close(archive_fd)
            if tree_fingerprint(worktree, excluded) != before:
                raise WorkerError("Worker files changed during cleanup archive; refusing removal.")
            proof = {"archive": str(archive), "archive_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
                     "tree_sha256": before, "patch_sha256": task.get("patch_sha256"), "created_at": now()}
            task["cleanup_proof"] = proof
            write_manifest(path, manifest)
            if tree_fingerprint(worktree, excluded) != before:
                raise WorkerError("Worker files changed before removal; refusing cleanup.")
            if gone:
                require_no_session(task)
                # Force only discards the exact integrated patch proven above; an
                # abandoned worktree must still be clean when Git removes it.
                force = ["--force"] if task.get("status") == "integrated" else []
                run(["git", f"--git-dir={task['repository_id']}", "worktree", "remove", *force, str(worktree)])
            else:
                run(["herdr", "worktree", "remove", "--workspace", task["workspace_id"], "--force"])
            if worktree.exists():
                raise WorkerError("Removal reported success but worktree still exists.")
        task["cleaned_at"] = now()
        write_manifest(path, manifest)
        # Remove only empty generated containers, never the configured root.
        for directory in (worktree.parent, worktree.parent.parent):
            with contextlib.suppress(OSError):
                directory.rmdir()
    print(json.dumps({"name": args.name, "cleaned": True,
                      "branch_retained": task["branch"] if proof else None,
                      "archive": proof["archive"] if proof else None}, indent=2))
    return 0


def command_prune(args: argparse.Namespace) -> int:
    """Delete recovery archives only of cleaned workers, keeping patches and manifests."""
    cutoff = datetime.now(UTC) - timedelta(days=args.older_than)
    manifests = [manifest_path(args.run_id)] if args.run_id else sorted(state_root().glob("*.json"))
    records = []
    for path in manifests:
        with lock(path.with_suffix(".lock")):
            manifest = read_manifest(path)
            archives = (path.parent / path.stem / "archives").resolve()
            for task in manifest["tasks"].values():
                proof = task.get("cleanup_proof")
                if (not proof or not task.get("cleaned_at") or task.get("archive_pruned_at")
                        or datetime.fromisoformat(task["cleaned_at"]) > cutoff):
                    continue
                archive = Path(proof["archive"])
                if archive.is_symlink() or archive.resolve().parent != archives:
                    raise WorkerError(f"Recorded archive is outside its run directory: {archive}")
                if not archive.is_file():
                    continue
                records.append({"run_id": path.stem, "name": task["name"], "archive": str(archive),
                                "cleaned_at": task["cleaned_at"], "bytes": archive.stat().st_size})
                if args.delete:
                    archive.unlink()
                    task["archive_pruned_at"] = now()
                    write_manifest(path, manifest)
    print(json.dumps({"deleted": args.delete, "older_than_days": args.older_than,
                      "total_bytes": sum(item["bytes"] for item in records), "archives": records}, indent=2))
    return 0
