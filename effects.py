"""Colour measurements and grades, Fusion effect recipes and rough-cut ranges. FFmpeg and the standard library only.

A grade is an ASC CDL: out = clamp(in * slope + offset) ^ power per channel, then saturation around Rec.709 luma.
"""
import math
import subprocess

import mcp_server as M

LUMA = (0.2126, 0.7152, 0.0722)
NEUTRAL = {"slope": [1.0] * 3, "offset": [0.0] * 3, "power": [1.0] * 3, "saturation": 1.0}
PIVOT = 0.435  # contrast turns around middle grey
LOOKS = {  # small, combinable starting points: slope, offset, power, saturation
    "warm": ([1.05, 1.0, 0.93], [0.0] * 3, [1.0] * 3, 1.05),
    "cool": ([0.95, 1.0, 1.06], [0.0] * 3, [1.0] * 3, 0.98),
    "teal_orange": ([1.08, 1.0, 0.92], [-0.02, 0.005, 0.03], [1.0] * 3, 1.1),
    "faded": ([0.9, 0.9, 0.9], [0.05, 0.05, 0.055], [1.0] * 3, 0.85),
    "punchy": ([1.12, 1.12, 1.12], [-0.05, -0.05, -0.05], [1.0] * 3, 1.15),
    "night": ([0.85, 0.92, 1.08], [-0.01, -0.005, 0.01], [1.05] * 3, 0.85),
    "black_white": ([1.0] * 3, [0.0] * 3, [1.0] * 3, 0.0),
}


# ---------- measuring ----------
def pixels(frame, width=160, height=90):
    raw = subprocess.run([M._binary("ffmpeg", "FFMPEG"), "-nostdin", "-v", "error", "-i", frame, "-vf",
                          f"scale={width}:{height}:flags=area,format=rgb24", "-frames:v", "1", "-f", "rawvideo", "-"],
                         capture_output=True, timeout=60).stdout
    if len(raw) != width * height * 3:
        raise RuntimeError("FFmpeg could not read the picture")
    return [(raw[i] / 255, raw[i + 1] / 255, raw[i + 2] / 255) for i in range(0, len(raw), 3)]


