-- cc-wez: Claude Code session status for WezTerm.
--
-- Reads per-pane state files written by `cc-wez hook` (a Claude Code hook) and
-- shows it as tab-title icons, right-status counts, toasts, and a fuzzy picker.

local wezterm = require 'wezterm'
local act = wezterm.action

local M = {}

local is_windows = wezterm.target_triple:find('windows', 1, true) ~= nil

local STATES = {
  needs_input = { icon = '⚠', color = '#f9a825', rank = 1, label = 'needs input' },
  error = { icon = '✗', color = '#e53935', rank = 2, label = 'error' },
  working = { icon = '●', color = '#42a5f5', rank = 3, label = 'working' },
  done = { icon = '✓', color = '#66bb6a', rank = 4, label = 'done' },
  idle = { icon = '○', color = '#9e9e9e', rank = 5, label = 'idle' },
}
local UNKNOWN = { icon = '?', color = '#9e9e9e', rank = 6, label = 'unknown' }

local function state_info(name)
  return STATES[name] or UNKNOWN
end

local defaults = {
  state_dir = wezterm.home_dir .. '/.local/state/cc-wez/panes',
  -- Windows keeps Win-key combinations for itself
  key = { key = 'J', mods = is_windows and 'CTRL|ALT' or 'CMD|SHIFT' },
  main_key = { key = 'M', mods = is_windows and 'CTRL|ALT' or 'CMD|SHIFT' },
  main_tab_title = 'Main',
  notify = true,
  -- Background of tabs whose Claude session is working; false to disable.
  -- (Use false, not nil, to turn options off: nil keys are indistinguishable
  -- from absent ones, so the default would win.)
  working_bg = '#2e7d32',
  status_update_interval = 1000,
}

local opts = defaults

-- pane id (string) -> state record. Refreshed on every update-status tick and
-- only read elsewhere, so format-tab-title never touches the filesystem.
local cache = {}
-- pane id (string) -> last state seen, for toast-on-transition.
local last_states = {}

local function sessions()
  return cache
end

local function read_file(path)
  local f = io.open(path, 'r')
  if not f then
    return nil
  end
  local content = f:read 'a'
  f:close()
  return content
end

local function is_claude_process(pane)
  if is_windows then
    -- WezTerm guesses the foreground process from the newest child there, which is
    -- often a tool or MCP server that claude started. Trust the state file.
    return true
  end
  local ok, name = pcall(function()
    return pane:get_foreground_process_name()
  end)
  if not ok or not name then
    -- Unknown (e.g. remote mux pane): trust the state file.
    return true
  end
  -- Native installs exec ~/.local/share/claude/versions/<ver>; npm installs exec node.
  return name:find('claude', 1, true) ~= nil or name:match '/node$' ~= nil
end

-- Read every state file, keep only those whose pane is alive and still running
-- claude (or mid-turn), and return a table keyed by pane id as a string.
local function scan()
  local ok, entries = pcall(wezterm.read_dir, opts.state_dir)
  if not ok then
    return {}
  end
  local result = {}
  for _, path in ipairs(entries) do
    local id = path:match '[/\\](%d+)%.json$'
    if id then
      local content = read_file(path)
      local parsed_ok, rec = pcall(wezterm.json_parse, content or '')
      if parsed_ok and type(rec) == 'table' then
        local pane = wezterm.mux.get_pane(tonumber(id))
        if pane and (rec.state == 'working' or is_claude_process(pane)) then
          rec.pane_id = tonumber(id)
          result[id] = rec
        end
      end
    end
  end
  return result
end

local function now_ms()
  return os.time() * 1000
end

local function age(ms)
  if type(ms) ~= 'number' then
    return ''
  end
  local secs = math.max(0, math.floor((now_ms() - ms) / 1000))
  if secs < 60 then
    return secs .. 's'
  elseif secs < 3600 then
    return math.floor(secs / 60) .. 'm'
  end
  return string.format('%dh%02dm', math.floor(secs / 3600), math.floor((secs % 3600) / 60))
end

-- Truncate/pad to exactly `width` display columns (UTF-8 and wide-char safe).
local function fit(text, width)
  text = wezterm.truncate_right(text or '', width)
  return text .. string.rep(' ', width - wezterm.column_width(text))
end

local function basename(path)
  if type(path) ~= 'string' then
    return ''
  end
  return path:match '([^/\\]+)[/\\]?$' or path
end

-- The most urgent session state among the given pane ids, or nil.
local function tab_state(pane_ids)
  local best
  local all = sessions()
  for _, id in ipairs(pane_ids) do
    local rec = all[tostring(id)]
    if rec and (not best or state_info(rec.state).rank < state_info(best).rank) then
      best = rec.state
    end
  end
  return best
end

local function notify(window, rec)
  local title = rec.title or basename(rec.cwd)
  local body
  if rec.state == 'needs_input' then
    body = rec.message or 'Needs your input'
  else
    body = 'Finished' .. (rec.last_prompt and (': ' .. rec.last_prompt) or '')
  end
  window:toast_notification('Claude · ' .. title, body, nil, 6000)
end

local function on_update_status(window, pane)
  local current = scan()
  cache = current

  -- Toast on transitions into needs_input/done for panes you aren't looking at.
  -- update-status fires per window; updating last_states as soon as a change
  -- is seen means each transition toasts once, whichever window sees it first.
  local active_id = tostring(pane:pane_id())
  for id, rec in pairs(current) do
    local prev = last_states[id]
    last_states[id] = rec.state
    local changed = prev ~= nil and prev ~= rec.state
    if opts.notify and changed and id ~= active_id and (rec.state == 'needs_input' or rec.state == 'done') then
      notify(window, rec)
    end
  end
  for id in pairs(last_states) do
    if not current[id] then
      last_states[id] = nil
    end
  end

  local counts = {}
  for _, rec in pairs(current) do
    counts[rec.state] = (counts[rec.state] or 0) + 1
  end
  local cells = {}
  for _, name in ipairs { 'needs_input', 'error', 'working', 'done', 'idle' } do
    if counts[name] then
      local info = STATES[name]
      table.insert(cells, { Foreground = { Color = info.color } })
      table.insert(cells, { Text = ' ' .. info.icon .. ' ' .. counts[name] .. ' ' })
    end
  end
  window:set_right_status(wezterm.format(cells))
