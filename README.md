# Fedora Sway and CLI Dotfiles

Portable configuration for a Fedora Sway desktop, a headless CLI host and WSL.
Chezmoi manages configuration and setup scripts; Mise manages a pinned, locked
set of shared CLI tools. The host and DevPod use the same pinned global Mise tools.
Every profile gets the shared shell, development tools, Codex, Claude Code, Pi,
Herdr, Copier and DevPod. The desktop profile adds the GUI configuration.

## Install

Install Git and curl, then initialize chezmoi and select `fedora-sway` or `cli`:

```bash
sh -c "$(curl -fsLS get.chezmoi.io)" -- init --apply https://github.com/merlrwx/dotfiles.git
```

The first apply installs CLI prerequisites and the locked Mise tools. The desktop
profile also installs Fedora packages, the IoskeleyMono font and Gruvbox Material
themes. From a clone, run `./setup` instead. Sign in to Codex, Claude Code and Pi
separately afterwards. The root `install` is the DevPod callback, not host setup.

## Guides

| Topic | Guide |
| --- | --- |
| Interactive, parallel and isolated ways of working | [Workflow modes](docs/workflow-modes.md) |
| DevPod dotfiles and isolated workers | [DevPod workspaces](docs/devpod.md) |
| Bash, prompt, theme, shortcuts and Git defaults | [Shell](docs/shell.md) |
| WezTerm and the Windows side | [WSL](docs/wsl.md) |
| Editor keys, plugins and the Mise update workflow | [Neovim](docs/neovim.md) |
| `agent-worker` runs, host capacity and cleanup | [Parallel work](docs/parallel-work.md) |
| Goals that keep running until verified | [Autonomous goals](docs/autonomous-goals.md) |
| Branches and worktrees | [Git branch lifecycle](docs/git-branch-lifecycle.md) |
| Restricted remote worker transport | [Ciel worker](docs/ciel-worker.md) |
| Optional homelab MCP access | [Homelab MCP](docs/homelab-mcp.md) |

## Agents

The `project-scaffold` skill is available to Codex, Claude Code and Pi from
`~/.codex/skills`. Agents start every new repository with
`new-project DEST [copier options]`, which generates it from the latest
`devops-template` release. In any repository that defines a Mise `check` task, the
`agent-check` Stop hook for Claude Code and Codex runs `mise run check` before the
agent finishes a turn that changed files, and asks it to fix the root cause when the
check fails. It skips clean trees, trees that already passed and active autonomous
goals; set `AGENT_CHECK_HOOK=0` to turn it off.

Claude Code and Codex ask before they run homelab commands or read Vault secrets.
Workers started with full access skip Claude Code's prompts. An existing
`~/.codex/config.toml` is never changed, so remove older approvals there by hand.

### Plan a complex change

Discuss and research the idea in ChatGPT, save a draft `PLAN.md` in the
repository, then use `/skill:grill-me` to find missing decisions and sharpen its
acceptance criteria in a Pi session. Keep that planning work separate. Start a
fresh Codex session to implement the revised plan.

See [the example plan](docs/PLAN-example.md) and
[the autonomous goal workflow](docs/autonomous-goals.md).

## Develop these dotfiles

`mise run check` lints everything and runs every regression check, three at a time
(`CHECK_JOBS` changes that). GitHub Actions runs the same command for pushes and pull
requests.

Downloads are pinned with checksums in `.chezmoiexternals` and `mise.lock`. To update
Mise, ble.sh or the LazyVim starter, change the version or commit and its SHA-256
together. The Codex, Claude Code, Pi and Herdr installers always fetch the current
release, because those tools update themselves.

`old-setup` and the `archive_*` files keep the earlier symlink-based setup.
