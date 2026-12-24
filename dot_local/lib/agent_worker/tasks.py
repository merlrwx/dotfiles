"""Turn a requested task into a validated worktree plan."""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import subprocess
import tomllib
from pathlib import Path
from typing import Any

from .common import WorkerError, git, now, run
from .state import require_identity, validate_name


REQUIRED_GOAL_HEADINGS = (
    "## outcome",
    "## acceptance criteria",
    "## scope",
    "### may modify",
    "### may operate",
    "## invariants",
    "## verification",
    "## git workflow",
)


def repository_id(root: Path) -> str:
    common = Path(git(root, "rev-parse", "--git-common-dir"))
    return str((root / common).resolve())


def worktree_directory(override: str | None) -> Path:
    value = override
    if value is None:
        config = Path(os.environ.get("HERDR_CONFIG_PATH", str(Path(os.environ.get(
            "XDG_CONFIG_HOME", str(Path.home() / ".config"))) / "herdr/config.toml"))).expanduser()
        try:
            settings = tomllib.loads(config.read_text()) if config.is_file() else {}
            section = settings.get("worktrees", {})
            if not isinstance(section, dict):
                raise ValueError("worktrees must be a table")
            value = section.get("directory", "~/.herdr/worktrees")
        except (OSError, ValueError) as error:
            raise WorkerError(f"Invalid Herdr config {config}: {error}") from error
    if (not isinstance(value, str) or not value.strip()
            or not (value.startswith("/") or value.startswith("~/"))):
        raise WorkerError("Worktree root must be a nonempty absolute or ~/ path; relative roots are not allowed.")
    return Path(value).expanduser().resolve()


# Codex owns /goal natively, Pi through its extension, and Claude Code through
# the agent-goal Stop hook installed in its settings.
CONTINUATION = {"codex": "native", "pi": "pi", "claude": "hook"}


def policy_arguments(kind: str, profile: str) -> list[str]:
    if kind == "codex":
        sandbox = {"full-access": "danger-full-access", "workspace-write": "workspace-write", "read-only": "read-only"}[profile]
        return ["--sandbox", sandbox, "--config", 'approval_policy="never"', "--enable", "goals"]
    if kind == "pi" and profile == "full-access":
        return []  # Pi has no filesystem sandbox; only this explicit profile is supported.
    if kind == "claude" and profile == "full-access":
        # Claude Code prompts for tools outside bypass mode, which would stall an
        # unattended worker; only the explicit full-access profile is supported.
        return ["--model", "sonnet", "--dangerously-skip-permissions"]
    raise WorkerError(f"Permission profile {profile} is unsupported for {kind}; no autonomous adapter available.")


def repo_root(path: str) -> Path:
    candidate = Path(path).expanduser().resolve()
    root = Path(git(candidate, "rev-parse", "--show-toplevel")).resolve()
    if git(root, "rev-parse", "--is-bare-repository") == "true":
        raise WorkerError("Workers need a non-bare Git checkout.")
    return root


def main_checkout(root: Path) -> Path:
    """Herdr creates worktrees only from the repository's main checkout."""
    entry = git(root, "worktree", "list", "--porcelain").split("\n\n")[0].splitlines()
    main = Path(entry[0].removeprefix("worktree "))
    if "bare" in entry or not main.is_dir():
        return root
    top = git(main, "rev-parse", "--show-toplevel", check=False)
    return main if top and Path(top).resolve() == main.resolve() else root


def resolve_verifier(root: Path, base_commit: str, value: str) -> tuple[str, Path, bool]:
    source = Path(value)
    source = source.resolve() if source.is_absolute() else (root / source).resolve()
    if not source.is_file() or not os.access(source, os.X_OK):
        raise WorkerError(f"Verifier is missing or not executable: {source}")
    try:
        relative = source.relative_to(root)
    except ValueError:
        relative = None
    if relative is None or str(relative).startswith(".agent/"):
        return ".agent/VERIFY", source, True
    entry = git(root, "ls-tree", base_commit, "--", str(relative))
    if not entry or entry.split(maxsplit=1)[0] != "100755":
        raise WorkerError(f"Verifier is not executable in the selected base: {relative}")
    return str(relative), source, False


def validate_goal(text: str, name: str) -> str:
    lowered = text.lower()
    missing = [heading for heading in REQUIRED_GOAL_HEADINGS if heading not in lowered]
    if not text.lstrip().lower().startswith("# goal") or missing:
        raise WorkerError(
            "The task goal must be a complete contract with these headings: "
            "# Goal, ## Outcome, ## Acceptance criteria, ## Scope, "
            "### May modify, ### May operate, ## Invariants, ## Verification, "
            "and ## Git workflow."
        )
    if f"## worker ownership\n\nTask: {name}" not in lowered:
        text = text.rstrip() + f"\n\n## Worker ownership\n\nTask: {name}. Work only on this contract. Do not discover or adopt sibling goals or tasks, and do not delegate recursively.\n"
    return text.rstrip() + "\n"


def git_status(root: Path) -> str:
    return git(root, "status", "--porcelain", "--untracked-files=all")


