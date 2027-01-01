"""What this computer and this Resolve can really do, and what to do instead when they can't.

Three answers, never mixed up: available, missing, or unknown (Resolve wasn't there to ask)."""
import ctypes
import importlib.util
import json
import os
import subprocess
import time
import uuid

import editor_tools as E
import mcp_server as M

from . import library, store

TABLE = os.path.join(os.path.dirname(library.SEEDS), "alternatives.json")
FUSION = ("Transform", "Blur", "BrightnessContrast", "EllipseMask", "RectangleMask", "SoftGlow", "FilmGrain", "DirectionalBlur", "Custom",
          "Merge", "Background", "TextPlus", "Crop", "FastNoise", "pEmitter", "pRender", "RemoveNoise", "Tracker", "Dimension.PlanarTracker",
          "DeltaKeyer", "LumaKeyer", "ColorCorrector", "Displace")
FILTERS = ("hqdn3d", "nlmeans", "afftdn", "vidstabdetect", "vidstabtransform", "drawtext", "lut3d", "scale", "waveform", "vectorscope",
           "blackdetect", "freezedetect", "ebur128", "aformat")
_memo = {}


def table():
    with open(TABLE, encoding="utf-8") as f:
        return json.load(f)


def computer():
    memory = None
    try:
        if os.name == "nt":
            class Status(ctypes.Structure):
                _fields_ = [("size", ctypes.c_ulong), ("load", ctypes.c_ulong), *[(k, ctypes.c_ulonglong) for k in (
                    "total", "free", "page_total", "page_free", "virtual_total", "virtual_free", "extended")]]
            s = Status(size=ctypes.sizeof(Status))
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)):
                memory = (s.total / 2 ** 30, s.free / 2 ** 30)
        else:
            page = os.sysconf("SC_PAGE_SIZE")
            memory = (os.sysconf("SC_PHYS_PAGES") * page / 2 ** 30, None)
    except (OSError, ValueError, AttributeError):
        pass
    light = not memory or memory[0] < 12 or (os.cpu_count() or 1) <= 4
    return {"memory_gb": memory and round(memory[0], 1), "free_memory_gb": memory and memory[1] and round(memory[1], 1), "processors": os.cpu_count(),
            "profile": "light" if light else "normal",
            "advice": ["one Fusion effect per clip, and short clips for particles", "previews at 360p, one at a time",
                       "transcribe with the base model", "render before judging playback: the preview will stutter"] if light else []}


def _ffmpeg():
    try:
        out = subprocess.run([M._binary("ffmpeg", "FFMPEG"), "-hide_banner", "-filters"], capture_output=True, text=True, timeout=30).stdout
    except (RuntimeError, OSError, subprocess.SubprocessError):
        return None
    have = {line.split()[1] for line in out.splitlines() if len(line.split()) > 2}
    return {f: f in have for f in FILTERS}


def _resolve():
    """Asks Resolve; with no answer, falls back to what it said last time."""
    try:
        r = M.call_bridge("capabilities", {"tools": list(FUSION)}, timeout=30, ack_timeout=5)
        if r.get("ok"):
            got = r["result"]
            got["fonts"] = sorted(got["fonts"]) if isinstance(got.get("fonts"), list) else []
            return store.put("scan", {"id": "resolve", "when": time.strftime("%Y-%m-%d %H:%M"), **got}), True
        if "unknown op" in str(r.get("error", "")).lower() or "not allowed" in str(r.get("error", "")).lower():
            return {"note": "the bridge running in Resolve is older than this server: run setup again, then start it again"}, False
    except Exception:  # not running, busy, or stopped halfway: all mean nobody answered
        pass
    return store.get("scan", "resolve"), False