def measure(px):
    """Percentages and 0-1 levels. The cast is how far mid-tones lean from grey, not proof of a mistake."""
    luma = sorted(sum(c * w for c, w in zip(p, LUMA)) for p in px)
    n = len(px)
    mids = [p for p in px if 0.15 < sum(c * w for c, w in zip(p, LUMA)) < 0.85] or px
    mean = [sum(p[c] for p in px) / n for c in range(3)]
    mid = [sum(p[c] for p in mids) / len(mids) for c in range(3)]
    return {"brightness": round(sum(luma) / n, 3), "black": round(luma[n // 100], 3), "white": round(luma[-1 - n // 100], 3),
            "clipped_white_percent": round(100 * sum(max(p) >= 0.995 for p in px) / n, 1),
            "crushed_black_percent": round(100 * sum(max(p) <= 0.012 for p in px) / n, 1),
            "warm_cool": round(mid[0] - mid[2], 3), "green_magenta": round(mid[1] - (mid[0] + mid[2]) / 2, 3),
            "saturation": round(sum(max(p) - min(p) for p in px) / n, 3),
            "mean": [round(v, 4) for v in mean],
            "spread": [round(math.sqrt(sum((p[c] - mean[c]) ** 2 for p in px) / n), 4) for c in range(3)]}


def outliers(rows, limits=(("brightness", 0.12), ("warm_cool", 0.08), ("green_magenta", 0.05), ("saturation", 0.12))):
    """Which clips sit far from the middle of the group, as {index: [words]}."""
    out = {}
    if len(rows) < 3:
        return out
    for key, limit in limits:
        middle = sorted(r[key] for r in rows)[len(rows) // 2]
        for i, r in enumerate(rows):
            if abs(r[key] - middle) > limit:
                out.setdefault(i, []).append(f"{key.replace('_', '/') if key != 'brightness' else key} {r[key]:+.2f} against {middle:+.2f} for the group")
    return out


# ---------- grading ----------
def _then(g, slope, offset):
    """g followed by another slope and offset."""
    return {**g, "slope": [a * b for a, b in zip(g["slope"], slope)], "offset": [a * b + c for a, b, c in zip(g["offset"], slope, offset)]}


def grade(px, neutral=None, exposure=0.0, contrast=0.0, warmth=0.0, saturation=1.0, look=None, match=None, strength=1.0,
          size=(160, 90)):
    """Builds one CDL. neutral is a point (0-1) that should be grey; match is measure() of a reference picture."""
    g = {k: list(v) if isinstance(v, list) else v for k, v in NEUTRAL.items()}
    if match:
        now = measure(px)
        slope = [min(1.6, max(0.6, b / max(a, 0.02))) for a, b in zip(now["spread"], match["spread"])]
        g = _then(g, slope, [b - s * a for a, b, s in zip(now["mean"], match["mean"], slope)])
    if neutral:
        x, y = min(size[0] - 1, int(neutral[0] * size[0])), min(size[1] - 1, int(neutral[1] * size[1]))
        near = [px[j * size[0] + i] for j in range(max(0, y - 2), min(size[1], y + 3)) for i in range(max(0, x - 2), min(size[0], x + 3))]
        spot = [sum(p[c] for p in near) / len(near) * g["slope"][c] + g["offset"][c] for c in range(3)]
        if not all(0.08 < v < 0.95 for v in spot):
            raise ValueError("that neutral point is too dark or too bright to balance from; pick a mid-grey")
        grey = sum(v * w for v, w in zip(spot, LUMA))
        slope = [grey / v for v in spot]
        if max(slope) > 1.6 or min(slope) < 0.6:
            raise ValueError("that point is strongly coloured, so it is probably not a neutral")
        g = _then(g, slope, [0.0] * 3)
    lift = 2 ** exposure
    g = _then(g, [lift * (1 + 0.1 * warmth), lift, lift * (1 - 0.1 * warmth)], [0.0] * 3)
    g = _then(g, [1 + contrast] * 3, [-PIVOT * contrast] * 3)
    if look:
        s, o, p, sat = LOOKS[look]
        g = {**_then(g, s, o), "power": list(p), "saturation": g["saturation"] * sat}
    g["saturation"] *= saturation
    blend = lambda a, b: round(a + (b - a) * strength, 4)
    return {"slope": [blend(1, v) for v in g["slope"]], "offset": [blend(0, v) for v in g["offset"]],
            "power": [blend(1, v) for v in g["power"]], "saturation": blend(1, g["saturation"])}


def apply(g, p):
    v = [max(0.0, min(1.0, c * s + o)) ** w for c, s, o, w in zip(p, g["slope"], g["offset"], g["power"])]
    y = sum(c * w for c, w in zip(v, LUMA))
    return tuple(max(0.0, min(1.0, y + (c - y) * g["saturation"])) for c in v)


def cdl_filter(g):
    """The same grade as an FFmpeg filter."""
    ch = [f"{n}='clip(clip(val/maxval*{s}+{o},0,1)^{w}*maxval,0,maxval)'" for n, s, o, w in zip("rgb", g["slope"], g["offset"], g["power"])]
    s, m = g["saturation"], []
    for row in range(3):
        m += [f"{'rgb'[row]}{'rgb'[col]}={LUMA[col] * (1 - s) + (s if row == col else 0):.6f}" for col in range(3)]
    return f"format=gbrp16le,lutrgb={':'.join(ch)},colorchannelmixer={':'.join(m)}"


# ---------- Fusion effects ----------
FX_NAMES = ("push_in", "pull_out", "pan_left", "pan_right", "punch_in", "shake", "vignette", "blur", "focus_in")


def fx_nodes(effects, frames, focus=(0.5, 0.5)):
    """Node chain for the bridge, and the framing views (zoom, pan, tilt in fractions of the picture) at given frames.

    effects: [{type, amount 0-1, at (frame, punch_in only)}]. Movement never uncovers an edge: it only happens inside
    the zoom it adds."""
    if len(effects) != len({e["type"] for e in effects}):
        raise ValueError("use each effect once")
    nodes, last = [], frames - 1
    moves = [e for e in effects if e["type"] in ("push_in", "pull_out", "pan_left", "pan_right", "punch_in", "shake")]
    if len(moves) > 1:
        raise ValueError("use one movement per clip")
    still = lambda f: (1.0, 0.0, 0.0)
    view, pivot = still, (focus[0], 1 - focus[1])
    if moves:
        kind, amount = moves[0]["type"], float(moves[0].get("amount", 0.5))
        move = {"tool": "Transform", "inputs": {"Edges": 0}, "keys": {}}
        ease = lambda f: (lambda u: u * u * (3 - 2 * u))(max(0.0, min(1.0, f / last)))
        about = lambda z: (z, (1 - z) * (focus[0] - 0.5), (1 - z) * (0.5 - focus[1]))
        if kind in ("push_in", "pull_out", "punch_in"):
            top = 1 + 0.3 * amount
            a, b = (top, 1.0) if kind == "pull_out" else (1.0, top)
            if kind == "punch_in":
                at = int(moves[0].get("at") if moves[0].get("at") is not None else frames // 2)
                if not 0 < at < last:
                    raise ValueError("punch_in needs `at` inside the clip")
                move["keys"]["Size"] = [[0, 1.0], [at - 1, 1.0], [at, top], [last, top]]
                view = lambda f: about(top if f >= at else 1.0)
            else:
                move["keys"]["Size"] = [[0, a], [last, b]]
                view = lambda f: about(a + (b - a) * ease(f))
            move["inputs"]["Pivot"] = [pivot[0], pivot[1]]
        else:
            z = 1.04 if kind == "shake" else 1 + 0.25 * amount
            room = (z - 1) / 2
            move["inputs"]["Size"] = z
            if kind == "shake":
                step, k = max(2, frames // 40), 0.9 * room * amount
                points = [[f, 0.5 + k * math.sin(1.7 * i) * math.cos(0.9 * i * i), 0.5 + k * math.sin(2.3 * i + 1) * math.cos(1.3 * i)]
                          for i, f in enumerate(range(0, frames, step))]
                view = lambda f: (z, points[min(len(points) - 1, f // step)][1] - 0.5, points[min(len(points) - 1, f // step)][2] - 0.5)
            else:
                sign = 1 if kind == "pan_left" else -1  # the picture moves right when the view pans left
                points = [[0, 0.5 - sign * room, 0.5], [last, 0.5 + sign * room, 0.5]]
                view = lambda f: (z, sign * room * (2 * ease(f) - 1), 0.0)
            move["keys"]["Center"] = points
        nodes.append(move)
    for e in effects:
        amount = float(e.get("amount", 0.5))
        if e["type"] == "blur":
            nodes.append({"tool": "Blur", "inputs": {"XBlurSize": 12 * amount}})
        elif e["type"] == "focus_in":
            nodes.append({"tool": "Blur", "keys": {"XBlurSize": [[0, 20 * amount], [min(last, max(2, frames // 4)), 0.0]]}})
        elif e["type"] == "vignette":
            nodes.append({"tool": "BrightnessContrast", "inputs": {"Gain": 1 - 0.75 * amount},
                          "mask": {"tool": "EllipseMask", "inputs": {"Width": 0.95, "Height": 0.95, "SoftEdge": 0.35, "Invert": 1}}})
    return nodes, view


def fx_filter(effects):
    """FFmpeg look-alike of the still effects, for previews. Close, not identical."""
    out = []
    for e in effects:
        amount = float(e.get("amount", 0.5))
        if e["type"] == "blur":
            out.append(f"gblur=sigma={4 * amount:.2f}")
        elif e["type"] == "vignette":
            out.append(f"vignette=angle={0.2 + 0.35 * amount:.3f}")
    return ",".join(out)


# ---------- rough cut ----------
def keep_ranges(duration, silences, padding=0.15, shortest=0.1):
    """The parts of a clip between silences, in seconds, with a little air left on both sides."""
    out, at = [], 0.0
    for s in [*silences, {"start": duration, "end": duration}]:
        end = duration if s["end"] is None else s["end"]
        a, b = max(0.0, at - (padding if at else 0)), min(duration, s["start"] + (padding if s["start"] < duration else 0))
        if min(duration, s["start"]) - at >= shortest:
            if out and a <= out[-1][1]:
                out[-1][1] = b
            else:
                out.append([a, b])
        at = end
    return out


def scene_changes(path, threshold=0.3):
    proc = subprocess.run([M._binary("ffmpeg", "FFMPEG"), "-nostdin", "-hide_banner", "-i", M._media_path(path), "-an", "-vf",
                           f"scale=320:-2,select='gt(scene,{threshold})',metadata=print:file=-", "-f", "null", "-"],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
    if proc.returncode:
        raise RuntimeError(proc.stderr[-1000:])
    times = [float(line.split("pts_time:")[1].split()[0]) for line in proc.stdout.splitlines() if "pts_time:" in line]
    return [t for i, t in enumerate(times) if not i or t - times[i - 1] > 0.3]  # a fast fade counts once
