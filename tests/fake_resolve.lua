-- A small stateful stand-in for Resolve's API, for tests/test_bridge_ops.py. It follows the behaviour this project has
-- written down (copies and new timelines become current, titles are always 5 s, lists carry __flags). It is a model of
-- Resolve, not evidence about Resolve. Python supplies: note(key, value), touch(path), export_csv(path, comments).
local n = 0
local function uid(p) n = n + 1; return p .. n end
local function class() local c = {}; c.__index = c; return c end
local function list(t) local r = { __flags = 2097152 }; for i, v in ipairs(t) do r[i] = v end; return r end
local function copy(t) local r = {}; for k, v in pairs(t) do r[k] = v end; return r end
local function drop(t, x) for i = #t, 1, -1 do if t[i] == x then table.remove(t, i) end end end

local project = { name = "demo", timelines = {}, settings = {}, jobs = {} }

local Clip = class()
function Clip:GetMediaId() return self.id end
function Clip:GetName() return self.name end
function Clip:GetClipProperty() return { Type = self.kind, Frames = tostring(self.frames), FPS = self.fps, ["File Path"] = self.path } end
function Clip:SetMetadata(k, v) self[k] = v; return true end
function Clip:GetTimeline() return self.timeline end
local function new_clip(name, frames, fps, path)
  return setmetatable({ id = uid("media"), name = name, frames = frames, fps = fps, path = path, kind = "Video + Audio" }, Clip)
end

local Folder = class()
function Folder:GetName() return self.name end
function Folder:GetClipList() return list(self.clips) end
function Folder:GetSubFolderList() return list(self.subs) end
local function new_folder(name) return setmetatable({ name = name, clips = {}, subs = {} }, Folder) end
local root = new_folder("Master")
local current_folder = root
root.clips = { new_clip("a.mp4", 300, "30", "C:\\v\\a.mp4"), new_clip("slow.mp4", 300, "15", "C:\\v\\slow.mp4"), new_clip("photo.jpg", 1, "30", "C:\\v\\photo.jpg") }
root.clips[3].kind = "Still"