def scan(refresh=False):
    hit = _memo.get("scan")
    if hit and not refresh and time.monotonic() < hit[0]:
        return dict(hit[1])
    resolve, live = _resolve()
    resolve = resolve or {}
    try:
        found = sum(f.lower().endswith(".cube") for _, _, files in os.walk(E._lut_home()) for f in files)
    except ValueError:
        found = 0
    studio = resolve.get("studio")
    out = {"resolve": {"answered_now": live, "last_seen": resolve.get("when"), "version": resolve.get("version"), "product": resolve.get("product"),
                       "edition": "unknown" if studio is None else "Studio" if studio else "free", **({"note": resolve["note"]} if resolve.get("note") else {})},
           "fusion_tools": resolve.get("tools") or {}, "fonts": resolve.get("fonts") or [], "luts": found, "ffmpeg_filters": _ffmpeg(),
           "transcription": importlib.util.find_spec("faster_whisper") is not None, "computer": computer()}
    _memo["scan"] = (time.monotonic() + (600 if live else 20), out)  # Resolve may be opened any moment, but asking in vain takes seconds
    return dict(out)


def _state(option, have):
    """available, missing or unknown for one way of doing something."""
    states = []
    filters, tools = have["ffmpeg_filters"], have["fusion_tools"]
    states += [("missing" if filters is None or filters.get(f) is False else "available") for f in option.get("filters", [])]
    states += ["unknown" if t not in tools else "available" if tools[t] else "missing" for t in option.get("fusion", [])]
    states += ["available" if m == "faster_whisper" and have["transcription"] else "missing" for m in option.get("modules", [])]
    return "missing" if "missing" in states else "unknown" if "unknown" in states else "available"


def find(need):
    """The table entry a need is about, or None."""
    asked, rows = library.words(need), table()
    if need.strip().lower() in rows:
        return need.strip().lower()
    scored = sorted(((len(asked & library.words(name)) * 2 + len(asked & library.words(row["words"])), name) for name, row in rows.items()), reverse=True)
    return scored[0][1] if scored and scored[0][0] >= min(2, max(1, len(asked))) else None


def solve(need, have=None):
    have, name = have or scan(), find(need)
    solved = next((g for g in store.every("gap") if g["status"] == "solved" and library.alike(g["need"], need) >= library.SAME), None)
    if solved:
        return {"need": need, "status": "available", "use": {"how": solved["solution"]}, "added_by": "capability expansion", "result": solved.get("evidence")}
    if not name:
        return {"need": need, "status": "gap", "next": "Nothing here is known to do this. If a simpler idea serves the story as well, use it. Otherwise "
                "record it with action=gap and follow 'Adding a missing capability' in the editing skill."}
    row = table()[name]
    options = [{**{k: v for k, v in o.items() if k in ("how", "tool", "by_hand", "note")}, "status": _state(o, have)} for o in row["options"]]
    own = row["studio_only"] and have["resolve"]["edition"] == "Studio"
    best = next((o for want in ("available", "unknown") for o in options if o["status"] == want and not o.get("by_hand")), None) or next(
        (o for o in options if o["status"] != "missing"), None)
    return {"need": name, "studio_only_in_resolve": row["studio_only"], **({"note": "this is Studio, so Resolve's own tool is there too"} if own else {}),
            "status": best["status"] if best else "gap", "use": best, "others": [o for o in options if o is not best]}


def blocked(need, have=None):
    r = solve(need, have)
    if r["status"] == "gap":
        return f"{need!r} can't be done here yet; choose another idea or add the capability first (create__capabilities)"
    return None


def gap(need, why, project=None, step=None):
    """Remembers something the editor could not do, once, with where the edit stopped."""
    def edit(docs):
        same = next((g for g in docs.values() if library.alike(g["need"], need) >= library.SAME), None)
        place = {"project": project, "step": step} if project else None
        doc = {**same, "times": same["times"] + 1} if same else {"id": "G" + uuid.uuid4().hex[:8], "need": need, "why": why, "status": "open", "times": 1, "waiting": []}
        if same and same["status"] == "solved":
            return [], [], same
        if place and place not in doc["waiting"]:
            doc["waiting"] = [*doc["waiting"], place]
        return [doc], [], doc
    return store.change("gap", edit)


def solved(key, solution, evidence):
    if len(evidence.strip()) < 15:
        raise ValueError("evidence must say which test ran and what it showed; an untested idea is not a capability")

    def edit(docs):
        if key not in docs:
            raise ValueError(f"no gap {key}")
        doc = {**docs[key], "status": "solved", "solution": solution, "evidence": evidence, "solved_on": time.strftime("%Y-%m-%d")}
        return [doc], [], doc
    return store.change("gap", edit)
