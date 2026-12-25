-- Zettelkasten keys. Only jobs that take several steps get a key here;
-- finding, searching and following links use the LazyVim defaults.
-- The how-to lives in the vault: "Neovim Workflow.md".

local M = {}

M.root = vim.fs.normalize(vim.env.ZETTELKASTEN or "~/jd/20-29-code/repos/private/zettelkasten")

-- Label, folder, template: the note types in "Zettelkasten Lifecycle.md".
local note_types = {
    { "Input: course lesson", "Input/Courses", "Input.md" },
    { "Input: video", "Input/Videos", "Input.md" },
    { "Input: article", "Input/Articles", "Input.md" },
    { "Input: book", "Input/Books", "Input.md" },
    { "Input: documentation", "Input/Docs", "Input.md" },
    { "Input: podcast", "Input/Podcasts", "Input.md" },
    { "Input: conversation", "Input/Conversations", "Input.md" },
    { "Inbox: rough idea", "Inbox", "Inbox.md" },
    { "Zettel: one finished idea", "Zettelkasten", "Zettelkasten.md" },
    { "Structure note: links ideas together", "Zettelkasten", "Structure Note.md" },
    { "Output: draft to share", "Output", "Output.md" },
}

local function notify(message, level)
    vim.notify(message, level or vim.log.levels.INFO, { title = "Zettelkasten" })
end

-- Fill in the few Templater tags the vault templates use, so Obsidian and
-- Neovim share the same templates.
function M.render(template, title, now)
    local today = os.date("*t", now)
    local function day(offset)
        local noon = { year = today.year, month = today.month, day = today.day + offset, hour = 12 }
        return os.date("%Y-%m-%d", os.time(noon))
    end
    local values = {
        ["tp.date.yesterday()"] = day(-1),
        ["tp.date.tomorrow()"] = day(1),
        ['tp.date.now("YYYY-MM-DD")'] = day(0),
        ['tp.date.now("gggg-[W]ww")'] = os.date("%G-W%V", now),
        ['tp.date.now("YYYYMMDDHHmm")'] = os.date("%Y%m%d%H%M", now),
        ["tp.file.title"] = title,
    }
    return (template:gsub("<%%%s*(.-)%s*%%>", function(tag)
        return values[(tag:gsub("%s+%(", "("))]
    end))
end

-- Open a note, creating it from its template only when it does not exist.
function M.open(relative, template)
    local path = vim.fs.joinpath(M.root, relative)
    if not vim.uv.fs_stat(path) then
        local source = io.open(vim.fs.joinpath(M.root, "Templates", template))
        if not source then
            return notify("Missing template: " .. template, vim.log.levels.ERROR)
        end
        local text = M.render(source:read("*a"), vim.fn.fnamemodify(path, ":t:r"), os.time())
        source:close()
        vim.fn.mkdir(vim.fs.dirname(path), "p")
        local note = assert(io.open(path, "w"))
        note:write(text)
        note:close()
    end
    vim.cmd.edit(vim.fn.fnameescape(path))
end

function M.today()
    M.open("Periodic Notes/Daily/" .. os.date("%Y-%m-%d") .. ".md", "daily.md")
end

function M.week()
    M.open("Periodic Notes/Weekly/" .. os.date("%G-W%V") .. ".md", "weekly.md")
end

function M.month()
    M.open("Periodic Notes/Monthly/" .. os.date("%Y-%m") .. ".md", "monthly.md")
end

local function ask_title(kind)
    vim.ui.input({ prompt = "Note title: " }, function(title)
        title = vim.trim(title or "")
        if title == "" then
            return
        end
        if title:find('[/\\:*?"<>|#^%[%]]') then
            return notify('A title cannot contain / \\ : * ? " < > | # ^ [ ]', vim.log.levels.ERROR)
        end
        M.open(kind[2] .. "/" .. title .. ".md", kind[3])
    end)
end

function M.new()
    vim.ui.select(note_types, {
        prompt = "Note type",
        format_item = function(item)
            return item[1]
        end,
    }, function(kind)
        if kind then
            -- The closing picker leaves insert mode. Ask after that, or the
            -- first letters of the title run as normal-mode commands.
            vim.defer_fn(function()
                ask_title(kind)
            end, 50)
        end
    end)
end

-- Save, commit, pull, push. A conflict undoes the pull and keeps the commit,
-- so the notes are never left half merged.
function M.sync()
    vim.cmd("silent! wall")
    local function git(...)
        local result = vim.system({ "git", ... }, {
            cwd = M.root,
            text = true,
            timeout = 60000,
            env = { GIT_TERMINAL_PROMPT = "0", GIT_EDITOR = "true" },
        }):wait()
        return result.code == 0, vim.trim((result.stdout or "") .. (result.stderr or ""))
    end
    local function fail(step, output)
        notify(step .. "\n" .. output, vim.log.levels.ERROR)
        return false
    end

    local ok, output = git("status", "--porcelain")
    if not ok then
        return fail("Could not read the vault's Git status.", output)
    end
    if output ~= "" then
        ok, output = git("add", "--all")
        if ok then
            ok, output = git("commit", "--message", "vault: notes " .. os.date("%Y-%m-%d %H:%M"))
        end
        if not ok then
            return fail("Commit failed. Nothing was pulled or pushed.", output)
        end
    end
    ok, output = git("pull", "--rebase")
    if not ok then
        git("rebase", "--abort")
        return fail("Pull failed. Your notes are committed on this machine only.", output)
    end
    vim.cmd("checktime")
    ok, output = git("push")
    if not ok then
        return fail("Push failed. Your notes are committed on this machine only.", output)
    end
    notify("Vault synced")
    return true
end

function M.setup()
    if not vim.uv.fs_stat(M.root) then
        return
    end

    vim.keymap.set("n", "<leader>zd", M.today, { desc = "Today's note" })
    vim.keymap.set("n", "<leader>zw", M.week, { desc = "This week's note" })
    vim.keymap.set("n", "<leader>zm", M.month, { desc = "This month's note" })
    vim.keymap.set("n", "<leader>zn", M.new, { desc = "New note (choose type)" })
    vim.keymap.set("n", "<leader>zs", M.sync, { desc = "Sync (commit, pull, push)" })

    -- Notes are prose: no lint warnings, no spelling underlines, and no
    -- formatter rewriting them on save. Other repositories keep all three.
    vim.api.nvim_create_autocmd("BufWinEnter", {
        group = vim.api.nvim_create_augroup("zettelkasten", { clear = true }),
        pattern = "*.md",
        callback = function(event)
            local file = vim.uv.fs_realpath(event.match) or event.match
            local root = vim.uv.fs_realpath(M.root) or M.root
            if not vim.startswith(file, root .. "/") then
                return
            end
            vim.diagnostic.enable(false, { bufnr = event.buf })
            vim.b[event.buf].autoformat = false
            vim.opt_local.spell = false
            vim.opt_local.wrap = true
            vim.opt_local.linebreak = true
        end,
    })
end

return M
