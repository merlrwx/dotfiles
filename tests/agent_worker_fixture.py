"""A repository, goal contracts and a fake Herdr for the agent-worker checks."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from contextlib import contextmanager
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Iterator


source_root = Path(__file__).resolve().parents[1]
worker_script = source_root / "dot_local/bin/executable_agent-worker"
goal_cli = Path(os.environ.get("AGENT_GOAL_BIN", source_root / "dot_local/bin/executable_agent-goal"))


def run(argv: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None,
        check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(argv, cwd=cwd, env=env, text=True, capture_output=True)
    if check and result.returncode:
        raise AssertionError(f"command failed: {argv}\n{result.stdout}\n{result.stderr}")
    return result


def git(root: Path, *args: str) -> str:
    return run(["git", "-C", str(root), *args]).stdout.strip()


def contract(name: str, verify: str, owned: str) -> str:
    return f"""# Goal

## Outcome

Complete task {name}.

## Acceptance criteria

- Update {owned} to the task result.
- The task verifier passes.

## Scope

### May modify

- {owned}

### May operate

- Run the task verifier.

## Invariants

- Do not change sibling-owned files.

## Verification

Run `{verify}`.

## Git workflow

No commits, pushes, PRs, or deployments are authorized.
"""


@contextmanager
def worker_fixture(*, integrated: bool = False) -> Iterator[SimpleNamespace]:
    """Yield an isolated run environment; integrated starts after all three phases landed."""
    with TemporaryDirectory(prefix="agent-worker-check-") as temporary:
        temp = Path(temporary)
        repo = temp / "project"
        repo.mkdir()
        run(["git", "init", "-q", str(repo)])
        git(repo, "config", "user.email", "worker-test@example.invalid")
        git(repo, "config", "user.name", "Agent Worker Test")
        (repo / "scripts").mkdir()
        (repo / "component-a.txt").write_text("baseline\n")
        (repo / "component-b.txt").write_text("baseline\n")
        (repo / "component-c.txt").write_text("baseline\n")
        verify_all = repo / "scripts/verify"
        verify_all.write_text(
            "#!/usr/bin/env bash\nset -euo pipefail\n"
            "[[ $(cat component-a.txt) == A ]]\n"
            "[[ $(cat component-b.txt) == B ]]\n"
            "[[ $(cat component-c.txt) == C ]]\n"
        )
        (repo / "scripts/verify-ab").write_text(
            "#!/usr/bin/env bash\nset -euo pipefail\n"
            'if [[ -n "${WORKER_TEST_GATE:-}" ]]; then touch "$WORKER_TEST_GATE"; sleep 0.5; fi\n'
            "[[ $(cat component-a.txt) == A ]]\n"
            "[[ $(cat component-b.txt) == B ]]\n"
        )
        for name, value in (("a", "A"), ("b", "B"), ("c", "C")):
            (repo / f"scripts/verify-{name}").write_text(
                f"#!/usr/bin/env bash\nset -euo pipefail\n[[ $(cat component-{name}.txt) == {value} ]]\n"
            )
        for verifier in (repo / "scripts").iterdir():
            verifier.chmod(0o755)
        run(["git", "-C", str(repo), "add", "--all"])
        run(["git", "-C", str(repo), "commit", "-qm", "test: baseline"])
        base = git(repo, "rev-parse", "HEAD")

        goals = temp / "goals"
        goals.mkdir()
        for index, letter in enumerate(("a", "b", "c"), start=1):
            selected_verifier = ".agent/VERIFY" if letter == "c" else f"scripts/verify-{letter}"
            (goals / f"phase-0{index}.md").write_text(
                contract(f"phase-0{index}", selected_verifier, f"component-{letter}.txt")
            )
        custom_verifier = goals / "phase-03.verify"
        custom_verifier.write_text(
            "#!/usr/bin/env bash\nset -euo pipefail\n[[ $(cat component-c.txt) == C ]]\n"
        )
        custom_verifier.chmod(0o755)

        fake_bin = temp / "bin"
        fake_bin.mkdir()
        fake_state = temp / "herdr.json"
        fake_herdr = fake_bin / "herdr"
        fake_herdr.write_text("""#!/usr/bin/env python3
import json, os, subprocess, sys, time
from pathlib import Path

state_file = Path(os.environ['FAKE_HERDR_STATE'])
state = json.loads(state_file.read_text()) if state_file.exists() else {'agents': {}, 'workspaces': {}}
args = sys.argv[1:]
def option(name):
    return args[args.index(name) + 1]
if args[:2] == ['agent', 'list']:
    print(json.dumps({'result': {'agents': [dict(item, name=name) for name, item in state['agents'].items()]}}))
elif args[:2] == ['workspace', 'get']:
    if args[2] not in state['workspaces']:
        print(json.dumps({'error': {'code': 'workspace_not_found', 'message': f'workspace {args[2]} not found'}}), file=sys.stderr)
        raise SystemExit(1)
    item = state['workspaces'][args[2]]
    print(json.dumps({'result': {'workspace': dict(item, workspace_id=args[2], worktree={'checkout_path': item['path']})}}))
elif args[:2] == ['workspace', 'list']:
    print(json.dumps({'result': {'workspaces': [dict(item, workspace_id=key, worktree={'checkout_path': item['path']}) for key,item in state['workspaces'].items()]}}))
elif args[:2] == ['pane', 'list']:
    item = state['workspaces'][option('--workspace')]
    print(json.dumps({'result': {'panes': [{'pane_id': item['pane']}] + item.get('extra_panes', [])}}))
