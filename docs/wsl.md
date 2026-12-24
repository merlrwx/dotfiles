# WSL

Under WSL the default profile is `cli`, even on Fedora, because Windows owns
the desktop. A host that already chose a profile keeps it: run `chezmoi init
--prompt` to choose again.

`chezmoi apply` inside WSL also sets up the Windows side:

- **WezTerm:** `assets/wsl/wezterm.lua` is copied to `%USERPROFILE%\.wezterm.lua`
  and opens the distribution it was applied from. Copy and paste work as in
  Windows Terminal: Ctrl+V and right-click paste, and Ctrl+C and right-click
  copy a selection. Ctrl+C with nothing selected still interrupts, and vim's
  block selection moves to Ctrl+Q. WezTerm starts tmux, which takes the
  mouse: dragging copies when you release the button, and Shift+right-click pastes.
  Hold Shift in Herdr or vim too when they have the mouse.
- **Font:** IoskeleyMono Nerd Font is installed for the Windows user if missing.
- **`.wslconfig`:** gets `networkingMode=mirrored`, so `localhost` works both
  ways (Windows 11 22H2 or later). Other settings are kept and the old file is
  backed up. Run `wsl --shutdown` in PowerShell to apply it; that stops every
  running WSL distribution.
- **Downloads:** `~/Downloads` links to the Windows Downloads folder unless it
  is already a real folder.

Changed files on Windows are backed up as `*.bak` next to them. Edit the copies
in this repository, not the ones on Windows, which the next apply replaces.

Interactive Bash drops the Windows folders WSL appends to `PATH`, because
searching them slows every command lookup. Run any other Windows program by its
`/mnt/c/...` path. `pbcopy` and `pbpaste` use the Windows clipboard (and
Wayland or X11 elsewhere), Neovim's `+` register uses them, and `open` opens
files, folders and URLs in Windows. `BROWSER` points at `open` unless the host
already set one.
