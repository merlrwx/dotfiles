# DevPod workspaces

## Lightweight DevPod dotfiles

DevPod installs the same pinned global Mise tools as the host, plus the personal
shell, editor, Git defaults, and shared agent instructions. Project-specific
runtimes and platform tools remain in the project's `mise.toml` and
`.devcontainer`.

For one workspace, add the dotfiles repository when creating it:

```bash
devpod up <project-or-workspace> \
  --dotfiles https://github.com/merlrwx/dotfiles.git \
  --dotfiles-script install
```

To use this for all new workspaces in the selected DevPod context:

```bash
devpod context set-options \
  -o DOTFILES_URL=https://github.com/merlrwx/dotfiles.git \
  -o DOTFILES_SCRIPT=install
```

Each container otherwise gets its own copy of the Mise tools (about 3 GB). To share one
copy between workspaces, mount these volumes in the project's `devcontainer.json`,
replacing `/root` with the remote user's home. Mise keeps its locks in the cache
directory, so mount both:

```json
"mounts": [
  "source=dotfiles-mise,target=/root/.local/share/mise,type=volume",
  "source=dotfiles-mise-cache,target=/root/.cache/mise,type=volume"
]
```

Only share them between containers that trust each other and use the same remote
user: any of them can change the tools the others run.

The workspace installer installs the same pinned global Mise tools as the host,
then adds Codex, Claude Code, and Pi, the shared Neovim config, a small Bash overlay, Gruvbox
Material Starship settings, Git defaults, shared agent instructions, and a
minimal Codex theme config. The Codex theme is seeded only when no user config
exists. It includes the portable goal commands, Pi continuation extension, and
Pi's docs-first GrillMe skill. It does not install Herdr or
homelab MCP configuration. It never copies host agent auth or MCP files, Git,
SSH, Docker, or provider credentials. DevPod provides HTTPS Git credential
helpers, SSH agent forwarding, and Docker credential forwarding where
supported. GitHub/GitLab API CLI sign-ins and other provider credentials need
their own supported auth flow; they are not the Git credential helper.
See [DevPod dotfiles](https://devpod.sh/docs/developing-in-workspaces/dotfiles-in-a-workspace)
and [DevPod credential forwarding](https://devpod.sh/docs/developing-in-workspaces/credentials).

## Isolated Codex workers (V2)

This mode works with a normal DevPod provider, such as Docker on a laptop or
work machine. It does not require Tailscale or homelab MCP. Each worker has a
unique DevPod ID and a Git worktree under its own `~/.herdr/worktrees` directory.
Create a fresh workspace for each task from the same repository:

```bash
repo=https://github.com/<owner>/<repo>
project=${repo##*/}
project=${project%.git}
task=api-timeouts

devpod up "$repo" \
  --id "$task" \
  --ide none \
  --dotfiles https://github.com/merlrwx/dotfiles.git \
  --dotfiles-script install
```

Start a named Herdr session on the host and connect it to that worker:

```bash
herdr --session "codex-$task"
# In the Herdr pane:
devpod ssh "$task" --workdir "/workspaces/$project"
```

Inside the project directory in the workspace shell, create the task worktree
and start Codex there:

```bash
task=api-timeouts
git fetch origin
project=$(basename "$PWD")
run=api-upgrade
worktree="$HOME/.herdr/worktrees/$project/$run/$task"
mkdir -p "$(dirname "$worktree")"
git worktree add "$worktree" -b "agent/$run/$task" HEAD
cd "$worktree"
codex
```

Repeat with a new task name and DevPod ID for every additional worker. The
worktree remains inside the DevPod container, with its DevContainer tools,
without creating folders beside the source repository. Keep the worktree until
its changes are verified and integrated. Codex can push branches through DevPod's
Git credential helper or forwarded SSH agent. DevPod also supports Docker
registry credential forwarding. Codex itself uses a separate workspace sign-in;
on first use run `codex login --device-auth` and finish the device flow. Its
auth stays in that workspace and is never copied from the host. See the
[Codex CLI install guide](https://learn.chatgpt.com/docs/codex/cli) and
[login reference](https://learn.chatgpt.com/docs/developer-commands).

To try Pi in a worker, run `pi` from its task worktree and use `/login` on
first start. Pi and Codex have separate workspace sign-ins; choose one harness
per worktree. See the [Pi quickstart](https://pi.dev/docs/latest/quickstart).

GitHub/GitLab API CLIs and cloud CLIs have their own authentication. If a task
needs them, install the required CLI in that project's DevContainer and use its
normal sign-in flow. Ordinary Git fetch, commit, and push remain independent
of those APIs and of homelab MCP. Herdr sees the DevPod SSH command rather than
the Codex process, so its worker-state indicator may be limited across that
SSH hop.

On a Fedora or other SELinux-enforcing Linux host, a workspace can fail with
`Permission denied` under `/workspaces` even when file ownership looks correct.
DevPod's Linux guidance is to relabel the project mount in that project's
`.devcontainer/devcontainer.json`:

```json
{
  "workspaceMount": "",
  "workspaceFolder": "/workspaces/${localWorkspaceFolderBasename}",
  "runArgs": [
    "--volume=${localWorkspaceFolder}:/workspaces/${localWorkspaceFolderBasename}:Z"
  ]
}
```

Merge these values with the project's existing DevContainer settings. Use this
SELinux-specific mount only on enforcing Linux hosts; other hosts should keep
their normal workspace mount. See [DevPod Linux troubleshooting](https://devpod.sh/docs/troubleshooting/linux-troubleshooting).
