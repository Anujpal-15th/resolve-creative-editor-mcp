-- resolve_bridge.lua: runs INSIDE DaVinci Resolve. Start it from Workspace > Console (Lua tab) with
--   Resolve 21.2 and newer:  fusion:RunScript(os.getenv("USERPROFILE").."\\resolve-claude-bridge\\resolve_bridge.lua")
--   Resolve 21.1 and older:  dofile(os.getenv("USERPROFILE").."\\resolve-claude-bridge\\resolve_bridge.lua")
-- mcp_server.py writes request.lua into %USERPROFILE%\resolve-claude-bridge\;
-- this loop runs it against a fixed allowlist of Resolve operations.
-- MCP callers can only name an operation from that list. The folder itself is trusted, though: request.lua and this
-- script are Lua files that Resolve runs, so anyone who can write there can run code in Resolve. Keep it private.
-- Run it again to restart; the old loop stops by itself.
--
-- Two transports, picked at run time from what this Resolve build still allows:
-- * 21.1 and older: requests are read with loadfile; the reply is stored as
--   `claude_bridge_res = "<id>:<hex json>"` via fusion:SetData + fusion:SavePrefs() in Fusion.prefs.
-- * 21.2 (free) removed loadfile, dofile, io and fusion:SavePrefs. Requests are read with fusion:RunScript
--   (request.lua stores its JSON with fusion:SetData), and the reply is written into the Comments metadata
--   of a 16x16 token clip in a "Claude Bridge" media-pool bin, then exported with MediaPool:ExportMetadata
--   to reply.csv, which mcp_server.py reads. The token clip is the only thing this transport changes.
-- An empty payload ("<id>:") is the ack that tells mcp_server.py the bridge is alive.
-- ponytail: writes the reply file twice per request; fine for interactive use, not for high call rates.

-- Not under AppData: the Claude desktop app is MSIX-packaged, so its writes to AppData\Local get redirected
-- into its private package folder where Resolve cannot see them.
local DIR = BRIDGE_DIR or (os.getenv("USERPROFILE") .. "\\resolve-claude-bridge\\")
local REQ = DIR .. "request.lua"
local fu = fusion or fu or (resolve or Resolve()):Fusion()

local REPLY_CSV = DIR .. "reply.csv"
local TOKEN_FILE = DIR .. "bridge_token.png"  -- written by mcp_server.py; Lua here cannot write files
local TOKEN_BIN = "Claude Bridge"
local USE_PREFS = fu.SavePrefs ~= nil  -- 21.1 and older

local function log(msg) print("resolve_bridge: " .. tostring(msg)) end

local function readreq()
  if loadfile then  -- 21.1 and older
    local chunk = loadfile(REQ)  -- nil when missing
    if not chunk then return nil end
    local ok, s = pcall(chunk)
    if ok and type(s) == "string" and s ~= "" then return s end
    return nil
  end
  -- 21.2+: run request.lua, which hands its JSON over with fusion:SetData. Ids filter out stale values.
  if bmd and bmd.fileexists then
    local ok, exists = pcall(bmd.fileexists, REQ)
    if ok and not exists then return nil end
  end
  pcall(fu.RunScript, fu, REQ)
  local s = fu:GetData("claude_bridge_req")
  if type(s) == "string" and s ~= "" then return s end
  return nil
end

-- 21.2+: find or create the token clip that carries replies.
local function token_clip()
  local res = resolve or Resolve()
  local proj = res and res:GetProjectManager():GetCurrentProject()
  if not proj then return nil, nil, "no project is open in Resolve" end
  local mp = proj:GetMediaPool()
  local root = mp:GetRootFolder()
  local bin
  for _, f in ipairs(root:GetSubFolderList() or {}) do
    if f:GetName() == TOKEN_BIN then bin = f break end
  end
  local prev = mp:GetCurrentFolder()
  if not bin then bin = mp:AddSubFolder(root, TOKEN_BIN) end
  if not bin then return nil, nil, "could not create the '" .. TOKEN_BIN .. "' bin" end
  local clip
  for _, c in ipairs(bin:GetClipList() or {}) do  -- never write into a clip the user put in this bin
    if c:GetName() == "bridge_token.png" then clip = c break end
  end
  if not clip then
    mp:SetCurrentFolder(bin)
    local got = mp:ImportMedia({ TOKEN_FILE })
    clip = got and got[1]
  end
  if prev then mp:SetCurrentFolder(prev) end
  if not clip then return nil, nil, "could not import " .. TOKEN_FILE end
  return mp, clip
end

local HEX = {}
for i = 0, 255 do HEX[string.char(i)] = string.format("%02x", i) end
local function hex(s) return (s:gsub(".", HEX)) end
local function reply(id, payload)
  local value = id .. ":" .. (payload and hex(payload) or "")
  local function write()
    if USE_PREFS then
      fu:SetData("claude_bridge_res", value)
      fu:SavePrefs()
      return
    end
    local mp, clip, why = token_clip()
    if not clip then error(why, 0) end
    if not clip:SetMetadata("Comments", value) then error("could not write the reply into the token clip", 0) end
    if not mp:ExportMetadata(REPLY_CSV, { clip }) then error("could not export " .. REPLY_CSV, 0) end
  end
  -- An error here must not end the bridge. Files can be briefly locked on Windows, so try again before giving up.
  local ok, err
  for _ = 1, 3 do
    ok, err = pcall(write)
    if ok then return true end
    if bmd and bmd.wait then bmd.wait(0.2) end
  end
  log("reply failed: " .. tostring(err))
  return false
end

local function main()
log("starting")
local resolve = resolve or Resolve()
if not resolve then error("no resolve object available to this script") end
local sleep = bmd.wait or function(s) local t = os.clock() + s while os.clock() < t do end end

