-- WezTerm on Windows, opening the WSL distribution these dotfiles run in.
-- chezmoi copies this to %USERPROFILE%\.wezterm.lua from WSL; edit the copy in
-- the dotfiles (assets/wsl/wezterm.lua), not the one on Windows.
local wezterm = require 'wezterm'
local act = wezterm.action
local config = wezterm.config_builder()

-- chezmoi fills in the distribution it was applied from; WezTerm then opens it
-- as a WSL domain, so new tabs and panes start in the current folder.
local distribution = '@WSL_DISTRO_NAME@'
if distribution ~= '' and not distribution:find('@', 1, true) then
  config.default_domain = 'WSL:' .. distribution
else
  config.default_prog = { 'wsl.exe', '--cd', '~' }
end

config.font = wezterm.font_with_fallback({
  'IoskeleyMonoTerm Nerd Font Mono',
  'Cascadia Mono',
  'Consolas',
})
config.font_size = 12
config.audible_bell = 'Disabled'
config.hide_tab_bar_if_only_one_tab = true
config.window_padding = { left = 8, right = 8, top = 4, bottom = 4 }

-- Gruvbox Material dark, hard contrast, matching Alacritty on the desktop.
config.colors = {
  foreground = '#d4be98',
  background = '#1d2021',
  cursor_bg = '#d8a657',
  cursor_fg = '#1d2021',
  cursor_border = '#d8a657',
  selection_fg = '#d4be98',
  selection_bg = '#504945',
  ansi = { '#32302f', '#ea6962', '#a9b665', '#d8a657', '#7daea3', '#d3869b', '#89b482', '#d4be98' },
  brights = { '#928374', '#ea6962', '#a9b665', '#d8a657', '#7daea3', '#d3869b', '#89b482', '#ddc7a1' },
}

-- Copy and paste the way Windows Terminal does. Ctrl+C copies when text is
-- selected and otherwise interrupts as usual; Ctrl+V pastes, so vim's block
-- selection is Ctrl+Q instead. Ctrl+Shift+C/V and Shift+Insert still work.
config.keys = {
  {
    key = 'c',
    mods = 'CTRL',
    action = wezterm.action_callback(function(window, pane)
      if window:get_selection_text_for_pane(pane) ~= '' then
        window:perform_action(act.CopyTo 'Clipboard', pane)
        window:perform_action(act.ClearSelection, pane)
      else
        window:perform_action(act.SendKey { key = 'c', mods = 'CTRL' }, pane)
      end
    end),
  },
  { key = 'v', mods = 'CTRL', action = act.PasteFrom 'Clipboard' },
}

-- Right-click copies the selection if there is one, otherwise pastes. In tmux,
-- Herdr or vim with the mouse on, hold Shift to reach WezTerm.
config.mouse_bindings = {
  {
    event = { Down = { streak = 1, button = 'Right' } },
    mods = 'NONE',
    action = wezterm.action_callback(function(window, pane)
      if window:get_selection_text_for_pane(pane) ~= '' then
        window:perform_action(act.CopyTo 'Clipboard', pane)
        window:perform_action(act.ClearSelection, pane)
      else
        window:perform_action(act.PasteFrom 'Clipboard', pane)
      end
    end),
  },
}

return config