local Tool = class()
Tool.ID = "TextPlus"
function Tool:SetInput(k, v) self.inputs[k] = v; note(k, type(v) == "table" and (v[1] .. "," .. v[2]) or v) end
function Tool:AddModifier(k, id) self.driven = self.driven or {}; self.driven[k] = { SetKeyFrames = function(_, p)
  local f = {}; for at in pairs(p) do f[#f + 1] = at end; table.sort(f)
  for i, at in ipairs(f) do f[i] = at .. "=" .. p[at][1] end; note("keys " .. k, table.concat(f, " ")) end } end
Tool.__index = function(t, k)
  if Tool[k] ~= nil then return Tool[k] end
  local d = rawget(t, "driven"); return d and d[k] and { GetConnectedOutput = function() return { GetTool = function() return d[k] end } end } or nil
end
function Tool:GetInput(k) return self.inputs[k] end
function Tool:GetInputList() return { { GetAttrs = function() return { INPS_ID = "Size" } end } } end

-- Fusion compositions, as real 21.1 behaved: a new one holds MediaIn1 -> MediaOut1, modifiers are tools too, and
-- SetKeyFrames handles are measured from their key.
local Comp = class()
local FxTool = {}
-- Setting names Blackmagic's own Fusion templates use. A name outside the list does nothing in Fusion, so here it is an error.
local INPUTS = {}
for id, names in pairs({
  Background = "Width Height Depth UseFrameFormatSettings Type TopLeftRed TopLeftGreen TopLeftBlue TopLeftAlpha BottomLeftRed BottomLeftGreen BottomLeftBlue BottomLeftAlpha",
  Blur = "Input EffectMask XBlurSize", BrightnessContrast = "Input EffectMask Gain Brightness ClipWhite",
  Custom = "Image1 RedExpression GreenExpression BlueExpression AlphaExpression NumberIn1 NumberIn2",
  EllipseMask = "Center Width Height SoftEdge Invert Angle", RectangleMask = "Center Width Height SoftEdge Invert Angle",
  Merge = "Background Foreground EffectMask Blend Size Angle Center ApplyMode", MediaOut = "Input",
  TextPlus = "Width Height Depth UseFrameFormatSettings StyledText Font Style Size Center CharacterSpacing Opacity1 Red1 Green1 Blue1",
  pEmitter = "Number Lifespan Velocity VelocityVariance Angle AngleVariance Style Region RectRgn.Width RectRgn.Height ParticleStyle.Size ParticleStyle.SizeVariance",
  pRender = "Input Width Height UseFrameFormatSettings PreGenerateFrames OutputMode" }) do
  INPUTS[id] = {}
  for name in names:gmatch("%S+") do INPUTS[id][name] = true end
end
local function known(tool, k) if INPUTS[tool.ID] and not INPUTS[tool.ID][k] then error(tool.ID .. " has no input " .. k, 0) end end
FxTool.__index = function(t, k)
  if FxTool[k] ~= nil then return FxTool[k] end
  return { SetExpression = function(_, e) t.inputs[k] = e end, GetConnectedOutput = function() return { GetTool = function() return t.driven[k] end } end }
end
local function fx_tool(comp, id, name) return setmetatable({ ID = id, Name = name, comp = comp, inputs = {}, driven = {}, from = {} }, FxTool) end
function FxTool:SetInput(k, v)
  known(self, k)
  local group = k:match("^(%w+)Rgn%.")
  if group and self.inputs.Region ~= group .. "Rgn" then return end  -- a region's settings exist only once it is chosen
  self.inputs[k] = v
end
function FxTool:ConnectInput(k, other)
  known(self, k)
  if other.ID == "pRender" and other.inputs.OutputMode ~= "TwoD" then return false end  -- it makes a 3D scene unless told otherwise
  self.from[k] = other
  return true
end
function FxTool:AddModifier(k, id) known(self, k); self.driven[k] = self.comp:AddTool(id); return true end
function FxTool:SetKeyFrames(points) self.points = points end
function FxTool:GetInput(k, f)
  local s = self.driven[k]
  if not s then return self.inputs[k] end
  local a, b
  for at in pairs(s.points) do if at <= f and (not a or at > a) then a = at end; if at >= f and (not b or at < b) then b = at end end
  if a == b then return s.points[a][1] end
  local u = (f - a) / (b - a)
  local p, q, right, left = s.points[a][1], s.points[b][1], s.points[a].RH, s.points[b].LH
  assert(math.abs(right[1] - (b - a) / 3) < 1e-6 and math.abs(left[1] + (b - a) / 3) < 1e-6, "handles are relative to their key")
  local w = 1 - u
  return w * w * w * p + 3 * w * w * u * (p + right[2]) + 3 * w * u * u * (q + left[2]) + u * u * u * q
end
function Comp:AddTool(id) local t = fx_tool(self, id, id .. #self.tools); self.tools[#self.tools + 1] = t; return t end
function Comp:FindTool(name) for _, t in ipairs(self.tools) do if t.Name == name then return t end end end
function Comp:FindToolByID(id) for _, t in ipairs(self.tools) do if t.ID == id then return t end end end
function Comp:GetToolList() return self.tools end
function Comp:GetAttrs() return { COMPN_RenderStartTime = 0 } end
local function new_comp() local c = setmetatable({ tools = {} }, Comp); c.tools = { fx_tool(c, "MediaIn", "MediaIn1"), fx_tool(c, "MediaOut", "MediaOut1") }; return c end

local Item = class()
function Item:GetUniqueId() return self.id end
function Item:GetName() return self.name end
function Item:GetStart() return self.start end
function Item:GetEnd() return self.start + self.duration end
function Item:GetDuration() return self.duration end
function Item:GetLeftOffset() return self.left end
function Item:GetType() return self.type or self.kind end
function Item:GetProperty(k) if k then return self.props[k] end return copy(self.props) end
function Item:SetProperty(k, v) if self.props[k] == nil then return false end
  self.props[k] = k == "AudioVolume" and math.min(v, 30) or v; return true end  -- live: 35.1 dB was accepted and became 30
function Item:GetFades() return copy(self.fades) end
function Item:SetFades(f) self.fades = copy(f); return true end
function Item:GetClipEnabled() return self.enabled end
function Item:SetClipEnabled(v) self.enabled = v; return true end
function Item:GetClipColor() return self.color end
function Item:SetClipColor(v) self.color = v; return true end
function Item:GetFlagList() return list(self.flags) end
function Item:AddFlag(v) self.flags[#self.flags + 1] = v; return true end
function Item:GetMarkers() return self.markers end
function Item:AddMarker(f, color, name, text, duration, data)
  self.markers[f] = { color = color, name = name, note = text, duration = duration, customData = data }; return true
end
function Item:GetMediaPoolItem() return self.clip end
function Item:GetLinkedItems() return list(self.linked) end
function Item:GetSpeed() return { Percentage = self.speed } end
function Item:SetSpeed(s) self.speed = s.Percentage; return true end
function Item:GetSourceStartFrame() return self.left end
function Item:GetSourceEndFrame() return self.left + self.duration end
function Item:GetFusionCompCount() return self.tool and 1 or #self.comps end
function Item:GetFusionCompByIndex()
  local t = self.tool
  return t and { FindToolByID = function() return t end, GetAttrs = function() return { COMPN_RenderStartTime = 0 } end }
end
function Item:GetFusionCompNameList() local r = {}; for i, c in ipairs(self.comps) do r[i] = c.name end; if self.tool then r[1] = "Template" end; return list(r) end
function Item:GetFusionCompByName(name) for _, c in ipairs(self.comps) do if c.name == name then return c end end end
function Item:AddFusionComp() local c = new_comp(); n = n + 1; c.name = "Composition " .. n; self.comps[#self.comps + 1] = c; return c end
-- Notes what really ended up in the composition: "tool.setting" -> value, and the way back from the output to the clip.
local function describe(comp)
  local seen = {}
  local function walk(tool)
    if seen[tool] then return end
    seen[tool] = true
    note("comp", "uses " .. tool.ID)
    for k, v in pairs(tool.inputs) do note("comp", tool.ID .. "." .. k .. "=" .. (type(v) == "table" and table.concat({ v[1], v[2] }, ",") or tostring(v))) end
    for k, m in pairs(tool.driven) do 
      note("comp", tool.ID .. "." .. k .. " moves")
      if m.driven.X then  -- where it is a quarter of the way to its second point
        local f = {}
        for at in pairs(m.driven.X.points) do f[#f + 1] = at end
        table.sort(f)
        note("quarter", m:GetInput("X", f[1] + (f[2] - f[1]) / 4))
      end
    end
    for _, from in pairs(tool.from) do walk(from) end
  end
  walk(comp:FindTool("MediaOut1"))
end
function Item:RenameFusionCompByName(a, b) local c = self:GetFusionCompByName(a); if c then c.name = b; describe(c) end; return c ~= nil end
function Item:DeleteFusionCompByName(name)
  if #self.comps < 2 then return false end  -- real 21.1 keeps the last one
  for i, c in ipairs(self.comps) do if c.name == name then table.remove(self.comps, i); return true end end
  return false
end
function Item:GetTakesCount() return 0 end
-- A clip's colour nodes: self.nodes[n] = { label, grade, lut }. As on free 21.1, nothing can add or name one: a node tree only comes
-- in whole, from a still. Writing to a node that isn't there is refused.
local function copy_nodes(l) local r = {}; for i, x in ipairs(l) do r[i] = copy(x) end; return r end
STILLS = {}  -- file name -> nodes, filled by the tests
function Item:GetNumNodes() return #self.nodes end
function Item:GetNodeGraph()
  local it = self
  return { GetNumNodes = function() return #it.nodes end,
           GetNodeLabel = function(_, n) return it.nodes[n].label end,
           GetLUT = function(_, n) return ((it.nodes[n].lut or ""):gsub("/", "\\")) end,  -- as 21.1 on Windows answers
           SetLUT = function(_, n, path) return it:SetLUT(n, path) end,
           ApplyGradeFromDRX = function(_, path, mode)
             local still = STILLS[path:match("[^\\/]+$")]
             note("still", path .. "|" .. tostring(mode))
             if not still then return false end
             it.nodes = copy_nodes(still)
             return true
           end,
           GetToolsInNode = function(_, n)
             local tools, node = {}, it.nodes[n]
             if node.lut then tools[1] = "LUT: " .. node.lut end
             if node.grade then tools[#tools + 1] = "Primary Balance" end
             return list(tools)
           end }
end
function Item:GetVersionNameList() return list(self.versions) end
function Item:GetCurrentVersion() return { versionName = self.version, versionType = 0 } end
function Item:AddVersion(name)  -- the new one starts as a copy, as in Resolve
  self.saved[self.version] = copy_nodes(self.nodes); self.versions[#self.versions + 1] = name; self.version = name; return true
end
function Item:LoadVersionByName(name)
  self.saved[self.version] = copy_nodes(self.nodes)
  self.version, self.nodes = name, copy_nodes(self.saved[name] or { { label = "" } })
  return true
end
function Item:SetCDL(c)
  local node = self.nodes[tonumber(c.NodeIndex)]
  if not node then return false end
  node.grade = c.Slope
  note("cdl", c.Slope .. "|" .. c.Saturation); note("node", node.label .. "=" .. c.Slope .. "|" .. c.Saturation)
  return true
end
function Item:SetLUT(n, path)
  if not self.nodes[n] then return false end
  self.nodes[n].lut = path; note("lut", path); note("node", self.nodes[n].label .. "=" .. path); return true
end
function Item:CopyGrades(to) for _, x in ipairs(to) do x.nodes = copy_nodes(self.nodes); note("grade_copied", tostring(self.nodes[1].grade)) end; return true end
local Timeline = class()
local function new_item(t, kind, track, name, start, duration, left, clip)
  local it = setmetatable({ id = uid("item"), kind = kind, track = track, name = name, start = start, duration = duration, left = left,
    clip = clip, enabled = true, comps = {}, nodes = { { label = "" } }, versions = { "Version 1" }, version = "Version 1", saved = {}, color = "", flags = {}, markers = {}, linked = {}, speed = 100, fades = { FadeIn = 0, FadeOut = 0 },
    props = kind == "video" and { Pan = 0, Tilt = 0, ZoomX = 1, ZoomY = 1, RotationAngle = 0, Pitch = 0, Yaw = 0, Opacity = 100, FlipX = false, FlipY = false } or { AudioVolume = 0, AudioPan = 0 },
    timeline = t }, Item)
  t.items[#t.items + 1] = it
  return it
end
function Item:AddTransition(o)
  local d = o.duration or 24
  local at = (o.position == "start" and self.start or self:GetEnd()) - math.floor(d / 2)
  local tr = new_item(self.timeline, self.kind, self.track, o.type, at, d, 0)
  tr.type = "transition"
  return tr
end

function Timeline:GetName() return self.name end
function Timeline:GetSetting(k)
  local v = self.settings[k]
  if v == "true" then return true end  -- some builds may hand back booleans
  return v or ({ timelineFrameRate = 30, timelineDropFrameTimecode = "0",
    timelineResolutionWidth = "1920", timelineResolutionHeight = "1080", timelineInputResMismatchBehavior = "scaleToFit" })[k]
end
function Timeline:SetSetting(k, v) self.settings[k] = v; return true end
function Timeline:GetStartFrame() return 108000 end
function Timeline:GetEndFrame() local e = 108000; for _, x in ipairs(self.items) do e = math.max(e, x:GetEnd()) end; return e end
function Timeline:GetCurrentTimecode() return self.tc end
function Timeline:SetCurrentTimecode(tc)
  local h, m, s, f = tc:match("^(%d+):(%d+):(%d+):(%d+)$")
  if not h or tonumber(h) < 1 then return false end
  self.tc, self.playhead = tc, ((h * 60 + m) * 60 + s) * 30 + f
  return true
end
function Timeline:GetTrackCount(kind) return self.tracks[kind] or 0 end
function Timeline:AddTrack(kind) self.tracks[kind] = self.tracks[kind] + 1; return true end
function Timeline:DeleteTrack(kind) self.tracks[kind] = self.tracks[kind] - 1; return true end
function Timeline:SetTrackLock(kind, i, v) note("lock", tostring(v)); return true end
function Timeline:GetItemListInTrack(kind, i)
  local r = {}
  for _, x in ipairs(self.items) do if x.kind == kind and x.track == i then r[#r + 1] = x end end
  return list(r)
end
function Timeline:DeleteClips(l) for _, x in ipairs(l) do drop(self.items, x) end; return true end
function Timeline:SetClipsLinked(l) for _, a in ipairs(l) do for _, b in ipairs(l) do if a ~= b then a.linked[#a.linked + 1] = b end end end; return true end
function Timeline:AddMarker(f, color, name, text, duration)
  if self.markers[f] then return false end
  self.markers[f] = { color = color, name = name, note = text, duration = duration }; return true
end
function Timeline:GetMarkers() return self.markers end
function Timeline:DeleteMarkerAtFrame(f) local had = self.markers[f] ~= nil; self.markers[f] = nil; return had end
function Timeline:InsertFusionTitleIntoTimeline(name)
  local it = new_item(self, "video", 1, name, self.playhead, 150, 0)
  it.tool = setmetatable({ inputs = { Center = { 0.3, 0.7 } } }, Tool)
  return it
end
function Timeline:GetMediaPoolItem() return self.clip end
function Timeline:GetNormalizeAudioModes() return { [1] = "EBU R128", [2] = "YouTube", __flags = 1 } end
-- Real 21.1 raised a quiet clip until its peak was at the limit, whatever loudness was asked for, and still said true.
function Timeline:NormalizeAudioLevel(l, o) for _, x in ipairs(l) do x.props.AudioVolume = 16.1 end; note("normalize", o.normalizationMode .. "|" .. tostring(o.setLevelMode)); return true end
function Timeline:Export(path, kind) touch(path); note("export", kind); return true end

local function add_timeline(name)
  for _, t in ipairs(project.timelines) do if t.name == name then return nil end end
  local t = setmetatable({ name = name, items = {}, markers = {}, settings = {}, tracks = { video = 1, audio = 1, subtitle = 0 },
    tc = "01:00:00:00", playhead = 108000 }, Timeline)
  t.clip = new_clip(name, 100000, "30", "")
  t.clip.timeline, t.clip.kind = t, "Timeline"
  current_folder.clips[#current_folder.clips + 1] = t.clip
  project.timelines[#project.timelines + 1] = t
  project.current = t
  return t
end
function Timeline:DuplicateTimeline(name)
  local t = add_timeline(name)
  if t then for _, x in ipairs(self.items) do new_item(t, x.kind, x.track, x.name, x.start, x.duration, x.left, x.clip) end end
  return t
end

local Pool = class()
function Pool:GetRootFolder() return root end
function Pool:GetCurrentFolder() return current_folder end
function Pool:SetCurrentFolder(f) current_folder = f; return true end
function Pool:AddSubFolder(parent, name) local f = new_folder(name); parent.subs[#parent.subs + 1] = f; current_folder = f; return f end
function Pool:ImportMedia(paths)
  local out = {}
  for i, p in ipairs(paths) do out[i] = new_clip(p:match("[^\\/]+$"), 60, "30", p); current_folder.clips[#current_folder.clips + 1] = out[i] end
  return list(out)
end
function Pool:ExportMetadata(path, clips) export_csv(path, clips[1].Comments); return true end
function Pool:CreateEmptyTimeline(name) return add_timeline(name) end
function Pool:CreateTimelineFromClips(name, clips)
  local t = add_timeline(name)
  if t then for _, c in ipairs(clips) do self:AppendToTimeline({ { mediaPoolItem = c, startFrame = 0, endFrame = c.frames } }) end end
  return t
end
function Pool:AppendToTimeline(specs)
  local t, out = project.current, {}
  for _, s in ipairs(specs) do
    local start, track = s.recordFrame or t:GetEndFrame(), s.trackIndex or 1
    local duration = math.floor((s.endFrame - s.startFrame) * 30 / tonumber(s.mediaPoolItem.fps) + 0.5)
    if s.mediaPoolItem.kind == "Still" then duration = 150 end  -- like Resolve: always the default still length
    local made = {}
    for i, kind in ipairs({ "video", "audio" }) do
      if not s.mediaType or s.mediaType == i then
        if track > t.tracks[kind] then return list(out) end
        made[#made + 1] = new_item(t, kind, track, s.mediaPoolItem.name, start, duration, s.startFrame, s.mediaPoolItem)
      end
    end
    if #made > 1 then t:SetClipsLinked(made) end
    for _, x in ipairs(made) do out[#out + 1] = x end
  end
  return list(out)
end
function Pool:DeleteTimelines(l) for _, t in ipairs(l) do drop(project.timelines, t); drop(root.clips, t.clip) end; return true end

local pool = setmetatable({}, Pool)
function project:GetSetting(k) return k == "colorScienceMode" and "davinciYRGB" or nil end
function project:GetName() return self.name end
function project:GetMediaPool() return pool end
function project:GetCurrentTimeline() return self.current end
function project:SetCurrentTimeline(t) self.current = t; return true end
function project:GetTimelineCount() return #self.timelines end
function project:GetTimelineByIndex(i) return self.timelines[i] end
function project:RefreshLUTList() return true end
function project:ExportCurrentFrameAsStill(path) touch(path); return true end
function project:GetRenderPresetList() return list({ "H.264 Master" }) end
function project:LoadRenderPreset(p) return p == "H.264 Master" end
function project:SetRenderSettings(s) note("render_dir", s.TargetDir); return true end
function project:AddRenderJob() self.jobs[#self.jobs + 1] = { JobId = uid("job") }; return self.jobs[#self.jobs].JobId end
function project:GetRenderJobList() return list(self.jobs) end
function project:GetRenderJobStatus() return { JobStatus = "Ready" } end
function project:StartRendering() note("render", "started"); return true end
function project:IsRenderingInProgress() return false end

local manager = { GetCurrentProject = function() return project end, SaveProject = function() note("saved", 1); return true end }
local project_name = project:GetName()
function project:GetName() return project_name end
function manager:GetProjectListInCurrentFolder() return { project_name, "Holiday", "Locked" } end
function manager:LoadProject(name)
  if name == "Locked" then return nil end
  note("loaded", name)
  project_name = name
  return project
end
resolve = { EXPORT_OTIO = "otio", EXPORT_FCPXML_1_10 = "fcpxml", EXPORT_EDL = "edl", EXPORT_AAF = "aaf", EXPORT_DRT = "drt",
  EXPORT_NONE = "none", EXPORT_AAF_NEW = "new", NORMALIZE_AUDIO_SET_LEVEL_RELATIVE = "relative",
  NORMALIZE_AUDIO_SET_LEVEL_INDEPENDENT = "independent",
  GetProjectManager = function() return manager end,
  GetMediaStorage = function() return { AddItemListToMediaPool = function(_, paths) return pool:ImportMedia(paths) end } end,
  GetVersionString = function() return "fake" end, GetCurrentPage = function() return "edit" end,
  OpenPage = function(_, p) note("page", p); return true end }
resolve.GetProductName = function() return "DaVinci Resolve" end
-- What this fake owns: every Fusion tool but one, and two fonts. The planar tracker answers to its full name only, as in real 21.1.
fusion.GetRegAttrs = function(_, id) if id ~= "RemoveNoise" and id ~= "PlanarTracker" then return { REGS_ID = id } end end
fusion.FontManager = { GetFontList = function() return { Arial = { Bold = "" }, Impact = { Regular = "" } } end }
add_timeline("Main")
