local function executable(name)
    return vim.fn.executable(name) == 1
end

local function is_wsl()
    local path = "/proc/sys/kernel/osrelease"
    if vim.fn.filereadable(path) == 0 then
        return false
    end

    local release = table.concat(vim.fn.readfile(path), "\n")
    return release:lower():find("microsoft", 1, true) ~= nil
end

local function has_native_clipboard()
    if vim.env.WAYLAND_DISPLAY and vim.env.WAYLAND_DISPLAY ~= ""
        and executable("wl-copy") and executable("wl-paste") then
        return true
    end

    return vim.env.DISPLAY ~= nil and vim.env.DISPLAY ~= ""
        and (executable("xclip") or executable("xsel"))
end

-- pbcopy and pbpaste reach the Windows clipboard by full path, so this works
-- with the Windows folders left out of PATH, and they convert to UTF-16 so
-- text beyond ASCII survives the copy.
local pbcopy = vim.fn.expand("~/.local/bin/pbcopy")
local pbpaste = vim.fn.expand("~/.local/bin/pbpaste")
if is_wsl() and executable(pbcopy) and executable(pbpaste) then
    vim.g.clipboard = {
        name = "WslClipboard",
        copy = { ["+"] = pbcopy, ["*"] = pbcopy },
        paste = { ["+"] = pbpaste, ["*"] = pbpaste },
        cache_enabled = 0,
    }
elseif (
    vim.env.REMOTE_CONTAINERS ~= nil
    or vim.env.DEVPOD ~= nil
    or vim.env.SSH_TTY ~= nil
    or vim.env.SSH_CONNECTION ~= nil
) and not has_native_clipboard() then
    -- Remote terminals can write to the host clipboard via OSC 52 even when
    -- the container has no X11/Wayland server or clipboard executable.
    vim.g.clipboard = "osc52"
end
