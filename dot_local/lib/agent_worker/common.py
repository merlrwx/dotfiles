"""Shared process, Git, verifier and host-capacity helpers."""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import signal
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


# Herdr answers from a local socket; creating or removing a large checkout is slower.
HERDR_TIMEOUT = 120
HERDR_WORKTREE_TIMEOUT = 600
DEFAULT_VERIFY_TIMEOUT = 3600
QUEUE_GAVE_UP = 75  # agent-heavy stopped the command.
# A new worker needs room for its agent plus a build; see require_resources.
DEFAULT_MIN_MEMORY_MB = 1536
DEFAULT_MIN_DISK_MB = 5120


class WorkerError(RuntimeError):
    pass


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def run(
    argv: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    timeout = None
    if argv[0] == "herdr":
        timeout = HERDR_WORKTREE_TIMEOUT if argv[1] == "worktree" else HERDR_TIMEOUT
    try:
        result = subprocess.run(
            argv,
            cwd=cwd,
            env=env,
            check=False,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as error:
        raise WorkerError(f"{' '.join(argv[:3])} timed out after {timeout}s; inspect before retrying.") from error
    if check and result.returncode:
        detail = result.stderr.strip() or result.stdout.strip() or f"exit code {result.returncode}"
        raise WorkerError(f"{' '.join(argv)} failed: {detail}")
    return result


def git(root: Path, *args: str, check: bool = True, env: dict[str, str] | None = None) -> str:
    return run(["git", "-C", str(root), *args], env=env, check=check).stdout.strip()


def diff_bytes(root: Path, base: str, env: dict[str, str]) -> bytes:
    """Return a patch untouched: decoding would alter CRLF and reject other encodings."""
    result = subprocess.run(["git", "-C", str(root), "diff", "--cached", "--binary", base],
                            env=env, capture_output=True, check=False)
    if result.returncode:
        raise WorkerError(f"git diff failed: {result.stderr.decode(errors='replace').strip()}")
    return result.stdout


def sibling_command(name: str) -> str | None:
    """Find a command installed beside agent-worker, or its copy in the dotfiles source."""
    directory = Path(__file__).resolve().parents[2] / "bin"
    for candidate in (directory / name, directory / f"executable_{name}"):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def queued(command: list[str], *options: str) -> list[str]:
    """Run through agent-heavy, when installed, so checks cannot pile up on the host."""
    helper = sibling_command("agent-heavy")
    return [helper, *options, "--", *command] if helper else command


def stop_group(process: subprocess.Popen[Any]) -> None:
    """Stop a command that is still running, letting agent-heavy stop its own child first."""
    if process.poll() is not None:
        return
    process.terminate()
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(5)
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    process.wait()


def run_verifier(verifier: Path, root: Path) -> None:
    try:
        timeout = float(os.environ.get("AGENT_VERIFY_TIMEOUT", DEFAULT_VERIFY_TIMEOUT))
    except ValueError as error:
        raise WorkerError("AGENT_VERIFY_TIMEOUT must be a number of seconds (0 disables it).") from error
    late = f"{verifier} exceeded {timeout:g}s; set AGENT_VERIFY_TIMEOUT if it needs longer."
    command = [str(verifier)]
    # The limit covers the verifier, not the time it spends waiting for a slot.
    queue = queued(command, *(["--timeout", f"{timeout:g}"] if timeout > 0 else []))
    process = subprocess.Popen(queue, cwd=root, encoding="utf-8", errors="replace",
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    try:
        output, errors = process.communicate(timeout=timeout if timeout > 0 and queue == command else None)
    except subprocess.TimeoutExpired as error:
        raise WorkerError(late) from error
    finally:
        stop_group(process)
    if queue != command and process.returncode == QUEUE_GAVE_UP:
        raise WorkerError(late)
    if process.returncode:
        raise WorkerError(f"{verifier} failed: {errors.strip() or output.strip() or f'exit code {process.returncode}'}")


def minimum_mb(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError as error:
        raise WorkerError(f"{name} must be a whole number of MiB (0 disables it).") from error


def require_resources(worktree: Path) -> None:
    """Refuse to start another agent on a host that is nearly out of memory or disk."""
    memory = minimum_mb("AGENT_MIN_MEMORY_MB", DEFAULT_MIN_MEMORY_MB)
    with contextlib.suppress(FileNotFoundError):  # Only Linux has /proc/meminfo.
        available = re.search(r"^MemAvailable:\s+(\d+) kB$", Path("/proc/meminfo").read_text(), re.MULTILINE)
        if available and int(available[1]) // 1024 < memory:
            raise WorkerError(f"Only {int(available[1]) // 1024} MiB of memory is available; a new worker needs "
                              f"{memory}. Close idle sessions, or set AGENT_MIN_MEMORY_MB.")
    disk = minimum_mb("AGENT_MIN_DISK_MB", DEFAULT_MIN_DISK_MB)
    existing = next(path for path in (worktree, *worktree.parents) if path.exists())
    free = shutil.disk_usage(existing).free // 2**20
    if free < disk:
        raise WorkerError(f"Only {free} MiB of disk is free at {existing}; a new worker needs {disk}. "
                          "Run agent-tidy, or set AGENT_MIN_DISK_MB.")