elif args[:2] == ['tab', 'list']:
    item = state['workspaces'][option('--workspace')]
    print(json.dumps({'result': {'tabs': [{'tab_id': 'root-tab'}] + item.get('extra_tabs', [])}}))
elif args[:2] == ['worktree', 'create']:
    repo = option('--cwd')
    branch = option('--branch')
    base = option('--base')
    path = option('--path')
    label = option('--label')
    git_dirs = subprocess.run(['git', '-C', repo, 'rev-parse', '--path-format=absolute', '--git-dir', '--git-common-dir'],
        check=True, text=True, capture_output=True).stdout.split()
    if git_dirs[0] != git_dirs[1]:
        print(json.dumps({'error': {'code': 'linked_worktree_source'}}), file=sys.stderr)
        raise SystemExit(1)
    subprocess.run(['git', '-C', repo, 'worktree', 'add', '-q', '-b', branch, path, base], check=True)
    state["sequence"] = state.get("sequence", 0) + 1
    workspace_id = f"test-w{state['sequence']}"
    pane_id = f"{workspace_id}:p1"
    state['workspaces'][workspace_id] = {'repo': repo, 'path': path, 'name': label, 'pane': pane_id}
    state_file.write_text(json.dumps(state))
    if os.environ.get('FAKE_HERDR_LOSE_CREATE'):
        raise SystemExit('lost create response')
    print(json.dumps({'result': {'workspace': {'workspace_id': workspace_id}, 'root_pane': {'pane_id': pane_id}}}))
elif args[:2] == ['agent', 'start']:
    name = args[2]
    workspace_id = next(key for key,item in state['workspaces'].items() if item['pane'] == option('--pane'))
    blocked = os.environ.get('FAKE_HERDR_BLOCK_START')
    state['agents'][name] = {'agent_status': 'blocked' if blocked else 'idle', 'prompt': '',
        'pane_id': option('--pane'), 'workspace_id': workspace_id, 'agent': option('--kind'),
        'terminal_id': 'terminal-' + workspace_id, 'agent_session': None,
        'cwd': state['workspaces'][workspace_id]['path'], 'argv': args, 'starts': 1}
    state_file.write_text(json.dumps(state))
    if blocked:
        print('startup approval required', file=sys.stderr)
        raise SystemExit(1)
    print(json.dumps({'ok': True}))
elif args[:2] == ['agent', 'prompt']:
    name = args[2]
    state['agents'][name]['agent_status'] = 'working'
    state['agents'][name]['prompt'] = args[3]
    state_file.write_text(json.dumps(state))
    print(json.dumps({'ok': True}))
elif args[:2] == ['agent', 'wait']:
    deadline = time.monotonic() + int(option('--timeout')) / 1000
    while json.loads(state_file.read_text())['agents'][args[2]]['agent_status'] == 'working':
        if time.monotonic() >= deadline:
            raise SystemExit('timed out')
        time.sleep(0.05)
elif args[:2] == ['agent', 'get']:
    print(json.dumps({'result': {'agent': state['agents'][args[2]]}}))
elif args[:2] == ['agent', 'read']:
    print('mock worker output')
elif args[:2] == ['worktree', 'remove']:
    workspace_id = option('--workspace')
    item = state['workspaces'][workspace_id]
    subprocess.run(['git', '-C', item['repo'], 'worktree', 'remove', item['path']] + (['--force'] if '--force' in args else []), check=True)
    del state['workspaces'][workspace_id]
    state['agents'] = {k:v for k,v in state['agents'].items() if v['workspace_id'] != workspace_id}
    state_file.write_text(json.dumps(state))
    if os.environ.get('FAKE_HERDR_LOSE_REMOVE'):
        raise SystemExit('lost remove response')
    print(json.dumps({'ok': True}))
else:
    raise SystemExit(f"unexpected fake Herdr command: {args}")
""")
        fake_herdr.chmod(0o755)

        environment = os.environ.copy()
        environment.update({
            "PATH": f"{fake_bin}:/usr/bin:/bin",
            "HERDR_ENV": "1",
            "AGENT_RUNS_DIR": str(temp / "state/agent-runs"),
            "FAKE_HERDR_STATE": str(fake_state),
            "AGENT_GOAL_BIN": str(goal_cli),
            "AGENT_MIN_MEMORY_MB": "0",
            "AGENT_MIN_DISK_MB": "0",
        })
        worktree_root = temp / "worktrees"
        # Never read the caller's Herdr config.
        herdr_config = temp / "herdr.toml"
        central = temp / "central"
        herdr_config.write_text(f'[worktrees]\ndirectory = "{central}"\n')
        environment["HERDR_CONFIG_PATH"] = str(herdr_config)
        verify_ok = goals / "ok"
        verify_ok.write_text("#!/bin/sh\nexit 0\n")
        verify_ok.chmod(0o755)

        def call_worker(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
            return run([sys.executable, str(worker_script), *args], env=environment, check=check)

        def spawn(name: str, goal: str, verifier: str, *extra: str) -> dict:
            output = call_worker(
                "spawn", "--repo", str(repo), "--run-id", "three-phase",
                "--name", name, "--goal", str(goals / goal), "--kind", "codex",
                "--base", git(repo, "rev-parse", "HEAD"), "--verify", verifier,
                "--worktree-root", str(worktree_root), *extra,
            ).stdout
            return json.loads(output)

        if integrated:
            for name, value in (("a", "A"), ("b", "B"), ("c", "C")):
                (repo / f"component-{name}.txt").write_text(f"{value}\n")
            git(repo, "commit", "-qam", "feat: integrate all phases")

        yield SimpleNamespace(**locals())