def check_dependencies(
    manifest: dict[str, Any],
    dependencies: list[str],
    root: Path,
    base_commit: str,
) -> None:
    for dependency in dependencies:
        item = manifest["tasks"].get(dependency)
        if item is None:
            raise WorkerError(f"Dependency is not in this run: {dependency}")
        if item.get("status") != "integrated" or not item.get("integration_commit"):
            raise WorkerError(f"Dependency is not integrated and verified: {dependency}")
        dependency_repository = item.get("repository_id")
        if dependency_repository is None:
            dependency_repository = repository_id(Path(item["repo"]))
        if dependency_repository != repository_id(root):
            continue
        ancestor = run(
            ["git", "-C", str(root), "merge-base", "--is-ancestor", item["integration_commit"], base_commit],
            check=False,
        )
        if ancestor.returncode:
            raise WorkerError(
                f"Base {base_commit} does not include integrated dependency {dependency}."
            )


def base_file(root: Path, commit: str, name: str) -> dict[str, Any]:
    candidate = Path(name)
    if candidate.is_absolute():
        try:
            candidate = candidate.relative_to(root)
        except ValueError as error:
            raise WorkerError("Verifier inputs must be inside their repository.") from error
    if ".." in candidate.parts or not candidate.parts:
        raise WorkerError("Verifier input paths must not contain traversal.")
    name = str(candidate)
    entry = git(root, "ls-tree", commit, "--", name).split()
    if len(entry) < 3 or entry[0] not in {"100644", "100755"} or entry[1] != "blob":
        raise WorkerError(f"Verifier input must be a regular tracked file at the selected base: {name}")
    result = subprocess.run(["git", "-C", str(root), "cat-file", "blob", entry[2]], capture_output=True, check=False)
    if result.returncode:
        raise WorkerError(f"Cannot read verifier input at selected base: {name}")
    return {"path": name, "sha256": hashlib.sha256(result.stdout).hexdigest(), "mode": int(entry[0], 8) & 0o777}


def prepare_task(args: argparse.Namespace, manifest: dict[str, Any]) -> dict[str, Any]:
    validate_name(args.name)
    root = repo_root(args.repo)
    if git_status(root):
        raise WorkerError("The source checkout has changes; start workers from a clean integration commit.")
    policy_arguments(args.kind, args.permission_profile)
    if not isinstance(args.depends_on, list) or not all(isinstance(item, str) for item in args.depends_on):
        raise WorkerError("depends_on must be a list of task names.")
    if args.max_turns and CONTINUATION[args.kind] != "hook":
        raise WorkerError("max_turns counts Stop-hook continuations; only claude workers support it.")
    if args.max_minutes and CONTINUATION[args.kind] == "native":
        raise WorkerError("Codex goals own their budget; max_minutes supports claude and pi workers.")
    base = git(root, "rev-parse", "--verify", f"{args.base}^{{commit}}")
    verifier, source, copy = resolve_verifier(root, base, args.verify)
    goal = validate_goal(Path(args.goal).expanduser().resolve().read_text(), args.name)
    identity = repository_id(root)
    repo_key = re.sub(r"[^a-zA-Z0-9_-]", "-", Path(identity).parent.name)[:24] + "-" + hashlib.sha256(identity.encode()).hexdigest()[:12]
    digest = hashlib.sha256(f"{identity}/{args.run_id}/{args.name}".encode()).hexdigest()[:16]
    resource = f"w-{args.name[:13]}-{digest}"
    worktree = worktree_directory(args.worktree_root) / repo_key / args.run_id / args.name
    branch = f"agent/{args.run_id}/{args.name}"
    if worktree.exists() or git(root, "show-ref", "--verify", f"refs/heads/{branch}", check=False):
        raise WorkerError("Worktree path or branch already exists; refusing to adopt it.")
    if args.name in manifest["tasks"]:
        raise WorkerError(f"Task name is already present in run {args.run_id}: {args.name}")
    return {
        "name": args.name, "kind": args.kind, "permission_profile": args.permission_profile,
        "agent_arguments": policy_arguments(args.kind, args.permission_profile),
        "continuation": CONTINUATION[args.kind],
        "max_turns": args.max_turns, "max_minutes": args.max_minutes,
        "repo": str(root), "repository_id": identity, "herdr_name": resource,
        "worktree": str(worktree), "branch": branch, "base_commit": base,
        "base_ref": args.base, "initial_base_commit": base,
        "dependencies": args.depends_on, "verifier": verifier,
        "verify_inputs": [base_file(root, base, item) for item in dict.fromkeys(args.verify_input)],
        "verifier_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "verifier_content": source.read_text() if copy else None,
        "goal_text": goal, "goal_sha256": hashlib.sha256(goal.encode()).hexdigest(),
        "status": "queued", "created_at": now(),
    }


def validate_worktree(task: dict[str, Any]) -> None:
    require_identity(task)
    root = Path(task["worktree"])
    if repo_root(str(root)) != root.resolve() or repository_id(root) != task["repository_id"]:
        raise WorkerError("Worktree repository/path identity mismatch.")
    if git(root, "symbolic-ref", "--short", "HEAD") != task["branch"]:
        raise WorkerError("Worktree branch identity mismatch.")
