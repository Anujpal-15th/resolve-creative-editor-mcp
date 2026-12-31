"""Short rough versions of one idea, made outside Resolve so they leave no extra timelines behind."""
import os
import re
import shutil
import tempfile
import uuid

import mcp_server as M

from . import analysis as A, critic

FPS = 25


def _segment(s, size, out):
    path = M._media_path(s["path"])
    seconds, still = float(s["seconds"]), path.lower().endswith(A.PHOTO)
    if not 0.1 <= seconds <= 15:
        raise ValueError("each segment lasts 0.1 to 15 seconds")
    if not still:
        have = A.facts(path)["seconds"]
        if float(s.get("start") or 0) + seconds > have + 0.05:
            raise ValueError(f"{os.path.basename(path)} is {have:.1f} s long; the segment ends after that")
    w, h = size
    look = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,fps={FPS},format=yuv420p"
    if s.get("transition") == "dip":
        look += f",fade=t=in:st=0:d={min(0.3, seconds / 3):.2f}"
    frames = max(1, round(seconds * FPS))
    source = ["-loop", "1", "-i", path] if still else ["-ss", f"{float(s.get('start') or 0):.3f}", "-i", path]
    A._ffmpeg([*source, "-map", "0:v:0", "-an", "-vf", look, "-frames:v", str(frames), "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-threads", "2", "-y", out], 300)
    return frames / FPS


def make(options, music=None, wide=True):
    """options: 2 to 4 of {name, approach, segments: [{path, start, seconds, transition, why}]}. Returns results best first."""
    if not 2 <= len(options) <= 4:
        raise ValueError("give 2 to 4 options; one is not an experiment")
    for o in options:
        total = sum(float(s["seconds"]) for s in o["segments"])
        if not 1 <= len(o["segments"]) <= 40 or not 2 <= total <= 30:
            raise ValueError(f"{o['name']}: a preview has up to 40 segments and lasts 2 to 30 seconds")
        idle = [i for i, s in enumerate(o["segments"][1:], 2) if s.get("transition") == "dip" and len(str(s.get("why") or "")) < 8]
        if idle:
            raise ValueError(f"{o['name']}: say why segments {idle} dip to black; a plain cut needs no reason")
    size = (640, 360) if wide else (360, 640)
    folder = os.path.join(M.DIR, "creative_previews")
    os.makedirs(folder, exist_ok=True)
    song = M._media_path(music["path"]) if music else None
    begin = float((music or {}).get("start") or 0)
    done = []
    for o in options:
        with tempfile.TemporaryDirectory() as work:
            cuts, at = [], 0.0
            for i, s in enumerate(o["segments"]):
                if i:
                    cuts.append(at)
                at += _segment(s, size, os.path.join(work, f"{i:03d}.mp4"))
            with open(os.path.join(work, "list.txt"), "w", encoding="utf-8") as f:
                f.writelines(f"file '{i:03d}.mp4'\n" for i in range(len(o["segments"])))
            made = os.path.join(work, "out.mp4")
            sound = ["-ss", f"{begin:.3f}", "-i", song, "-map", "0:v", "-map", "1:a:0", "-af", f"afade=t=out:st={max(0, at - 0.6):.2f}:d=0.6", "-c:a", "aac", "-b:a", "128k"] if song else ["-map", "0:v"]
            A._ffmpeg(["-f", "concat", "-safe", "0", "-i", os.path.join(work, "list.txt"), *sound, "-c:v", "copy", "-t", f"{at:.3f}", "-y", made], 300)
            name = re.sub(r"\W+", "_", o["name"])[:30].strip("_") or "option"
            path = shutil.move(made, os.path.join(folder, f"{name}_{uuid.uuid4().hex[:6]}.mp4"))
        report = critic.review(path, song, begin, cuts=cuts)
        done.append({"name": o["name"], "approach": o.get("approach"), "path": path, "seconds": round(at, 2), "technical_score": report["technical_score"], "rhythm": report["rhythm"],
                     "findings": report["findings"][:6], "_image": report["_images"][0]["data"]})
    done.sort(key=lambda d: -d["technical_score"])
    images = [{"label": f"{d['name']}: shots in order", "data": d.pop("_image")} for d in done]
    return {"previews": done, "how_to_choose": "The order counts technical faults only. Look at each sheet and ask which one makes the feeling of the concept clearest in its first two seconds; show the "
            "user the files and record the choice with create__project action=note.", "_images": images}
