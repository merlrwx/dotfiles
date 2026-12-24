# Workflow modes

Use the same portable baseline on a laptop, at work, or on the home agentbox.
The host owns normal developer credentials. DevPod forwards supported Git,
SSH-agent, and Docker credentials to workspaces. Codex and Pi sign in separately
inside a workspace; host agent auth is never copied there. Regular project work
does not require homelab MCP.

```mermaid
flowchart LR
  subgraph host["Laptop or agentbox — portable host"]
    herdr["Herdr sessions"]
    credentials["Host credentials<br/>Git · SSH agent · Docker registry"]
    devpod["DevPod CLI"]
    checkout["Interactive host checkout"]
    coordinator["Coordinator Codex or Pi<br/>host sign-in"]
    workers["Herdr Git worktrees<br/>up to three workers"]
    workeragents["Codex or Pi workers<br/>host sign-in"]
    connect["Herdr pane:<br/>devpod ssh task"]
    herdr --> checkout --> coordinator --> workers --> workeragents
    herdr --> connect
    devpod --> connect
  end

  subgraph workspace["Optional isolated project workspace"]
    project["Project .devcontainer<br/>+ lightweight personal dotfiles"]
    worktree["One dedicated Git worktree<br/>per worker"]
    worker["Codex or Pi<br/>separate workspace sign-in"]
    project --> worktree --> worker
  end

  connect --> project
  credentials -.-> coordinator
  credentials -.-> workeragents
  credentials -. "DevPod forwarding where supported" .-> project
  mcp["Optional homelab MCP\nfor homelab/API work"] -.-> coordinator
```

**Interactive mode:** run an agent on the host in Herdr. Use the host checkout
and its normal credentials; start DevPod only when the project's tools require
its DevContainer.

**Herdr parallel mode:** when you ask a coordinator to delegate (Claude Code may
delegate independent work on its own), the
`parallel-work` skill can launch up to three named workers in separate Git
worktrees. `agent-worker` prepares one autonomous goal per worktree, starts
Codex, Pi, or Claude Code on Sonnet through Herdr, and records run metadata under
`~/.local/state/agent-runs/`. The coordinator reviews each verifier result,
collects its patch, integrates it, and then starts dependent phases. Workers do
not delegate recursively. See [parallel work](parallel-work.md) for the
three modes, boundaries, and recovery steps, and [Git branches and worktrees](git-branch-lifecycle.md)
for branch integration and cleanup. Coordination stays with the active agent;
there is no background scheduler.

The coordinator can also start in a parent folder containing several repositories.
Use `agent-worker discover` to select repositories and `plan`/`launch` to queue a
shared run. The parent needs no Git repository or `.agent` folder. Worker folders
stay under Herdr's configured central root (normally `~/.herdr/worktrees`), with
unique repository/run/task paths. See the [organization example](parallel-work.md#organization-run-from-a-parent-folder).

From a coordinator already running in Herdr, a request can look like this:

```text
$autonomous-goal Implement PLAN.md. Use parallel-work isolated mode for the
independent phases, start with two workers, and keep all changes local. You may
make local integration commits to unblock dependent phases; do not push or deploy.
```

The commit sentence is needed only when dependent work must start from a
verified integration commit. Without that authority, the coordinator keeps
dependent phases pending. Herdr worktree and agent CLI details are handled by
the installed Herdr skill.

**Isolated workers in DevPod (optional):** create a DevPod workspace with a
unique ID per task, then a dedicated Git worktree inside it. This remains useful
when a project needs DevContainer tools or workspace-level isolation. Homelab
MCP is available only when separately configured and reachable; it is not
needed for portable Git or project work.

For the regular host flow, open a Herdr session and start Codex in its pane:

```bash
herdr --session codex
# In the Herdr pane:
codex
```

The Bash wrapper starts interactive Codex sessions without the shared
background daemon. This avoids feature-setting conflicts between CLI sessions
and other Codex clients; management commands such as `codex mcp` keep their
normal behavior. Resume preserves the caller's permission flags; it does not
automatically add `--yolo`. Use `agent-worker resume` for a managed worker so
its recorded policy is reused. Filesystem access never grants push or deployment
authority by itself.

Pi can use its own session too:

```bash
herdr --session pi
# In the Herdr pane:
pi
```

Pi executes tools with the permissions of the account that started it and does
not need a `--yolo` flag. Project trust controls loading project resources; it
does not grant additional operating-system permissions. Invoke skills explicitly
with `/skill:grill-me` or `/skill:herdr`. The Herdr skill requires a Herdr pane.
Bash enables Node's system certificate store so Pi can trust locally installed
homelab certificate authorities.

Both profiles include Git, SSH, curl, jq, mise, editors, terminal tools,
GitHub/GitLab CLIs, kubectl, Helm, Flux, Docker, DevPod, Codex, Pi, and Herdr.
Herdr manages host sessions and visibility. Repository DevContainer
instructions and `mise` tasks take precedence when available.
