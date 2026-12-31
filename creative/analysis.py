"""Measuring references, music and material. FFmpeg and the standard library only, on small pictures, so it runs on a weak computer.

Numbers here describe. What a picture means, and why it works, is for the assistant to judge by looking at the sheets that come back."""
import array
import colorsys
import hashlib
import math
import os
import statistics
import subprocess
import tempfile

import effects
import mcp_server as M

from . import store

W, H = 64, 36
RATE = 5  # pictures a second for movement
VIDEO = (".mp4", ".mov", ".mkv", ".avi", ".m4v", ".webm", ".mts", ".mxf")
PHOTO = (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff")
SOUND = (".mp3", ".wav", ".m4a", ".flac", ".aac", ".ogg", ".aif", ".aiff")
VERSION = 1  # raise it when the measuring changes, so old answers are not reused


def _ffmpeg(args, timeout=600):
    p = subprocess.run([M._binary("ffmpeg", "FFMPEG"), "-nostdin", "-v", "error", *args], capture_output=True, timeout=timeout)
    if p.returncode:
        raise RuntimeError(p.stderr.decode("utf-8", "replace")[-800:])
    return p.stdout


def _remember(path, what, make):
    """Measured once per file version: the same file is not analysed twice."""
    s = os.stat(path)
    key = hashlib.sha1(f"{VERSION}|{what}|{os.path.abspath(path)}|{s.st_size}|{s.st_mtime_ns}".encode()).hexdigest()
    hit = store.get("measured", key)
    if hit:
        return hit["value"]
    value = make()
    store.put("measured", {"id": key, "value": value})
    return value


def facts(path):
    info = M.run_media_tool("probe_media", {"path": path})
    v = next((s for s in info["streams"] if s["type"] == "video"), None)
    out = {"seconds": round(float(info.get("duration") or 0), 3), "sound": any(s["type"] == "audio" for s in info["streams"])}
    if v:
        n, _, d = (v["frame_rate"] or "0/1").partition("/")
        out.update(width=v["width"], height=v["height"], fps=round(float(n) / float(d or 1), 3) if float(d or 1) else 0)
    return out


# ---------- pictures ----------
def _grey(path, start=None, length=None, rate=RATE):
    raw = _ffmpeg([*(["-ss", f"{start:.3f}"] if start else []), *(["-t", f"{length:.3f}"] if length else []), "-i", path, "-an", "-vf",
                   f"fps={rate},scale={W}:{H}:flags=area,format=gray", "-f", "rawvideo", "-"], 1800)
    return [raw[i:i + W * H] for i in range(0, len(raw) - W * H + 1, W * H)]


def _slide(a, b, reach=8):
    """How far profile b moved against a, in samples, with a fraction."""
    ma, mb, best = sum(a) / len(a), sum(b) / len(b), []
    for d in range(-reach, reach + 1):
        pairs = [(a[i], b[i + d]) for i in range(len(a)) if 0 <= i + d < len(b)]
        best.append((sum(abs((x - ma) - (y - mb)) for x, y in pairs) / len(pairs), d))
    cost, d = min(best)
    around = dict((d, c) for c, d in best)
    if abs(d) < reach:
        left, right = around[d - 1], around[d + 1]
        if left + right - 2 * cost > 1e-6:
            d += (left - right) / (2 * (left + right - 2 * cost))
    return d


def movement(frames):
    """Camera movement between small grey pictures: per second, in shares of the picture. A guess: a big moving subject looks the same."""
    if len(frames) < 3:
        return {"change": 0.0, "camera": "too short to tell"}
    change = [sum(abs(x - y) for x, y in zip(a, b)) / (255 * W * H) for a, b in zip(frames, frames[1:])]
    cols = [[sum(f[x::W]) / H for x in range(W)] for f in frames]
    rows = [[sum(f[y * W:(y + 1) * W]) / W for y in range(H)] for f in frames]
    pan = [_slide(a, b) / W for a, b in zip(cols, cols[1:])]
    tilt = [_slide(a, b, 5) / H for a, b in zip(rows, rows[1:])]
    gap = min(4, len(frames) - 1)  # a zoom moves the edges too little to see from one small picture to the next
    zoom = [(_slide(a[W // 2:], b[W // 2:], 6) - _slide(a[:W // 2], b[:W // 2], 6)) / W / gap for a, b in zip(cols, cols[gap:])]
    per = lambda v: statistics.median(v) * RATE
    p, t, z, jitter = per(pan), per(tilt), per(zoom), statistics.pstdev(pan) * RATE + statistics.pstdev(tilt) * RATE
    words = [w for w, on in (("pushes in" if z > 0 else "pulls out", abs(z) > 0.03 and abs(z) > abs(p)), ("pans left" if p > 0 else "pans right", abs(p) > 0.04 and abs(p) >= abs(z)),
                             ("tilts up" if t > 0 else "tilts down", abs(t) > 0.05)) if on]
    change = statistics.mean(change)
    return {"change": round(change, 4), "camera": " and ".join(words) or ("handheld or busy" if jitter > 0.25 else "still" if change < 0.012 else "still camera, moving subject")}


def _picture(path, seconds, width=160, height=90):
    raw = _ffmpeg([*(["-ss", f"{seconds:.3f}"] if seconds > 0 else []), "-i", path, "-map", "0:v:0", "-frames:v", "1", "-vf",
                   f"scale={width}:{height}:flags=area,format=rgb24", "-f", "rawvideo", "-"], 120)
    if len(raw) < width * height * 3:
        raise RuntimeError("no picture there")
    return [(raw[i] / 255, raw[i + 1] / 255, raw[i + 2] / 255) for i in range(0, width * height * 3, 3)]


def sharpness(px, width=160):
    """Fine detail, 0 upwards. Compare it only between moments of similar pictures: fog and blur look alike."""
    y = [r * 0.2126 + g * 0.7152 + b * 0.0722 for r, g, b in px]
    edges = [abs(4 * y[i] - y[i - 1] - y[i + 1] - y[i - width] - y[i + width]) for i in range(width + 1, len(y) - width - 1) if 0 < i % width < width - 1]
    edges.sort()
    return round(100 * statistics.mean(edges[-len(edges) // 10:]), 2)


def palette(px, count=5):
    """Main colours and how they relate on the colour wheel."""
    bins = {}
    for p in px:
        bins.setdefault(tuple(int(c * 5.999) for c in p), []).append(p)
    top = sorted(bins.values(), key=len, reverse=True)[:count]
    colours = [{"hex": "#" + "".join(f"{round(255 * sum(p[c] for p in g) / len(g)):02x}" for c in range(3)), "percent": round(100 * len(g) / len(px))} for g in top]
    wheel = [0.0] * 12
    for p in px:
        h, s, v = colorsys.rgb_to_hsv(*p)
        wheel[int(h * 12) % 12] += s * v
    total = sum(wheel) or 1
    strong = [i for i, w in enumerate(wheel) if w / total > 0.15]
    gaps = {min((a - b) % 12, (b - a) % 12) for a in strong for b in strong if a != b}
    average = total / len(px)
    harmony = ("nearly colourless" if average < 0.06 else "one hue" if not gaps else "opposite hues" if max(gaps) >= 5 else "neighbouring hues" if max(gaps) <= 2 else "mixed hues")
    return {"colours": colours, "harmony": harmony}


def light(m):
    spread = m["white"] - m["black"]
    return {"key": "low key, mostly dark" if m["brightness"] < 0.28 else "high key, mostly bright" if m["brightness"] > 0.6 else "middle key",
            "contrast": "hard" if spread > 0.85 else "soft" if spread < 0.55 else "normal",
            "temperature": "warm" if m["warm_cool"] > 0.06 else "cool" if m["warm_cool"] < -0.06 else "neutral",
            "blacks": "lifted" if m["black"] > 0.07 else "deep"}


def sheet(shots, width=320, columns=4):
    """One JPEG from [(path, seconds)], in reading order."""
    with tempfile.TemporaryDirectory() as folder:
        for i, (path, at) in enumerate(shots):
            _ffmpeg([*(["-ss", f"{at:.3f}"] if at > 0 else []), "-i", path, "-map", "0:v:0", "-frames:v", "1", "-vf",
                     f"scale={width}:{width * 9 // 16}:force_original_aspect_ratio=decrease,pad={width}:{width * 9 // 16}:-1:-1,setsar=1", "-y", os.path.join(folder, f"{i:03d}.png")], 120)
        columns = min(columns, len(shots))
        rows = math.ceil(len(shots) / columns)
        return _ffmpeg(["-i", os.path.join(folder, "%03d.png"), "-vf", f"tile={columns}x{rows}:padding=4", "-frames:v", "1", "-q:v", "4", "-f", "mjpeg", "-"])


def shots_of(path, seconds, threshold=0.3):
    cuts = [t for t in effects.scene_changes(path, threshold) if 0.05 < t < seconds - 0.05]
    return [[round(a, 3), round(b, 3)] for a, b in zip([0.0, *cuts], [*cuts, seconds])]


def rhythm(shots):
    """Shot lengths in numbers, and how the pace changes over thirds of the video."""
    lengths = [b - a for a, b in shots]
    end = shots[-1][1]
    thirds = [sum(1 for a, _ in shots[1:] if end * i / 3 <= a < end * (i + 1) / 3) / (end / 3) for i in range(3)]
    even = statistics.pstdev(lengths) / statistics.mean(lengths) if len(lengths) > 1 else 0
    shape = "one shot" if len(shots) == 1 else "speeds up" if thirds[2] > 1.4 * max(thirds[0], 0.01) else "slows down" if thirds[0] > 1.4 * max(thirds[2], 0.01) else "peaks in the middle" if thirds[1] > 1.4 * max(
        thirds[0], thirds[2], 0.01) else "steady"
    return {"shots": len(shots), "average_seconds": round(statistics.mean(lengths), 2), "shortest": round(min(lengths), 2), "longest": round(max(lengths), 2),
            "variation": round(even, 2), "cuts_per_second_by_third": [round(t, 2) for t in thirds], "shape": shape}


# ---------- music ----------
def _levels(path, start=None, length=None, hop=256, rate=11025):
    """Loudness curves: everything, bass, voice range and top, one value per hop."""
    graph = (f"[0:a:0]aresample={rate},aformat=channel_layouts=mono,asplit=4[a][b][c][d];[b]lowpass=f=150[bb];[c]highpass=f=300,lowpass=f=3000[cc];"
             "[d]highpass=f=4000[dd];[a][bb][cc][dd]join=inputs=4:channel_layout=quad:map=0.0-FL|1.0-FR|2.0-BL|3.0-BR[o]")
    raw = _ffmpeg([*(["-ss", f"{start:.3f}"] if start else []), *(["-t", f"{length:.3f}"] if length else []), "-i", path, "-filter_complex", graph,
                   "-map", "[o]", "-f", "s16le", "-"], 1800)
    data = array.array("h")
    data.frombytes(raw[:len(raw) // 8 * 8])
    out = []
    for c in range(4):
        one = data[c::4]
        out.append([math.sqrt(sum(x * x for x in one[i:i + hop]) / hop) / 32768 for i in range(0, len(one) - hop + 1, hop)])
    return out, hop / rate


def _tempo(rise, step):
    """Beats a minute and the first beat, from how the onset curve repeats itself. confidence is 0-1."""
    if len(rise) * step < 4:
        return None
    mean = statistics.mean(rise)
    r = [x - mean for x in rise]
    power = sum(x * x for x in r) or 1
    corr = lambda lag: sum(a * b for a, b in zip(r, r[lag:])) / power * len(r) / max(1, len(r) - lag)
    low, high = max(2, int(60 / 185 / step)), min(len(r) // 3, math.ceil(60 / 62 / step))
    if high <= low + 2:
        return None
    seen = {lag: corr(lag) for lag in range(low - 1, 2 * high + 3) if lag < len(r) - 1}
    near = lambda lag: max(seen.get(l, 0) for l in (lag - 1, lag, lag + 1))
    # Doubles of a true beat repeat too; people tap near 115, so lean gently that way.
    score = {lag: (seen[lag] + 0.5 * near(2 * lag)) * math.exp(-0.5 * (math.log2(60 / (lag * step) / 115) / 0.9) ** 2) for lag in range(low, high + 1) if lag in seen}
    lag = max(score, key=score.get)
    a, b, c = seen.get(lag - 1, 0), seen[lag], seen.get(lag + 1, 0)
    period = (lag + ((a - c) / (2 * (a + c - 2 * b)) if abs(a + c - 2 * b) > 1e-9 and b >= max(a, c) else 0)) * step
    # Small errors add up over a song: try periods close by, and keep the one whose grid collects the most onsets.
    at = lambda t: max(rise[min(len(rise) - 1, max(0, round(t / step) + k))] for k in (-1, 0, 1))

    def grid(per, phase):
        n = int((len(rise) * step - phase) / per)
        return sum(at(phase + i * per) for i in range(n)) / max(1, n)
    _, period, phase = max((grid(per, ph * per / 24), per, ph * per / 24) for per in (period * (1 + k / 1000) for k in range(-12, 13)) for ph in range(24))
    return {"bpm": round(60 / period, 1), "beat_seconds": round(period, 4), "first_beat": round(phase, 3), "confidence": round(max(0.0, min(1.0, seen[lag])), 2)}


def music(path, voice=False, model=None):
    """Tempo, sections by energy, sudden changes, and with voice=True the sung or spoken phrases."""
    result = _remember(path, "music", lambda: _music(path))
    if voice:
        try:
            said = M.run_media_tool("transcribe_audio", {"path": path, **({"model": model} if model else {})})["segments"]
            result = {**result, "phrases": [{"start": s["start"], "end": s["end"], "text": s["text"].strip()} for s in said][:200],
                      "phrases_note": "Words over music are often heard wrong. Use the times; check any word before showing it."}
        except (RuntimeError, OSError) as exc:
            result = {**result, "phrases_note": f"phrases were not read: {exc}"}
    return result


def _music(path):
    (full, bass, voice, top), step = _levels(path)
    if not full or max(full) < 1e-4:
        raise ValueError("this file is silent")
    seconds = len(full) * step
    db = lambda v: 20 * math.log10(max(v, 1e-5))
    rise = [0.0] + [max(0.0, db(b) - db(a)) + max(0.0, db(d) - db(c)) for a, b, c, d in zip(full, full[1:], bass, bass[1:])]
    loud = max(full)
    rise = [r if f > loud * 0.02 else 0.0 for r, f in zip(rise, full)]  # noise between notes is not a beat
    tempo = _tempo(rise, step)
    steady = tempo and tempo["confidence"] >= 0.15
    bar = 4 * tempo["beat_seconds"] if steady else 2.0
    # Energy per bar (or 2 s), then sections where it stays at one level.
    size = max(1, round(bar / step))
    first = round(tempo["first_beat"] / step) % size if steady else 0
    marks = [*([0] if first else []), *range(first, len(full) - size // 2, size)]
    rows = []
    for a, b in zip(marks, [*marks[1:], len(full)]):
        part = lambda v: sum(v[a:b]) / max(1, b - a)
        rows.append({"at": a * step, "end": b * step, "db": db(part(full)), "bass": part(bass) / max(1e-6, part(full)), "voice": part(voice) / max(1e-6, part(full)), "top": part(top) / max(1e-6, part(full))})
    levels = sorted(r["db"] for r in rows)
    low, high = levels[len(levels) // 10], levels[-1 - len(levels) // 10]
    span = max(high - low, 1e-6)
    for r in rows:
        r["energy"] = max(0.0, min(1.0, (r["db"] - low) / span)) if span > 3 else 0.6  # less than 3 dB apart: one level all through
    sections = []
    for r in rows:
        if sections and abs(r["energy"] - statistics.mean(x["energy"] for x in sections[-1])) < 0.28 and abs(r["bass"] - statistics.mean(x["bass"] for x in sections[-1])) < 0.22:
            sections[-1].append(r)
        else:
            sections.append([r])
    joined = []
    for s in sections:  # a single odd bar belongs to its neighbour
        if joined and len(s) == 1 and len(sections) > 2 and abs(s[0]["energy"] - joined[-1][-1]["energy"]) < 0.6:
            joined[-1] += s
        else:
            joined.append(s)
    out = []
    for i, s in enumerate(joined):
        e = statistics.mean(x["energy"] for x in s)
        slope = s[-1]["energy"] - s[0]["energy"]
        before = statistics.mean(x["energy"] for x in joined[i - 1]) if i else 0
        kind = ("rises" if slope > 0.35 else "falls away" if slope < -0.35 else "quiet" if e < 0.35 else "full" if e > 0.75 else "moderate")
        out.append({"start": round(s[0]["at"], 2), "end": round(s[-1]["end"], 2), "energy": round(e, 2), "character": kind, **({"enters_with": "a jump up" if e - before > 0.35 else "a drop"} if i and abs(e - before) > 0.35 else {}),
                    "bass": "strong" if statistics.mean(x["bass"] for x in s) > 0.45 else "light", "brightness": "bright" if statistics.mean(x["top"] for x in s) > 0.18 else "soft"})
    beats = [round(tempo["first_beat"] + i * tempo["beat_seconds"], 3) for i in range(int((seconds - tempo["first_beat"]) / tempo["beat_seconds"]) + 1)] if steady else []
    return {"seconds": round(seconds, 2), "tempo": tempo, "steady_beat": bool(steady), "beats": beats[:2000], "sections": out,
            "changes": [s["start"] for s in out if s.get("enters_with")],
            "note": "Energy and rhythm are measured; feeling is not. Nobody has listened to this: ask the user to, or describe the plan in terms of energy."}


def cut_points(m, start=0.0, seconds=None):
    """Places a cut would have a reason, calmer sections getting fewer. Times count from `start` in the song."""
    end = min(m["seconds"], start + (seconds or m["seconds"]))
    phrases, points = m.get("phrases") or [], []
    for s in m["sections"]:
        a, b = max(s["start"], start), min(s["end"], end)
        if b - a < 0.2:
            continue
        if a > start:
            points.append([a, "the music changes" + (f": {s['enters_with']}" if s.get("enters_with") else "")])
        every = 8 if s["energy"] < 0.35 else 4 if s["energy"] < 0.75 else 2
        for i, t in enumerate(m["beats"]):
            if a + 0.2 < t < b - 0.2 and i % every == 0:
                points.append([t, f"beat {i % 4 + 1}, one cut every {every} beats while it is {s['character']}"])
    points += [[p["start"], "a phrase starts"] for p in phrases if start < p["start"] < end]
    inside = lambda t: any(p["start"] + 0.15 < t < p["end"] - 0.15 for p in phrases)
    rank = lambda why: 0 if why.startswith("the music") else 1 if why.startswith("a phrase") else 2
    kept = []
    for t, why in sorted(points, key=lambda p: (rank(p[1]), p[0])):
        if all(abs(t - k["at"]) > 0.35 for k in kept):
            kept.append({"at": t, "why": why, **({"careful": "inside a phrase: the picture can change, the thought should not"} if inside(t) else {})})
    return [{**k, "at": round(k["at"] - start, 3)} for k in sorted(kept, key=lambda k: k["at"])]


# ---------- a reference ----------
def reference(path):
    """Everything measurable about a reference photo or video, and one sheet of its shots to look at."""
    kind = "photo" if path.lower().endswith(PHOTO) else "video"
    out = _remember(path, "reference", lambda: _photo(path) if kind == "photo" else _video(path))
    if kind == "photo":
        return out, _ffmpeg(["-i", path, "-vf", "scale=960:-2", "-frames:v", "1", "-q:v", "4", "-f", "mjpeg", "-"])
    pick = out["shot_list"]
    if len(pick) > 24:
        pick = [pick[round(i * (len(pick) - 1) / 23)] for i in range(24)]
    points = [(path, (s["start"] + s["end"]) / 2) for s in pick]
    if len(pick) < 6:  # few shots: show how each one develops instead
        points = [(path, s["start"] + (s["end"] - s["start"]) * k) for s in pick for k in (0.08, 0.5, 0.92)]
    return {**out, "sheet_shows": f"{len(points)} moments in order, from {points[0][1]:.1f} s to {points[-1][1]:.1f} s"}, sheet(points)


def _photo(path):
    px = _picture(path, 0)
    m = effects.measure(px)
    f = facts(path)
    return {"kind": "photo", "size": [f.get("width"), f.get("height")], "light": light(m), "palette": palette(px), "detail_by_third": _weights(px)}


def _weights(px):
    """Where the detail is, as shares of a 3x3 grid read left to right, top to bottom."""
    y = [r * 0.3 + g * 0.6 + b * 0.1 for r, g, b in px]
    cells = [0.0] * 9
    for i in range(161, len(y)):
        if i % 160:
            cells[min(2, i // 160 // 30) * 3 + min(2, i % 160 * 3 // 160)] += abs(y[i] - y[i - 1]) + abs(y[i] - y[i - 160])
    total = sum(cells) or 1
    return [round(c / total, 2) for c in cells]


def _video(path):
    f = facts(path)
    if f["seconds"] > 1200:
        raise ValueError("a reference longer than 20 minutes: cut out the part that matters first")
    shots = shots_of(path, f["seconds"])
    grey = _grey(path)
    rows, colours = [], []
    step = max(1, len(shots) // 40)
    for i, (a, b) in enumerate(shots):
        frames = grey[math.ceil(a * RATE + 0.5):max(0, int(b * RATE - 0.5))]
        row = {"start": a, "end": b, "seconds": round(b - a, 2), **movement(frames)}
        if i % step == 0:
            px = _picture(path, (a + b) / 2)
            row["light"] = light(effects.measure(px))
            colours += px[::7]
        rows.append(row)
    cams = {}
    for r in rows:
        cams[r["camera"]] = cams.get(r["camera"], 0) + 1
    out = {"kind": "video", **{k: f.get(k) for k in ("seconds", "width", "height", "fps")}, "rhythm": rhythm(shots), "camera": cams, "palette": palette(colours),
           "light": light(effects.measure(colours)), "opening": {"first_shot_seconds": rows[0]["seconds"], "camera": rows[0]["camera"]}, "shot_list": rows[:120],
           "limits": "Dissolves and quick flashes can hide or fake a cut. Camera words are estimates."}
    if f["sound"]:
        try:
            m = _music(path)
            out["sound"] = {"tempo": m["tempo"], "steady_beat": m["steady_beat"], "sections": m["sections"][:20]}
            cuts = [a for a, _ in shots[1:]]
            if m["steady_beat"] and cuts:
                out["sound"]["cuts_on_beat_percent"] = round(100 * on_beat(cuts, m["beats"]))
                out["sound"]["by_chance_percent"] = round(min(100, 100 * 0.16 / m["tempo"]["beat_seconds"]))
        except (ValueError, RuntimeError):
            out["sound"] = {"note": "silent"}
    return out


def on_beat(cuts, beats, near=0.08):
    return sum(any(abs(c - b) <= near for b in beats) for c in cuts) / len(cuts)


# ---------- choosing material ----------
def files(paths, kinds, limit):
    """Files from files and folders (one level down), and how many were left out."""
    found = []
    for p in paths:
        p = os.path.abspath(os.path.expanduser(p))
        if os.path.isdir(p):
            for base, folders, names in os.walk(p):
                if base[len(p):].count(os.sep) >= 1:
                    folders.clear()
                found += [os.path.join(base, n) for n in sorted(names) if n.lower().endswith(kinds)]
        elif os.path.isfile(p) and p.lower().endswith(kinds):
            found.append(p)
        else:
            raise ValueError(f"not a folder or a {'/'.join(k[1:] for k in kinds[:3])} file: {p}")
    found = list(dict.fromkeys(found))
    return found[:limit], max(0, len(found) - limit)


def clip_facts(path):
    """What a shot is like, from up to 6 moments, and its best moment."""
    def make():
        f = facts(path)
        still = path.lower().endswith(PHOTO)
        times = [0.0] if still else [f["seconds"] * k for k in (0.08, 0.25, 0.42, 0.58, 0.75, 0.92)]
        looks = []
        for t in times:
            try:
                px = _picture(path, t)
            except RuntimeError:
                continue
            m = effects.measure(px)
            looks.append({"at": round(t, 2), "sharp": sharpness(px), "brightness": m["brightness"], "clipped": m["clipped_white_percent"], "crushed": m["crushed_black_percent"],
                          "warm": m["warm_cool"], "saturation": m["saturation"]})
        if not looks:
            raise RuntimeError("no readable picture")
        best = max(looks, key=lambda x: x["sharp"] - 0.1 * x["clipped"] - 0.1 * x["crushed"])
        move = {"change": 0.0, "camera": "photo"} if still else movement(_grey(path, max(0, best["at"] - 1.5), 3))
        mid = lambda k: statistics.median(x[k] for x in looks)
        return {**f, "photo": still, "wide": f.get("width", 0) >= f.get("height", 1), "best_moment": best["at"], "sharpness": round(mid("sharp"), 2), "sharpest": best["sharp"], "brightness": round(mid("brightness"), 2),
                "clipped": round(mid("clipped"), 1), "crushed": round(mid("crushed"), 1), "warmth": round(mid("warm"), 3), "saturation": round(mid("saturation"), 2), **move}
    return _remember(path, "clip", make)


def rank_clips(paths, roles, wide=True, limit=60):
    """Scores clips for what each role in the story needs. Measures only: what is in the picture has to be seen on the sheet."""
    found, left = files(paths, VIDEO + PHOTO, limit)
    rows, failed = [], []
    for p in found:
        try:
            rows.append({"path": p, "name": os.path.basename(p), **clip_facts(p)})
        except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
            failed.append({"name": os.path.basename(p), "reason": str(exc)[-160:]})
    if not rows:
        return {"clips": [], "failed": failed, "left_out": left}, []
    order = sorted(r["sharpest"] for r in rows)
    for r in rows:
        r["quality"] = round(0.55 * (order.index(r["sharpest"]) + 1) / len(order) + 0.25 * (1 - min(1, abs(r["brightness"] - 0.45) / 0.4)) + 0.2 * (1 - min(1, (r["clipped"] + r["crushed"]) / 30)), 2)
        r["concerns"] = [w for w, on in (("softer than most", len(rows) > 3 and r["sharpest"] < 0.5 * order[len(order) // 2]), ("very dark", r["brightness"] < 0.12), ("bright areas are lost", r["clipped"] > 8),
                                         ("upright in a wide video" if wide else "wide in an upright video", r["wide"] != wide), ("under a second long", not r["photo"] and r["seconds"] < 1)) if on]
    moves = sorted(r["change"] for r in rows)
    middle = moves[len(moves) // 2]
    out, used = [], set()
    for role in roles:
        def fit(r):
            s, why = r["quality"], []
            for key, value in (("motion", role.get("motion")), ("light", role.get("light")), ("colour", role.get("colour"))):
                if not value:
                    continue
                good = {"calm": r["change"] <= middle, "lively": r["change"] >= middle, "dark": r["brightness"] < 0.35, "bright": r["brightness"] > 0.45, "warm": r["warmth"] > 0.03, "cool": r["warmth"] < -0.01}.get(value)
                if good is None:
                    raise ValueError(f"{key} can't be {value!r}")
                s += 0.35 if good else -0.25
                if good:
                    why.append(value)
            enough = r["photo"] or r["seconds"] >= float(role.get("seconds") or 0)
            return s - (0 if enough else 0.6) - 0.3 * (r["wide"] != wide) - 0.5 * (r["path"] in used), why
        best = sorted(((*fit(r), r) for r in rows), key=lambda x: -x[0])[:3]
        used.add(best[0][2]["path"])
        out.append({"role": role.get("role"), "choices": [{"path": r["path"], "from": max(0, round(r["best_moment"] - float(role.get("seconds") or 2) / 2, 2)), "score": round(s, 2), "because": why + ["quality " + str(r["quality"])], "concerns": r["concerns"]} for s, why, r in best]})
    rows.sort(key=lambda r: -r["quality"])
    keep = ("path", "seconds", "best_moment", "quality", "camera", "brightness", "warmth", "concerns")
    return {"clips": [{k: r[k] for k in keep} for r in rows], "roles": out, "failed": failed, "left_out": left,
            "sheet_shows": f"the {min(24, len(rows))} best clips, in the order of `clips`, at their best moment",
            "look_first": "These are measurements. Look at the sheet for what is in each shot, and drop private things, strangers' faces and anything the user turned down."}, [(r["path"], 0 if r["photo"] else r["best_moment"]) for r in rows[:24]]


def _licence(path):
    """A licence note kept beside the file, such as song.licence.txt or LICENSE.txt in its folder."""
    base, folder = os.path.splitext(path)[0], os.path.dirname(path)
    for p in (base + ".licence.txt", base + ".license.txt", base + ".txt", os.path.join(folder, "LICENSE.txt"), os.path.join(folder, "LICENCE.txt")):
        if os.path.isfile(p):
            with open(p, encoding="utf-8", errors="replace") as f:
                return {"note_file": p, "says": f.read(300).strip()}
    return None


def rank_music(paths, want, seconds, limit=25):
    """Songs against the wanted energy curve, tempo and length. want: {energy: [0-1, ...], bpm: [low, high]}."""
    found, left = files(paths, SOUND, limit)
    rows, failed = [], []
    curve = want.get("energy") or []
    if any(not isinstance(v, (int, float)) or not 0 <= v <= 1 for v in curve):
        raise ValueError("energy is a list of numbers from 0 to 1, from the opening to the end")
    for p in found:
        try:
            m = music(p)
        except (RuntimeError, ValueError, OSError) as exc:
            failed.append({"name": os.path.basename(p), "reason": str(exc)[-160:]})
            continue
        at = lambda t: next((s["energy"] for s in m["sections"] if s["start"] <= t < s["end"]), m["sections"][-1]["energy"])
        length, best = min(seconds or m["seconds"], m["seconds"]), (0.5, 0.0)
        if curve:
            starts = [0.0] + [s["start"] for s in m["sections"][1:] if s["start"] + length <= m["seconds"] + 0.5]
            best = max((1 - statistics.mean(abs(at(s + (i + 0.5) * length / len(curve)) - v) for i, v in enumerate(curve)), -s) for s in starts)
        score, why = best[0], [f"energy fits {round(100 * best[0])} percent"] if curve else []
        bpm = (m["tempo"] or {}).get("bpm")
        if want.get("bpm") and m["steady_beat"]:
            low, high = want["bpm"]
            good = any(low <= bpm * k <= high for k in (1, 2, 0.5))
            score += 0.2 if good else -0.2
            why.append(f"{bpm} bpm" + ("" if good else ", outside the wanted tempo"))
        if seconds and m["seconds"] < seconds:
            score -= 0.4
            why.append("shorter than the video")
        licence = _licence(p)
        rows.append({"path": p, "score": round(score, 2), "because": why, "start_at": -best[1] + 0.0, "bpm": bpm, "seconds": m["seconds"], "sections": [f"{s['start']:.0f}-{s['end']:.0f} s {s['character']}" for s in m["sections"]][:10],
                     "licence": licence or "unknown: ask the user where it comes from and whether it may be used"})
    rows.sort(key=lambda r: -r["score"])
    return {"songs": rows, "failed": failed, "left_out": left, "note": "Chosen by energy and tempo only. Nobody has listened: play the first two for the user, or ask them to."}


def rank_sounds(paths, need, limit=150):
    """Short sounds by name, length and shape."""
    from . import library
    asked = library.words(need)
    found, left = files(paths, SOUND, limit)
    rows = []
    for p in found:
        name = os.path.splitext(os.path.basename(p))[0]
        hit = len(asked & library.words(name.replace("_", " ").replace("-", " ") + " " + os.path.basename(os.path.dirname(p)).replace("_", " ")))
        rows.append((hit, p))
    rows.sort(key=lambda r: -r[0])
    out = []
    for hit, p in [r for r in rows if r[0]][:12]:
        try:
            (full, *_), step = _levels(p, length=20)
            peak = full.index(max(full)) * step
            out.append({"path": p, "name_matches": hit, "seconds": facts(p)["seconds"], "loudest_at": round(peak, 2), "shape": "builds up to a hit" if peak > 0.5 and peak > 0.4 * len(full) * step else "hits at once" if peak < 0.15 else "even",
                        "licence": _licence(p) or "unknown: ask the user"})
        except (RuntimeError, ValueError, OSError):
            continue
    return {"sounds": out, "left_out": left, "note": "Matched by name and shape, not by listening. Line up `loudest_at` with the moment it belongs to." if out else "Nothing matches by name. Describe the sound to the user, or leave the moment silent: silence is a choice too."}


FONTS = {  # feelings and families often installed or free
    "strong": ["Anton", "Bebas Neue", "Impact", "Montserrat", "Oswald", "Arial Black", "Franklin Gothic Heavy"],
    "elegant": ["Playfair Display", "Cormorant Garamond", "Bodoni MT", "Didot", "Garamond", "Georgia", "Baskerville Old Face"],
    "modern": ["Inter", "Poppins", "Montserrat", "Helvetica Neue", "Segoe UI", "Bahnschrift", "Century Gothic", "Arial"],
    "warm": ["Nunito", "Quicksand", "Gabriola", "Candara", "Corbel", "Segoe UI"],
    "handmade": ["Caveat", "Segoe Script", "Segoe Print", "Ink Free", "Bradley Hand ITC", "Lucida Handwriting"],
    "technical": ["JetBrains Mono", "Consolas", "Cascadia Mono", "Courier New", "Lucida Console"],
    "eerie": ["Cinzel", "Trajan Pro", "Chiller", "Old English Text MT", "Times New Roman"],
}
FEELS = {"calm": "warm", "sad": "elegant", "epic": "strong", "fast": "strong", "scary": "eerie", "happy": "warm", "travel": "modern", "luxury": "elegant", "documentary": "modern", "game": "technical", "memory": "handmade", "romantic": "elegant"}


def pick_fonts(mood, installed):
    from . import library
    asked = library.words(mood)
    styles = [k for k in FONTS if library.words(k) & asked] or list(dict.fromkeys(v for k, v in FEELS.items() if library.words(k) & asked)) or ["modern"]
    have = {f.lower(): f for f in installed}
    return {"styles": styles, "fonts": [{"style": s, "installed": [have[f.lower()] for f in FONTS[s] if f.lower() in have][:3] if installed else "unknown: Resolve has not been asked yet",
                                       **({"suggestions": FONTS[s][:3]} if not installed else {})} for s in styles],
            "advice": "One family for the whole video, two weights at most. Heavy for one or two words, light and spaced for small lines."}