end

local function on_format_tab_title(tab, _tabs, _panes, _config, _hover, max_width)
  local title = tab.tab_title
  if not title or #title == 0 then
    title = tab.active_pane.title
  end
  local ids = {}
  for _, p in ipairs(tab.panes) do
    table.insert(ids, p.pane_id)
  end
  local st = tab_state(ids)
  local prefix = ' ' .. (tab.tab_index + 1) .. ': '
  if not st then
    return wezterm.truncate_right(prefix .. title .. ' ', max_width)
  end
  local info = state_info(st)
  -- prefix + icon + space + title + trailing space
  local room = math.max(1, max_width - wezterm.column_width(prefix) - wezterm.column_width(info.icon) - 2)
  if st == 'working' and opts.working_bg then
    return {
      { Background = { Color = opts.working_bg } },
      { Foreground = { Color = '#ffffff' } },
      { Text = prefix .. info.icon .. ' ' .. wezterm.truncate_right(title, room) .. ' ' },
    }
  end
  return {
    { Text = prefix },
    { Foreground = { Color = info.color } },
    { Text = info.icon },
    'ResetAttributes',
    { Text = ' ' .. wezterm.truncate_right(title, room) .. ' ' },
  }
end

local function find_tab_index(pane_id)
  local pane = wezterm.mux.get_pane(pane_id)
  if not pane then
    return nil
  end
  local tab = pane:tab()
  if not tab then
    return nil
  end
  for _, info in ipairs(tab:window():tabs_with_info()) do
    if info.tab:tab_id() == tab:tab_id() then
      return info.index + 1
    end
  end
end

local function picker_choices()
  local list = {}
  for _, rec in pairs(sessions()) do
    table.insert(list, rec)
  end
  table.sort(list, function(a, b)
    local ra, rb = state_info(a.state).rank, state_info(b.state).rank
    if ra ~= rb then
      return ra < rb
    end
    return (a.state_since or 0) < (b.state_since or 0)
  end)

  local choices = {}
  for _, rec in ipairs(list) do
    local info = state_info(rec.state)
    local idx = find_tab_index(rec.pane_id)
    local name = rec.title or basename(rec.cwd)
    local detail = rec.message or rec.last_prompt or ''
    local label = wezterm.format {
      { Foreground = { Color = info.color } },
      { Text = string.format('%s %-11s', info.icon, info.label) },
      'ResetAttributes',
      { Text = string.format(' %5s  tab %-3s %s  ', age(rec.state_since), idx or '?', fit(name, 24)) },
      { Attribute = { Italic = true } },
      { Text = detail },
    }
    table.insert(choices, { id = tostring(rec.pane_id), label = label })
  end
  return choices
end

local function activate_pane(window, pane_id)
  local pane = wezterm.mux.get_pane(pane_id)
  if not pane then
    window:toast_notification('cc-wez', 'Pane ' .. pane_id .. ' no longer exists', nil, 3000)
    return
  end
  local tab = pane:tab()
  if tab then
    tab:activate()
  end
  pane:activate()
end

local function show_picker(window, pane)
  local choices = picker_choices()
  if #choices == 0 then
    window:toast_notification('cc-wez', 'No Claude sessions tracked', nil, 3000)
    return
  end
  window:perform_action(
    act.InputSelector {
      title = 'Claude sessions',
      fuzzy = true,
      fuzzy_description = 'Claude session: ',
      choices = choices,
      action = wezterm.action_callback(function(win, _, id)
        if id then
          activate_pane(win, tonumber(id))
        end
      end),
    },
    pane
  )
end

local function activate_main_tab(window, _pane)
  for _, tab in ipairs(window:mux_window():tabs()) do
    if tab:get_title() == opts.main_tab_title then
      tab:activate()
      return
    end
  end
  window:toast_notification('cc-wez', 'No tab titled "' .. opts.main_tab_title .. '"', nil, 3000)
end

local function append_keys(config, keys)
  config.keys = config.keys or {}
  for _, k in ipairs(keys) do
    table.insert(config.keys, k)
  end
end

function M.apply_to_config(config, user_opts)
  opts = {}
  for k, v in pairs(defaults) do
    opts[k] = v
  end
  for k, v in pairs(user_opts or {}) do
    opts[k] = v
  end

  config.status_update_interval = opts.status_update_interval

  wezterm.on('update-status', on_update_status)
  wezterm.on('format-tab-title', on_format_tab_title)

  if opts.main_tab_title then
    wezterm.on('gui-startup', function(cmd)
      local tab, _, _ = wezterm.mux.spawn_window(cmd or {})
      tab:set_title(opts.main_tab_title)
    end)
  end

  local keys = {}
  if opts.key then
    table.insert(keys, { key = opts.key.key, mods = opts.key.mods, action = wezterm.action_callback(show_picker) })
  end
  if opts.main_key then
    table.insert(
      keys,
      { key = opts.main_key.key, mods = opts.main_key.mods, action = wezterm.action_callback(activate_main_tab) }
    )
  end
  append_keys(config, keys)
end

-- Exposed for tests and for users composing their own UI.
M._scan = scan
M._picker_choices = picker_choices

return M
