"""High-level edit__ tools built on the Lua bridge and FFmpeg.

Rules every mutating tool follows:
- Without confirm=true it only returns a preview of what it would do.
- It checks first, acts, then reads the timeline back. Results carry an `_operation` block
  (status, verification, changes, warnings), an idea borrowed from the upstream Resolve MCP.
- Clips are never deleted before their replacement exists with the grade and settings copied onto it.
Responses are compact by default; pass detail/limit for more.
"""
import array
import contextlib
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import tempfile
import time
from fractions import Fraction

import effects
import framing
import luts
import mcp_server as M
from creative import executor
from creative.recipes import RECIPES, build as build_recipe

S, I, B, N = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}, {"type": "number"}
IDS = {"type": "array", "items": S}
WHEN = {"type": ["integer", "string"], "description": "Absolute timeline frame or timecode like 01:00:12:05"}
TRACK = {"type": "integer", "minimum": 1}
I0, N0 = {"type": "integer", "minimum": 0}, {"type": "number", "minimum": 0}
POINT = {"type": "array", "items": N}
CONFIRM = {"type": "boolean", "description": "Omit for a preview. Set true only after the user approves."}
SEGMENTS = {"type": "array", "items": {"type": "object", "properties": {"start": N0, "end": N0, "text": S},
                                       "required": ["start", "end", "text"]},
            "description": "Caption lines in seconds. Omit to transcribe `path` instead."}
AUDIT = os.path.join(M.DIR, "audit.jsonl")
CAPTION_BIN = "Captions (Resolve Creative Editor)"
CARD_SECONDS = 5  # Text+ is inserted at Resolve's standard 5 s length and can't be lengthened by script


def T(name, desc, props=None, req=()):
    return {"name": name, "description": desc,
            "inputSchema": {"type": "object", "properties": props or {}, "required": list(req)}}


TOOLS = [
    T("doctor", "Check Python, FFmpeg, transcription, the upstream engine and the live Resolve bridge."),
    T("timeline_summary", "Compact health check of the current timeline: per-track counts, gaps, overlaps, "
      "transitions and reused source clips, with timecodes. Run before editing. limit caps listed issues.",
      {"limit": I}),
    T("inspect_range", "Items between two points (frames or timecodes). details=true adds speed, fades, "
      "changed transform and audio settings, links and the number of Fusion compositions. For grades use review_color.", {"start": WHEN, "end": WHEN, "details": B}, ["start", "end"]),
    T("find_media", "Search the media pool by name. Returns id, name, frames, fps.", {"query": S, "limit": I}),
    T("snapshot_timeline", "Duplicate the current timeline as a timestamped backup and stay on the original.",
      {"label": S}),
    T("place_clips", "Put media-pool clips on the timeline at exact frames. Source range is [start_frame, end_frame) "
      "in the clip's own frames. Refuses anything that would overwrite existing items.",
      {"clips": {"type": "array", "items": {"type": "object", "properties": {
          "clip": S, "start_frame": I, "end_frame": I, "record": WHEN, "track_index": TRACK,
          "media_type": {"type": "integer", "enum": [1, 2], "description": "1 video only, 2 audio only"}},
          "required": ["clip", "record"]}}, "confirm": CONFIRM}, ["clips"]),
    T("move_item", "Move a clip (and its linked audio/video) to a new frame or track. Builds the replacement first and "
      "copies grade, transform, audio levels, fades, colour, flags and markers onto it. Keyframes are not copied.",
      {"item_id": S, "record": WHEN, "track_index": TRACK, "include_linked": B, "confirm": CONFIRM},
      ["item_id", "record"]),
    T("trim_item", "Trim a clip (and its linked audio/video). Positive frames shorten that end, negative extend it into "
      "spare source media. Same settings-preserving method as move_item.",
      {"item_id": S, "head_frames": I, "tail_frames": I, "include_linked": B, "confirm": CONFIRM}, ["item_id"]),
    T("set_enabled", "Disable or enable clips: a reversible alternative to deleting them.",
      {"item_ids": IDS, "enabled": B}, ["item_ids", "enabled"]),
    T("set_fades", "Set video or audio fade-in/out lengths in frames on clips, with read-back.",
      {"item_ids": IDS, "fade_in": I0, "fade_out": I0}, ["item_ids"]),
    T("add_transition", "Add a native transition at the start or end of a clip (Resolve 21.1+). Needs spare source "
      "frames on both sides of the cut.",
      {"item_id": S, "type": S, "position": {"type": "string", "enum": ["start", "end"]},
       "alignment": {"type": "string", "enum": ["left", "center", "right"]}, "duration": I0,
       "category": {"type": "string", "enum": ["simple", "fusion", "ofx", "audio"]}}, ["item_id"]),
    T("set_audio", "Set clip volume (dB) and/or pan (-100..100) on audio items, with read-back.",
      {"item_ids": IDS, "volume_db": {**N, "maximum": 30}, "pan": N}, ["item_ids"]),
    T("normalize_audio", "Bring audio clips to a loudness: YouTube -14 LUFS, EBU R128 -23, or target_loudness. The sound is measured and the clip volume "
      "set from it, replacing the volume it had; `partial` means a loud peak or Resolve's +30 dB limit stops it short. Modes without a loudness use Resolve's own.",
      {"item_ids": IDS, "mode": S, "target_level": {"type": "number", "description": "highest peak allowed, dBTP, default -1"},
       "target_loudness": {"type": "number", "description": "LUFS, instead of the mode's own"},
       "independent": {"type": "boolean", "description": "Level each clip separately instead of keeping balance"},
       "confirm": CONFIRM}, ["item_ids"]),
    T("set_speed", "Change clip speed (percentage, 0 = freeze). Doesn't ripple the timeline.",
      {"item_id": S, "percentage": N0, "confirm": CONFIRM}, ["item_id", "percentage"]),
    T("copy_grade", "Copy one clip's grade onto other clips.", {"from_id": S, "to_ids": IDS, "confirm": CONFIRM},
      ["from_id", "to_ids"]),
    T("add_markers", "Add several timeline markers at once.",
      {"markers": {"type": "array", "items": {"type": "object", "properties": {
          "at": WHEN, "name": S, "note": S, "color": S, "duration": I0}, "required": ["at"]}}}, ["markers"]),
    T("add_audio_markers", "Mark silences or musical onsets found in a file. dry_run only lists them. Measurements, "
      "not edit decisions. timeline_offset_frames is where the file starts relative to the timeline start.",
      {"path": S, "kind": {"type": "string", "enum": ["silence", "beats"]}, "timeline_offset_frames": I,
       "color": S, "noise_db": N, "min_duration": N, "max_markers": I, "dry_run": B}, ["path", "kind"]),
    T("add_captions", "Editable Text+ captions at exact times and lengths, from segments or by transcribing `path`. "
      "record is where the audio starts (default timeline start). Each caption is a small timeline in a bin, "
      "placed like a clip; long lines are split. dry_run only lists them.",
      {"path": S, "segments": SEGMENTS, "record": WHEN, "track_index": TRACK, "max_chars": I, "model": S, "language": S,
       "font": S, "size": N, "y": N, "animation": {"type": "string", "enum": ["none", "fade", "pop"]},
       "folder": {"type": "string", "description": "bin for the caption timelines"}, "limit": I, "dry_run": B, "confirm": CONFIRM}),
    T("export_srt", "Write an .srt subtitle file from segments or by transcribing `path`. Import it in Resolve with "
      "File > Import > Subtitle (importing subtitles by script can crash Resolve 21).",
      {"path": S, "segments": SEGMENTS, "output": S, "model": S, "language": S, "max_chars": I}),
    T("export_timeline", "Export the current timeline as OTIO, FCPXML, EDL, AAF or DRT for review or hand-off.",
      {"format": {"type": "string", "enum": ["OTIO", "FCPXML", "EDL", "AAF", "DRT"]}, "output": S}, ["format"]),
    T("review_framing", "Pictures of clips as framed now, with a rule-of-thirds grid, so you can judge composition: subject "
      "off balance, too much headroom, no room in front of a face, crooked horizon. Changes nothing. Default is every video "
      "clip, 8 per call; follow next_offset. at is the moment in each clip (0-1, default 0.5); check 0.1 and 0.9 if things move.",
      {"item_ids": IDS, "start": WHEN, "end": WHEN, "at": N, "limit": I, "offset": I}),
    T("fix_framing", "Reframe clips with zoom, position and rotation, never leaving black edges. Look at review_framing first. "
      "Points are 0-1 across that picture: x from left, y from top. Preview returns before | after pictures: check them. It "
      "can't change the camera's viewpoint or follow movement. Leave deliberate framing alone.",
      {"fixes": {"type": "array", "items": {"type": "object", "properties": {
          "item_id": S, "subject": dict(POINT, description="[x, y] of the main subject; for people, the eyes"),
          "target": dict(POINT, description="[x, y] where it should go. Default: upper third, nearest third or centre"),
          "facing": {"type": "string", "enum": ["left", "right"], "description": "Leaves room on that side"},
          "level": dict(POINT, description="[x1, y1, x2, y2] along a line that should be level or upright"),
          "zoom": {"type": "number", "description": "Extra zoom, 1 = none, 1.2 = 20% tighter"},
          "max_zoom": {"type": "number", "description": "Limit on total zoom, default 1.5"}}, "required": ["item_id"]}},
       "at": N, "confirm": CONFIRM}, ["fixes"]),
    T("review_color", "Pictures and measurements of clips before grading: brightness, clipping, colour cast, saturation, and which "
      "clips differ from the rest. Changes nothing. Same choices as review_framing. Numbers describe, they don't prove a mistake.",
      {"item_ids": IDS, "start": WHEN, "end": WHEN, "at": N, "limit": I, "offset": I,
       "scopes": {"type": "boolean", "description": "also a waveform (brightness from left to right) and a vectorscope (colour) under each picture"}}),
    T("grade", "Grade ungraded clips. Look at review_color first; correct before adding a look. Preview shows before | after. Goes into a "
      "new colour version; refuses clips that already have a grade. Afterwards you get Resolve's own frames of the first 4 clips: check them.",
      {"fixes": {"type": "array", "items": {"type": "object", "properties": {
          "item_id": S, "neutral": dict(POINT, description="[x, y] of something that should be grey or white, 0-1 in the picture"),
          "exposure": {"type": "number", "description": "-2 to 2, 0.1 is subtle"},
          "contrast": {"type": "number", "description": "-0.5 to 1, 0.1 is subtle"},
          "warmth": {"type": "number", "description": "-3 cooler to 3 warmer"},
          "saturation": {"type": "number", "description": "1 = unchanged"},
          "look": {"type": "string", "enum": list(effects.LOOKS)}, "strength": {"type": "number", "description": "0-1"},
          "match_to": {"type": "string", "description": "id of a clip whose colours to match"}}, "required": ["item_id"]}},
       "at": N, "confirm": CONFIRM}, ["fixes"]),
    T("film_look", "Put a film-style look (3D LUT) on clips, on top of edit__grade. Correct and match the clips with grade first: a "
      "look can't repair them. Use one look, at one strength, for a whole scene. Preview shows before | after of up to 4 clips. "
      "Looks: " + "; ".join(f"{k} = {v['about']}" for k, v in luts.LOOKS.items()) + ".",
      {"item_ids": IDS, "look": {"type": "string", "enum": list(luts.LOOKS)},
       "strength": {"type": "number", "description": "0-1, default 0.8; 0.5 is gentle"},
       "lut": {"type": "string", "description": "instead of look: a name made by make_lut"}, "at": N, "confirm": CONFIRM}, ["item_ids"]),
    T("node_grade", "Grade ungraded clips with every correction in its own labelled node, so the user can adjust each on the Color page: exposure in "
      "Exposure; neutral and warmth in White Balance; contrast in Contrast; look in Look; saturation in Output. Skin stays empty: a script can't select "
      "skin, so that is done by hand. Uses a node template still from the templates folder. Use it instead of grade and film_look, not on top of them.",
      {"fixes": {"type": "array", "items": {"type": "object", "properties": {
          "item_id": S, "exposure": {"type": "number", "description": "-2 to 2, 0.1 is subtle"},
          "neutral": dict(POINT, description="[x, y] of something that should be grey or white, 0-1 in the picture"),
          "warmth": {"type": "number", "description": "-3 cooler to 3 warmer"},
          "contrast": {"type": "number", "description": "-0.5 to 1, 0.1 is subtle"},
          "look": {"type": "string", "enum": [*effects.LOOKS, *luts.LOOKS]},
          "strength": {"type": "number", "description": "of the look, 0-1, default 0.8"},
          "saturation": {"type": "number", "description": "1 = unchanged"}}, "required": ["item_id"]}},
       "template": {"type": "string", "description": "name of a still in the templates folder; default the highest version"},
       "at": N, "confirm": CONFIRM}, ["fixes"]),
    T("make_lut", "Write .cube files into Resolve's LUT folder without touching the timeline: one look, `all` of them, or one learned "
      "from up to 12 reference pictures or videos on this computer that the user may use. Learning reads tones, tint and colour strength; "
      "it can't copy a grade exactly. For Rec.709 pictures: log and HDR footage needs a Color Space Transform before it.",
      {"look": {"type": "string", "enum": [*luts.LOOKS, "all"]}, "pictures": {"type": "array", "items": S, "description": "file paths"},
       "strength": {"type": "number", "description": "0-1, default 1"}, "name": S}),
    T("add_effect", "Movement and effects on one clip through Fusion: push_in, pull_out, pan_left, pan_right, punch_in, shake, vignette, "
      "blur, focus_in (starts blurred), glow, grain, halftone, and accents on a cut: flash, zoom_blur, glitch. box shows the clip small over the track "
      "below until frame `at`. One movement per clip, plus others. Do it last: move and trim refuse the clip afterwards.",
      {"item_id": S, "effects": {"type": "array", "items": {"type": "object", "properties": {
          "type": {"type": "string", "enum": list(effects.FX_NAMES)}, "amount": {"type": "number", "description": "0-1, default 0.5"},
          "at": {"type": "integer", "description": "punch_in, box, flash, zoom_blur, glitch: frame within the clip"}}, "required": ["type"]}},
       "focus": dict(POINT, description="[x, y] a zoom goes towards, 0-1"), "confirm": CONFIRM}, ["item_id", "effects"]),
    T("apply_recipe", "Put a ready-made Fusion recipe on one clip: masks, light, titles, particles, compositing. Call create__recipes for what each "
      "does, its controls and when not to use it. Same rules as add_effect: one composition per clip, last step, undo with remove_look.",
      {"item_id": S, "recipe": {"type": "string", "enum": list(RECIPES)}, "controls": {"type": "object", "description": "the recipe's own settings by name, from create__recipes"}, "confirm": CONFIRM}, ["item_id", "recipe"]),
    T("remove_look", "Undo edit__film_look, edit__grade or edit__node_grade (what=grade: takes off the look if there is one, otherwise the grade), edit__add_effect or edit__apply_recipe. Refuses grades and "
      "compositions it didn't make, or where anything was added since; changed settings inside an effect are lost with it.",
      {"item_ids": IDS, "what": {"type": "string", "enum": ["grade", "effect"]}, "confirm": CONFIRM}, ["item_ids", "what"]),
    T("rough_cut", "Make a NEW timeline from one media-pool clip without its silences, split at scene changes, or from ranges you give. "
      "The open timeline is untouched. Preview lists the pieces and the longest pauses removed.",
      {"clip": S, "mode": {"type": "string", "enum": ["silence", "scenes"]}, "keep": {"type": "array", "items": POINT,
       "description": "[[start, end], ...] in seconds, instead of a mode"}, "min_duration": {"type": "number", "description":
       "shortest silence to cut, seconds, default 0.7"}, "noise_db": N, "padding": N, "threshold": N, "name": S, "confirm": CONFIRM}, ["clip"]),
    T("qc_file", "Quality check a rendered file: loudness (LUFS, true peak), black frames, frozen frames, silence.",
      {"path": S}, ["path"]),
    T("batch", "Run several edit__ tools in order with one backup, stopping at the first failure. Each operation is "
      "{tool, args}. confirm applies to all of them.",
      {"operations": {"type": "array", "items": {"type": "object", "properties": {"tool": S, "args": {"type": "object"}},
                                                  "required": ["tool"]}}, "confirm": CONFIRM}, ["operations"]),
    T("creative_guide", "How to make an edit that feels cinematic: choosing shots, rhythm, layers, Fusion, colour and the checks that catch mistakes. "
      "Read it before making a reel, recreating a reference, or when asked for something amazing.", {}),
    T("audit_log", "Recent changes made through this server.", {"limit": I}),
]
NAMES = {t["name"] for t in TOOLS}


