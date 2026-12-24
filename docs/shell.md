# Shell, theme, and typography

The shared CLI palette is Gruvbox Material Dark Hard: it is reflected in the
Starship prompt, Bash syntax colors, Neovim, Yazi, tmux status bar, Alacritty,
and matching desktop UI themes. A fresh Codex config receives the matching
theme; existing Codex runtime configuration is preserved. Fedora Sway installs
and selects `IoskeleyMonoTerm Nerd Font Mono` for supported desktop
applications; remote terminal font rendering comes from the local terminal
client.

Bash uses ble.sh for interactive editing and completion, including syntax
highlighting, suggestions, and the navigable menu; Starship owns the prompt and
uses a portable ASCII `>` alongside the current branch. `cat`
uses `bat` and the `ls` family uses `lsd` when those Mise tools are installed.
Git status appears as colored symbols when relevant: `+` staged, `~` modified,
`?` untracked, `⇡` ahead, `⇣` behind, and `⇕` diverged. Register native Bash
providers in `~/.config/bash/completions/init`; their generated scripts are
cached by executable path and modification time, then loaded on explicit Tab.
Automatic suggestions have no intentional delay and avoid these CLI lookups.
DevPod workspace and Herdr session lists are cached for 30 seconds.

On Bash 5+ with ble.sh, `~/.config/bash/starship` uses the editor's hooks and
Bash's clock to render Starship once per prompt, without separate timer or
unused right-prompt processes. This integration matches the left-only prompt
in `starship.toml`; use upstream `starship init bash` if adding a right prompt
or jobs module. Upstream initialization remains the fallback without ble.sh or
the Bash clock. Remote identity is exported once per shell instead of running
shell commands on every prompt. ble.sh attaches at the first prompt and batches
palette setup; its editing, highlighting, and completion features remain enabled.

Measure actual interactive startup with `tests/benchmark-bash-startup --samples 5`;
add `--tmux` to include an isolated tmux server/client. The benchmark reports
first visible prompt, first command execution from launch, and steady prompt
round trips separately. It does not measure Alacritty's GUI startup. Open a new
terminal or run `exec bash` after applying startup changes.

At an idle prompt, Ctrl+C cancels the current line in both vi editing modes. The
`k` alias retains kubectl completion, Fabric pattern aliases are generated from
installed pattern names, and `yt` requests a video transcript. At interactive
Bash startup, a lightweight cat-only banner appears once per tmux session. It
does not display a system summary or gather system information. Color falls
back to plain text when `NO_COLOR` is set or the terminal does not support
color. The banner works in Bash terminals on Fedora and RHEL-family Linux, and
on Windows through WSL or Git Bash; this describes banner support and does not
claim full native Windows dotfiles provisioning. Tmux uses the matching status
colors and enables terminal clipboard forwarding where the client supports it;
detach with the usual `Ctrl-b`, then `d`.

## Shortcuts and sessions

- `repos`, `dot` and `cdzk` open the shared repositories, these dotfiles and the
  Zettelkasten (`~/jd/20-29-code/repos/private/zettelkasten`). `dot` uses chezmoi's source
  when there is no working checkout. Set `DOTFILES` or `ZETTELKASTEN` to use other folders.
- The first Alacritty or WezTerm window opens or resumes the tmux session `main`. While
  `main` is on screen, further windows and tabs get their own session. Herdr panes do not
  start tmux.
- Shells without an inherited SSH agent share one agent on a fixed socket.
- Git defaults live in `dot_config/git/config`; your identity and any overrides stay in
  `~/.gitconfig`. Diffs use `delta` when it is installed, otherwise `less`.