-- ---------- minimal JSON ----------
local json = {}
do
  local function skip(s, i) return s:find("%S", i) or #s + 1 end
  local esc = { ['"'] = '"', ['\\'] = '\\', ['/'] = '/', b = '\b', f = '\f', n = '\n', r = '\r', t = '\t' }
  local function utf8char(cp)
    assert(cp and cp >= 0 and cp <= 0x10FFFF, "invalid unicode code point")
    if cp < 0x80 then
      return string.char(cp)
    elseif cp < 0x800 then
      return string.char(0xC0 + math.floor(cp / 64), 0x80 + cp % 64)
    elseif cp < 0x10000 then
      return string.char(0xE0 + math.floor(cp / 4096), 0x80 + math.floor(cp / 64) % 64, 0x80 + cp % 64)
    end
    return string.char(0xF0 + math.floor(cp / 262144),
      0x80 + math.floor(cp / 4096) % 64,
      0x80 + math.floor(cp / 64) % 64,
      0x80 + cp % 64)
  end
  local function read_hex4(s, i)
    local hex = s:sub(i, i + 3)
    assert(#hex == 4 and hex:match("^%x%x%x%x$"), "invalid unicode escape")
    return tonumber(hex, 16)
  end
  local function dstring(s, i)
    assert(s:sub(i, i) == '"', "expected string")
    local out, j = {}, i + 1
    while true do
      local c = s:sub(j, j)
      if c == '"' then return table.concat(out), j + 1 end
      assert(c ~= "", "unterminated string")
      if c == "\\" then
        local n = s:sub(j + 1, j + 1)
        if n == "u" then
          local cp = read_hex4(s, j + 2)
          j = j + 6
          if cp >= 0xD800 and cp <= 0xDBFF then
            assert(s:sub(j, j + 1) == "\\u", "missing low surrogate")
            local low = read_hex4(s, j + 2)
            assert(low >= 0xDC00 and low <= 0xDFFF, "invalid low surrogate")
            cp = 0x10000 + (cp - 0xD800) * 0x400 + (low - 0xDC00)
            j = j + 6
          else
            assert(not (cp >= 0xDC00 and cp <= 0xDFFF), "unexpected low surrogate")
          end
          out[#out + 1] = utf8char(cp)
        else
          out[#out + 1] = assert(esc[n], "bad escape")
          j = j + 2
        end
      else
        assert(string.byte(c) >= 0x20, "unescaped control character")
        out[#out + 1] = c
        j = j + 1
      end
    end
  end
  local function dvalue(s, i)
    i = skip(s, i)
    local c = s:sub(i, i)
    if c == "{" then
      local t = {}
      i = skip(s, i + 1)
      if s:sub(i, i) == "}" then return t, i + 1 end
      while true do
        local k
        k, i = dstring(s, skip(s, i))
        i = skip(s, i)
        assert(s:sub(i, i) == ":", "expected :")
        t[k], i = dvalue(s, i + 1)
        i = skip(s, i)
        c = s:sub(i, i)
        if c == "}" then return t, i + 1 end
        assert(c == ",", "expected ,")
        i = i + 1
      end
    elseif c == "[" then
      local t, n = {}, 0
      i = skip(s, i + 1)
      if s:sub(i, i) == "]" then return t, i + 1 end
      while true do
        n = n + 1
        t[n], i = dvalue(s, i)
        i = skip(s, i)
        c = s:sub(i, i)
        if c == "]" then return t, i + 1 end
        assert(c == ",", "expected ,")
        i = i + 1
      end
    elseif c == '"' then return dstring(s, i)
    elseif s:sub(i, i + 3) == "true" then return true, i + 4
    elseif s:sub(i, i + 4) == "false" then return false, i + 5
    elseif s:sub(i, i + 3) == "null" then return nil, i + 4
    else
      local num = s:match("^-?%d+%.?%d*[eE]?[-+]?%d*", i)
      assert(num and #num > 0, "bad json at " .. i)
      return tonumber(num), i + #num
    end
  end
  function json.decode(s) return (dvalue(s, 1)) end

  local function is_array(t)
    local n = 0
    for k in pairs(t) do
      if type(k) ~= "number" then return false end
      n = n + 1
    end
    return n == #t
  end
  function json.encode(v)
    local t = type(v)
    if v == nil then return "null"
    elseif t == "boolean" then return tostring(v)
    elseif t == "number" then
      if v ~= v or v == math.huge or v == -math.huge then return "null" end
      if v == math.floor(v) and math.abs(v) < 1e15 then return string.format("%d", v) end
      return string.format("%.17g", v)
    elseif t == "string" then
      return '"' .. (v:gsub('[%c"\\]', function(ch) return string.format("\\u%04x", ch:byte()) end)) .. '"'
    elseif t == "table" then
      local out = {}
      if next(v) == nil then return "[]" end
      if is_array(v) then
        for i = 1, #v do out[i] = json.encode(v[i]) end
        return "[" .. table.concat(out, ",") .. "]"
      end
      for k, val in pairs(v) do out[#out + 1] = json.encode(tostring(k)) .. ":" .. json.encode(val) end
      return "{" .. table.concat(out, ",") .. "}"
    end
    return json.encode(tostring(v)) -- Resolve objects etc.
  end
end

-- ---------- Resolve helpers ----------
-- Resolve lists carry extra non-index keys (e.g. __flags = <number>); keep only numeric keys, in order.
local function each(t)
  local keys, r = {}, {}
  if type(t) == "table" then for k in pairs(t) do if type(k) == "number" then keys[#keys + 1] = k end end end
  table.sort(keys)
  for _, k in ipairs(keys) do r[#r + 1] = t[k] end
  return r
end

-- Markers keyed by frame. String keys, or JSON would turn a lone marker at frame 1 into a list and lose its frame.
local function by_frame(t)
  local r = {}
  for k, v in pairs(t or {}) do if type(k) == "number" then r[string.format("%d", k)] = v end end
  return r
end

local function proj()
  local p = resolve:GetProjectManager():GetCurrentProject()
  if not p then error("No project open in Resolve", 0) end
  return p
end

local function tl()
  local t = proj():GetCurrentTimeline()
  if not t then error("No current timeline", 0) end
  return t
end

local function pool() return proj():GetMediaPool() end

local function all_clips(folder, out)
  out = out or {}
  folder = folder or pool():GetRootFolder()
  for _, c in ipairs(each(folder:GetClipList())) do out[#out + 1] = c end
  for _, f in ipairs(each(folder:GetSubFolderList())) do
    if f:GetName() ~= TOKEN_BIN then all_clips(f, out) end  -- skip the bridge's own token clip
  end
  return out
end

local function find_clip(ref)
  local by_id, by_name = {}, {}
  for _, c in ipairs(all_clips()) do
    if c:GetMediaId() == ref then by_id[#by_id + 1] = c end
    if c:GetName() == ref then by_name[#by_name + 1] = c end
  end
  local hit = (#by_id > 0) and by_id or by_name
  if #hit == 0 then error("clip not found: " .. tostring(ref), 0) end
  if #hit > 1 then error("ambiguous clip name " .. tostring(ref) .. "; use its id", 0) end
  return hit[1]
end

local function clip_info(c)
  local p = c:GetClipProperty() or {}
  return { id = c:GetMediaId(), name = c:GetName(), type = p["Type"], duration = p["Duration"],
           frames = p["Frames"], fps = p["FPS"], resolution = p["Resolution"], path = p["File Path"] }
end

local function item_info(it, kind, track)
  local okl, left = pcall(function() return it:GetLeftOffset() end)
  local okt, ty = pcall(function() return it:GetType() end)
  return { id = it:GetUniqueId(), name = it:GetName(), start = it:GetStart(), ["end"] = it:GetEnd(),
           duration = it:GetDuration(), source_start = okl and left or nil, type = okt and ty or nil,
           track_type = kind, track = track }
end

local function items(kind)
  local t, out = tl(), {}
  for i = 1, (t:GetTrackCount(kind) or 0) do
    for _, it in ipairs(each(t:GetItemListInTrack(kind, i))) do out[#out + 1] = { it, kind, i } end
  end
  return out
end

local function find_item(id)
  for _, kind in ipairs({ "video", "audio", "subtitle" }) do
    for _, x in ipairs(items(kind)) do
      if x[1]:GetUniqueId() == id then return x[1] end
    end
  end
  error("timeline item not found: " .. tostring(id), 0)
end

-- All ids are looked up before anything changes, so one bad id can't leave a half-done edit.
local function find_items(ids)
  if type(ids) ~= "table" or #ids == 0 then error("item_ids must be a non-empty list", 0) end
  local by_id, out = {}, {}
  for _, kind in ipairs({ "video", "audio", "subtitle" }) do
    for _, x in ipairs(items(kind)) do by_id[x[1]:GetUniqueId()] = x[1] end
  end
  for i, id in ipairs(ids) do
    out[i] = by_id[id] or error("timeline item not found: " .. tostring(id), 0)
  end
  return out
end

-- Frame <-> timecode. Timecode counts nominal frames: 29.97 is base 30; drop frame skips numbers, not frames.
local function clock(t)
  local base = math.floor((tonumber(tostring(t:GetSetting("timelineFrameRate")):match("[%d%.]+")) or 0) + 0.5)
  local drop = tostring(t:GetSetting("timelineDropFrameTimecode")):lower()  -- same values as _clock() in editor_tools.py
  return base, (drop == "1" or drop == "true") and base % 30 == 0 and math.floor(base / 15 + 0.5) or 0
end
local function frame_to_tc(t, f)
  local base, skip = clock(t)
  if skip > 0 then
    local ten, minute = base * 600 - skip * 9, base * 60 - skip
    local tens, rest = math.floor(f / ten), f % ten
    f = f + skip * 9 * tens + (rest > skip and skip * math.floor((rest - skip) / minute) or 0)
  end
  return string.format("%02d:%02d:%02d%s%02d", math.floor(f / (base * 3600)), math.floor(f / (base * 60)) % 60,
                       math.floor(f / base) % 60, skip > 0 and ";" or ":", f % base)
end
local function tc_to_frame(t, tc)
  local base, skip = clock(t)
  local h, m, s, f = tostring(tc):match("(%d+)%D(%d+)%D(%d+)%D(%d+)")
  if not h or base == 0 then return nil end
  local minutes = h * 60 + m
  return (minutes * 60 + s) * base + f - skip * (minutes - math.floor(minutes / 10))
end

local PROPS = {}
for _, k in ipairs({ "Pan", "Tilt", "ZoomX", "ZoomY", "ZoomGang", "Opacity", "RotationAngle", "Pitch", "Yaw",
  "CropLeft", "CropRight", "CropTop", "CropBottom", "CropSoftness", "CropRetain", "FlipX", "FlipY", "CompositeMode",
  "RetimeProcess", "MotionEstimation", "AnchorPointX", "AnchorPointY", "Distortion", "DynamicZoomEase", "Scaling", "ResizeFilter",
  "AudioVolume", "AudioPan", "AudioPitchSemiTones", "AudioPitchCents" }) do
  PROPS[k] = true
end
local PAGES = { media = true, cut = true, edit = true, fusion = true, color = true, fairlight = true, deliver = true }

-- ---------- operations (allowlist) ----------
local OPS = {}

function OPS.get_state()
  local p = resolve:GetProjectManager():GetCurrentProject()
  local t = p and p:GetCurrentTimeline()
  return { resolve = resolve:GetVersionString(), page = resolve:GetCurrentPage(), project = p and p:GetName(),
           timeline = t and t:GetName(), timeline_fps = t and t:GetSetting("timelineFrameRate"),
           timeline_drop_frame = t and t:GetSetting("timelineDropFrameTimecode"),
           timeline_start_frame = t and t:GetStartFrame(), timeline_end_frame = t and t:GetEndFrame(),
           current_timecode = t and t:GetCurrentTimecode(),
           tracks = t and { video = t:GetTrackCount("video"), audio = t:GetTrackCount("audio") } }
end

function OPS.list_timelines()
  local p, out = proj(), {}
  for i = 1, p:GetTimelineCount() do out[#out + 1] = p:GetTimelineByIndex(i):GetName() end
  return out
end

local function go_to_timeline(name)
  local p = proj()
  for i = 1, p:GetTimelineCount() do
    local t = p:GetTimelineByIndex(i)
    if t:GetName() == name then
      -- Resolve can switch timelines again a moment later (e.g. after DuplicateTimeline), so check it stuck.
      for _ = 1, 6 do
        p:SetCurrentTimeline(t)
        sleep(0.3)
        if p:GetCurrentTimeline():GetName() == name then return end
      end
      error("Resolve did not stay on timeline " .. name, 0)
    end
  end
  error("timeline not found: " .. tostring(name), 0)
end

function OPS.set_current_timeline(a) go_to_timeline(a.name); return { ok = true } end

-- An edit names the project and timeline it was planned for. If the user opened another timeline meanwhile, go back
-- first; in another project, refuse. Without this, "not found" could mean "deleted" and clips could land elsewhere.
local function hold_target(want)
  local p = proj()
  if p:GetName() ~= want.project then
    error("project " .. tostring(p:GetName()) .. " is open, but this edit is for " .. tostring(want.project), 0)
  end
  local t = p:GetCurrentTimeline()
  if t and t:GetName() == want.timeline then return end
  if want.preview then error("another timeline was opened during the preview; preview again", 0) end
  go_to_timeline(want.timeline)
end

function OPS.list_media()
  local out = {}
  for _, c in ipairs(all_clips()) do out[#out + 1] = clip_info(c) end
  return out
end

function OPS.import_media(a)
  local out = {}
  for _, c in ipairs(each(resolve:GetMediaStorage():AddItemListToMediaPool(a.paths))) do out[#out + 1] = clip_info(c) end
  return out
end

function OPS.create_timeline(a)
  local t
  if a.clips and #a.clips > 0 then
    local cs = {}
    for _, r in ipairs(a.clips) do cs[#cs + 1] = find_clip(r) end
    t = pool():CreateTimelineFromClips(a.name, cs)
  else
    t = pool():CreateEmptyTimeline(a.name)
  end
  if not t then error("Resolve refused to create the timeline (name already used, or a message box open in Resolve?)", 0) end
  return { name = t:GetName() }
end

-- Resolve may switch to a timeline it just made again a moment later, so make sure we are back on ours.
local function back_to(target)
  for _ = 1, 6 do
    proj():SetCurrentTimeline(target)
    sleep(0.3)
    if tl():GetName() == target:GetName() then return end
  end
end

-- Resolve gives every picture its default length and has no call to trim it, so put it in a small timeline of its own,
-- which can be placed at any length.
local function still_timeline(clip, frames)
  local target, inner = tl(), nil
  local name = clip:GetName():gsub("[^%w%._%- ]", "_")
  for n = 1, 200 do
    inner = pool():CreateEmptyTimeline(n == 1 and "Still " .. name or "Still " .. name .. " " .. n)
    if inner then break end
  end
  if not inner then error("could not create a timeline for " .. clip:GetName(), 0) end
  proj():SetCurrentTimeline(inner)
  local item = inner:GetMediaPoolItem()
  for _ = 1, 100 do
    if inner:GetEndFrame() - inner:GetStartFrame() >= frames then break end
    if #each(pool():AppendToTimeline({ { mediaPoolItem = clip, startFrame = 0, endFrame = 1, mediaType = 1 } })) == 0 then break end
  end
  local long_enough = inner:GetEndFrame() - inner:GetStartFrame() >= frames
  back_to(target)
  if not item or not long_enough then error("could not hold " .. clip:GetName() .. " for " .. frames .. " frames", 0) end
  return item
end

function OPS.append_clips(a)
  if type(a.clips) ~= "table" or #a.clips == 0 then
    error("clips must be a non-empty array", 0)
  end
  local list = {}
  for index, spec in ipairs(a.clips) do
    if type(spec) ~= "table" or type(spec.clip) ~= "string" or spec.clip == "" then
      error("clips[" .. index .. "].clip must be a non-empty media id or exact name", 0)
    end
    local c = find_clip(spec.clip)
    local props = c:GetClipProperty() or {}
    local total_frames = tonumber(props["Frames"])
    local first = tonumber(spec.start_frame or 0)
    local finish = tonumber(spec.end_frame)
    if first == nil or first < 0 or first ~= math.floor(first) then
      error("clips[" .. index .. "].start_frame must be a non-negative integer", 0)
    end
    if finish == nil then
      if not total_frames or total_frames < 1 then
        error("cannot infer source duration for " .. spec.clip .. "; provide end_frame", 0)
      end
      finish = math.floor(total_frames)
    end
    if finish <= first or finish ~= math.floor(finish) then
      error("clips[" .. index .. "].end_frame is an exclusive bound and must be an integer > start_frame", 0)
    end
    local still = props["Type"] == "Still"
    if total_frames and finish > total_frames and not still then
      error("clips[" .. index .. "] exclusive end_frame exceeds source duration (" .. total_frames .. " frames)", 0)
    end
    local d = { mediaPoolItem = c, startFrame = first, endFrame = finish }
    if spec.track_index ~= nil then
      local track = tonumber(spec.track_index)
      if not track or track < 1 or track ~= math.floor(track) then
        error("clips[" .. index .. "].track_index must be a positive integer", 0)
      end
      d.trackIndex = track
    end
    if spec.record_frame ~= nil then
      local record = tonumber(spec.record_frame)
      if not record or record < 0 or record ~= math.floor(record) then
        error("clips[" .. index .. "].record_frame must be a non-negative integer", 0)
      end
      d.recordFrame = record
    end
    if spec.media_type ~= nil then
      local media_type = tonumber(spec.media_type)
      if media_type ~= 1 and media_type ~= 2 then
        error("clips[" .. index .. "].media_type must be 1 (video only) or 2 (audio only)", 0)
      end
      d.mediaType = media_type
    end
    if still then
      if (d.trackIndex or 1) > tl():GetTrackCount("video") then error("video track " .. d.trackIndex .. " does not exist", 0) end
      d.startFrame, d.endFrame, d.mediaType, d.still = 0, finish - first, 1, c
    end
    list[#list + 1] = d
  end
  for _, d in ipairs(list) do  -- only once every clip in the request has been checked
    if d.still then d.mediaPoolItem, d.still = still_timeline(d.still, d.endFrame), nil end
  end
  local appended = pool():AppendToTimeline(list)
  if not appended then error("Resolve AppendToTimeline returned no result; a message box may be open in Resolve", 0) end
  local out = {}
  for _, it in ipairs(each(appended)) do out[#out + 1] = item_info(it) end
  return out
end

function OPS.duplicate_timeline(a)
  local t = tl():DuplicateTimeline(a.name)
  if not t then error("Resolve refused to duplicate the timeline (name already used, or a message box open in Resolve?)", 0) end
  return { name = t:GetName() }
end

function OPS.add_track(a)
  local kind = a.track_type or "audio"
  if kind ~= "audio" and kind ~= "video" then error("track_type must be audio or video", 0) end
  local t = tl()
  local before, ok = t:GetTrackCount(kind) or 0, nil
  if kind == "audio" then
    ok = t:AddTrack("audio", "stereo")
  else
    ok = t:AddTrack("video")
  end
  if not ok or t:GetTrackCount(kind) ~= before + 1 then error("Resolve did not add a " .. kind .. " track", 0) end
  return { ok = true, count = before + 1 }
end

-- Primary grade on node 1 via ASC CDL. slope/offset/power are "r g b" strings, saturation a number string.
-- Which colour-page calls does this Resolve expose to scripts? (reports, changes nothing)
function OPS.probe_color(a)
  local it = find_item(a.item_id)
  local out = { item = {}, graph = {} }
  for _, k in ipairs({ "GetNumNodes", "SetLUT", "GetLUT", "SetCDL", "GetNodeGraph", "AddNode", "AddVersion",
                       "GetColorGroup", "CopyGrades", "ApplyGradeFromDRX", "SetClipColor" }) do
    out.item[k] = type(it[k])
  end
  local okg, g = pcall(function() return it:GetNodeGraph() end)
  if okg and g then
    for _, k in ipairs({ "GetNumNodes", "SetLUT", "GetLUT", "SetNodeEnabled", "GetNodeLabel", "ApplyGradeFromDRX",
                         "ApplyArriCdlLut", "ResetAllGrades", "AddNode", "AddSerialNode", "GetToolsInNode" }) do
      out.graph[k] = type(g[k])
    end
    local okn, n = pcall(function() return g:GetNumNodes() end)
    out.graph_nodes = okn and n or nil
  end
  local okn, n = pcall(function() return it:GetNumNodes() end)
  out.item_nodes = okn and n or nil
  return out
end

function OPS.refresh_luts() return { ok = proj():RefreshLUTList() and true or false } end

-- Load a .cube LUT onto node `node` (default 1) of each item.
function OPS.set_lut(a)
  local out = {}
  for i, it in ipairs(find_items(a.item_ids)) do out[a.item_ids[i]] = it:SetLUT(a.node or 1, a.path) and true or false end
  return out
end

function OPS.set_grade(a)
  local cdl = { NodeIndex = tostring(a.node or 1), Slope = a.slope or "1 1 1", Offset = a.offset or "0 0 0",
                Power = a.power or "1 1 1", Saturation = tostring(a.saturation or 1) }
  local out = {}
  for i, it in ipairs(find_items(a.item_ids)) do out[a.item_ids[i]] = it:SetCDL(cdl) and true or false end
  return out
end

function OPS.list_timeline_items(a)
  local out = {}
  for _, x in ipairs(items(a.track_type or "video")) do out[#out + 1] = item_info(x[1], x[2], x[3]) end
  return out
end

function OPS.set_item_properties(a)
  for k in pairs(a.properties) do
    if not PROPS[k] then error("property not allowed: " .. k, 0) end
  end
  local it, out = find_item(a.item_id), {}
  for k, v in pairs(a.properties) do out[k] = it:SetProperty(k, v) and true or false end
  return out
end

function OPS.delete_items(a)
  return { ok = tl():DeleteClips(find_items(a.item_ids), a.ripple == true) and true or false }
end

local function text_tool(it)
  local comp = it:GetFusionCompByIndex(1)
  local tool = comp and comp:FindToolByID("TextPlus")
  if not tool then
    for _, x in pairs(comp and comp:GetToolList(false) or {}) do
      if x.ID == "TextPlus" then tool = x end
    end
  end
  if not tool then error("no Text+ tool in this title", 0) end
  return tool
end

-- Font/size/position plus other Text+ inputs by id. Enabled* first: an element's inputs don't exist until it is on.
local function apply_text_style(tool, a)
  if a.font then tool:SetInput("Font", a.font) end
  if a.style then tool:SetInput("Style", a.style) end
  if a.size then tool:SetInput("Size", a.size) end
  if a.x or a.y then  -- keep the axis that wasn't given
    local ok, now = pcall(function() return tool:GetInput("Center") end)
    if not ok or type(now) ~= "table" then now = {} end
    tool:SetInput("Center", { a.x or now[1] or 0.5, a.y or now[2] or 0.5 })
  end
  local keys = {}
  for k, v in pairs(a.inputs or {}) do
    if type(k) == "string" and k:match("^%a+%d?$") and type(v) == "number" then keys[#keys + 1] = k end
  end
  table.sort(keys, function(p, q)
    local ep, eq = p:match("^Enabled") ~= nil, q:match("^Enabled") ~= nil
    if ep ~= eq then return ep end
    return p < q
  end)
  for _, k in ipairs(keys) do tool:SetInput(k, a.inputs[k]) end
end

-- Restyle existing Text+ titles without replacing them.
function OPS.style_text_plus(a)
  local n = 0
  local tools = {}
  for i, it in ipairs(find_items(a.item_ids)) do tools[i] = text_tool(it) end
  for _, tool in ipairs(tools) do apply_text_style(tool, a); n = n + 1 end
  return { styled = n }
end

-- Editable Text+ titles. Each spec: {text, record_frame, frames}. Style is optional (font, style, size, x, y).
-- Reports which length/track calls this Resolve exposes, because they vary by version.
function OPS.add_text_plus(a)
  local t = tl()
  local report = { timeline = {}, item = {} }
  for _, k in ipairs({ "InsertFusionTitleIntoTimeline", "InsertTitleIntoTimeline", "SetTrackLock", "GetIsTrackLocked",
                       "SetTrackEnable" }) do report.timeline[k] = type(t[k]) end
  local locked = {}
  for _, n in ipairs(a.lock_video_tracks or {}) do
    -- A track the user had already locked stays locked afterwards.
    local had = type(t.GetIsTrackLocked) == "function" and t:GetIsTrackLocked("video", n)
    if not had and t:SetTrackLock("video", n, true) then locked[#locked + 1] = n end
  end
  local out = {}
  local ok, err = pcall(function()
    for _, spec in ipairs(a.items) do
      local at = spec.timecode or frame_to_tc(t, spec.record_frame)
      if not t:SetCurrentTimecode(at) then error("could not move playhead to " .. at, 0) end
      local it = t:InsertFusionTitleIntoTimeline("Text+")
      if not it then error("Resolve refused to insert Text+", 0) end
      for _, k in ipairs({ "SetStart", "SetEnd", "SetDuration", "SetLeftOffset", "SetRightOffset", "GetFusionCompByIndex" }) do
        report.item[k] = type(it[k])
      end
      local tool = text_tool(it)
      tool:SetInput("StyledText", spec.text)
      apply_text_style(tool, a)
      if a.list_inputs then
        report.inputs = {}
        for _, inp in pairs(tool:GetInputList()) do report.inputs[#report.inputs + 1] = inp:GetAttrs().INPS_ID end
      end
      local trimmed = "none"
      if spec.frames then
        if type(it.SetEnd) == "function" and it:SetEnd(spec.record_frame + spec.frames) then trimmed = "SetEnd"
        elseif type(it.SetDuration) == "function" and it:SetDuration(spec.frames) then trimmed = "SetDuration" end
      end
      local info = item_info(it, "video")
      info.trimmed = trimmed
      out[#out + 1] = info
    end
  end)
  for _, n in ipairs(locked) do t:SetTrackLock("video", n, false) end
  if not ok then error(err, 0) end
  report.items = out
  return report
end

function OPS.add_marker(a)
  return { ok = tl():AddMarker(a.frame, a.color or "Blue", a.name or "", a.note or "", a.duration or 1, "") and true or false }
end

function OPS.list_markers() return by_frame(tl():GetMarkers()) end

function OPS.delete_marker(a) return { ok = tl():DeleteMarkerAtFrame(a.frame) and true or false } end

function OPS.goto_timecode(a) return { ok = tl():SetCurrentTimecode(a.timecode) and true or false } end

function OPS.export_frame(a)
  if a.timecode then  -- or we'd show the wrong frame as if it were right
    local t = tl()
    if not t:SetCurrentTimecode(a.timecode) then error("could not move the playhead to " .. a.timecode, 0) end
    -- Resolve accepts times past the end and shows black.
    local frame = tc_to_frame(t, t:GetCurrentTimecode())
    if frame and frame >= t:GetEndFrame() then error(a.timecode .. " is past the end of the timeline", 0) end
  end
  local path = DIR .. "frame.png"
  for _ = 1, 6 do  -- the first LUT of a session keeps Resolve busy for some seconds, and it refuses stills meanwhile
    if proj():ExportCurrentFrameAsStill(path) then return { path = path } end
    sleep(1)
  end
  error("ExportCurrentFrameAsStill failed (try the Edit or Color page)", 0)
end

function OPS.open_page(a)
  if not PAGES[a.page] then error("unknown page: " .. tostring(a.page), 0) end
  return { ok = resolve:OpenPage(a.page) and true or false }
end

function OPS.save_project() return { ok = resolve:GetProjectManager():SaveProject() and true or false } end

function OPS.list_render_presets() return each(proj():GetRenderPresetList()) end

function OPS.queue_render(a)
  local p = proj()
  if a.preset and not p:LoadRenderPreset(a.preset) then error("render preset not found: " .. a.preset, 0) end
  if not p:SetRenderSettings({ SelectAllFrames = true, TargetDir = a.target_dir, CustomName = a.name }) then
    error("SetRenderSettings failed", 0)
  end
  local job = p:AddRenderJob()
  if not job then error("AddRenderJob failed", 0) end
  return { job_id = job }
end

function OPS.start_render(a)
  local p = proj()
  local ok
  if a.job_ids and #a.job_ids > 0 then ok = p:StartRendering(a.job_ids) else ok = p:StartRendering() end
  return { ok = ok and true or false }
end

function OPS.stop_render() proj():StopRendering(); return { ok = true } end

function OPS.render_status()
  local p, jobs = proj(), {}
  for _, j in ipairs(each(p:GetRenderJobList())) do
    local st = p:GetRenderJobStatus(j.JobId) or {}
    st.job = j.JobId
    jobs[#jobs + 1] = st
  end
  return { rendering = p:IsRenderingInProgress() and true or false, jobs = jobs }
end

-- ---------- loop ----------
-- ---------- clip settings, native 21.1 operations, batching ----------
local unpack = unpack or table.unpack
local reload_requested = false
local BRIDGE_FILE = (os.getenv("APPDATA") or "") .. "\\Blackmagic Design\\DaVinci Resolve\\Support\\Fusion\\Scripts\\Utility\\resolve_bridge.lua"

-- Call a method that may not exist on this Resolve build. Never use this for Studio-gated calls: on free
-- they raise a modal dialog that blocks every later API call.
local function try(obj, name, ...)
  local args, n = { ... }, select("#", ...)
  local ok, r = pcall(function() return obj[name](obj, unpack(args, 1, n)) end)
  if ok then return r end
  return nil
end

function OPS.probe_api(a)
  local t = tl()
  local it = a.item_id and find_item(a.item_id)
  if not it then for _, x in ipairs(items("video")) do it = x[1]; break end end
  local out = { timeline = {}, item = {}, resolve = {} }
  for _, k in ipairs({ "NoSuchMethodXYZ", "DeleteTrack", "SetClipsLinked", "NormalizeAudioLevel", "GetNormalizeAudioModes",
                       "Export", "GetSelectedClips", "GetIsTrackLocked", "InsertFusionTitleIntoTimeline" }) do
    out.timeline[k] = type(t[k])
  end
  if it then
    for _, k in ipairs({ "NoSuchMethodXYZ", "GetProperty", "SetProperty", "GetSpeed", "SetSpeed", "GetFades", "SetFades",
                         "AddTransition", "GetType", "CopyGrades", "GetLinkedItems", "GetSourceStartFrame", "GetSourceEndFrame",
                         "SetClipEnabled", "GetClipEnabled", "GetFlagList", "AddFlag", "SetClipColor", "GetClipColor",
                         "GetFusionCompCount", "GetTakesCount", "SetStart", "SetEnd", "SetDuration", "SetLeftOffset",
                         "SetRightOffset", "GetMarkers", "AddMarker" }) do
      out.item[k] = type(it[k])
    end
  end
  for _, k in ipairs({ "IsStudio", "GetProductName", "GetCurrentPage" }) do out.resolve[k] = type(resolve[k]) end
  out.product = try(resolve, "GetProductName")
  return out
end

local fx_tools  -- defined with the Fusion operations
local function item_detail(it)
  local mp = try(it, "GetMediaPoolItem")
  local linked = {}
  for _, l in ipairs(each(try(it, "GetLinkedItems"))) do linked[#linked + 1] = l:GetUniqueId() end
  return { id = it:GetUniqueId(), name = it:GetName(), type = try(it, "GetType"), media_id = mp and try(mp, "GetMediaId"),
           properties = try(it, "GetProperty"), speed = try(it, "GetSpeed"), fades = try(it, "GetFades"),
           enabled = try(it, "GetClipEnabled"), color = try(it, "GetClipColor"), flags = each(try(it, "GetFlagList")),
           markers = by_frame(try(it, "GetMarkers")), fusion_comps = try(it, "GetFusionCompCount"), fusion_tools = (try(it, "GetFusionCompCount") or 0) > 0 and fx_tools(it) or 0, takes = try(it, "GetTakesCount"),
           source_start = try(it, "GetSourceStartFrame"), source_end = try(it, "GetSourceEndFrame"), linked = linked }
end

function OPS.item_details(a)
  local out = {}
  for i, it in ipairs(find_items(a.item_ids)) do out[i] = item_detail(it) end
  return out
end

-- Copy everything the API can read from one item to another, then read it back.
function OPS.copy_settings(a)
  local src, dst = find_item(a.from_id), find_item(a.to_id)
  local copied, failed = {}, {}
  local function mark(name, ok) if ok then copied[#copied + 1] = name else failed[#failed + 1] = name end end
  if a.kind == "video" then mark("grade", try(src, "CopyGrades", { dst })) end
  for k, v in pairs(try(src, "GetProperty") or {}) do
    if type(v) == "number" or type(v) == "boolean" then
      if try(dst, "GetProperty", k) ~= v then
        try(dst, "SetProperty", k, v)
        mark("property:" .. k, try(dst, "GetProperty", k) == v)
      end
    end
  end
  local fades = try(src, "GetFades")
  if type(fades) == "table" and ((tonumber(fades.FadeIn) or 0) > 0 or (tonumber(fades.FadeOut) or 0) > 0) then
    mark("fades", try(dst, "SetFades", { FadeIn = math.floor(tonumber(fades.FadeIn) or 0), FadeOut = math.floor(tonumber(fades.FadeOut) or 0) }))
  end
  local enabled = try(src, "GetClipEnabled")
  if enabled == false then mark("disabled", try(dst, "SetClipEnabled", false)) end
  local color = try(src, "GetClipColor")
  if type(color) == "string" and color ~= "" then mark("clip_color", try(dst, "SetClipColor", color)) end
  for _, f in ipairs(each(try(src, "GetFlagList"))) do mark("flag", try(dst, "AddFlag", f)) end
  local shift, duration = a.marker_shift or 0, dst:GetDuration()
  for frame, m in pairs(try(src, "GetMarkers") or {}) do
    local f = (tonumber(frame) or -1) + shift
    if type(m) == "table" and f >= 0 and f < duration then
      mark("marker", try(dst, "AddMarker", f, m.color, m.name or "", m.note or "", m.duration or 1, m.customData or ""))
    end
  end
  return { copied = copied, failed = failed }
end

function OPS.link_items(a)
  return { ok = tl():SetClipsLinked(find_items(a.item_ids), true) and true or false }
end

-- Only removes the last track, and only when it is empty.
function OPS.delete_empty_track(a)
  local t = tl()
  if a.track ~= t:GetTrackCount(a.track_type) then error("only the last track can be removed", 0) end
  if #each(t:GetItemListInTrack(a.track_type, a.track)) > 0 then error("track is not empty", 0) end
  return { ok = t:DeleteTrack(a.track_type, a.track) and true or false }
end

function OPS.set_fades(a)
  local it = find_item(a.item_id)
  local ok = it:SetFades({ FadeIn = a.fade_in or 0, FadeOut = a.fade_out or 0 })
  return { ok = ok and true or false, fades = try(it, "GetFades") }
end

function OPS.set_speed(a)
  local it = find_item(a.item_id)
  local ok = it:SetSpeed({ Percentage = a.percentage, RippleTimeline = a.ripple or false })
  return { ok = ok and true or false, speed = try(it, "GetSpeed") }
end

function OPS.add_transition(a)
  local tr = find_item(a.item_id):AddTransition(a.options)
  if not tr then error("Resolve refused the transition (the clips may have no spare source frames)", 0) end
  return { id = tr:GetUniqueId(), name = tr:GetName(), start = tr:GetStart(), ["end"] = tr:GetEnd(), duration = tr:GetDuration() }
end

function OPS.set_enabled(a)
  local n = 0
  if type(a.enabled) ~= "boolean" then error("enabled must be true or false", 0) end
  for _, it in ipairs(find_items(a.item_ids)) do if it:SetClipEnabled(a.enabled) then n = n + 1 end end
  return { changed = n }
end

function OPS.review_item(a)
  local it, out = find_item(a.item_id), {}
  if a.color then out.color = it:SetClipColor(a.color) and true or false end
  if a.flag then out.flag = it:AddFlag(a.flag) and true or false end
  return out
end

function OPS.copy_grade(a)
  return { ok = find_item(a.from_id):CopyGrades(find_items(a.to_ids)) and true or false }
end

-- ---------- grades ----------
-- What is already on a clip's grade, so a new one never replaces work: tools and LUT per node, and colour versions.
function OPS.grade_info(a)
  local out = {}
  for i, it in ipairs(find_items(a.item_ids)) do
    local g = try(it, "GetNodeGraph")
    local n = g and try(g, "GetNumNodes")
    local nodes = {}
    for k = 1, n or 0 do nodes[k] = { label = try(g, "GetNodeLabel", k) or "", tools = each(try(g, "GetToolsInNode", k)), lut = try(g, "GetLUT", k) or "" } end
    local v = try(it, "GetCurrentVersion")
    out[i] = { id = it:GetUniqueId(), nodes = nodes, known = g ~= nil and n ~= nil and type(g.GetToolsInNode) ~= "nil",
               version = type(v) == "table" and v.versionName or nil, remote = type(v) == "table" and v.versionType == 1 or false, versions = each(try(it, "GetVersionNameList", 0)) }
  end
  return { items = out, color_science = proj():GetSetting("colorScienceMode") }
end

-- One CDL on node 1. With a version name it goes into a new colour version, so the old one stays available.
function OPS.apply_cdl(a)
  local it, version = find_item(a.item_id), false
  if a.version then
    version = try(it, "AddVersion", a.version, 0) and true or false
    if not version then error("Resolve did not add a colour version, so the grade was not changed", 0) end
  end
  local ok = it:SetCDL({ NodeIndex = "1", Slope = a.slope, Offset = a.offset, Power = a.power, Saturation = a.saturation })
  return { ok = ok and true or false, new_version = version }
end

-- A LUT on node 1, in a new colour version that starts as a copy of the present one. If that fails, or the copy came
-- without the grade it should have, the old version is put back.
function OPS.apply_lut(a)
  local it = find_item(a.item_id)
  local was = try(it, "GetCurrentVersion")
  local function tools()
    local g = try(it, "GetNodeGraph")
    return #each(g and try(g, "GetToolsInNode", 1))
  end
  local before = tools()
  if type(was) ~= "table" or not try(it, "AddVersion", a.version, 0) then
    error("Resolve did not add a colour version, so nothing was changed", 0)
  end
  local why
  if tools() < before then why = "Resolve's new colour version came without the clip's grade"
  elseif not it:SetLUT(1, a.path) then why = "Resolve did not load the LUT " .. tostring(a.path) end
  if why then
    it:LoadVersionByName(was.versionName, 0)
    error(why .. "; the clip is back on " .. was.versionName, 0)
  end
  return { ok = true }
end

-- A node tree from a still, in a new colour version, with each correction in the node of its name. Free Resolve can't add or name nodes,
-- so the tree has to come from the still. write = {{node = name, slope.. | lut = path}}. Anything unexpected: back to the old version.
function OPS.apply_node_tree(a)
  local it = find_item(a.item_id)
  local was = try(it, "GetCurrentVersion")
  if type(was) ~= "table" or not try(it, "AddVersion", a.version, 0) then error("Resolve did not add a colour version, so nothing was changed", 0) end
  local ok, why = pcall(function()
    if not it:GetNodeGraph():ApplyGradeFromDRX(a.path, 0) then error("Resolve did not load the node template", 0) end
    local g, at = it:GetNodeGraph(), {}
    for k = 1, g:GetNumNodes() do
      at[(g:GetNodeLabel(k) or ""):match("^%s*(.-)%s*$")] = k
      if (a.labels[k] or "") ~= (g:GetNodeLabel(k) or ""):match("^%s*(.-)%s*$") or #each(g:GetToolsInNode(k)) > 0 or (g:GetLUT(k) or "") ~= "" then
        error("the template must have six empty nodes called " .. table.concat(a.labels, ", "), 0)
      end
    end
    if g:GetNumNodes() ~= #a.labels then error("the template must have six empty nodes called " .. table.concat(a.labels, ", "), 0) end
    for _, w in ipairs(a.write) do
      local k, done = at[w.node], nil
      if w.lut then done = it:SetLUT(k, w.lut)
      else done = it:SetCDL({ NodeIndex = tostring(k), Slope = w.slope, Offset = w.offset, Power = w.power, Saturation = w.saturation }) end
      if not done then error("Resolve did not write to the " .. w.node .. " node", 0) end
    end
  end)
  if not ok then
    it:LoadVersionByName(was.versionName, 0)
    local now = try(it, "GetCurrentVersion")
    error(tostring(why) .. (type(now) == "table" and now.versionName == was.versionName and "; the clip is back on " or "; the clip could NOT be put back on ") .. was.versionName, 0)
  end
  return { ok = true }
end

function OPS.load_version(a)
  local it = find_item(a.item_id)
  local ok = it:LoadVersionByName(a.name, 0)
  local v = try(it, "GetCurrentVersion")
  return { ok = ok and type(v) == "table" and v.versionName == a.name or false }
end

-- ---------- Fusion effects on a clip ----------
-- Builds one composition as a straight chain MediaIn1 -> nodes -> MediaOut1 from a fixed list of tools. Keys are
-- { frame, value } or { frame, x, y } counted from the start of the clip.
local FX = { Transform = true, Blur = true, BrightnessContrast = true, EllipseMask = true, SoftGlow = true, FilmGrain = true,
             DirectionalBlur = true, Custom = true }
local FX_PREFIX = "RCE "

local function tools_in(comp)
  local out = {}
  for _, tool in pairs(comp:GetToolList(false) or {}) do
    if tool.ID ~= "MediaIn" and tool.ID ~= "MediaOut" then out[#out + 1] = tool.ID end
  end
  table.sort(out)
  return out
end

-- Tools besides the media in and out, over all compositions. An empty composition changes nothing.
function fx_tools(it)
  local n = 0
  for _, name in ipairs(each(it:GetFusionCompNameList())) do
    local comp = it:GetFusionCompByName(name)
    if not comp then return 1 end  -- unreadable: treat as somebody's work
    n = n + #tools_in(comp)
  end
  return n
end

-- Resolve refuses to delete a clip's last composition, so an empty one takes its place.
local function drop_comp(it, name)
  if it:GetFusionCompCount() == 1 and not it:AddFusionComp() then return false end
  return it:DeleteFusionCompByName(name) and true or false
end

local function spline(owner, input, keys, column, first, steady)
  owner:AddModifier(input, "BezierSpline")
  local s = owner[input]:GetConnectedOutput():GetTool()
  local points = {}
  for i, k in ipairs(keys) do
    local f, v, before, after = first + k[1], k[column], keys[i - 1], keys[i + 1]
    points[f] = { v }
    -- Handles a third of the way, measured from the key itself. Level: eases in and out. steady: straight to the next key.
    if after then points[f].RH = { (after[1] - k[1]) / 3, steady and (after[column] - v) / 3 or 0 } end
    if before then points[f].LH = { -(k[1] - before[1]) / 3, steady and (before[column] - v) / 3 or 0 } end
  end
  s:SetKeyFrames(points, true)  -- true: replaces the key AddModifier leaves at the playhead
end

local function animate(tool, input, keys, first, steady)
  if keys[1][3] == nil then return spline(tool, input, keys, 2, first, steady) end
  tool:AddModifier(input, "XYPath")
  local xy = tool[input]:GetConnectedOutput():GetTool()
  spline(xy, "X", keys, 2, first, steady)
  spline(xy, "Y", keys, 3, first, steady)
end

function OPS.add_fx(a)
  local it = find_item(a.item_id)
  if fx_tools(it) > 0 or it:GetFusionCompCount() > 1 then error("this clip already has a Fusion composition", 0) end
  local empty = each(it:GetFusionCompNameList())[1]
  for _, n in ipairs(a.nodes) do
    if not FX[n.tool] or (n.mask and not FX[n.mask.tool]) then error("tool not allowed: " .. tostring(n.tool), 0) end
  end
  local comp = it:AddFusionComp()
  if not comp then error("Resolve did not add a Fusion composition", 0) end
  local names = {}
  for _, name in ipairs(each(it:GetFusionCompNameList())) do if name ~= empty then names[#names + 1] = name end end
  local ok, err = pcall(function()
    local first = comp:GetAttrs().COMPN_RenderStartTime
    local source, sink = comp:FindTool("MediaIn1"), comp:FindTool("MediaOut1")
    if not source or not sink or not first then error("unexpected new composition", 0) end
    local function build(n)
      local tool = comp:AddTool(n.tool, -32768, -32768)
      if not tool then error("Fusion did not add " .. n.tool, 0) end
      for k, v in pairs(n.inputs or {}) do tool:SetInput(k, v) end
      for k, keys in pairs(n.keys or {}) do animate(tool, k, keys, first) end
      return tool
    end
    local last = source
    for _, n in ipairs(a.nodes) do
      local tool = build(n)
      tool:ConnectInput(n.into or "Input", last)  -- Custom calls it Image1
      if n.mask then tool:ConnectInput("EffectMask", build(n.mask)) end
      last = tool
    end
    sink:ConnectInput("Input", last)
    -- The name records what we built, so later additions by the user can be told apart and are never deleted.
    local final = FX_PREFIX .. a.name .. " [" .. table.concat(tools_in(comp), ",") .. "]"
    if not it:RenameFusionCompByName(names[1], final) then error("could not name the composition", 0) end
    names[1] = final
    if empty and not it:DeleteFusionCompByName(empty) then error("could not replace the empty composition", 0) end
  end)
  if not ok then  -- this one is ours, so take it away again
    drop_comp(it, names[1])
    error(tostring(err) .. (fx_tools(it) > 0 and "; the unfinished composition could not be removed" or ""), 0)
  end
  return OPS.fx_info({ item_ids = { a.item_id } })[1]
end

-- A small node graph from creative/recipes.py: nodes = {{id, tool, inputs, keys, from = {input = id}}}, "clip" being the picture coming
-- in; the last node goes to MediaOut. Only drawing tools are listed: nothing here can read or write files or run scripts.
local GRAPH = { Transform = true, Blur = true, BrightnessContrast = true, EllipseMask = true, RectangleMask = true, SoftGlow = true,
                Custom = true, Merge = true, Background = true, TextPlus = true, pEmitter = true, pRender = true }
function OPS.add_graph(a)
  local it = find_item(a.item_id)
  if fx_tools(it) > 0 or it:GetFusionCompCount() > 1 then error("this clip already has a Fusion composition", 0) end
  if #(a.nodes or {}) == 0 then error("the graph is empty", 0) end
  for _, n in ipairs(a.nodes) do if not GRAPH[n.tool] then error("tool not allowed: " .. tostring(n.tool), 0) end end
  local empty = each(it:GetFusionCompNameList())[1]
  local comp = it:AddFusionComp()
  if not comp then error("Resolve did not add a Fusion composition", 0) end
  local mine
  for _, name in ipairs(each(it:GetFusionCompNameList())) do if name ~= empty then mine = name end end
  local ok, err = pcall(function()
    local first = comp:GetAttrs().COMPN_RenderStartTime
    local source, sink = comp:FindTool("MediaIn1"), comp:FindTool("MediaOut1")
    if not source or not sink or not first then error("unexpected new composition", 0) end
    local made, last = { clip = source }, nil
    for _, n in ipairs(a.nodes) do
      local tool = comp:AddTool(n.tool, -32768, -32768)
      if not tool then error("Fusion did not add " .. n.tool, 0) end
      local inputs = n.inputs or {}
      if inputs.Width and inputs.Height and not n.tool:match("Mask$") then
        tool:SetInput("UseFrameFormatSettings", 0)  -- first, or Fusion ignores Width and Height
        if n.tool ~= "pRender" then tool:SetInput("Depth", 1) end  -- 8 bits: full-size float pictures fill small memories
      end
      local early = { "Font", "Style", "Region", "OutputMode" }  -- choices that decide which other settings and connections exist
      for _, k in ipairs(early) do if inputs[k] ~= nil then tool:SetInput(k, inputs[k]) end; early[k] = true end
      for k, v in pairs(inputs) do if not early[k] then tool:SetInput(k, v) end end
      for k, keys in pairs(n.keys or {}) do animate(tool, k, keys, first, n.steady) end
      for input, id in pairs(n.from or {}) do
        if not made[id] then error("node " .. tostring(n.id) .. " needs " .. tostring(id) .. ", which comes later or not at all", 0) end
        if tool:ConnectInput(input, made[id]) == false then error("Fusion would not connect " .. tostring(id) .. " to " .. tostring(n.id), 0) end
      end
      made[n.id], last = tool, tool
    end
    sink:ConnectInput("Input", last)
    local final = FX_PREFIX .. a.name .. " [" .. table.concat(tools_in(comp), ",") .. "]"
    if not it:RenameFusionCompByName(mine, final) then error("could not name the composition", 0) end
    mine = final
    if empty and not it:DeleteFusionCompByName(empty) then error("could not replace the empty composition", 0) end
  end)
  if not ok then
    drop_comp(it, mine)
    error(tostring(err), 0)
  end
  return OPS.fx_info({ item_ids = { a.item_id } })[1]
end

-- What this Resolve has: edition, Fusion tools by id, and font families. Changes nothing.
function OPS.capabilities(a)
  local fu, product, tools, fonts = fusion, try(resolve, "GetProductName"), {}, {}
  for _, id in ipairs(a.tools or {}) do
    local ok, attrs = pcall(function() return fu:GetRegAttrs(id) end)
    if ok then tools[id] = attrs ~= nil and attrs ~= false end  -- a failed question is left out: unknown, not missing
  end
  local ok, list = pcall(function() return fu.FontManager:GetFontList() end)
  if ok and type(list) == "table" then for family in pairs(list) do if type(family) == "string" then fonts[#fonts + 1] = family end end end
  return { version = resolve:GetVersionString(), product = product, studio = product and product:match("Studio") ~= nil, tools = tools, fonts = fonts }
end

-- One composition on a clip drawn on a full-size transparent canvas, so a small source keeps its pixels.
-- card: the clip, cropped and turned, flying towards the camera at a steady speed. On frame f of the clip it is
--   k / (t0 - f) canvas widths wide and (x, y) card widths from the vanishing point. white = {hold, fade} opens it white.
-- source_width/height: the card's pixels after cropping, before turning; pixels: its width on screen at size 1.
-- Frames are the clip's own: a source at another rate than the timeline moves in its own steps.
-- texts: Text+ lines in place of the clip's picture, same growth when k and t0 are given (until frame `stop`).
function OPS.add_canvas_fx(a)
  local it = find_item(a.item_id)
  if fx_tools(it) > 0 or it:GetFusionCompCount() > 1 then error("this clip already has a Fusion composition", 0) end
  local function num(v, what)
    v = tonumber(v)
    if not v or v ~= v or math.abs(v) > 1e6 then error("bad number: " .. what, 0) end
    return string.format("%.6f", v)
  end
  local W, H = tonumber(a.width) or 1920, tonumber(a.height) or 1080
  local card, texts = a.card, a.texts or {}
  if not card and #texts == 0 and not a.fill then error("give a card, texts or a fill", 0) end
  local empty = each(it:GetFusionCompNameList())[1]
  local comp = it:AddFusionComp()
  if not comp then error("Resolve did not add a Fusion composition", 0) end
  local mine
  for _, name in ipairs(each(it:GetFusionCompNameList())) do if name ~= empty then mine = name end end
  local ok, err = pcall(function()
    local first = comp:GetAttrs().COMPN_RenderStartTime
    local source, sink = comp:FindTool("MediaIn1"), comp:FindTool("MediaOut1")
    if not source or not sink or not first then error("unexpected new composition", 0) end
    local function add(id, inputs)
      local tool = comp:AddTool(id, -32768, -32768)
      if not tool then error("Fusion did not add " .. id, 0) end
      -- First, or Fusion ignores Width and Height.
      if id == "Background" or id == "TextPlus" then tool:SetInput("UseFrameFormatSettings", 0) end
      -- 8 bits like phone and camera files: twenty full-size float canvases at once can fill 8 GB of memory.
      if id == "Background" or id == "TextPlus" then tool:SetInput("Depth", a.depth or 1) end
      for k, v in pairs(inputs or {}) do tool:SetInput(k, v) end
      return tool
    end
    local function distance(o)  -- frames left before it reaches the camera
      local f = "time-" .. num(first, "start")
      if o.stop then f = "min(" .. f .. "," .. num(o.stop, "stop") .. ")" end
      return "(" .. num(o.t0, "t0") .. "-(" .. f .. "))"
    end
    local last = add("Background", { Width = W, Height = H, TopLeftAlpha = 0,
                                     TopLeftRed = 0, TopLeftGreen = 0, TopLeftBlue = 0 })
    if a.fill then  -- {top = {r,g,b}, bottom = {r,g,b}}: a plain colour fade instead of an empty canvas
      last:SetInput("Type", "Vertical")
      for corner, rgb in pairs({ TopLeft = a.fill.top, BottomLeft = a.fill.bottom }) do
        for i, ch in ipairs({ "Red", "Green", "Blue" }) do last:SetInput(corner .. ch, rgb[i]) end
        last:SetInput(corner .. "Alpha", 1)
      end
    end
    if card then
      local c, img = card.crop, source
      if c then
        local crop = add("Crop", { XOffset = c.x, YOffset = c.y, XSize = c.width, YSize = c.height })
        crop:ConnectInput("Input", img)
        img = crop
      end
      if card.white then
        -- A plate of the card's own size: brightening the clip itself would whiten the whole canvas.
        local plate = add("Background", { Width = card.source_width, Height = card.source_height, TopLeftAlpha = 1,
                                          TopLeftRed = 0.93, TopLeftGreen = 0.93, TopLeftBlue = 0.93 })
        local over, hold = add("Merge"), card.white[1]
        over:ConnectInput("Background", img)
        over:ConnectInput("Foreground", plate)
        animate(over, "Blend", { { 0, 1 }, { hold, 1 }, { hold + card.white[2], 0 } }, first)
        img = over
      end
      local m, d = add("Merge", { Angle = card.angle or 0 }), distance(card)
      m:ConnectInput("Background", last)
      m:ConnectInput("Foreground", img)
      local k = num(card.k, "k") .. "/" .. d
      m.Size:SetExpression(k .. "*" .. num(W / card.pixels, "pixels"))
      m.Center:SetExpression("Point(0.5+" .. num(card.x, "x") .. "*" .. k .. ",0.5+" .. num(card.y * W / H, "y") .. "*" .. k .. ")")
      last = m
    end
    for _, t in ipairs(texts) do
      local text = add("TextPlus", { Width = W, Height = H, StyledText = t.text })
      apply_text_style(text, t)
      if t.k then text.Size:SetExpression(num(t.k, "k") .. "/" .. distance(t)) end
      if t.opacity then animate(text, "Opacity1", t.opacity, first) end
      local m = add("Merge")
      m:ConnectInput("Background", last)
      m:ConnectInput("Foreground", text)
      last = m
    end
    sink:ConnectInput("Input", last)
    local final = FX_PREFIX .. a.name .. " [" .. table.concat(tools_in(comp), ",") .. "]"
    if not it:RenameFusionCompByName(mine, final) then error("could not name the composition", 0) end
    mine = final
    if empty and not it:DeleteFusionCompByName(empty) then error("could not replace the empty composition", 0) end
  end)
  if not ok then
    drop_comp(it, mine)
    error(tostring(err), 0)
  end
  return OPS.fx_info({ item_ids = { a.item_id } })[1]
end

-- Compositions on clips with their tools, and the value of any keyed input at the frames asked for.
function OPS.fx_info(a)
  local out = {}
  for i, it in ipairs(find_items(a.item_ids)) do
    local comps = {}
    for k, name in ipairs(each(it:GetFusionCompNameList())) do
      local comp = it:GetFusionCompByName(name)
      local tools = comp and tools_in(comp) or {}
      comps[k] = { name = name, tools = tools }
      local first = comp and comp:GetAttrs().COMPN_RenderStartTime
      if a.frames and first then
        local tool = comp:FindToolByID("Transform")
        comps[k].size = {}
        for j, f in ipairs(a.frames) do comps[k].size[j] = tool and tool:GetInput("Size", first + f) or nil end
      end
    end
    out[i] = { id = it:GetUniqueId(), comps = comps }
  end
  return out
end

-- Deletes only a composition this connector made, and only if nobody added other tools to it since.
function OPS.remove_fx(a)
  local it = find_item(a.item_id)
  local info = OPS.fx_info({ item_ids = { a.item_id } })[1].comps
  if #info ~= 1 or info[1].name:sub(1, #FX_PREFIX) ~= FX_PREFIX then error("this clip has no effect made by this tool", 0) end
  if info[1].name:match("%[(.*)%]$") ~= table.concat(info[1].tools, ",") then
    error("something was added to or taken from this effect since; remove it by hand on the Fusion page", 0)
  end
  return { ok = drop_comp(it, info[1].name) and fx_tools(it) == 0 }
end

-- ---------- rough cut ----------
-- Makes a new timeline from ranges of one clip in a single step and comes back; the open timeline is not touched.
function OPS.cut_to_new_timeline(a)
  local p, home, c = proj(), tl(), find_clip(a.clip)
  local t = pool():CreateEmptyTimeline(a.name)
  if not t then error("Resolve refused to create timeline " .. tostring(a.name) .. " (name already used?)", 0) end
  local out = {}
  local ok, err = pcall(function()
    go_to_timeline(a.name)
    for _, k in ipairs({ "timelineFrameRate", "timelineResolutionWidth", "timelineResolutionHeight" }) do
      if tostring(t:GetSetting(k)) ~= tostring(home:GetSetting(k)) then
        t:SetSetting("useCustomSettings", "1")
        t:SetSetting(k, tostring(home:GetSetting(k)))
      end
      if tostring(t:GetSetting(k)) ~= tostring(home:GetSetting(k)) then
        error("new timelines in this project get other settings (" .. k .. ") than the open one", 0)
      end
    end
    local list = {}
    for i, r in ipairs(a.ranges) do list[i] = { mediaPoolItem = c, startFrame = r[1], endFrame = r[2] } end
    pool():AppendToTimeline(list)
    for _, kind in ipairs({ "video", "audio" }) do
      out[kind] = {}
      for i, it in ipairs(each(t:GetItemListInTrack(kind, 1))) do out[kind][i] = { it:GetStart() - t:GetStartFrame(), it:GetDuration(), it:GetLeftOffset() } end
    end
  end)
  go_to_timeline(home:GetName())
  if not ok then
    local empty = t:GetEndFrame() <= t:GetStartFrame() and pool():DeleteTimelines({ t })  -- ours, and nothing in it
    error(tostring(err) .. (empty and "" or "; the unfinished timeline " .. a.name .. " was left in the media pool"), 0)
  end
  return out
end

function OPS.audio_modes() return tl():GetNormalizeAudioModes() or {} end

function OPS.normalize_audio(a)
  local list, options = find_items(a.item_ids), {}
  for k, v in pairs(a.options or {}) do options[k] = v end
  if type(options.setLevelMode) == "string" then options.setLevelMode = resolve[options.setLevelMode] end
  return { ok = tl():NormalizeAudioLevel(list, options) and true or false }
end

function OPS.add_markers(a)
  local t, n = tl(), 0
  for _, m in ipairs(a.markers) do
    if t:AddMarker(m.frame, m.color or "Blue", m.name or "", m.note or "", m.duration or 1, "") then n = n + 1 end
  end
  return { added = n }
end

local EXPORTS = { OTIO = "EXPORT_OTIO", FCPXML = "EXPORT_FCPXML_1_10", EDL = "EXPORT_EDL", AAF = "EXPORT_AAF", DRT = "EXPORT_DRT" }
function OPS.export_timeline(a)
  local kind = EXPORTS[a.format]
  if not kind then error("unknown format: " .. tostring(a.format), 0) end
  local subtype = (a.format == "AAF") and resolve.EXPORT_AAF_NEW or ((a.format == "EDL") and resolve.EXPORT_NONE or nil)
  local ok
  if subtype ~= nil then ok = tl():Export(a.path, resolve[kind], subtype) else ok = tl():Export(a.path, resolve[kind]) end
  return { ok = ok and true or false }
end

-- Clean-up for automated tests: only names carrying the test prefix can be removed.
function OPS.delete_scratch(a)
  local p, out = proj(), {}
  if a.timeline then
    if a.timeline:sub(1, 5) ~= "_RCE_" then error("scratch timelines must start with _RCE_", 0) end
    if p:GetCurrentTimeline():GetName() == a.timeline then error("switch away from the scratch timeline first", 0) end
    for i = 1, p:GetTimelineCount() do
      local t = p:GetTimelineByIndex(i)
      if t:GetName() == a.timeline then out.timeline = pool():DeleteTimelines({ t }) and true or false; break end
    end
  end
  if a.folder then
    if a.folder:sub(1, 5) ~= "_RCE_" then error("scratch bins must start with _RCE_", 0) end
    for _, f in ipairs(each(pool():GetRootFolder():GetSubFolderList())) do
      if f:GetName() == a.folder then
        local tls = {}
        for _, c in ipairs(each(f:GetClipList())) do
          local inner = try(c, "GetTimeline")
          if inner then tls[#tls + 1] = inner end
        end
        out.timelines = (#tls == 0 or pool():DeleteTimelines(tls)) and #tls or false
        out.folder = pool():DeleteFolders({ f }) and true or false
      end
    end
  end
  if a.clip then
    if a.clip:sub(1, 4) ~= "rce_" then error("scratch clips must start with rce_", 0) end
    out.clip = pool():DeleteClips({ find_clip(a.clip) }) and true or false
  end
  return out
end

-- Text+ titles can't be resized or moved by script, so each card lives on its own small timeline in a bin and
-- that timeline is placed like a clip: exact frame, exact length, chosen track (upstream issue #74 route).
function OPS.add_title_cards(a)
  local p, mp, target = proj(), pool(), tl()
  if (tonumber(a.track_index) or 0) > target:GetTrackCount("video") then error("video track " .. tostring(a.track_index) .. " does not exist", 0) end
  local root, folder = mp:GetRootFolder(), nil
  for _, f in ipairs(each(root:GetSubFolderList())) do if f:GetName() == a.folder then folder = f end end
  folder = folder or mp:AddSubFolder(root, a.folder)
  if not folder then error("could not create bin " .. tostring(a.folder), 0) end
  local previous = mp:GetCurrentFolder()
  mp:SetCurrentFolder(folder)
  local out = {}
  local ok, err = pcall(function()
    for i, c in ipairs(a.cards) do
      local inner = mp:CreateEmptyTimeline(c.name)
      if not inner then error("could not create timeline " .. c.name, 0) end
      p:SetCurrentTimeline(inner)
      local title = inner:InsertFusionTitleIntoTimeline("Text+")
      if not title then error("Text+ insert failed", 0) end
      local tool = text_tool(title)
      tool:SetInput("StyledText", c.text)
      apply_text_style(tool, a)
      for k, keys in pairs(c.keys or {}) do
        if k ~= "Opacity1" and k ~= "Size" then error("title input not allowed: " .. tostring(k), 0) end
        animate(tool, k, keys, title:GetFusionCompByIndex(1):GetAttrs().COMPN_RenderStartTime)
      end
      local item = try(inner, "GetMediaPoolItem")
      p:SetCurrentTimeline(target)
      if not item then error("this Resolve build gives timelines no media pool item", 0) end
      local placed = each(mp:AppendToTimeline({ { mediaPoolItem = item, startFrame = 0, endFrame = c.frames,
                                                   trackIndex = a.track_index, recordFrame = c.record_frame, mediaType = 1 } }))
      if not placed[1] then error("Resolve refused to place card " .. i .. " (track busy at that frame?)", 0) end
      out[#out + 1] = item_info(placed[1], "video", a.track_index)
    end
  end)
  back_to(target)
  mp:SetCurrentFolder(previous)
  if not ok then return { placed = out, error = tostring(err) } end
  return { placed = out }
end

function OPS.list_projects()
  return { open = proj():GetName(), projects = each(resolve:GetProjectManager():GetProjectListInCurrentFolder()) }
end

-- Saves the open project first: Resolve closes it when it opens another.
function OPS.open_project(a)
  local pm = resolve:GetProjectManager()
  local here = pm:GetCurrentProject()
  if here and here:GetName() == a.name then return { project = a.name, already_open = true } end
  local found = false
  for _, n in ipairs(each(pm:GetProjectListInCurrentFolder())) do if n == a.name then found = true end end
  if not found then error("no project named " .. tostring(a.name) .. " in the Project Manager's current folder", 0) end
  if here and not pm:SaveProject() then error("could not save the open project, so nothing was opened", 0) end
  local p = pm:LoadProject(a.name)
  if not p then error("Resolve could not open " .. tostring(a.name) .. " (open somewhere else, or a message box in Resolve?)", 0) end
  return { project = proj():GetName() }
end

-- Saves the open project first: Resolve closes it when it makes a new one.
function OPS.create_project(a)
  local pm = resolve:GetProjectManager()
  if not pm:SaveProject() then error("could not save the current project, so no new project was made", 0) end
  local p = pm:CreateProject(a.name)
  if not p then error("Resolve refused to create project " .. tostring(a.name) .. " (name already used?)", 0) end
  local applied = {}
  for k, v in pairs(a.settings or {}) do applied[k] = p:SetSetting(k, tostring(v)) and true or false end
  return { name = p:GetName(), settings = applied }
end

function OPS.import_timeline(a)
  local p = proj()
  local t = pool():ImportTimelineFromFile(a.path, { timelineName = a.name, importSourceClips = true })
  if not t then error("Resolve could not import " .. tostring(a.path), 0) end
  p:SetCurrentTimeline(t)
  return { name = t:GetName() }
end

-- Remove caption cards made by add_title_cards: the placed item and its small timeline, only from the named bin.
function OPS.remove_title_cards(a)
  local folder
  for _, f in ipairs(each(pool():GetRootFolder():GetSubFolderList())) do if f:GetName() == a.folder then folder = f end end
  if not folder then error("bin not found: " .. tostring(a.folder), 0) end
  local inbin = {}
  for _, c in ipairs(each(folder:GetClipList())) do inbin[c:GetMediaId()] = c end
  local items, timelines = {}, {}
  for _, id in ipairs(a.item_ids) do
    local it = find_item(id)
    local mp = try(it, "GetMediaPoolItem")
    local inner = mp and inbin[mp:GetMediaId()] and try(mp, "GetTimeline")
    if not inner then error("item " .. id .. " is not a caption card from bin " .. a.folder, 0) end
    items[#items + 1], timelines[#timelines + 1] = it, inner
  end
  local ok = tl():DeleteClips(items, false)
  return { items = ok and #items or 0, timelines = (ok and pool():DeleteTimelines(timelines)) and #timelines or 0 }
end

-- Sets timeline settings such as timelineResolutionWidth/Height; reports what Resolve accepted.
function OPS.set_timeline_settings(a)
  local t, out = tl(), {}
  for k, v in pairs(a.settings or {}) do out[k] = t:SetSetting(k, tostring(v)) and true or false end
  return { applied = out, width = t:GetSetting("timelineResolutionWidth"), height = t:GetSetting("timelineResolutionHeight"),
           scaling = t:GetSetting("timelineInputResMismatchBehavior") }
end

function OPS.reload_bridge()
  reload_requested = true
  return { ok = true }
end

function OPS.batch(a)
  local out = {}
  for i, call in ipairs(a.calls) do
    if call.op == "batch" or call.op == "reload_bridge" or not OPS[call.op] then error("op not allowed in batch: " .. tostring(call.op), 0) end
    local ok, r = pcall(OPS[call.op], call.args or {})
    out[i] = { ok = ok, result = ok and r or nil, error = (not ok) and tostring(r) or nil }
    if not ok then break end
  end
  return out
end

-- Each reply makes Resolve save a file, about 35 ms. Operations that change nothing skip the ack: running one that
-- nobody waits for any more does no harm, and its answer is ack enough. Reads that can take long still ack.
local READS = {}
for _, k in ipairs({ "get_state", "list_timelines", "list_timeline_items", "list_markers", "item_details", "audio_modes",
                     "grade_info", "fx_info", "capabilities" }) do READS[k] = true end
local function quick_read(op, args)
  if not READS[op] then return false end
  if #(args and args.item_ids or {}) > 50 then return false end
  if op ~= "list_timeline_items" then return true end
  local ok, n = pcall(function()  -- a long timeline takes a while to list
    local t, n = tl(), 0
    for _, kind in ipairs({ "video", "audio" }) do
      for i = 1, t:GetTrackCount(kind) or 0 do n = n + #(t:GetItemListInTrack(kind, i) or {}) end
    end
    return n
  end)
  return not ok or n < 400
end
local function only_reads(req)
  if req.op ~= "batch" then return quick_read(req.op, req.args) end
  for _, call in ipairs(req.args and req.args.calls or {}) do if not quick_read(call.op, call.args) then return false end end
  return true
end

-- No delete/rename here: requests carry an id and we answer each id once. mcp_server.py deletes old files.
local me = tostring({}):gsub("table: ", "")  -- unique per run
fu:SetData("claude_bridge_inst", me)  -- in-memory; a newer run overwrites it and this loop exits
local function req_id(raw) return raw and raw:match('"id"%s*:%s*"([^"]*)"') end
-- Ignore a request left from before this run. After a reload that is the one the old copy answered, not whatever is
-- waiting now: that may be new, and skipping it would tell its caller the bridge isn't running.
local last = fu:GetData("claude_bridge_last") or req_id(readreq())
fu:SetData("claude_bridge_last", nil)
log("running (" .. (USE_PREFS and "Fusion.prefs" or "RunScript + token clip") .. " transport). Folder: " .. DIR)

local quick = 0  -- short sleeps left: requests come in bursts, so look more often for about a second after one
while fu:GetData("claude_bridge_inst") == me do
  local raw = readreq()
  local id = req_id(raw)
  local ok, req = false, nil
  if id and id ~= last then ok, req = pcall(json.decode, raw) end
  if ok and type(req) == "table" then
    last, quick = id, 100
    -- The caller deletes request.lua when it gives up and is told nothing was done. So nothing may run unless the ack
    -- went out and the request is still there.
    local reading = only_reads(req)
    local told = reading or reply(id)
    if reading or (told and req_id(readreq()) == id) then
      local good, out = pcall(function()
        local op = OPS[req.op]
        if not op then error("unknown op: " .. tostring(req.op), 0) end
        if req.target then hold_target(req.target) end
        return { id = id, ok = true, result = op(req.args or {}) }
      end)
      if not good then out = { id = id, ok = false, error = tostring(out) } end
      reply(id, json.encode(out))
    else
      log("skipped " .. tostring(req.op) .. ": the caller is no longer waiting")
      if told then reply(id, json.encode({ id = id, ok = false, error = "nothing was done: the request disappeared" })) end
    end
    if reload_requested then
      fu:SetData("claude_bridge_last", id)
      if not loadfile then  -- 21.2+: start the new copy; it takes over and this loop exits
        fu:RunScript(DIR .. "resolve_bridge.lua")
        return
      end
      -- A copy in the bridge folder wins: apps sandboxed by Windows can't write to the real AppData.
      local staged = loadfile(DIR .. "resolve_bridge.lua")
      if staged then return staged() end
      return dofile(BRIDGE_FILE)
    end
  elseif quick > 0 then
    quick = quick - 1
    sleep(0.01)
  else
    sleep(0.1)
  end
end
log("stopped (another copy started).")
end

local ok, err = pcall(main)
if not ok then log("FAILED: " .. tostring(err)) end