# ---------- frame rates and timecode ----------
NTSC = {23.976: Fraction(24000, 1001), 29.97: Fraction(30000, 1001), 47.952: Fraction(48000, 1001),
        59.94: Fraction(60000, 1001), 119.88: Fraction(120000, 1001)}


def parse_fps(value):
    """Resolve reports rates like 30, '29.97' or '23.976'. Returns an exact Fraction."""
    match = re.search(r"\d+(?:\.\d+)?", str(value if value is not None else ""))
    if not match:
        raise ValueError(f"unreadable frame rate: {value!r}")
    rate = float(match.group())
    for nominal, exact in NTSC.items():
        if abs(rate - nominal) < 0.01:
            return exact
    return Fraction(rate).limit_denominator(1001)


def frame_to_tc(frame, fps, drop=False):
    base = round(float(fps))
    frame = int(frame)
    if drop:  # SMPTE drop frame: skip 2 (or 4) frame numbers each minute except every tenth
        skip = round(base / 15)
        per_ten, per_minute = base * 600 - skip * 9, base * 60 - skip
        tens, rest = divmod(frame, per_ten)
        frame += skip * 9 * tens + (skip * ((rest - skip) // per_minute) if rest > skip else 0)
    sep = ";" if drop else ":"
    return (f"{frame // (base * 3600):02d}:{frame // (base * 60) % 60:02d}:{frame // base % 60:02d}"
            f"{sep}{frame % base:02d}")


def tc_to_frame(tc, fps, drop=False):
    parts = [int(x) for x in re.split(r"[:;.]", tc.strip())]
    if len(parts) != 4:
        raise ValueError(f"timecode must look like 01:00:12:05, got {tc!r}")
    h, m, s, f = parts
    base = round(float(fps))
    frame = ((h * 60 + m) * 60 + s) * base + f
    if drop:
        minutes = h * 60 + m
        frame -= round(base / 15) * (minutes - minutes // 10)
    return frame


def seconds_to_frames(seconds, fps):
    return round(Fraction(str(seconds)) * fps)


# ---------- bridge access, cache, audit ----------
_cache = {}
_target = None  # {project, timeline} of the edit in progress; every bridge call in it is held to that timeline
_backup = None  # newest backup made by the edit in progress
_previewed = {}  # what was previewed -> the timeline it was previewed on


def invalidate():
    _cache.clear()


def _b(op, **args):
    executor.note(op, args)
    try:
        res = M.call_bridge(op, args, target=_target) if _target else M.call_bridge(op, args)
    except ConnectionError:  # it was never picked up
        executor.never_ran(op, args)
        raise
    if not res.get("ok"):
        said = res.get("error", "bridge error")
        if said.startswith("timeline item not found"):  # the bridge looks clips up before it touches anything
            executor.never_ran(op, args)
        raise RuntimeError(said)
    return res.get("result")


def _cached(key, fetch, ttl=3.0):
    """Short-lived cache so one tool call (or a quick sequence) doesn't re-read the timeline. Writes invalidate it."""
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < ttl:
        return hit[1]
    value = fetch()
    _cache[key] = (time.monotonic(), value)
    return value


def _list(value):
    return value if isinstance(value, list) else []


def _state():
    return _cached("state", lambda: _b("get_state"))


def here():
    """The timeline that is open right now, as the executor names it."""
    invalidate()
    s = _state()
    return f"{s.get('project')} / {s['timeline']}" if s.get("timeline") else None


def _clock():
    state = _state()
    if not state.get("timeline"):
        raise RuntimeError("no current timeline")
    fps = parse_fps(state["timeline_fps"])
    return fps, str(state.get("timeline_drop_frame")) in ("1", "true", "True") and round(float(fps)) % 30 == 0, state


def _read():
    """State and both item lists in one trip."""
    out = _b("batch", calls=[{"op": "get_state", "args": {}}, {"op": "list_timeline_items", "args": {"track_type": "video"}},
                             {"op": "list_timeline_items", "args": {"track_type": "audio"}}])
    now = time.monotonic()
    if out[0].get("ok"):
        _cache["state"] = (now, out[0]["result"])
    for part in out:
        if not part.get("ok"):
            raise RuntimeError(part.get("error", "bridge error"))
    _cache["items"] = (now, _list(out[1]["result"]) + _list(out[2]["result"]))


def _items():
    hit = _cache.get("items")
    if not hit or time.monotonic() - hit[0] >= 3.0:
        _read()
    return _cache["items"][1]


def _media():
    return _cached("media", lambda: _list(_b("list_media")), ttl=10.0)


def _frame(value):
    """Absolute timeline frame from an int or a timecode string."""
    if isinstance(value, bool) or value is None:
        raise ValueError("expected a frame number or timecode")
    if isinstance(value, (int, float)):
        return int(value)
    fps, drop, _ = _clock()
    return tc_to_frame(str(value), fps, drop)


def _tc(frame):
    fps, drop, _ = _clock()
    return frame_to_tc(frame, fps, drop)


def log_audit(tool, args, status):
    try:
        with open(AUDIT, "a", encoding="utf-8") as f:
            f.write(json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "tool": tool, "args": args,
                                "status": status}, ensure_ascii=False, default=str) + "\n")
    except OSError:
        pass


def _op(status, verified=None, changes=None, warnings=(), **payload):
    verification = "unverified" if verified is None else ("passed" if verified else "contradiction")
    payload["_operation"] = {"status": status, "verification": verification, "changes": changes or {},
                             "warnings": list(warnings)}
    return payload


def _blocked(reason):
    return _op("blocked", reason=reason)


def _preview(plan, warnings=()):
    return _op("preview", plan=plan, warnings=warnings, next="Show this to the user; call again with confirm=true.")


# ---------- read-only inspection ----------
def analyze(items, limit=10, tc=str):
    """Pure timeline analysis: gaps, overlaps, transitions, reused source clips."""
    tracks, gaps, overlaps, used, transitions = {}, [], [], {}, 0
    for it in items:
        if it.get("type") == "transition":
            transitions += 1
            continue
        tracks.setdefault((it["track_type"], it["track"]), []).append(it)
        if it["track_type"] == "video" and it.get("type") != "generator":
            used.setdefault(it["name"], []).append(it["start"])
    for (kind, track), row in sorted(tracks.items()):
        row.sort(key=lambda x: x["start"])
        for a, b in zip(row, row[1:]):
            where = f"{'V' if kind == 'video' else 'A'}{track}"
            if b["start"] > a["end"]:
                gaps.append({"track": where, "at": tc(a["end"]), "frames": b["start"] - a["end"]})
            elif b["start"] < a["end"]:
                overlaps.append({"track": where, "at": tc(b["start"]), "frames": a["end"] - b["start"],
                                 "items": [a["id"], b["id"]]})
    reused = {n: [tc(s) for s in starts] for n, starts in sorted(used.items()) if len(starts) > 1}
    return {"items": len(items) - transitions, "transitions": transitions,
            "tracks": {f"{'V' if k == 'video' else 'A'}{t}": len(r) for (k, t), r in sorted(tracks.items())},
            "gaps": {"count": len(gaps), "first": gaps[:limit]},
            "overlaps": {"count": len(overlaps), "first": overlaps[:limit],
                         "note": "Same-track audio overlaps are usually crossfades." if overlaps else None},
            "reused_clips": reused}


def timeline_summary(a):
    items = _items()  # reads the state too
    _, _, state = _clock()
    report = analyze(items, a.get("limit") or 10, _tc)
    report.update({"timeline": state["timeline"], "fps": state["timeline_fps"],
                   "range": [_tc(state["timeline_start_frame"]), _tc(state["timeline_end_frame"])]})
    return report


DEFAULTS = {"Pan": 0, "Tilt": 0, "ZoomX": 1, "ZoomY": 1, "RotationAngle": 0, "Opacity": 100, "CropLeft": 0,
            "CropRight": 0, "CropTop": 0, "CropBottom": 0, "FlipX": False, "FlipY": False, "CompositeMode": 0,
            "AudioVolume": 0, "AudioPan": 0, "AudioPitchSemiTones": 0}


def inspect_range(a):
    items = _items()
    start, end = _frame(a["start"]), _frame(a["end"])
    hits = [x for x in items if x["start"] < end and start < x["end"]]
    rows = [{"id": x["id"], "name": x["name"], "track": f"{x['track_type'][0].upper()}{x['track']}",
             "type": x.get("type"), "in": _tc(x["start"]), "out": _tc(x["end"]), "frames": x["duration"],
             "source_start": x.get("source_start")} for x in sorted(hits, key=lambda x: (x["start"], x["track_type"]))]
    if a.get("details") and rows:
        details = {d["id"]: d for d in _list(_b("item_details", item_ids=[r["id"] for r in rows if r["type"] != "transition"]))}
        for r in rows:
            d = details.get(r["id"])
            if d:
                props = d.get("properties") or {}
                r.update({"speed": (d.get("speed") or {}).get("Percentage"), "fades": d.get("fades"),
                          "enabled": d.get("enabled"), "color": d.get("color") or None, "markers": len(d.get("markers") or {}),
                          "linked": d.get("linked"), "fusion_comps": d.get("fusion_comps"),
                          "changed_settings": {k: v for k, v in props.items()
                                               if k in DEFAULTS and v != DEFAULTS[k]}})
    return {"range": [_tc(start), _tc(end)], "count": len(rows), "items": rows}


def find_media(a):
    query, limit = (a.get("query") or "").lower(), a.get("limit") or 20
    hits = [m for m in _media() if query in (m.get("name") or "").lower()]
    return {"count": len(hits), "media": [{k: m.get(k) for k in ("id", "name", "frames", "fps", "type")}
                                          for m in hits[:limit]]}


def _unique(pattern="%Y%m%d-%H%M%S"):
    """A time stamp for names that must not repeat, even for two edits within one second."""
    now = time.time()
    return time.strftime(pattern, time.localtime(now)) + f"-{int(now * 1000) % 1000:03d}"


def snapshot_timeline(a):
    current = _state()["timeline"]
    if not current:
        return _blocked("no current timeline")
    global _backup
    name = f"{current} {a.get('label') or 'backup'} {_unique()}"
    _b("duplicate_timeline", name=name)  # Resolve makes the copy current
    _backup = name
    _b("set_current_timeline", name=current)  # the bridge retries until Resolve stays on it
    invalidate()
    ok = name in _list(_b("list_timelines")) and _b("get_state")["timeline"] == current
    if not ok:
        raise RuntimeError(f"backup made, but Resolve did not return to {current}; nothing was edited")
    return _op("success" if ok else "partial", ok, {"created_timeline": name}, snapshot=name)


# ---------- placing clips ----------
def _clip(ref):
    hits = [m for m in _media() if m.get("id") == ref] or [m for m in _media() if m.get("name") == ref]
    if len(hits) != 1:
        raise ValueError(f"need exactly one media-pool clip matching {ref!r}, found {len(hits)}")
    return hits[0]


def _no_track(kind, track):
    """Why nothing can go on this track, or None. (A bridge from before 2026-12-22 doesn't report the counts.)"""
    have = (_state().get("tracks") or {}).get(kind)
    if have is not None and track > have:
        return f"there is no {kind} track {track}; add it first with legacy__add_track"
    return None


def _collides(kind, track, start, end, ignore=()):
    for x in _items():
        if (x["track_type"] == kind and x["track"] == track and x["id"] not in ignore
                and x.get("type") != "transition" and x["start"] < end and start < x["end"]):
            return x
    return None


def _timeline_frames(clip, source_frames, fps):
    """Length on the timeline. Resolve keeps real time when rates differ; 23.976 against 24 counts as equal."""
    try:
        clip_fps = round(float(parse_fps(clip.get("fps"))))
    except ValueError:  # stills and some audio report no rate
        clip_fps = 0
    return math.ceil(Fraction(source_frames * round(float(fps)), clip_fps)) if clip_fps else source_frames


def place_clips(a):
    plan, warnings = [], []
    fps, _, state = _clock()
    start = state["timeline_start_frame"]
    for spec in a["clips"]:
        clip = _clip(spec["clip"])
        first = spec.get("start_frame") or 0
        last = spec.get("end_frame") or int(float(clip.get("frames") or 0))
        record, track = _frame(spec["record"]), spec.get("track_index") or 1
        if record < start:
            return _blocked(f"{clip['name']}: {_tc(max(0, record))} is before the timeline starts ({_tc(start)})")
        if last <= first:
            return _blocked(f"{clip['name']}: end_frame must be greater than start_frame")
        kinds = {1: ["video"], 2: ["audio"]}.get(spec.get("media_type"), ["video", "audio"])
        length = _timeline_frames(clip, last - first, fps)
        for kind in kinds:
            hit = _collides(kind, track, record, record + length)
            if hit:
                return _blocked(f"{clip['name']} would overwrite {hit['name']} on {kind[0].upper()}{track} at {_tc(hit['start'])}")
            for p in plan:  # clips in the same request must not overlap each other either
                p_kinds = {1: ["video"], 2: ["audio"]}.get(p["media_type"], ["video", "audio"])
                if (kind in p_kinds and p["track_index"] == track and p["record_frame"] < record + length
                        and record < p["record_frame"] + p["frames"]):
                    return _blocked(f"{clip['name']} overlaps {p['name']} in this same request at {_tc(record)}")
        has = {k for k in kinds if k in (clip.get("type") or "").lower()} or set(kinds[:1])
        missing = next(filter(None, (_no_track(kind, track) for kind in sorted(has))), None)
        if missing:
            return _blocked(f"{clip['name']}: {missing}")
        plan.append({"clip": clip["id"], "name": clip["name"], "lands_on": sorted(has), "start_frame": first, "end_frame": last,
                     "record_frame": record, "track_index": track, "media_type": spec.get("media_type"),
                     "still": clip.get("type") == "Still",  # placed inside a small timeline of its own, so its name differs
                     "at": _tc(record), "frames": length})
    if not a.get("confirm"):
        return _preview(plan, warnings)
    _b("append_clips", clips=[{k: p[k] for k in ("clip", "start_frame", "end_frame", "record_frame", "track_index",
                                                  "media_type") if p[k] is not None} for p in plan])
    invalidate()
    landed = sum(1 for p in plan if all(any(x["start"] == p["record_frame"] and x["track"] == p["track_index"]
                                            and (p["still"] or x["name"] == p["name"]) and x["track_type"] == kind for x in _items())
                                        for kind in p["lands_on"]))
    return _op("success" if landed == len(plan) else "partial", landed == len(plan), {"clips_placed": landed})


# ---------- settings-preserving replace (move and trim) ----------
def _has_fusion(d):
    """Whether Fusion does something on a clip. An older bridge reports only the number of compositions."""
    return bool(d.get("fusion_comps") if d.get("fusion_tools") is None else d["fusion_tools"])


REFUSE_REASONS = [
    (_has_fusion, "it has a Fusion composition, which can't be copied"),
    (lambda d: d.get("takes"), "it has takes, which can't be copied"),
    (lambda d: (d.get("speed") or {}).get("Percentage", 100) != 100, "it has a speed change; set speed to 100% first"),
    (lambda d: not d.get("media_id"), "it isn't a media-pool clip (title, generator or compound clip)"),
]


def _plan_replace(item_id, include_linked, new_range):
    """new_range(item) -> (first, last, record, track). Returns (plan, warnings) or a reason string."""
    items = {x["id"]: x for x in _items()}
    if item_id not in items:
        return f"timeline item not found: {item_id}"
    root = _list(_b("item_details", item_ids=[item_id]))[0]
    ids = [item_id] + [i for i in (root.get("linked") or []) if include_linked and i in items]
    details = {d["id"]: d for d in _list(_b("item_details", item_ids=ids))}
    fps, _, state = _clock()
    plan = []
    for i in ids:
        item, d = items[i], details[i]
        for test, why in REFUSE_REASONS:
            if test(d):
                return f"{item['name']} on {item['track_type']} {item['track']}: {why}"
        media = next((m for m in _media() if m.get("id") == d["media_id"]), None)
        if not media or abs(float(parse_fps(media.get("fps"))) - float(fps)) > 0.001:
            return f"{item['name']}: clip frame rate differs from the timeline, so source frames would not line up"
        first, last, record, track = new_range(item)
        frames = int(float(media.get("frames") or 0))
        if first < 0 or last <= first or (frames and last > frames):
            return f"{item['name']}: source range {first}-{last} is outside the clip (0-{frames})"
        missing = _no_track(item["track_type"], track)
        if missing:
            return f"{item['name']}: {missing}"
        if record < state["timeline_start_frame"]:
            return f"{item['name']} would start before the timeline does"
        for p in plan:
            if (p["item"]["track_type"] == item["track_type"] and p["track"] == track
                    and p["record"] < record + last - first and record < p["record"] + p["last"] - p["first"]):
                return f"{item['name']} and its linked clip {p['item']['name']} would both land on the same track"
        hit = _collides(item["track_type"], track, record, record + last - first, ignore=ids)
        if hit:
            return f"{item['name']} would overwrite {hit['name']} at {_tc(hit['start'])}"
        for x in items.values():
            if (x.get("type") == "transition" and x["track_type"] == item["track_type"] and x["track"] == item["track"]
                    and x["start"] <= item["end"] and item["start"] <= x["end"]):
                return f"{item['name']} has a transition touching it; remove it in Resolve first"
        plan.append({"item": item, "detail": d, "media_id": d["media_id"], "names": {item["name"], media["name"]}, "first": first, "last": last,
                     "record": record, "track": track, "shift": item["source_start"] - first})
    return plan


def _append_one(media_id, kind, first, last, record, track):
    _b("append_clips", clips=[{"clip": media_id, "start_frame": first, "end_frame": last, "record_frame": record,
                               "track_index": track, "media_type": 1 if kind == "video" else 2}])
    for pause in (0.1, 0.3, 0):  # look again before calling it missing: Resolve may need a moment
        invalidate()
        for x in _items():
            if x["track_type"] == kind and x["track"] == track and x["start"] == record and x["duration"] == last - first:
                return x
        time.sleep(pause)
    raise RuntimeError(f"append to {kind} {track} at {record} did not land")


def _matches(old, new):
    keys = set(old.get("properties") or {}) & set(new.get("properties") or {})
    diff = [k for k in keys if old["properties"][k] != new["properties"][k]]
    for k in ("fades", "color", "enabled"):
        if old.get(k) != new.get(k):
            diff.append(k)
    return diff


def _replace(plan, backup=True):
    def copy(source, dest, kind, shift):
        report = _b("copy_settings", from_id=source, to_id=dest, kind=kind, marker_shift=shift)
        if report["failed"]:  # grades can't be read back, so this report is the only sign that one was lost
            raise RuntimeError(f"could not copy {', '.join(report['failed'])}")
    """Build replacements on staging tracks, copy settings, then swap. Original survives any failure before the swap."""
    snapshot = snapshot_timeline({"label": "before edit"}).get("snapshot") if backup else None
    invalidate()
    before = {x["id"] for x in _items()}
    staging, done = [], []  # staging: one new (kind, track) per clip, so linked clips never share one

    def strays(places):
        """Clips this edit added at these (kind, track, plan entry) places, even if the call that added them failed.
        Name and length must match too: the user may be editing at the same time."""
        invalidate()
        return [x["id"] for x in _items() if x["id"] not in before and any(
            (x["track_type"], x["track"], x["start"], x["duration"]) == (kind, track, p["record"], p["last"] - p["first"])
            and x["name"] in p["names"] for kind, track, p in places)]

    def incomplete(reason):  # no cleanup: the staged copies may be all that is left of the clip
        return _op("failed", reason=reason, snapshot=snapshot, warnings=[
            "the timeline is incomplete: press Ctrl+Z in Resolve or use the backup timeline",
            "copies with the clip settings are on temporary tracks " + ", ".join(f"{k[0].upper()}{t}" for k, t in staging)])

    def cleanup():
        """Removes the temporary clips and tracks. Returns a warning for anything left behind."""
        try:
            finished = {n["id"] for _, n in done}
            extra = [i for i in strays([(kind, track, p) for kind, track in staging for p in plan]) if i not in finished]
            if extra:
                _b("delete_items", item_ids=extra)
            for kind, track in reversed(staging):
                for pause in (0.1, 0.3, None):  # clips just deleted may be listed a moment longer
                    try:
                        _b("delete_empty_track", track_type=kind, track=track)
                        break
                    except RuntimeError:
                        if pause is None:
                            raise
                        time.sleep(pause)
            return []
        except Exception as exc:
            tracks = ", ".join(f"{k[0].upper()}{t}" for k, t in staging)
            return [f"temporary copies or tracks may be left on {tracks}: {exc}. Check before deleting them by hand"]
        finally:
            invalidate()

    try:
        for p in plan:
            kind = p["item"]["track_type"]
            try:
                staging.append((kind, _b("add_track", track_type=kind)["count"]))
            except (TimeoutError, ConnectionError) as exc:
                raise RuntimeError(f"{exc} An empty {kind} track may be left at the top") from exc
            if any(q["item"]["track_type"] == kind and q["track"] >= staging[-1][1] for q in plan):
                raise RuntimeError(f"the target {kind} track does not exist; add it first")  # never stage where the clip goes
            s = _append_one(p["media_id"], kind, p["first"], p["last"], p["record"], staging[-1][1])
            copy(p["item"]["id"], s["id"], kind, p["shift"])
            p["staged"] = s
    except Exception as exc:
        return _op("failed", reason=f"the original was not touched: {exc}", snapshot=snapshot, warnings=cleanup())

    refused = "Resolve refused to remove the original"
    try:
        _b("delete_items", item_ids=[p["item"]["id"] for p in plan])
    except Exception as exc:  # a timeout too: the delete may still have happened, so look
        refused = str(exc)
    originals = {p["item"]["id"] for p in plan}
    present = None
    for pause in (0.1, 0.3, 0):  # same: a clip that is still listed may be on its way out
        invalidate()
        try:
            present = {x["id"] for x in _items()}  # trust the timeline, not the return value
        except Exception as exc:
            unread = exc
        if present is not None and not originals & present:
            break
        time.sleep(pause)
    if present is None:
        return incomplete(f"the timeline could not be read after removing the original ({unread})")
    kept = [p for p in plan if p["item"]["id"] in present]
    if len(kept) == len(plan):
        return _op("failed", reason=f"the original was not touched: {refused}", snapshot=snapshot, warnings=cleanup())
    try:
        if kept:
            raise RuntimeError("Resolve removed only some of the linked items")
        for p in plan:
            kind = p["item"]["track_type"]
            n = _append_one(p["media_id"], kind, p["first"], p["last"], p["record"], p["track"])
            done.append((p, n))
            copy(p["staged"]["id"], n["id"], kind, 0)
    except Exception as exc:
        try:
            extra = strays([(p["item"]["track_type"], p["track"], p) for p in plan])
            if extra:
                _b("delete_items", item_ids=extra)
            restored = [p["item"]["id"] for p in kept]
            for p in plan:
                if p in kept:
                    continue
                item = p["item"]
                r = _append_one(p["media_id"], item["track_type"], item["source_start"],
                                item["source_start"] + item["duration"], item["start"], item["track"])
                copy(p["staged"]["id"], r["id"], item["track_type"], p["first"] - item["source_start"])
                restored.append(r["id"])
            if len(restored) > 1:
                _b("link_items", item_ids=restored)
        except Exception as again:
            return incomplete(f"swap failed ({exc}) and rebuilding the original failed too ({again})")
        left = cleanup()
        return _op("failed", reason=f"swap failed ({exc}); the original was rebuilt with its settings",
                   snapshot=snapshot, warnings=["keyframes on the original are lost"] + left)

    problems = []  # the swap itself is done, so from here on report and still clean up
    try:
        if len(done) > 1 and not _b("link_items", item_ids=[n["id"] for _, n in done]).get("ok"):
            problems.append("Resolve did not link the moved clips to each other again")
        after = {d["id"]: d for d in _list(_b("item_details", item_ids=[n["id"] for _, n in done]))}
        for p, n in done:
            diff = _matches(p["detail"], after[n["id"]])
            if diff:
                problems.append(f"{p['item']['name']}: {', '.join(diff)} differ")
    except Exception as exc:
        problems.append(f"the clips were moved, but linking or checking them failed: {exc}")
    problems += cleanup()
    changes = [{"item": p["item"]["name"], "track": f"{p['item']['track_type'][0].upper()}{p['track']}",
                "from": [_tc(p["item"]["start"]), p["item"]["duration"]], "to": [_tc(p["record"]), p["last"] - p["first"]],
                "new_id": n["id"]} for p, n in done]
    return _op("success" if not problems else "partial", not problems, {"replaced": changes},
               ["keyframes and other colour versions are not copied"] + problems, snapshot=snapshot)


def _replace_tool(a, new_range, verb):
    plan = _plan_replace(a["item_id"], a.get("include_linked", True), new_range)
    if isinstance(plan, str):
        return _blocked(plan)
    rows = [{"item": p["item"]["name"], "track": f"{p['item']['track_type'][0].upper()}{p['track']}",
             "from": [_tc(p["item"]["start"]), p["item"]["duration"]], "to": [_tc(p["record"]), p["last"] - p["first"]]}
            for p in plan]
    if not a.get("confirm"):
        return _preview({verb: rows, "method": "replacement built and settings copied before the original is removed"},
                        ["keyframes and colour versions other than the active one are not copied", "a backup timeline is made first"])
    return _replace(plan, a.get("backup", True))


def move_item(a):
    target = _frame(a["record"])
    root = next((x for x in _items() if x["id"] == a["item_id"]), None)
    if not root:
        return _blocked(f"timeline item not found: {a['item_id']}")
    shift = target - root["start"]
    return _replace_tool(a, lambda it: (it["source_start"], it["source_start"] + it["duration"], it["start"] + shift,
                                        a.get("track_index") or it["track"] if it["id"] == a["item_id"] else it["track"]),
                         "move")


def trim_item(a):
    head, tail = a.get("head_frames") or 0, a.get("tail_frames") or 0
    if not head and not tail:
        return _blocked("give head_frames and/or tail_frames")
    return _replace_tool(a, lambda it: (it["source_start"] + head, it["source_start"] + it["duration"] - tail,
                                        it["start"] + head, it["track"]), "trim")


# ---------- clip settings ----------
def _backup_first(a, label):
    return snapshot_timeline({"label": label}).get("snapshot") if a.get("backup", True) else None


def set_enabled(a):
    if not isinstance(a["enabled"], bool):
        return _blocked("enabled must be true or false")
    r = _b("set_enabled", item_ids=a["item_ids"], enabled=a["enabled"])
    got = [d.get("enabled") for d in _list(_b("item_details", item_ids=a["item_ids"]))]
    ok = all(e == a["enabled"] for e in got)
    return _op("success" if ok else "partial", ok, {"items_changed": r.get("changed")})


def set_fades(a):
    if a.get("fade_in") is None and a.get("fade_out") is None:
        return _blocked("give fade_in and/or fade_out")
    results = []
    for d in _list(_b("item_details", item_ids=a["item_ids"])):  # the fade you don't mention stays as it is
        now = d.get("fades") or {}
        want = [int(now.get(key) or 0) if a.get(arg) is None else int(a[arg]) for key, arg in (("FadeIn", "fade_in"), ("FadeOut", "fade_out"))]
        fades = _b("set_fades", item_id=d["id"], fade_in=want[0], fade_out=want[1]).get("fades") or {}
        results.append([int(fades.get(key, -1)) for key in ("FadeIn", "FadeOut")] == want)
    return _op("success" if all(results) else "partial", all(results), {"items_changed": sum(results)})


def add_transition(a):
    options = {"type": a.get("type") or "Cross Dissolve", "category": a.get("category") or "simple",
               "position": a.get("position") or "end", "alignment": a.get("alignment") or "center"}
    if a.get("duration"):
        options["duration"] = a["duration"]
    r = _b("add_transition", item_id=a["item_id"], options=options)
    invalidate()
    ok = not a.get("duration") or r.get("duration") == a["duration"]
    return _op("success" if ok else "partial", ok, {"transition": r.get("name"), "at": _tc(r["start"]),
                                                    "frames": r.get("duration")}, transition_id=r.get("id"))


def set_audio(a):
    props = {}
    if a.get("volume_db") is not None:
        props["AudioVolume"] = float(a["volume_db"])
    if a.get("pan") is not None:
        props["AudioPan"] = float(a["pan"])
    if not props:
        return _blocked("give volume_db and/or pan")
    ok_count = 0
    _b("item_details", item_ids=a["item_ids"])  # raises on an unknown id before anything changes
    for i in a["item_ids"]:
        _b("set_item_properties", item_id=i, properties=props)
    for d in _list(_b("item_details", item_ids=a["item_ids"])):
        got = d.get("properties") or {}
        ok_count += all(abs(float(got.get(k, 1e9)) - v) < 0.01 for k, v in props.items())
    ok = ok_count == len(a["item_ids"])
    return _op("success" if ok else "partial", ok, {"items_changed": ok_count},
               [] if ok else ["some items are not audio, or Resolve clamped the value"])


# What each of Resolve's modes aims at, in LUFS. Modes not listed (peak modes) are left to Resolve.
LOUDNESS = {"YouTube": -14.0, "EBU R128": -23.0, "ATSC A/85": -24.0, "OP-59": -24.0, "TR-B32": -24.0, "Netflix": -27.0}
MAX_VOLUME = 30.0  # dB; Resolve takes more, says yes and sets this
HISS = 20.0  # dB; a clip that needs more than this is mostly the noise of the room


def _sound_of(path, start, seconds):
    """Loudness (LUFS) and true peak (dBTP) of one part of a file; lufs is None for silence or less than 0.4 seconds."""
    # ponytail: FFmpeg's pick of the audio streams; ask Resolve for the channel mapping if multi-track sources matter
    proc = subprocess.run([M._binary("ffmpeg", "FFMPEG"), "-nostdin", "-hide_banner", "-ss", f"{max(0.0, start):.4f}", "-t", f"{seconds:.4f}",
                           "-i", M._media_path(path), "-vn", "-af", "ebur128=peak=true", "-f", "null", "-"],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    if proc.returncode:
        raise RuntimeError(proc.stderr[-300:])
    found = parse_qc(proc.stderr)
    silent = found["integrated_lufs"] is None or found["integrated_lufs"] <= -70 or found["true_peak_dbfs"] is None
    return {"lufs": None if silent else found["integrated_lufs"], "peak": found["true_peak_dbfs"], "seconds": seconds}


def _loudness_plan(ids, target, ceiling, independent):
    """({item: new volume in dB}, loudness reached, what the user should know, whether it stays below the target). Raises ValueError for sound that can't be measured from its file."""
    fps, _, _ = _clock()
    items, media = {i["id"]: i for i in _items()}, {c["id"]: c for c in _list(_b("list_media"))}
    heard = {}
    for d in _list(_b("item_details", item_ids=ids)):
        item, volume, speed = items.get(d["id"]) or {}, (d.get("properties") or {}).get("AudioVolume"), _speed(d)
        path = (media.get(d.get("media_id")) or {}).get("path")
        if item.get("track_type") != "audio" or volume is None:
            raise ValueError(f"{d['name']} is not an audio clip")
        if not path or not os.path.isfile(path) or speed <= 0:
            raise ValueError(f"{d['name']} has no file that can be measured, or is frozen or reversed")
        try:
            sound = _sound_of(path, (item.get("source_start") or 0) / float(fps), item["duration"] * speed / 100 / float(fps))
        except (RuntimeError, OSError, subprocess.SubprocessError) as e:
            raise ValueError(f"{d['name']} could not be measured: {e}")
        if sound["lufs"] is None:
            raise ValueError(f"{d['name']} is silent or too short to measure")
        heard[d["id"]] = {**sound, "name": f"{d['name']} ({_tc(item['start'])})", "volume": 0.0 if independent else float(volume)}
    loud = lambda group, volumes: 10 * math.log10(sum(heard[i]["seconds"] * 10 ** ((heard[i]["lufs"] + volumes[i]) / 10) for i in group)
                                                  / sum(heard[i]["seconds"] for i in group))
    now, new, stopped = {i: s["volume"] for i, s in heard.items()}, {}, {}
    for group in [[i] for i in heard] if independent else [list(heard)]:  # together: one change for all, so their balance stays
        wanted = target - loud(group, now)
        rooms = {i: min((ceiling - heard[i]["peak"] - now[i], "peak"), (MAX_VOLUME - now[i], "volume")) for i in group}  # in a tie "peak" comes first
        room, why = min(rooms.values())
        if wanted - room > 0.5:
            stopped.setdefault(why, []).append((group, [heard[i]["name"] for i in group if rooms[i][0] - room < 0.01]))
        new.update({i: round(now[i] + min(wanted, room), 2) for i in group})
    reaches, warnings = round(loud(list(heard), new), 1), []
    where = lambda why: ", ".join(f"{names[0]} at about {loud(g, new):.1f} LUFS" if len(g) == 1 else
                                  f"all {len(g)} clips at about {loud(g, new):.1f} LUFS" + (f" (held back by {', '.join(names)})" if len(names) < len(g) else "")
                                  for g, names in stopped[why])
    if "peak" in stopped:
        warnings.append(f"a loud peak stops {where('peak')} instead of {target:g}: going further would distort. Put a limiter on the "
                        "track in Fairlight, or lower the loud moment, and then raise the rest")
    if "volume" in stopped:
        warnings.append(f"Resolve's clip volume ends at +{MAX_VOLUME:g} dB, which stops {where('volume')} instead of {target:g}")
    noisy = [heard[i]["name"] for i in new if new[i] > HISS]
    if noisy:
        warnings.append(f"very quiet, so raising them by more than {HISS:g} dB brings up hiss and room noise: {', '.join(noisy)}. Leave them quieter unless "
                        "something in them must be heard")
    return new, reaches, warnings, bool(stopped)


def normalize_audio(a):
    modes = [v for k, v in (_b("audio_modes") or {}).items() if k != "__flags"]
    mode = a.get("mode") or "EBU R128"
    if mode not in modes:
        return _blocked(f"unknown mode {mode!r}; choose from {modes}")
    options = {"normalizationMode": mode,
               "setLevelMode": "NORMALIZE_AUDIO_SET_LEVEL_INDEPENDENT" if a.get("independent")
               else "NORMALIZE_AUDIO_SET_LEVEL_RELATIVE"}
    if a.get("target_level") is not None:
        options["targetLevel"] = a["target_level"]
    if a.get("target_loudness") is not None:
        options["targetLoudness"] = a["target_loudness"]
    # Resolve's own call only raises a clip until its peak is at the limit, whatever loudness was asked for, and says it worked.
    target, plan, warnings = a.get("target_loudness", LOUDNESS.get(mode)), None, []
    if target is not None:
        try:
            volumes, reaches, warnings, stopped = _loudness_plan(a["item_ids"], target, a.get("target_level", -1.0), a.get("independent"))
            plan = {"volume_db": volumes, "target_lufs": target, "reaches_lufs": reaches}
        except ValueError as e:
            warnings = [f"{e}; so Resolve's own normalizing is used, which stops at the loudest peak and often stays well below {target:g} LUFS"]
    if not a.get("confirm"):
        return _preview({"items": len(a["item_ids"]), **(plan or {"options": options})}, ["changes clip gain", "a backup timeline is made first", *warnings])
    snapshot = _backup_first(a, "before normalize")
    if plan:
        for i, volume in volumes.items():
            _b("set_item_properties", item_id=i, properties={"AudioVolume": volume})
        got = {d["id"]: (d.get("properties") or {}).get("AudioVolume") for d in _list(_b("item_details", item_ids=a["item_ids"]))}
        ok = all(got.get(i) is not None and abs(float(got[i]) - v) < 0.05 for i, v in volumes.items())
        return _op("partial" if stopped or not ok else "success", ok, {"volume_db": got}, warnings + ([] if ok else ["Resolve did not keep every volume"])
                   + ["measured from the source files; effects, track and bus levels are not included. Check the finished export with edit__qc_file"],
                   target_lufs=target, reaches_lufs=reaches if ok else None, snapshot=snapshot)
    before = {d["id"]: (d.get("properties") or {}).get("AudioVolume") for d in _list(_b("item_details", item_ids=a["item_ids"]))}
    ok = _b("normalize_audio", item_ids=a["item_ids"], options=options).get("ok")
    after = {d["id"]: (d.get("properties") or {}).get("AudioVolume") for d in _list(_b("item_details", item_ids=a["item_ids"]))}
    return _op("failed" if not ok else "success" if target is None else "partial", None, {"gain_db": {i: [before.get(i), after.get(i)] for i in after}},
               warnings + ["clip-volume read-back may not reflect normalization gain; listen to confirm"], snapshot=snapshot)


def set_speed(a):
    if not a.get("confirm"):
        return _preview({"item": a["item_id"], "percentage": a["percentage"]},
                        ["the clip keeps its timeline length, so it shows more or less of the source",
                         "a backup timeline is made first"])
    snapshot = _backup_first(a, "before speed")
    r = _b("set_speed", item_id=a["item_id"], percentage=float(a["percentage"]))
    invalidate()
    got = (r.get("speed") or {}).get("Percentage")
    ok = got is not None and abs(float(got) - float(a["percentage"])) < 0.01
    return _op("success" if ok else "failed", ok, {"speed": got}, snapshot=snapshot)


def copy_grade(a):
    if not a.get("confirm"):
        return _preview({"from": a["from_id"], "to": a["to_ids"]}, ["replaces the grade on the target clips", "a backup timeline is made first"])
    snapshot = _backup_first(a, "before grade")
    ok = _b("copy_grade", from_id=a["from_id"], to_ids=a["to_ids"]).get("ok")
    return _op("success" if ok else "failed", None, {"clips_graded": len(a["to_ids"]) if ok else 0},
               ["grades can't be read back by script; check the Color page"], snapshot=snapshot)


def add_markers(a):
    _, _, state = _clock()
    start = state["timeline_start_frame"]
    markers = [{"frame": _frame(m["at"]) - start, "name": m.get("name") or "", "note": m.get("note") or "",
                "color": m.get("color") or "Blue", "duration": m.get("duration") or 1} for m in a["markers"]]
    added = _b("add_markers", markers=markers).get("added", 0)
    return _op("success" if added == len(markers) else "partial", added == len(markers), {"markers_added": added},
               [] if added == len(markers) else ["a marker already exists at some of those frames"])


# ---------- framing ----------
FRAMING_KEYS = {"ZoomX": "zoom", "ZoomY": "zoom", "Pan": "pan", "Tilt": "tilt", "RotationAngle": "angle"}
FRAMING_BLOCKERS = ("Pitch", "Yaw", "FlipX", "FlipY", "AnchorPointX", "AnchorPointY", "Distortion", "Scaling",
                    "CropLeft", "CropRight", "CropTop", "CropBottom")


def _view(props):
    return {"zoom": float(props.get("ZoomX", 1)), "pan": float(props.get("Pan", 0)), "tilt": float(props.get("Tilt", 0)),
            "angle": float(props.get("RotationAngle", 0))}


def _framing_size():
    s = _b("set_timeline_settings", settings={})  # nothing to set: only reads the size back
    if s.get("scaling") not in (None, "", "scaleToFit"):
        raise ValueError(f"the project's mismatched resolution scaling is {s['scaling']}; only 'scale entire image to fit' "
                         "is supported")
    return int(float(s["width"])), int(float(s["height"]))


def _speed(detail):
    percent = (detail.get("speed") or {}).get("Percentage")
    return 100.0 if percent is None else float(percent)  # 0 is a freeze frame


def _framing_problem(item, detail, media):
    """Why this clip can't be reframed safely, or None."""
    if not item:
        return "timeline item not found"
    if not detail.get("media_id") or not (media or {}).get("path"):
        return "it has no video file (title, generator or compound clip)"
    props = detail.get("properties") or {}
    used = [k for k in FRAMING_BLOCKERS if float(props.get(k) or 0)]
    if _has_fusion(detail):
        return "it has a Fusion composition, which may already move or zoom it"
    if _speed(detail) < 0:
        return "it plays in reverse"
    if used or props.get("ZoomX") != props.get("ZoomY"):
        return f"it already uses {', '.join(used).lower() or 'uneven zoom'}, which this tool can't combine with"
    return None


def _framing_clips(ids):
    items = {x["id"]: x for x in _items() if x["track_type"] == "video" and x.get("type") != "transition"}
    known = [i for i in ids if i in items]
    details = {d["id"]: d for d in _list(_b("item_details", item_ids=known))} if known else {}
    media = {m.get("id"): m for m in _media()}
    out = []
    for i in ids:
        detail = details.get(i, {})
        clip = media.get(detail.get("media_id"))
        out.append((i, items.get(i), detail, clip, _framing_problem(items.get(i), detail, clip)))
    return out


def _framing_shot(item, detail, clip, at):
    fps, _, _ = _clock()
    # Resolve gives source_start in timeline frames, even when the clip's own rate differs. Aim half a frame early:
    # FFmpeg returns the first frame at or after the time, so an exact time rounds to the next one, or past the end.
    try:
        own = float(parse_fps(clip.get("fps")))
    except ValueError:
        own = 0
    if not own or "still" in (clip.get("type") or "").lower():  # a photo: one frame, no rate
        return framing.source_frame(clip["path"], 0)
    seconds = ((item.get("source_start") or 0) + at * item["duration"] * _speed(detail) / 100) / float(fps)
    return framing.source_frame(clip["path"], max(0.0, math.floor(seconds * own + 1e-6) - 0.5) / own)


def _moment(a):
    at = 0.5 if a.get("at") is None else float(a["at"])
    if not 0 <= at < 1:
        raise ValueError("at must be from 0 (start of the clip) to just under 1 (end)")
    return at


def review_framing(a):
    at, size = _moment(a), _framing_size()
    ids = a.get("item_ids")
    if not ids:
        start = _frame(a["start"]) if a.get("start") is not None else -math.inf
        end = _frame(a["end"]) if a.get("end") is not None else math.inf
        ids = [x["id"] for x in sorted(_items(), key=lambda x: (x["start"], x["track"]))
               if x["track_type"] == "video" and x.get("type") != "transition" and x["start"] < end and start < x["end"]]
    offset, limit = a.get("offset") or 0, min(a.get("limit") or 8, 12)
    clips, skipped, images = [], [], []
    for i, item, detail, clip, problem in _framing_clips(ids[offset:offset + limit]):
        if not problem:
            try:
                path, source = _framing_shot(item, detail, clip, at)
                try:
                    view = _view(detail["properties"])
                    images.append({"label": f"{item['name']} at {_tc(item['start'])} (id {i})",
                                   "data": framing.render(path, source, size, [view])})
                finally:
                    os.remove(path)
                clips.append({"id": i, "name": item["name"], "in": _tc(item["start"]), "track": item["track"],
                              "source_size": list(source), "framing": view})
                continue
            except (RuntimeError, ValueError, OSError) as exc:
                problem = str(exc)
        skipped.append({"id": i, "name": (item or {}).get("name"), "reason": problem})
    report = {"clips": clips, "skipped": skipped, "timeline_size": list(size), "_images": images}
    if offset + limit < len(ids):
        report["next_offset"] = offset + limit
    return report


def _points(fix, key, count):
    value = fix.get(key)
    if value is None:
        return None
    if len(value) != count or not all(0 <= float(v) <= 1 for v in value):
        raise ValueError(f"{key} needs {count} numbers from 0 to 1")
    return tuple(float(v) for v in value)


def fix_framing(a):
    at, fixes = _moment(a), a["fixes"]
    if not 1 <= len(fixes) <= 12 or len({f["item_id"] for f in fixes}) != len(fixes):
        return _blocked("give 1 to 12 fixes, one per clip")
    plan, warnings, images = [], ["one fixed framing per clip; it can't follow a moving subject",
                                  "any transform keyframes on these clips can't be read; reframe such clips by hand"], []
    try:
        size = _framing_size()
        for fix, (i, item, detail, clip, problem) in zip(fixes, _framing_clips([f["item_id"] for f in fixes])):
            name = (item or {}).get("name") or i
            if problem:
                return _blocked(f"{name}: {problem}")
            try:
                subject, target, level = _points(fix, "subject", 2), _points(fix, "target", 2), _points(fix, "level", 4)
                zoom, most = float(fix.get("zoom") or 1), float(fix.get("max_zoom") or 1.5)
                if not (subject or level or fix.get("zoom")):
                    raise ValueError("give subject, level or zoom")
                if target and not subject:
                    raise ValueError("target needs subject")
                if not 0.25 <= zoom <= 4 or not 1 <= most <= 4:
                    raise ValueError("zoom must be 0.25 to 4 and max_zoom 1 to 4")
                path, source = _framing_shot(item, detail, clip, at)
                try:
                    now = _view(detail["properties"])
                    view, notes = framing.solve(source, size, now, subject, target, level, zoom, most, fix.get("facing"))
                    enlarged = view["zoom"] * min(size[0] / source[0], size[1] / source[1])
                    if enlarged > 1.25:
                        notes.append(f"source pixels are enlarged {enlarged:.2f}x, so it may look soft")
                    if not a.get("confirm"):
                        images.append({"label": f"{name}: before | after", "data": framing.render(path, source, size, [now, view])})
                finally:
                    os.remove(path)
            except (RuntimeError, ValueError, OSError) as exc:
                return _blocked(f"{name}: {exc}")
            warnings += [f"{name}: {n}" for n in notes]
            plan.append({"id": i, "name": name, "at": _tc(item["start"]), "before": now, "after": view})
    except ValueError as exc:
        return _blocked(str(exc))
    if not a.get("confirm"):
        return {**_preview(plan, warnings), "_images": images}

    snapshot = _backup_first(a, "before reframe")
    done = 0
    for p in plan:
        for view in (p["after"], p["before"]):  # the second round only runs to put a clip back
            _b("set_item_properties", item_id=p["id"], properties={k: view[v] for k, v in FRAMING_KEYS.items()})
            got = _view(_list(_b("item_details", item_ids=[p["id"]]))[0]["properties"])
            ok = all(abs(got[k] - view[k]) < 0.01 for k in view)
            if view is p["after"] and ok:
                done += 1
                break
            if view is p["before"]:
                warnings.append(f"{p['name']}: Resolve did not accept the new framing; "
                                + ("the old one was put back" if ok else "check it by hand"))
    invalidate()
    return _op("success" if done == len(plan) else "partial" if done else "failed", done == len(plan),
               {"clips_reframed": done}, warnings, snapshot=snapshot, plan=plan)


# ---------- colour ----------
CDL_TOOLS = {"Primary Balance", "Saturation, Hue & Lum Mix"}  # what Resolve lists on a node that only has a CDL
CAME_FROM = " from "  # a version made here is named "RCE <time> from <the version that was active>", or "RCE <time> look from ..."
LUT_FOLDER = "Creative Editor"  # inside Resolve's LUT folder, so the looks also show up in its LUT browser
OURS = "RCE "  # grade versions and Fusion compositions made here start with this


def _pictures(a, make):
    """Runs make(item, detail, clip, frame, size) on each clip asked for. Shared by the review tools."""
    ids, at = a.get("item_ids"), _moment(a)
    if not ids:
        start = _frame(a["start"]) if a.get("start") is not None else -math.inf
        end = _frame(a["end"]) if a.get("end") is not None else math.inf
        ids = [x["id"] for x in sorted(_items(), key=lambda x: (x["start"], x["track"]))
               if x["track_type"] == "video" and x.get("type") != "transition" and x["start"] < end and start < x["end"]]
    offset, limit = a.get("offset") or 0, min(a.get("limit") or 8, 12)
    rows, skipped = [], []
    for i, item, detail, clip, _ in _framing_clips(ids[offset:offset + limit]):
        why = _no_picture(item, detail, clip)
        if not why:
            try:
                path, source = _framing_shot(item, detail, clip, at)
                try:
                    rows.append(make(item, detail, clip, path, source))
                finally:
                    os.remove(path)
                continue
            except (RuntimeError, ValueError, OSError) as exc:
                why = str(exc)
        skipped.append({"id": i, "name": (item or {}).get("name"), "reason": why})
    report = {"skipped": skipped}
    if offset + limit < len(ids):
        report["next_offset"] = offset + limit
    return rows, report


def _no_picture(item, detail, clip):
    if not item:
        return "timeline item not found"
    if not detail.get("media_id") or not (clip or {}).get("path"):
        return "it has no video file (title, generator or compound clip)"
    return "it plays in reverse" if _speed(detail) < 0 else None


def _graded(info):
    """Why a new grade could cover up work on this clip, or None."""
    if info.get("remote"):
        return "it uses a remote colour version, which other clips may share"
    if not info.get("known") or not info.get("nodes"):
        return "its grade can't be read, so it might already have one"
    added = _added(info)  # a grade made here may be redone, unless something was added to it since
    if added:
        return f"it already has a grade of its own ({added}); adjust it on the Color page, or make a new version there and reset its grade"
    if _is_tree(info):
        return "it has a node grade from edit__node_grade; adjust its nodes on the Color page, or take it off with edit__remove_look first"
    if _has_look(info):
        return "it has a look from edit__film_look on top; take that off with edit__remove_look, then grade, then add the look again"
    return None


NODES = ["Exposure", "White Balance", "Contrast", "Skin", "Look", "Output"]
TEMPLATES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")


def _is_tree(info):
    """The node tree node_grade puts on, whatever was changed in it since."""
    version = info.get("version") or ""
    return version.startswith(OURS) and version.split(CAME_FROM)[0].endswith(" nodes") and [
        (n.get("label") or "").strip() for n in info["nodes"]] == NODES


def _added(info):
    """What is on a clip's grade besides what was made here, in words, or ''. Changed wheels look the same as a grade made here."""
    if _is_tree(info):
        for label, node in zip(NODES, info["nodes"]):
            lut = (node.get("lut") or "").replace("\\", "/")
            tools = {t for t in _list(node.get("tools")) if not (lut and t.startswith("LUT"))} - (set() if label == "Skin" else CDL_TOOLS)
            if tools or lut and not (label == "Look" and lut.startswith(LUT_FOLDER + "/")):
                return f"{label}: {', '.join(sorted(tools)) or lut}"
        return ""
    if len(info["nodes"]) > 1:
        return f"{len(info['nodes'])} nodes"
    for node in info["nodes"]:
        lut, tools = node.get("lut"), set(_list(node.get("tools")))
        if lut:
            if not _has_look(info):
                return f"LUT {lut}"
            tools = {t for t in tools if not t.startswith("LUT")}  # Resolve lists the LUT there too
        if (info.get("version") or "").startswith(OURS):
            tools -= CDL_TOOLS
        if tools:
            return ", ".join(sorted(tools))
    return ""


def _is_look(version):
    return version.startswith(OURS) and version.split(CAME_FROM)[0].endswith(" look")


def _has_look(info):
    """A LUT of ours in a version made by film_look. The same LUT put on by hand is the user's."""
    return _is_look(info.get("version") or "") and any(
        (n.get("lut") or "").replace("\\", "/").startswith(LUT_FOLDER + "/") for n in info["nodes"])


def _came_from(version):
    """The version that was active before the first grade made here."""
    return version.split(CAME_FROM, 1)[1] if version.startswith(OURS) and CAME_FROM in version else version


def review_color(a):
    images = []

    def make(item, detail, clip, path, source):
        images.append({"label": f"{item['name']} at {_tc(item['start'])} (id {item['id']}), ungraded source",
                       "data": framing.render(path, source, source, [dict(framing.PLAIN)], grid=False)})
        if a.get("scopes"):
            images.append({"label": f"{item['name']}: waveform, vectorscope", "data": effects.scopes(path)})
        px = effects.pixels(path)
        return {"id": item["id"], "name": item["name"], "in": _tc(item["start"]), **effects.measure(px), **effects.skin(px)}
    rows, report = _pictures(a, make)
    info = {g["id"]: g for g in _list(_b("grade_info", item_ids=[r["id"] for r in rows])["items"])} if rows else {}
    for i, words in effects.outliers(rows).items():
        rows[i]["differs"] = words
    for r in rows:
        r.pop("mean"), r.pop("spread")
        r["already_graded"] = _graded(info.get(r["id"], {}))
    return {"measured": "the source files, before any grade in Resolve", "clips": rows, **report, "_images": images}


def _number(d, key, low, high, default):
    v = d.get(key)
    if v is None:
        return default
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not low <= v <= high:
        raise ValueError(f"{key} must be a number from {low} to {high}")
    return float(v)


def _with_real_frames(result, shots):
    """Adds what Resolve itself shows at [(label, timeline frame)] to a result, and goes back to where the playhead was."""
    result["_images"], was = [], None
    try:
        was = _state().get("current_timecode")
        for label, frame in shots:
            path = _b("export_frame", timecode=_tc(frame))["path"]
            result["_images"].append({"label": label, "data": framing.shrink(path)})
    except Exception as exc:  # pictures are a bonus; the edit itself is done
        result["_operation"]["warnings"].append(f"the result could not be checked by eye, no picture from Resolve: {exc}")
    try:
        if was:
            _b("goto_timecode", timecode=was)
    except Exception:  # only the playhead
        pass
    return result


def grade(a):
    at, fixes = _moment(a), a["fixes"]
    if not 1 <= len(fixes) <= 12 or len({f["item_id"] for f in fixes}) != len(fixes):
        return _blocked("give 1 to 12 fixes, one per clip")
    ids = [f["item_id"] for f in fixes]
    refs = [f["match_to"] for f in fixes if f.get("match_to")]
    info = _b("grade_info", item_ids=ids)
    if "yrgb" not in str(info.get("color_science") or "").lower() or "managed" in str(info.get("color_science")).lower():
        return _blocked(f"the project uses {info.get('color_science')} colour management, where these numbers would not mean the same")
    graded = {g["id"]: g for g in _list(info["items"])}
    plan, images, reference = [], [], {}
    try:
        for i, item, detail, clip, _ in _framing_clips(refs):
            why = _no_picture(item, detail, clip)
            if why:
                raise ValueError(f"match_to {i}: {why}")
            path, _ = _framing_shot(item, detail, clip, at)
            try:
                reference[i] = effects.measure(effects.pixels(path))
            finally:
                os.remove(path)
        for fix, (i, item, detail, clip, _) in zip(fixes, _framing_clips(ids)):
            name = (item or {}).get("name") or i
            why = _no_picture(item, detail, clip) or _graded(graded.get(i, {}))
            if why:
                return _blocked(f"{name}: {why}")
            try:
                if fix.get("look") is not None and fix["look"] not in effects.LOOKS:
                    raise ValueError(f"look must be one of {', '.join(effects.LOOKS)}")
                wanted = {"neutral": _points(fix, "neutral", 2), "exposure": _number(fix, "exposure", -2, 2, 0),
                          "contrast": _number(fix, "contrast", -0.5, 1, 0), "warmth": _number(fix, "warmth", -3, 3, 0),
                          "saturation": _number(fix, "saturation", 0, 3, 1), "look": fix.get("look"),
                          "strength": _number(fix, "strength", 0, 1, 1), "match": reference.get(fix.get("match_to"))}
                path, source = _framing_shot(item, detail, clip, at)
                try:
                    cdl = effects.grade(effects.pixels(path), **wanted)
                    if cdl == effects.NEUTRAL:
                        raise ValueError("nothing to change; give neutral, exposure, contrast, warmth, saturation, look or match_to")
                    if not a.get("confirm"):
                        images.append({"label": f"{name}: before | after (approximate)", "data": framing.render(
                            path, source, source, [dict(framing.PLAIN)] * 2, grid=False, last_filter=effects.cdl_filter(cdl))})
                finally:
                    os.remove(path)
            except (RuntimeError, ValueError, OSError) as exc:
                return _blocked(f"{name}: {exc}")
            plan.append({"id": i, "name": name, "at": _tc(item["start"]), "middle": item["start"] + int(at * item["duration"]),
                         "cdl": cdl, "version": graded[i].get("version")})
    except ValueError as exc:
        return _blocked(str(exc))
    shown = [{k: p[k] for k in ("id", "name", "at", "cdl")} for p in plan]
    if not a.get("confirm"):
        return {**_preview(shown, ["the after picture is calculated from the source file; log footage and LUTs will look different",
                                   "goes into a new colour version, so the present one stays; edit__remove_look goes back to it",
                                   "move and trim keep only the active version, so do those before grading if you may want to undo"]),
                "_images": images}
    snapshot, done, stamp = _backup_first(a, "before grade"), 0, OURS + _unique("%H%M%S")
    versions = {p["id"]: stamp + CAME_FROM + _came_from(p["version"] or "Version 1") for p in plan}
    trouble = []
    for p in plan:
        text = {k: " ".join(f"{v:g}" for v in p["cdl"][k]) for k in ("slope", "offset", "power")}
        try:
            done += bool(_b("apply_cdl", item_id=p["id"], version=versions[p["id"]], saturation=f"{p['cdl']['saturation']:g}", **text).get("ok"))
        except Exception as exc:  # say which clips were done instead of losing that
            trouble.append(f"stopped at {p['name']} ({p['at']}): {exc}")
            break
    try:
        now = {g["id"]: g for g in _list(_b("grade_info", item_ids=ids)["items"])}
    except Exception as exc:
        now = {}
        trouble.append(f"the result could not be read back: {exc}")
    ok = done == len(plan) and not trouble and all(now[i].get("version") == versions[i] and any(n.get("tools") for n in now[i]["nodes"]) for i in ids)
    return _with_real_frames(
        _op("success" if ok else "partial" if done else "failed", None if ok else False, {"clips_graded": done},
            trouble + ["look at the pictures: Resolve reports that a grade is there, but not its values"], snapshot=snapshot, plan=shown),
        [(f"{p['name']} in Resolve now", p["middle"]) for p in plan[:min(4, done)]])


# ---------- looks ----------
def _lut_home():
    known = (os.environ.get("RESOLVE_LUT_DIR"),
             os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"), "Blackmagic Design", "DaVinci Resolve", "Support", "LUT"),
             "/Library/Application Support/Blackmagic Design/DaVinci Resolve/LUT", "/opt/resolve/LUT", "/home/resolve/LUT")
    for path in known:
        if path and os.path.isdir(path):
            return path
    raise ValueError("Resolve's LUT folder was not found; set RESOLVE_LUT_DIR to it")


def _lut_name(name):
    """The name a LUT is saved and found under: one line, without what Windows forbids in a file name."""
    name = re.sub(r"\.cube$", "", " ".join(name.split()), flags=re.I)
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name)[:60].strip(" .") or "look"


def _save_lut(name, text):
    """Name for Resolve and full path. A file with other contents may be in use somewhere, so it is never replaced."""
    folder = os.path.join(_lut_home(), LUT_FOLDER)
    os.makedirs(folder, exist_ok=True)
    n = 1
    while True:
        file = f"{name}{f' v{n}' if n > 1 else ''}.cube"
        path = os.path.join(folder, file)
        try:
            with open(path, "x", encoding="utf-8", newline="\n") as f:
                f.write(text)
        except FileExistsError:
            with open(path, encoding="utf-8", errors="replace") as f:
                if f.read() != text:
                    n += 1
                    continue
        return f"{LUT_FOLDER}/{file}", path


def _look_name(look, strength):
    return look if strength == 1 else f"{look} {round(100 * strength)}"


def _reference_pixels(path):
    """A photo as one picture; a video as three."""
    length = float(M.run_media_tool("probe_media", {"path": path}).get("duration") or 0)
    out = []
    for at in ([0.15 * length, 0.5 * length, 0.85 * length] if length > 1 else [0]):
        frame, _ = framing.source_frame(path, at)
        try:
            out.append(effects.pixels(frame, 96, 54))
        finally:
            os.remove(frame)
    return out


def make_lut(a):
    strength, look, pictures = _number(a, "strength", 0.05, 1, 1.0), a.get("look"), a.get("pictures")
    if bool(look) == bool(pictures):
        return _blocked("give either a look or reference pictures")
    if pictures and len(pictures) > 12:
        return _blocked("give up to 12 pictures")
    if look == "all" and a.get("name"):
        return _blocked("a name goes with one look, not with all of them")
    if pictures:
        made = {a.get("name") or "learned look": luts.learn([px for p in pictures for px in _reference_pixels(p)])}
    elif look == "all":
        made = {_look_name(k, strength): v for k, v in luts.LOOKS.items()}
    else:
        made = {a.get("name") or _look_name(look, strength): luts.LOOKS[look]}
    out = []
    for name, numbers in made.items():
        name = _lut_name(name)
        lut, path = _save_lut(name, luts.cube(numbers, strength, title=name))
        out.append({"lut": lut, "file": path, "look": numbers})
    warnings = ["for corrected Rec.709 pictures; convert log and HDR footage first"]
    try:
        _b("refresh_luts")
    except (ConnectionError, OSError, RuntimeError):
        warnings.append("Resolve wasn't reached: restart it or right-click in the LUT browser and choose Refresh to see them")
    return _op("success", True, {"luts_written": len(out)}, warnings, luts=out)


def film_look(a):
    at, ids, look, strength = _moment(a), a["item_ids"], a.get("look"), _number(a, "strength", 0.05, 1, 0.8)
    if not ids or len(set(ids)) != len(ids):
        return _blocked("give one or more clips, each once")
    if bool(look) == bool(a.get("lut")):
        return _blocked("give either a look or the name of a LUT made by edit__make_lut")
    if look:
        name = _look_name(look, strength)
        text = luts.cube(luts.LOOKS[look], strength, title=name)
    else:
        if a.get("strength") is not None:
            return _blocked("a LUT's strength is set when it is made; make a gentler one with edit__make_lut")
        name = _lut_name(a["lut"].replace("\\", "/").rsplit(LUT_FOLDER + "/", 1)[-1])
        try:
            with open(os.path.join(_lut_home(), LUT_FOLDER, name + ".cube"), encoding="utf-8") as f:
                text = f.read()
            luts.read_cube(text)
        except (OSError, ValueError) as exc:
            return _blocked(f"no usable LUT called {name!r} from edit__make_lut: {exc}")
    info = _b("grade_info", item_ids=ids)
    if "yrgb" not in str(info.get("color_science") or "").lower() or "managed" in str(info.get("color_science")).lower():
        return _blocked(f"the project uses {info.get('color_science')} colour management; these looks are made for plain Rec.709")
    now, plan, images = {g["id"]: g for g in _list(info["items"])}, [], []
    with tempfile.TemporaryDirectory(prefix="rce_lut_") as folder:
        trial = os.path.join(folder, "look.cube")
        with open(trial, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        for i, item, detail, clip, _ in _framing_clips(ids):
            label, g = (item or {}).get("name") or i, now.get(i, {})
            replaces = bool(g) and _has_look(g) and not _added(g)
            why = _no_picture(item, detail, clip) or (None if replaces else _graded(g))
            if why:
                return _blocked(f"{label}: {why}")
            back = _came_from(g["version"]) if replaces else g.get("version") or "Version 1"
            plan.append({"id": i, "name": label, "at": _tc(item["start"]), "middle": item["start"] + int(at * item["duration"]),
                         "over_a_grade": back.startswith(OURS), "replaces_look": replaces, "back": back})
            if a.get("confirm") or len(images) == 4:
                continue
            try:
                path, source = _framing_shot(item, detail, clip, at)
                try:
                    images.append({"label": f"{label}: before | after (approximate)", "data": framing.render(
                        path, source, source, [dict(framing.PLAIN)] * 2, grid=False, last_filter=luts.lut_filter(trial))})
                finally:
                    os.remove(path)
            except (RuntimeError, ValueError, OSError) as exc:
                return _blocked(f"{label}: {exc}")
    shown = [{k: p[k] for k in ("id", "name", "at", "over_a_grade", "replaces_look")} for p in plan]
    if not a.get("confirm"):
        return {**_preview({"look": name, "clips": shown}, [
            "the pictures start from the source file, without the grade under the look",
            "log and HDR footage must be converted to Rec.709 first",
            "goes into a new colour version; edit__remove_look goes back to the one from before the look",
            *(["it replaces the look some clips already have, and edit__remove_look then goes back to before both"]
              if any(p["replaces_look"] for p in plan) else []),
            "move and trim keep only the active version, so do those first if you may want to undo"]), "_images": images}
    lut, _ = _save_lut(name, text)
    _b("refresh_luts")
    snapshot, stamp, versions, trouble = _backup_first(a, "before look"), OURS + _unique("%H%M%S") + " look", {}, []
    for p in plan:
        try:
            _b("apply_lut", item_id=p["id"], version=stamp + CAME_FROM + p["back"], path=lut)
            versions[p["id"]] = stamp + CAME_FROM + p["back"]
        except Exception as exc:
            trouble.append(f"stopped at {p['name']} ({p['at']}): {exc}")
            break
    try:
        after = {g["id"]: g for g in _list(_b("grade_info", item_ids=ids)["items"])}
    except Exception as exc:
        after = {}
        trouble.append(f"the result could not be read back: {exc}")
    good = [i for i, v in versions.items() if i in after and after[i].get("version") == v and _has_look(after[i])]
    ok = len(good) == len(plan) and not trouble
    return _with_real_frames(
        _op("success" if ok else "partial" if versions else "failed", ok, {"clips_with_look": len(good)}, trouble,
            snapshot=snapshot, lut=lut, plan=shown),
        [(f"{p['name']} in Resolve now", p["middle"]) for p in plan[:4] if p["id"] in versions])


# ---------- one correction per node ----------
def _template(name):
    """Name and path of a node template: the one asked for, or the highest version, the newest among equals."""
    try:
        found = {f[:-4]: os.path.join(TEMPLATES, f) for f in os.listdir(TEMPLATES) if f.lower().endswith(".drx")}
    except OSError:
        found = {}
    if not found:
        raise ValueError(f"there is no node template yet. On the Color page give one ungraded clip six empty nodes in a row, labelled {', '.join(NODES)}; "
                         f"right-click the picture > Grab Still; right-click the still > Export, and save it as .drx in {TEMPLATES}")
    if name and name not in found:
        raise ValueError(f"no template called {name!r}; there are: {', '.join(sorted(found))}")
    version = lambda n: int((re.findall(r"\bv(\d+)", n, re.I) or [1])[-1])
    best = name or max(found, key=lambda n: (version(n), os.path.getmtime(found[n])))
    return best, found[best]


def _node_cdls(px, fix):
    """{node: CDL}, each worked out from the picture as the nodes before it leave it; a node with nothing to do is left out."""
    strength = _number(fix, "strength", 0.05, 1, 0.8)
    if fix.get("look") is not None and fix["look"] not in (*effects.LOOKS, *luts.LOOKS):
        raise ValueError(f"look must be one of {', '.join([*effects.LOOKS, *luts.LOOKS])}")
    out = {}
    for node, wanted in (("Exposure", {"exposure": _number(fix, "exposure", -2, 2, 0)}),
                         ("White Balance", {"neutral": _points(fix, "neutral", 2), "warmth": _number(fix, "warmth", -3, 3, 0)}),
                         ("Contrast", {"contrast": _number(fix, "contrast", -0.5, 1, 0)}),
                         ("Look", {"look": fix.get("look"), "strength": strength} if fix.get("look") in effects.LOOKS else {}),
                         ("Output", {"saturation": _number(fix, "saturation", 0, 3, 1)})):
        cdl = effects.grade(px, **wanted)
        if cdl != effects.NEUTRAL:
            out[node] = cdl
            px = [effects.apply(cdl, p) for p in px]
    return out


def node_grade(a):
    at, fixes = _moment(a), a["fixes"]
    ids = [f["item_id"] for f in fixes]
    if not 1 <= len(ids) <= 12 or len(set(ids)) != len(ids):
        return _blocked("give 1 to 12 fixes, one per clip")
    info, plan, images = _b("grade_info", item_ids=ids), [], []
    if "yrgb" not in str(info.get("color_science") or "").lower() or "managed" in str(info.get("color_science")).lower():
        return _blocked(f"the project uses {info.get('color_science')} colour management, where these numbers would not mean the same")
    now = {g["id"]: g for g in _list(info["items"])}
    with tempfile.TemporaryDirectory(prefix="rce_lut_") as folder:
        name = None
        try:
            template, still = _template(a.get("template"))
            for fix, (i, item, detail, clip, _) in zip(fixes, _framing_clips(ids)):
                name = (item or {}).get("name") or i
                why = _no_picture(item, detail, clip) or _graded(now.get(i, {}))
                if why:
                    raise ValueError(why)
                path, source = _framing_shot(item, detail, clip, at)
                try:
                    cdls, film = _node_cdls(effects.pixels(path), fix), None
                    if fix.get("look") in luts.LOOKS:
                        strength = _number(fix, "strength", 0.05, 1, 0.8)
                        film = _look_name(fix["look"], strength)
                        film = film, luts.cube(luts.LOOKS[fix["look"]], strength, title=film)
                    if not cdls and not film:
                        raise ValueError("nothing to change; give exposure, neutral, warmth, contrast, look or saturation")
                    if not a.get("confirm"):
                        chain = [effects.cdl_filter(cdls[n]) for n in NODES if n in cdls]
                        if film:
                            trial = os.path.join(folder, f"{len(plan)}.cube")
                            with open(trial, "w", encoding="utf-8", newline="\n") as f:
                                f.write(film[1])
                            chain.insert(len(chain) - ("Output" in cdls), luts.lut_filter(trial))
                        images.append({"label": f"{name}: before | after (approximate)", "data": framing.render(
                            path, source, source, [dict(framing.PLAIN)] * 2, grid=False, last_filter=",".join(chain))})
                finally:
                    os.remove(path)
                plan.append({"id": i, "name": name, "at": _tc(item["start"]), "middle": item["start"] + int(at * item["duration"]),
                             "cdls": cdls, "film": film, "back": _came_from(now[i].get("version") or "Version 1")})
        except (RuntimeError, ValueError, OSError) as exc:
            return _blocked(f"{name}: {exc}" if name else str(exc))
    shown = {"template": template, "clips": [{**{k: p[k] for k in ("id", "name", "at")},
                                              "nodes": {**p["cdls"], **({"Look": p["film"][0]} if p["film"] else {})}} for p in plan]}
    skin = "the Skin node is left empty: a script can't select skin. Adjust it by hand on the Color page if faces need it"
    if not a.get("confirm"):
        return {**_preview(shown, [skin, "the after picture is calculated from the source file; log and HDR footage must be converted first",
                                   "goes into a new colour version, so the present one stays; edit__remove_look goes back to it",
                                   "move and trim keep only the active version, so do those first if you may want to undo"]), "_images": images}
    files = {p["film"]: _save_lut(*p["film"])[0] for p in plan if p["film"]}
    if files:
        _b("refresh_luts")
    snapshot, stamp, versions, trouble = _backup_first(a, "before node grade"), OURS + _unique("%H%M%S") + " nodes", {}, []
    for p in plan:
        write = [{"node": n, **{k: " ".join(f"{v:g}" for v in c[k]) for k in ("slope", "offset", "power")}, "saturation": f"{c['saturation']:g}"}
                 for n, c in p["cdls"].items()]
        if p["film"]:
            write.append({"node": "Look", "lut": files[p["film"]]})
        try:
            _b("apply_node_tree", item_id=p["id"], version=stamp + CAME_FROM + p["back"], path=still, labels=NODES, write=write)
            versions[p["id"]] = stamp + CAME_FROM + p["back"]
        except Exception as exc:
            trouble.append(f"stopped at {p['name']} ({p['at']}): {exc}")
            break
    try:
        after = {g["id"]: g for g in _list(_b("grade_info", item_ids=ids)["items"])}
    except Exception as exc:
        after = {}
        trouble.append(f"the result could not be read back: {exc}")
    good = 0
    for p in plan:
        g = after.get(p["id"]) or {}
        used = {n for n, node in zip(NODES, g.get("nodes") or []) if _list(node.get("tools")) or node.get("lut")}
        good += p["id"] in versions and g.get("version") == versions[p["id"]] and _is_tree(g) and used == {*p["cdls"], *(["Look"] if p["film"] else [])}
    ok = good == len(plan) and not trouble
    return _with_real_frames(
        _op("success" if ok else "partial" if versions else "failed", None if ok else False, {"clips_graded": good}, trouble + [
            skin, "look at the pictures: Resolve reports which nodes are used, but not their values"], snapshot=snapshot, plan=shown),
        [(f"{p['name']} in Resolve now", p["middle"]) for p in plan[:4] if p["id"] in versions])


# ---------- Fusion effects ----------
def _fx_target(i):
    """The clip, and why it can't take a Fusion composition, or None."""
    (i, item, detail, clip, _), = _framing_clips([i])
    name = (item or {}).get("name") or i
    why = _no_picture(item, detail, clip)
    if not why and _has_fusion(detail):
        why = "it already has a Fusion composition"
    if not why and _speed(detail) != 100:
        why = "it has a speed change"
    fps, _, _ = _clock()
    if not why and abs(float(parse_fps(clip.get("fps"))) - float(fps)) > 0.01:
        why = "its frame rate differs from the timeline"
    return i, item, detail, clip, name, why


def apply_recipe(a):
    i, item, detail, clip, name, why = _fx_target(a["item_id"])
    if why:
        return _blocked(f"{name}: {why}")
    if item["duration"] < 4:
        return _blocked("the clip needs 4 frames or more")
    path, source = _framing_shot(item, detail, clip, 0)
    os.remove(path)
    recipe = a["recipe"]
    try:
        nodes, used, moments = build_recipe(recipe, a.get("controls") or {}, item["duration"], source, _framing_size())
    except ValueError as exc:
        return _blocked(str(exc))
    warnings = ["do this last: move_item, trim_item and fix_framing refuse a clip with an effect on it until edit__remove_look"]
    if RECIPES[recipe][5] == "heavy":
        warnings.append("heavy: expect slow playback and rendering on this clip")
    if not a.get("confirm"):
        shots = [(f"{name}, frame {f}, before", item["start"] + f) for f in moments[:2]]
        return _with_real_frames(_preview({"item": name, "at": _tc(item["start"]), "recipe": recipe, "does": RECIPES[recipe][2], "avoid": RECIPES[recipe][4],
                                           "controls": used, "nodes": [n["tool"] for n in nodes]},
                                          [*warnings, "the pictures show the clip as it is: Resolve's own result comes back after confirming"]), shots)
    snapshot = _backup_first(a, "before recipe")
    _b("add_graph", item_id=i, name=recipe, nodes=nodes)
    invalidate()
    comps = _b("fx_info", item_ids=[i])[0]["comps"]
    ok = len(comps) == 1 and comps[0]["name"].startswith(OURS) and all(n["tool"] in comps[0]["tools"] for n in nodes)
    return _with_real_frames(
        _op("success" if ok else "partial", ok, {"recipe": recipe, "nodes": len(nodes)}, ["look at the pictures: the nodes are there, which doesn't prove the "
            "effect looks right"], snapshot=snapshot, item_id=i, controls=used),
        [(f"{name}, frame {f}, in Resolve now", item["start"] + f) for f in moments])


def add_effect(a):
    i, item, detail, clip, name, why = _fx_target(a["item_id"])
    if why:
        return _blocked(f"{name}: {why}")
    focus = _points(a, "focus", 2) or (0.5, 0.5)
    for e in a["effects"]:
        if e.get("type") not in effects.FX_NAMES:
            return _blocked(f"effect type must be one of {', '.join(effects.FX_NAMES)}")
        e["amount"] = _number(e, "amount", 0, 1, 0.5)
    if not a["effects"] or item["duration"] < 4:
        return _blocked("give at least one effect, on a clip of 4 frames or more")
    try:
        size = (1920, 1080)
        if any(e["type"] == "halftone" for e in a["effects"]):  # round dots, the same size whatever the clip's shape and resolution
            path, source = _framing_shot(item, detail, clip, 0)
            os.remove(path)
            size = tuple(round(v * 1920 / max(source)) for v in source)
        nodes, view = effects.fx_nodes(a["effects"], item["duration"], focus, size)
    except (ValueError, RuntimeError, OSError) as exc:
        return _blocked(str(exc))
    last = item["duration"] - 1
    starts = {min(last, e["at"] + (e["type"] == "glitch")) for e in a["effects"] if e.get("at") is not None}
    moments = sorted({0, last // 2, last} | starts)
    hidden = [e["type"] for e in a["effects"] if e["type"] in (*effects.TIMED, "focus_in")]
    if not a.get("confirm"):
        images = []
        for f in moments:
            path, source = _framing_shot(item, detail, clip, f / item["duration"])
            try:
                z, x, y = view(f)
                images.append({"label": f"{name}, frame {f} (approximate)", "data": framing.render(
                    path, source, source, [{"zoom": z, "pan": x * source[0], "tilt": y * source[1], "angle": 0.0}], grid=False,
                    last_filter=effects.fx_filter(a["effects"]))})
            finally:
                os.remove(path)
        return {**_preview({"item": name, "at": _tc(item["start"]), "effects": a["effects"]}, [
            "do this last: move_item, trim_item and fix_framing refuse a clip with an effect on it until edit__remove_look",
            "applied before any zoom or position set on the Edit page", "playback may be slow until Resolve has cached it",
            *([f"not in these pictures, look at the ones after confirming: {', '.join(hidden)}"] if hidden else []),
            *(["the track below, around the box, is not in these pictures"] if any(e["type"] == "box" for e in a["effects"]) else [])]), "_images": images}
    snapshot = _backup_first(a, "before effect")
    _b("add_fx", item_id=i, name=a["effects"][0]["type"], nodes=nodes)
    invalidate()
    comps = _b("fx_info", item_ids=[i], frames=moments)[0]["comps"]
    moving = any(n["tool"] == "Transform" for n in nodes)  # FilmGrain has a Size too
    ok = len(comps) == 1 and comps[0]["name"].startswith(OURS) and (not moving or all(
        s is not None and abs(s - view(f)[0]) < 0.01 for s, f in zip(comps[0].get("size") or [None] * 3, moments)))
    return _with_real_frames(
        _op("success" if ok else "partial", ok, {"effects_added": len(a["effects"])}, [], snapshot=snapshot, item_id=i),
        [(f"{name}, frame {f}, in Resolve now", item["start"] + f) for f in moments])


def remove_look(a):
    ids, what = a["item_ids"], a.get("what")
    if what not in ("grade", "effect"):
        return _blocked("what must be grade or effect")
    items = {x["id"]: x["name"] for x in _items()}
    todo = []
    if what == "grade":
        for g in _list(_b("grade_info", item_ids=ids)["items"]):
            back = _came_from(g.get("version") or "")
            if back == (g.get("version") or "") or back not in _list(g.get("versions")):
                return _blocked(f"{items.get(g['id'])}: its grade was not made by edit__grade, edit__node_grade or edit__film_look")
            if _added(g):
                return _blocked(f"{items.get(g['id'])}: {_added(g)} was added on the Color page since, and going back would hide it; "
                                f"to go back anyway, load {back!r} there (right-click the clip > Local Versions)")
            todo.append({"id": g["id"], "name": items.get(g["id"]), "removes": "look" if _is_look(g["version"]) else "grade", "back_to_version": back})
    else:
        for f in _list(_b("fx_info", item_ids=ids)):
            comps = _list(f.get("comps"))
            if len(comps) != 1 or not comps[0]["name"].startswith(OURS) or not comps[0]["tools"]:
                return _blocked(f"{items.get(f['id'])}: it has no effect made by edit__add_effect")
            todo.append({"id": f["id"], "name": items.get(f["id"]), "removes": comps[0]["name"].split(" [")[0]})
    if not a.get("confirm"):
        return _preview(todo, ["a backup timeline is made first", *(
            ["wheel changes made by hand since then can't be told apart: they stay in the present colour version, not in the one it goes back to"]
            if what == "grade" else [])])
    snapshot, done, trouble = _backup_first(a, "before remove"), 0, []
    for t in todo:
        try:
            done += bool(_b("load_version", item_id=t["id"], name=t["back_to_version"]).get("ok") if what == "grade"
                         else _b("remove_fx", item_id=t["id"]).get("ok"))
        except Exception as exc:
            trouble.append(f"{t['name']}: {exc}")
    return _op("success" if done == len(todo) else "partial" if done else "failed", done == len(todo), {"clips_restored": done}, trouble,
               snapshot=snapshot)


# ---------- rough cut ----------
def rough_cut(a):
    clip, mode = _clip(a["clip"]), a.get("mode") or "silence"
    fps, _, _ = _clock()
    if not clip.get("path"):
        return _blocked("that media-pool item has no file")
    if abs(float(parse_fps(clip.get("fps"))) - float(fps)) > 0.01:
        return _blocked("the clip's frame rate differs from the timeline, so cuts would drift")
    length = int(float(clip.get("frames") or 0)) / float(fps)
    warnings = []
    if a.get("keep"):
        ranges = sorted([float(s), float(e)] for s, e in a["keep"])
        if any(e <= s or s < 0 or s >= length for s, e in ranges) or any(p[1] > q[0] for p, q in zip(ranges, ranges[1:])):
            return _blocked("keep needs [start, end] seconds inside the clip that don't overlap")
        gaps = []
    elif mode == "silence":
        gaps = M.run_media_tool("detect_silence", {"path": clip["path"], "noise_db": _number(a, "noise_db", -90, 0, -35),
                                                   "min_duration": _number(a, "min_duration", 0.2, 10, 0.7)})["silence_intervals"]
        ranges = effects.keep_ranges(length, gaps, _number(a, "padding", 0, 2, 0.15))
        warnings.append("cuts follow loudness only: a pause can be a reaction or good timing, so check the longest ones")
    elif mode == "scenes":
        gaps, points = [], [0.0, *effects.scene_changes(clip["path"], _number(a, "threshold", 0.05, 0.95, 0.3)), length]
        ranges = [[s, e] for s, e in zip(points, points[1:]) if e > s]
    else:
        return _blocked("mode must be silence or scenes")
    total = int(float(clip["frames"]))
    frames = [[seconds_to_frames(s, fps), min(total, seconds_to_frames(e, fps))] for s, e in ranges]
    frames = [r for r in frames if r[1] > r[0]]
    if not frames:
        return _blocked("nothing would be left to keep")
    if len(frames) > 500:
        return _blocked(f"that makes {len(frames)} pieces; raise min_duration or threshold")
    kept = sum(e - s for s, e in frames)
    name = a.get("name") or f"{os.path.splitext(clip['name'])[0]} rough cut {_unique('%m%d-%H%M%S')}"
    if name in _list(_b("list_timelines")):
        return _blocked(f"a timeline named {name} exists already")
    cuts = zip([0, *(e for _, e in frames)], [*(s for s, _ in frames), total])  # what really goes
    longest = sorted(({"at": round(s / float(fps), 2), "seconds": round((e - s) / float(fps), 2)} for s, e in cuts if e > s),
                     key=lambda g: -g["seconds"])[:5]
    plan = {"pieces": len(frames), "keeps_seconds": round(kept / float(fps), 1), "removes_seconds": round((total - kept) / float(fps), 1),
            "first_pieces": [[round(s / float(fps), 2), round(e / float(fps), 2)] for s, e in frames[:15]], "longest_pauses_removed": longest}
    if not a.get("confirm"):
        return _preview(plan, warnings + ["makes a new timeline; the open one is not touched"])
    out = _b("cut_to_new_timeline", clip=clip["id"], name=name, ranges=frames)
    at, want = 0, []
    for s, e in frames:
        want.append([at, e - s, s])
        at += e - s
    kinds = [k for k in ("video", "audio") if k in (clip.get("type") or "").lower()] or ["video"]
    ok = all(_list(out.get(k)) == want for k in kinds)
    return _op("success" if ok else "partial", ok, {"created_timeline": name, "pieces": len(frames)},
               warnings + ([] if ok else ["not every piece landed where planned: compare before using it"]), plan=plan)


# ---------- audio analysis ----------
def onsets(samples, rate, hop=512, min_gap=0.25):
    """Energy-flux onset times in seconds. Works best on percussive audio."""
    energy = []
    for i in range(0, len(samples) - hop, hop):
        chunk = samples[i:i + hop]
        energy.append(math.log(sum(x * x for x in chunk) / hop + 1e-4))  # floor about -40 dB ignores hiss
    flux = [max(0.0, b - a) for a, b in zip(energy, energy[1:])]
    if len(flux) < 8:
        return []
    window, last, out = max(8, int(rate / hop)), -min_gap, []
    for i, value in enumerate(flux):
        local = flux[max(0, i - window):i + window]
        t = (i + 1) * hop / rate
        if value > statistics.mean(local) + 1.5 * statistics.pstdev(local) and value > 0.5 and t - last >= min_gap:
            out.append(round(t, 3))
            last = t
    return out


def _beats(path):
    rate = 11025
    ffmpeg = M._binary("ffmpeg", "FFMPEG")
    proc = subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-i", M._media_path(path), "-map", "0:a:0", "-ac", "1",
                           "-ar", str(rate), "-f", "s16le", "-"], capture_output=True, timeout=600)
    if proc.returncode:
        raise RuntimeError(proc.stderr.decode("utf-8", "replace")[-2000:])
    samples = array.array("h")
    samples.frombytes(proc.stdout[:len(proc.stdout) // 2 * 2])
    return onsets([x / 32768 for x in samples], rate)


def add_audio_markers(a):
    if a["kind"] == "beats":
        found = [{"start": t, "end": t} for t in _beats(a["path"])]
        name, color = "beat", a.get("color") or "Cyan"
    else:
        args = {"path": a["path"]}
        args.update({k: a[k] for k in ("noise_db", "min_duration") if k in a})
        result = M.run_media_tool("detect_silence", args)
        length = float(M.run_media_tool("probe_media", {"path": a["path"]}).get("duration") or 0)
        found = [{"start": x["start"], "end": x["end"] if x["end"] is not None else length}
                 for x in result["silence_intervals"]]
        name, color = "silence", a.get("color") or "Yellow"
    limit = a.get("max_markers") or 200
    warnings = [f"found {len(found)}, kept the first {limit}"] if len(found) > limit else []
    found = found[:limit]
    if a.get("dry_run"):
        return _op("planned", times=[[x["start"], x["end"]] for x in found], warnings=warnings)
    fps, _, _ = _clock()
    offset = a.get("timeline_offset_frames") or 0
    markers = [{"frame": offset + seconds_to_frames(x["start"], fps), "name": name, "color": color,
                "duration": max(1, seconds_to_frames(x["end"] - x["start"], fps))} for x in found]
    added = _b("add_markers", markers=markers).get("added", 0) if markers else 0
    return _op("success" if added == len(markers) else "partial", added == len(markers), {"markers_added": added},
               warnings)


# ---------- captions ----------
def _balanced_lines(text, max_chars):
    """Split at the word boundary nearest the middle (a comma wins), recursing until every line fits."""
    words = text.split()
    if len(text) <= max_chars or len(words) < 2:
        return [text]
    best = None
    for i in range(1, len(words)):
        left, right = " ".join(words[:i]), " ".join(words[i:])
        score = max(len(left), len(right)) - (6 if left.endswith(",") else 0)
        if best is None or score < best[0]:
            best = (score, left, right)
    return _balanced_lines(best[1], max_chars) + _balanced_lines(best[2], max_chars)


def split_segments(segments, max_chars=42):
    """One line per caption: long lines are split evenly, time is shared by length, and overlaps are trimmed."""
    out = []
    for s in segments:
        text = " ".join(s["text"].split())
        if not text:
            continue
        lines = _balanced_lines(text, max_chars)
        total, t = sum(len(x) for x in lines), float(s["start"])
        for x in lines:
            end = t + (float(s["end"]) - float(s["start"])) * len(x) / total
            out.append({"start": round(t, 3), "end": round(end, 3), "text": x})
            t = end
    out.sort(key=lambda x: x["start"])
    for a, b in zip(out, out[1:]):
        a["end"] = min(a["end"], b["start"])
    return [x for x in out if x["end"] > x["start"]]


def _segments(a):
    if a.get("segments"):
        return split_segments(a["segments"], a.get("max_chars") or 42)
    if not a.get("path"):
        raise ValueError("provide segments, or a path to transcribe")
    args = {"path": a["path"], "model": a.get("model") or "base"}
    if a.get("language"):
        args["language"] = a["language"]
    return split_segments(M.run_media_tool("transcribe_audio", args)["segments"], a.get("max_chars") or 42)


def caption_keys(animation, frames, first, last, size):
    """Text+ keys for one card. A line that continues on the next card only comes in on its first and leaves on its last."""
    if animation not in ("fade", "pop") or frames < 6:
        return {}
    n = min(6, frames // 3)
    if animation == "fade":
        keys = ([[0, 0.0], [n, 1.0]] if first else [[0, 1.0]]) + ([[frames - 1 - n, 1.0], [frames - 1, 0.0]] if last else [[frames - 1, 1.0]])
        return {"Opacity1": keys}
    return {"Size": [[0, 0.6 * size], [n - 1, 1.08 * size], [n + 3, size]]} if first and frames > n + 3 else {}


def caption_cards(segments, fps, base, timeline, stamp=""):
    """Timeline names must be unique in a project, so each run's cards carry a time stamp."""
    cards, timeline = [], f"{timeline[:70]} {stamp}".strip()  # the number at the end must survive
    for n, s in enumerate(segments, 1):
        start, end = base + seconds_to_frames(s["start"], fps), base + seconds_to_frames(s["end"], fps)
        while end - start > 0:  # a card can be at most 5 s, so longer lines continue on a second card
            frames = min(end - start, CARD_SECONDS * round(float(fps)))
            cards.append({"name": f"{timeline} caption {n:04d}{'' if frames == end - start else '+'}"[:120],
                          "text": s["text"], "record_frame": start, "frames": frames})
            start += frames
    return cards


def add_captions(a):
    segments = _segments(a)
    fps, _, state = _clock()
    base = _frame(a["record"]) if a.get("record") is not None else state["timeline_start_frame"]
    cards = caption_cards(segments, fps, base, state["timeline"], _unique("%m%d-%H%M%S"))
    style = {k: a[k] for k in ("font", "size", "y") if a.get(k) is not None}
    for k, high in (("size", 1), ("y", 1)):
        _number(style, k, 0, high, None)
    if a.get("animation") not in (None, "none"):
        style.setdefault("size", 0.08)
        for n, c in enumerate(cards):
            before, goes_on = n and cards[n - 1]["name"].endswith("+"), c["name"].endswith("+")
            c["keys"] = caption_keys(a["animation"], c["frames"], not before, not goes_on, style["size"])
    track = a.get("track_index")
    if track and _no_track("video", track):
        return _blocked(_no_track("video", track))
    for c in cards if track else []:
        hit = _collides("video", track, c["record_frame"], c["record_frame"] + c["frames"])
        if hit:
            return _blocked(f"V{track} is busy at {_tc(hit['start'])}; leave track_index out to use a new track")
    preview = [{"at": _tc(c["record_frame"]), "frames": c["frames"], "text": c["text"]} for c in cards]
    if a.get("dry_run") or not a.get("confirm") or not cards:
        return _preview({"captions": preview[: a.get("limit") or 20], "count": len(cards), "bin": CAPTION_BIN},
                        ["each caption is a small timeline in the bin; edit its text there"])
    snapshot = _backup_first(a, "before captions")
    if not track:
        track = _b("add_track", track_type="video")["count"]
    r = _b("add_title_cards", cards=cards, folder=a.get("folder") or CAPTION_BIN, track_index=track, **style)
    invalidate()
    placed = _list(r.get("placed"))
    ok = len(placed) == len(cards) and all(p["duration"] == c["frames"] for p, c in zip(placed, cards))
    return _op("success" if ok else ("partial" if placed else "failed"), ok,
               {"captions_added": len(placed), "track": f"V{track}"}, [r["error"]] if r.get("error") else [], snapshot=snapshot)


def _stamp(seconds):
    ms = round(seconds * 1000)
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def to_srt(segments):
    rows = [s for s in segments if s["text"].strip()]
    return "".join(f"{i}\n{_stamp(s['start'])} --> {_stamp(s['end'])}\n{s['text'].strip()}\n\n"
                   for i, s in enumerate(rows, 1))


def _output(a, suffix):
    output = a.get("output") or os.path.join(M.DIR, f"export_{_unique()}{suffix}")
    if not output.lower().endswith(suffix) or not os.path.isabs(output):
        raise ValueError(f"output must be a full path ending in {suffix}")
    if os.path.exists(output):
        raise FileExistsError(f"refusing to overwrite {output}")
    return output


def export_srt(a):
    output = _output(a, ".srt")
    text = to_srt(_segments(a))  # before opening, so a failed transcription leaves no empty file behind
    with open(output, "w", encoding="utf-8") as f:
        f.write(text)
    return _op("success", True, {"file_written": output}, output=output)


def export_timeline(a):
    suffix = {"OTIO": ".otio", "FCPXML": ".fcpxml", "EDL": ".edl", "AAF": ".aaf", "DRT": ".drt"}[a["format"]]
    output = _output(a, suffix)
    ok = _b("export_timeline", path=output, format=a["format"]).get("ok") and os.path.exists(output)
    return _op("success" if ok else "failed", ok, {"file_written": output if ok else None})


# ---------- final checks ----------
def parse_qc(log):
    def last(pattern):
        hits = re.findall(pattern, log)
        return float(hits[-1]) if hits else None
    black = [[float(a), float(b)] for a, b in re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", log)]
    freeze = [float(x) for x in re.findall(r"freeze_start: ([\d.]+)", log)]
    silence = M.silence_starts(log)
    return {"integrated_lufs": last(r"I:\s+(-?[\d.]+) LUFS"), "loudness_range_lu": last(r"LRA:\s+([\d.]+) LU"),
            "true_peak_dbfs": last(r"Peak:\s+(-?[\d.]+) dBFS"), "black_segments": black[:20],
            "frozen_at_seconds": freeze[:20], "silence_at_seconds": silence[:20]}


def qc_file(a):
    ffmpeg = M._binary("ffmpeg", "FFMPEG")
    proc = subprocess.run([ffmpeg, "-nostdin", "-hide_banner", "-i", M._media_path(a["path"]),
                           "-vf", "blackdetect=d=0.5:pix_th=0.10,freezedetect=n=-60dB:d=2",
                           "-af", "ebur128=peak=true,silencedetect=n=-50dB:d=1", "-f", "null", "-"],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3600)
    if proc.returncode:
        raise RuntimeError(proc.stderr[-2000:])
    report = parse_qc(proc.stderr)
    notes = []
    if report["true_peak_dbfs"] is not None and report["true_peak_dbfs"] > -1:
        notes.append("true peak above -1 dBFS may clip after upload encoding")
    if report["integrated_lufs"] is not None and not -16 <= report["integrated_lufs"] <= -12:
        notes.append("YouTube-style targets are around -14 LUFS")
    return _op("success", True, warnings=notes, qc=report)


def creative_guide(a):
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "CREATIVE_GUIDE.md"), encoding="utf-8") as f:
        return {"guide": f.read()}


def audit_log(a):
    try:
        with open(AUDIT, encoding="utf-8") as f:
            rows = f.readlines()
    except OSError:
        return {"entries": []}
    entries = []
    for row in rows:
        try:
            entries.append(json.loads(row))
        except ValueError:  # a line cut short by a crash or a full disk
            pass
    return {"entries": entries[-(a.get("limit") or 20):]}


def doctor(a=None):
    try:
        import importlib.util
        whisper = importlib.util.find_spec("faster_whisper") is not None
    except Exception:
        whisper = False
    report = {"python": os.sys.version.split()[0], "ffmpeg": bool(shutil.which("ffmpeg") or os.environ.get("FFMPEG")),
              "ffprobe": bool(shutil.which("ffprobe") or os.environ.get("FFPROBE")), "faster_whisper": whisper,
              "bridge_folder": M.DIR, "bridge_dir_ascii_safe": M.DIR.isascii()}
    if not report["bridge_dir_ascii_safe"]:
        # Resolve's embedded Lua os.getenv("USERPROFILE") is not guaranteed to read a non-ASCII profile
        # path the same way Python does, so the bridge can silently never connect.
        report["warning"] = ("bridge folder path has non-ASCII characters; Resolve's Lua console may read "
                             "%USERPROFILE% differently and never find this folder. If the bridge never "
                             "connects, copy resolve_bridge.lua to an ASCII-only folder, set RESOLVE_BRIDGE_DIR to it, "
                             "and in the Console set BRIDGE_DIR to the same folder before loading the script from "
                             "there. BRIDGE_DIR must end with a backslash. See docs/DOCTOR_ASCII_BRIDGE_DIR.md.")
    try:
        res = M.call_bridge("get_state", {}, timeout=6, ack_timeout=4)
        report["bridge"] = "connected" if res.get("ok") else res.get("error")
        report["resolve"] = res.get("result")
    except Exception as exc:
        report["bridge"] = f"not running: start it from the Resolve Console ({type(exc).__name__})"
    return report


def _preview_step(tool, args):
    """Only tools that take confirm or dry_run have a preview; calling any other writing tool would really do it."""
    if tool in DRY_RUN:
        args = {**args, "dry_run": True}
    if tool in DRY_RUN or tool in READ_ONLY or tool in CONFIRMED:
        result = run(tool, {k: v for k, v in args.items() if k != "confirm"})
        result.pop("_images", None)  # too big for a batch report
        return result
    return {"will_run_with": args}


def batch(a):
    ops = a["operations"]
    if not all(isinstance(o, dict) and isinstance(o.get("args") or {}, dict) for o in ops):
        return _blocked("each operation needs a tool name and an args object")
    unknown = [o.get("tool") for o in ops if o.get("tool") not in HANDLERS or o.get("tool") == "batch"]
    if unknown:
        return _blocked(f"unknown or nested tools: {unknown}")
    wrong, checked = [], []
    for o in ops:  # all of them before the first one runs
        try:
            checked.append({"tool": o["tool"], "args": _clean(SCHEMAS[o["tool"]], {k: v for k, v in (o.get("args") or {}).items()
                                                                              if k not in ("confirm", "backup")})})
        except ValueError as exc:
            wrong.append(f"{o['tool']}: {exc}")
    if wrong:
        return _blocked("; ".join(wrong))
    ops = checked
    if not a.get("confirm"):
        return _preview([{"tool": o["tool"], "preview": _preview_step(o["tool"], o.get("args") or {})} for o in ops])
    snapshot = snapshot_timeline({"label": "before batch"}).get("snapshot")
    results, sound = [], True
    for o in ops:
        args = dict(o.get("args") or {}, confirm=True, backup=False)
        before = executor.sent()
        try:
            r = run(o["tool"], args)
        except Exception as exc:  # earlier steps are already applied, so report them and the backup
            r = _op("failed", reason=f"{type(exc).__name__}: {exc}")
            if executor.half_done(exc, executor.sent() - before):
                executor.doubt()
        status = r.get("_operation", {}).get("status", "success")
        op = r.get("_operation", {})
        sound = sound and (status in ("success", "planned") or (status == "partial" and op.get("verification") == "passed"))
        results.append({"tool": o["tool"], "status": status, "reason": r.get("reason") or "; ".join(op.get("warnings") or []) or None})
        if status in ("failed", "blocked"):
            break
    ok = all(r["status"] in ("success", "planned") for r in results) and len(results) == len(ops)
    return _op("success" if ok else "partial", sound and len(results) == len(ops), {"steps_done": sum(r["status"] not in ("failed", "blocked") for r in results)}, results=results, snapshot=snapshot)


HANDLERS = {"doctor": doctor, "timeline_summary": timeline_summary, "inspect_range": inspect_range,
            "find_media": find_media, "snapshot_timeline": snapshot_timeline, "place_clips": place_clips,
            "move_item": move_item, "trim_item": trim_item, "set_enabled": set_enabled, "set_fades": set_fades,
            "add_transition": add_transition, "set_audio": set_audio, "normalize_audio": normalize_audio,
            "set_speed": set_speed, "copy_grade": copy_grade, "add_markers": add_markers,
            "add_audio_markers": add_audio_markers, "add_captions": add_captions, "export_srt": export_srt,
            "export_timeline": export_timeline, "review_framing": review_framing,
            "fix_framing": fix_framing, "review_color": review_color, "grade": grade, "film_look": film_look, "node_grade": node_grade, "make_lut": make_lut,
            "add_effect": add_effect, "apply_recipe": apply_recipe, "remove_look": remove_look, "rough_cut": rough_cut, "qc_file": qc_file, "batch": batch, "audit_log": audit_log,
            "creative_guide": creative_guide}
READ_ONLY = {"creative_guide", "doctor", "timeline_summary", "inspect_range", "find_media", "audit_log", "qc_file", "review_framing", "review_color"}
CONFIRMED = {t["name"] for t in TOOLS if "confirm" in t["inputSchema"]["properties"]}
DRY_RUN = {t["name"] for t in TOOLS if "dry_run" in t["inputSchema"]["properties"]}


SCHEMAS = {t["name"]: t["inputSchema"] for t in TOOLS}
KINDS = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}


def _clean(schema, value, where=""):
    """value as a tool's schema means it: whole decimals become integers and nulls count as left out. Raises ValueError for
    anything else that doesn't fit, unknown names included: a misspelled option must not turn into a different edit.
    Text like "2" for a track compares unequal in Python but is a number again in Lua, so it would get past the checks."""
    kinds = schema.get("type", "object")
    kinds = kinds if isinstance(kinds, list) else [kinds]
    if "integer" in kinds and isinstance(value, float) and value.is_integer():
        value = int(value)
    fits = any(isinstance(value, KINDS[k]) and (k == "boolean" or not isinstance(value, bool)) for k in kinds)
    if not fits or (isinstance(value, float) and not math.isfinite(value)):
        raise ValueError(f"{where or 'arguments'} must be {' or '.join(kinds)}, not {value!r:.60}")
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError(f"{where} must be one of {', '.join(map(str, schema['enum']))}")
    if "minimum" in schema and value < schema["minimum"]:
        raise ValueError(f"{where} must be at least {schema['minimum']}")
    if "maximum" in schema and value > schema["maximum"]:
        raise ValueError(f"{where} must be at most {schema['maximum']}")
    if isinstance(value, list) and "items" in schema:
        return [_clean(schema["items"], v, f"{where}[{i}]") for i, v in enumerate(value)]
    if isinstance(value, dict) and "properties" in schema:
        value, props, inside = {k: v for k, v in value.items() if v is not None}, schema["properties"], f"{where}: " if where else ""
        lacking = [k for k in schema.get("required", []) if k not in value]
        if lacking:
            raise ValueError(f"{inside}{', '.join(lacking)} missing")
        unknown = [str(k) for k in value if k not in props]
        if unknown:
            raise ValueError(f"{inside}unknown argument {', '.join(unknown)}; it takes {', '.join(props) or 'none'}")
        return {k: v if k == "dry_run" else _clean(props[k], v, f"{where}.{k}" if where else k) for k, v in value.items()}
    return value


def run(name, args):
    """Every tool goes through here. An edit is tied to one timeline from its first call to its last."""
    global _target, _backup
    args = dict(args)
    if "confirm" in args:
        args["confirm"] = args["confirm"] is True  # the text "false" is not a yes
    # confirm=true is harmless anywhere; false for a tool without previews is refused, or it would edit at once. backup is batch's own.
    passed = {k: args.pop(k) for k in ("confirm", "backup") if k in args and (k == "backup" or args[k])}
    try:
        args = {**_clean(SCHEMAS[name], args), **passed}
    except ValueError as exc:
        return _blocked(str(exc))
    if name in READ_ONLY:
        return HANDLERS[name](args)
    if _target or name in ("export_srt", "make_lut") or (name in DRY_RUN - CONFIRMED and args.get("dry_run")):  # inside a batch, or no timeline needed
        return _run_step(name, args)
    invalidate()  # the user may have edited or switched timeline since the last read
    if name in ("place_clips", "move_item", "trim_item"):
        try:
            _read()
        except RuntimeError:  # no timeline open: the tool itself says so
            pass
    state, _backup = _state(), None
    here = f"{state.get('project')} / {state.get('timeline')}"
    key = json.dumps([name, {k: v for k, v in args.items() if k not in ("confirm", "dry_run")}], sort_keys=True, default=str)
    if args.get("confirm") and not args.get("dry_run"):
        planned = _previewed.get(key, here)
        if planned != here:
            return _blocked(f"this was previewed on {planned}, but {here} is open now; preview it again")
    elif name in CONFIRMED:
        if len(_previewed) > 200:
            _previewed.clear()
        _previewed[key] = here
    if state.get("project") and state.get("timeline"):
        _target = {"project": state["project"], "timeline": state["timeline"]}
        if name in CONFIRMED and not args.get("confirm"):
            _target["preview"] = True  # a preview must not switch the user's timeline
    try:
        previewing = (name in CONFIRMED and not args.get("confirm")) or (name in DRY_RUN and args.get("dry_run"))
        with contextlib.nullcontext({}) if previewing else executor.door("edit__" + name, here, needs_floor=name not in ("export_timeline", "snapshot_timeline")) as entry:
            if entry.get("waited"):  # another session was changing things; check against what is there now
                invalidate()
            result = _run_step(name, args)
            status = result.get("_operation", {}).get("status") if isinstance(result, dict) else None
            if status in ("blocked", "failed", "partial"):
                entry.update(status=status, reason=result.get("reason") or "")
    except executor.Refused as exc:
        return _blocked(str(exc))
    except Exception as exc:
        if not _backup:
            raise
        said, exc.args = str(exc), (f"{exc}. Backup timeline: {_backup}",)  # say where the untouched copy is
        if _backup in str(exc):
            raise
        raise RuntimeError(f"{said}. Backup timeline: {_backup}") from exc  # some system errors ignore new args
    else:
        if args.get("confirm") and _target:
            note = None
            try:
                now = M.call_bridge("get_state", {}).get("result", {}).get("timeline")
                if now != _target["timeline"]:  # Resolve can switch timelines a moment after an edit
                    _b("set_current_timeline", name=_target["timeline"])
                    note = f"Resolve had switched to {now}; switched back to {_target['timeline']}"
            except Exception as exc:  # the edit is done: losing its result would invite doing it twice
                note = f"the edit finished, but the open timeline could not be checked afterwards: {exc}"
            if note:
                result.setdefault("_operation", {}).setdefault("warnings", []).append(note)
        return result
    finally:
        _target = None


def run_bridge(op, args):
    """A legacy__ step of a plan: one bridge operation on the open timeline, through the same door as everything else."""
    global _target
    where = here()
    if not where:
        return _blocked("no timeline is open")
    with executor.door("legacy__" + op, where):
        state = _state()
        _target = {"project": state["project"], "timeline": state["timeline"]}
        try:
            result = _b(op, **args)
        finally:
            _target = None
            invalidate()
    refused = [k for k, v in result.items() if v is False] if isinstance(result, dict) else []  # one answer per property, or a single ok
    status = "success" if not refused else "partial" if any(v is True for v in result.values()) else "failed"
    log_audit("legacy__" + op, args, status)
    return _op(status, result=result, reason=f"Resolve refused {', '.join(refused)}" if refused else None)


def _run_step(name, args):
    try:
        result = HANDLERS[name](args)
    except Exception:
        invalidate()  # the edit may have partly happened
        previewing = args.get("dry_run") if name in DRY_RUN else False
        if not previewing and (args.get("confirm") or name not in CONFIRMED):
            log_audit("edit__" + name, args, "failed")
        raise
    status = result.get("_operation", {}).get("status") if isinstance(result, dict) else None
    if status not in (None, "preview", "planned", "blocked"):
        invalidate()
        log_audit("edit__" + name, args, status)
    return result
