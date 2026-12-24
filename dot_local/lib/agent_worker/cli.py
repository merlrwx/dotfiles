"""Launch and track isolated coding workers through Herdr and Git."""

from __future__ import annotations

import argparse
import signal
import sys

from .cleanup import command_cleanup, command_prune
from .common import WorkerError
from .integrate import command_collect, command_integrated
from .launch import command_discover, command_launch, command_plan, command_retry, command_spawn
from .monitor import command_inspect, command_status, command_wait
from .tasks import CONTINUATION


def positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise ValueError
    return number


def parser() -> argparse.ArgumentParser:
    command = argparse.ArgumentParser(prog="agent-worker", description=__doc__)
    sub = command.add_subparsers(dest="command", required=True)

    spawn = sub.add_parser("spawn", help="create and launch one isolated worker")
    spawn.add_argument("--repo", default=".")
    spawn.add_argument("--name", required=True)
    spawn.add_argument("--goal", required=True, help="path to a complete task-specific goal contract")
    spawn.add_argument("--kind", default="codex", choices=sorted(CONTINUATION),
                       help="Herdr agent kind: codex, pi, or claude (runs Sonnet)")
    spawn.add_argument("--run-id", required=True)
    spawn.add_argument("--depends-on", action="append", default=[])
    spawn.add_argument("--base", default="HEAD")
    spawn.add_argument("--verify", default="scripts/verify")
    spawn.add_argument("--verify-input", action="append", default=[], help="pin an additional tracked verifier input from the selected base")
    spawn.add_argument("--worktree-root")
    spawn.add_argument("--permission-profile", choices=["full-access", "workspace-write", "read-only"], default="full-access")
    spawn.add_argument("--max-turns", type=positive, metavar="N", help="Stop-hook continuations before pausing (claude)")
    spawn.add_argument("--max-minutes", type=positive, metavar="N", help="stop continuing after this much time (claude and pi)")
    spawn.set_defaults(handler=command_spawn)

    for verb in ("retry", "resume"):
        retry = sub.add_parser(verb, help="recover a recorded worker using its explicit permission policy")
        retry.add_argument("name")
        retry.add_argument("--run-id", required=True)
        retry.set_defaults(handler=command_retry)
    discover = sub.add_parser("discover", help="deduplicate repositories in a parent and immediate children")
    discover.add_argument("parent")
    discover.set_defaults(handler=command_discover)
    plan = sub.add_parser("plan", help="durably queue tasks from a JSON tasks list")
    plan.add_argument("--run-id", required=True)
    plan.add_argument("--file", required=True)
    plan.set_defaults(handler=command_plan)
    launch = sub.add_parser("launch", help="launch ready queued tasks")
    launch.add_argument("--run-id", required=True)
    launch.add_argument("--jobs", type=int, choices=(1, 2, 3), default=2)
    launch.set_defaults(handler=command_launch)

    status = sub.add_parser("status", help="summarize saved worker runs")
    status.add_argument("--run-id")
    status.set_defaults(handler=command_status)

    inspect = sub.add_parser("inspect", help="read worker goal, Git, and Herdr state")
    inspect.add_argument("name")
    inspect.add_argument("--run-id")
    inspect.set_defaults(handler=command_inspect)

    wait = sub.add_parser("wait", help="block until a worker is verified or needs attention")
    wait.add_argument("names", nargs="*", metavar="name", help="defaults to every launched, uncollected worker")
    wait.add_argument("--run-id", required=True)
    wait.add_argument("--all", action="store_true", help="wait for every worker instead of the first")
    wait.add_argument("--timeout", type=positive, metavar="SECONDS", help="exit 1 if nothing settles in time")
    wait.set_defaults(handler=command_wait)

    collect = sub.add_parser("collect", help="save the verified worktree patch")
    collect.add_argument("name")
    collect.add_argument("--run-id")
    collect.set_defaults(handler=command_collect)

    integrated = sub.add_parser("integrated", help="record a verified patch in an integration commit")
    integrated.add_argument("name")
    integrated.add_argument("--run-id")
    integrated.add_argument("--at", required=True, help="integration commit containing this task patch")
    integrated.add_argument("--checkout", default=".", help="clean integration worktree at --at")
    integrated.add_argument("--verify", default="scripts/verify", help="combined integration verifier")
    integrated.add_argument("--superseded-by", metavar="COMMIT",
                            help="record that an amended form of the patch landed in COMMIT")
    integrated.set_defaults(handler=command_integrated)

    cleanup = sub.add_parser("cleanup", help="remove an integrated clean Herdr worktree")
    cleanup.add_argument("name")
    cleanup.add_argument("--run-id")
    cleanup.add_argument("--abandon", action="store_true", help="allow cleanup of a pristine abandoned worker or a failed launch that created nothing")
    cleanup.set_defaults(handler=command_cleanup)

    prune = sub.add_parser("prune", help="list old recovery archives of cleaned workers, or delete them")
    prune.add_argument("--run-id")
    prune.add_argument("--older-than", type=positive, default=30, metavar="DAYS", help="days since cleanup (default: 30)")
    prune.add_argument("--delete", action="store_true", help="delete the listed archives")
    prune.set_defaults(handler=command_prune)
    return command


def main() -> int:
    args = parser().parse_args()
    # Unwind on termination so a running verifier is stopped too.
    signal.signal(signal.SIGTERM, lambda number, _: sys.exit(128 + number))
    try:
        return args.handler(args)
    except (WorkerError, OSError, KeyError, ValueError) as error:
        print(f"agent-worker: {error}", file=sys.stderr)
        return 1
