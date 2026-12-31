"""Repairs Resolve Free can't do from a script: picture noise, steady hiss, shake, wandering frame rate. Always a new file."""
import json
import math
import os
import shutil
import statistics
import subprocess
import tempfile

import mcp_server as M

from . import analysis as A

PICTURE = {"light": "hqdn3d=2:1.5:4:4", "medium": "hqdn3d=4:3:7:6", "strong": "hqdn3d=7:5:12:10"}
SOUND = {"light": 8, "medium": 14, "strong": 22}
SHAKE = {"light": 10, "medium": 20, "strong": 35}


def noise(path, at):
    """Fine grain between neighbouring pictures, in levels of 255: the quieter half of the picture, so movement counts little."""
    raw = A._ffmpeg(["-ss", f"{at:.3f}", "-i", path, "-map", "0:v:0", "-an", "-frames:v", "4", "-vf", "crop=min(iw\\,480):min(ih\\,270),format=gray", "-f", "rawvideo", "-"], 120)
    n = len(raw) // 4
    if not n:
        return None
    seen = []
    for k in range(3):
        a, b = raw[k * n:(k + 1) * n:7], raw[(k + 1) * n:(k + 2) * n:7]
        d = sorted(abs(x - y) for x, y in zip(a, b))
        seen.append(statistics.mean(d[:max(1, len(d) * 3 // 4)]))
    return round(statistics.mean(seen), 2)


def hiss(path):
    """Level of the quietest tenth, in dB."""
    full = sorted(A._levels(path)[0][0])
    return round(20 * math.log10(max(1e-5, statistics.mean(full[:max(1, len(full) // 10)]))), 1)


def _graph(clean, strength, fps, shake=None):
    video = []
    if fps:
        video.append(f"fps={fps}")
    if shake:
        video.append(f"vidstabtransform=input={shake}:smoothing={SHAKE[strength]}:optzoom=1:crop=black")
    if "picture" in clean:
        video.append(PICTURE[strength])
    return ",".join(video)


def clean(path, what, strength="medium", at=None, fps=None, confirm=False):
    source = M._media_path(path)
    if not what:
        raise ValueError("say what to clean: picture, sound, shake or frame_rate")
    if ("frame_rate" in what) != bool(fps):
        raise ValueError("frame_rate needs fps, the timeline's rate, and fps needs frame_rate")
    f = A.facts(source)
    picture = [w for w in what if w != "sound"]
    if picture and not f.get("width"):
        raise ValueError("this file has no picture")
    if "sound" in what and not f["sound"]:
        raise ValueError("this file has no sound")
    info = json.loads(subprocess.run([M._binary("ffprobe", "FFPROBE"), "-v", "error", "-show_streams", "-of", "json", source], capture_output=True, text=True, encoding="utf-8", timeout=60).stdout or "{}")
    v = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), {})
    if picture and v.get("color_transfer") in ("smpte2084", "arib-std-b67"):
        raise ValueError("this is HDR footage: converting it here would change its colours")
    warnings = ["10-bit footage becomes 8-bit in the new file: clean before heavy grading"] if picture and "10" in str(v.get("pix_fmt")) else []
    if at is not None and not 0 <= at < f["seconds"]:
        raise ValueError(f"at must be inside the clip, 0 to {f['seconds']:.1f} seconds")
    at = f["seconds"] * 0.4 if at is None else at
    suffix = ".mp4" if f.get("width") else ".wav"
    with tempfile.TemporaryDirectory() as work:
        out = os.path.join(work, "part" + suffix)
        window = [] if confirm else ["-ss", f"{max(0, at - 1):.3f}", "-t", "3"]
        shake = None
        if "shake" in what:  # its helper file is named without a folder: a Windows path would break the filter's own syntax
            subprocess.run([M._binary("ffmpeg", "FFMPEG"), "-nostdin", "-v", "error", *window, "-i", source, "-an", "-vf",
                            (f"fps={fps}," if fps else "") + "vidstabdetect=shakiness=6:accuracy=12:result=moves.trf", "-f", "null", "-"], cwd=work, check=True, capture_output=True, timeout=7200)
            shake = "moves.trf"
        graph = _graph(what, strength, fps, shake)
        # FFmpeg's own noise tracking barely lowered a steady hiss in tests, so its level is measured here; +9 dB covers the part above 5 kHz.
        floor = round(min(-20, max(-80, hiss(source) + 9))) if "sound" in what else 0
        kind = ["-map", "0:v:0", *(["-vf", graph, "-c:v", "libx264", "-crf", "15", "-preset", "veryfast", "-pix_fmt", "yuv420p"] if graph else ["-c:v", "copy"])] if f.get("width") else []
        sound = []
        if f["sound"]:
            sound = ["-map", "0:a:0", *(["-af", f"highpass=f=60,afftdn=nr={SOUND[strength]}:nf={floor}"] if "sound" in what else []), *(["-c:a", "aac", "-b:a", "320k"] if f.get("width") else [])]
        p = subprocess.run([M._binary("ffmpeg", "FFMPEG"), "-nostdin", "-v", "error", *window, "-i", source, *kind, *sound, "-movflags", "+faststart", out] if suffix == ".mp4" else
                           [M._binary("ffmpeg", "FFMPEG"), "-nostdin", "-v", "error", *window, "-i", source, *sound, out], cwd=work, capture_output=True, timeout=7200)
        if p.returncode:
            raise RuntimeError(p.stderr.decode("utf-8", "replace")[-800:])
        seen = at if confirm else min(1.0, at)
        result = {"cleaned": what, "strength": strength, "original": "not changed", "warnings": warnings}
        images = []
        if "picture" in what:
            result["picture_noise"] = {"before": noise(source, at), "after": noise(out, seen)}
        if "sound" in what:
            result["quiet_parts_db"] = {"before": hiss(source), "after": hiss(out)}
            warnings.append("nobody has listened to this: ask the user whether voices still sound natural")
        if picture:
            images.append({"label": "before | after", "data": A.sheet([(source, at), (out, seen)], width=640, columns=2)})
        if not confirm:
            return {"_operation": {"status": "preview", "warnings": warnings}, **result, "next": "Look closely at skin and hair, then repeat with confirm=true for the whole clip.", "_images": images}
        made = _matches(out, f, fps)
        folder = os.path.join(M.DIR, "cleaned")
        os.makedirs(folder, exist_ok=True)
        final = os.path.join(folder, os.path.basename(M._output_path(source, suffix)))
        shutil.move(out, final)
    return {"_operation": {"status": "success" if made else "partial", "verified": made, "warnings": warnings}, **result, "path": final,
            "next": "Import it and use it in place of the original clip, at the same source times.", "_images": images}


def _matches(new, old, fps):
    n = A.facts(new)
    return abs(n["seconds"] - old["seconds"]) < 0.25 and n["sound"] == old["sound"] and (not old.get("width") or (n["width"], n["height"]) in (
        (old["width"], old["height"]), (old["height"], old["width"]))) and (not fps or abs(n["fps"] - fps) < 0.05)
