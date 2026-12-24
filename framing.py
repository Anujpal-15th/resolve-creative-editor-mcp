"""Reframing maths and pictures for edit__review_framing and edit__fix_framing. FFmpeg and the standard library only.

Points are (x, y) from 0 to 1 across the finished picture: (0, 0) is top left, (1, 1) bottom right.
A view is how Resolve places a clip: zoom, pan (right) and tilt (up) in timeline pixels, angle in degrees
counter-clockwise. The clip is first scaled to fit the timeline, then zoomed and rotated about its centre, then moved.
"""
import math
import os
import subprocess
import tempfile

import mcp_server as M

MAX_TILT = 15  # degrees; more than this is nearly always a deliberate Dutch angle
WIDTH = 640  # preview pixels per picture
PLAIN = {"zoom": 1.0, "pan": 0.0, "tilt": 0.0, "angle": 0.0}


def _turn(x, y, degrees):
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return x * c - y * s, x * s + y * c


def fit(source, size):
    scale = min(size[0] / source[0], size[1] / source[1])
    return source[0] * scale, source[1] * scale


def _centred(point, size):
    return (point[0] - 0.5) * size[0], (0.5 - point[1]) * size[1]


def to_source(point, size, view):
    """Picture point -> position on the fitted clip, in pixels from its centre."""
    x, y = _centred(point, size)
    x, y = _turn(x - view["pan"], y - view["tilt"], -view["angle"])
    return x / view["zoom"], y / view["zoom"]


def to_picture(place, size, view):
    x, y = _turn(place[0] * view["zoom"], place[1] * view["zoom"], view["angle"])
    return (x + view["pan"]) / size[0] + 0.5, 0.5 - (y + view["tilt"]) / size[1]


def covers(source, size, view, slack=0.01):
    """True when no part of the picture is left black."""
    w, h = fit(source, size)
    corners = (to_source(p, size, view) for p in ((0, 0), (1, 0), (0, 1), (1, 1)))
    return all(abs(x) <= w / 2 + slack and abs(y) <= h / 2 + slack for x, y in corners)


def default_target(subject, facing=None):
    """Upper third; sideways the nearest of left third, centre, right third, or room in front of a facing subject."""
    x = {"left": 2 / 3, "right": 1 / 3}.get(facing) or min((1 / 3, 0.5, 2 / 3), key=lambda t: abs(t - subject[0]))
    return x, 1 / 3


def solve(source, size, now, subject=None, target=None, level=None, zoom=1.0, max_zoom=1.5, facing=None):
    """New view with the least zoom that puts subject on target, straightens level and leaves no black edges."""
    notes, angle = [], now["angle"]
    if level:
        (ax, ay), (bx, by) = _centred(level[:2], size), _centred(level[2:], size)
        if (ax, ay) == (bx, by):
            raise ValueError("level needs two different points")
        off = (math.degrees(math.atan2(by - ay, bx - ax)) + 45) % 90 - 45  # from the nearest of horizontal and vertical
        if abs(off) > MAX_TILT:
            raise ValueError(f"that line is {abs(off):.0f} degrees off level, which looks deliberate; use up to {MAX_TILT}")
        angle = round(angle - off, 3)
    if subject and not target:
        target = default_target(subject, facing)
    subject = subject or (0.5, 0.5)
    px, py = to_source(subject, size, now)
    tx, ty = _turn(*_centred(target or subject, size), -angle)
    c, s = abs(math.cos(math.radians(angle))), abs(math.sin(math.radians(angle)))
    halves = [n / 2 for n in fit(source, size)]
    reach = ((size[0] * c + size[1] * s) / 2, (size[0] * s + size[1] * c) / 2)  # half the picture, along the clip's axes
    limit = max(max_zoom, now["zoom"])
    cover = max(reach[0] / halves[0], reach[1] / halves[1])
    if cover > limit + 1e-9:
        raise ValueError(f"filling the picture needs {cover:.2f}x zoom, above max_zoom {limit:g}")
    needed = max(now["zoom"] * zoom, cover)
    for p, t, half, r in ((px, tx, halves[0], reach[0]), (py, ty, halves[1], reach[1])):
        for sign in (1, -1):
            room = half - sign * p
            needed = max(needed, (r - sign * t) / room if room > 1e-6 else math.inf)
    if needed > limit:
        notes.append(f"max_zoom {limit:g} is too little to reach the target; moved as close as it allows")
    new = limit if needed > limit else min(limit, math.ceil(needed * 1000 - 1e-6) / 1000)
    # Centre of the picture on the zoomed clip, kept far enough from the clip's edges.
    centre = [max(-(new * half - r), min(new * half - r, new * p - t))
              for p, t, half, r in ((px, tx, halves[0], reach[0]), (py, ty, halves[1], reach[1]))]
    pan, tilt = _turn(-centre[0], -centre[1], angle)
    return {"zoom": new, "pan": round(pan, 3) + 0.0, "tilt": round(tilt, 3) + 0.0, "angle": angle}, notes


def source_frame(path, seconds):
    """One full-size frame as a temporary file, and its size as shown (phone rotation applied). Caller deletes it."""
    handle, out = tempfile.mkstemp(suffix=".png", prefix="rce_frame_")
    os.close(handle)
    try:
        M._run_media_command([M._binary("ffmpeg", "FFMPEG"), "-nostdin", "-y", "-v", "error",
                              *(["-ss", f"{seconds:.3f}"] if seconds > 0 else []),  # even -ss 0 gives no picture from a photo
                              "-i", M._media_path(path), "-map", "0:v:0", "-frames:v", "1", out], 120)
        if not os.path.getsize(out):
            raise RuntimeError(f"no picture at {seconds:.2f}s in {os.path.basename(path)}")
        stream = M.run_media_tool("probe_media", {"path": out})["streams"][0]
        return out, (stream["width"], stream["height"])
    except Exception:
        os.remove(out)
        raise


def render(frame, source, size, views, grid=True, last_filter=""):
    """JPEG bytes: the frame as the timeline would show it, one picture per view, side by side. last_filter is extra
    FFmpeg work on the last picture, such as a grade."""
    k = WIDTH / size[0]
    w, h = WIDTH, round(size[1] * k / 2) * 2
    fw, fh = fit(source, size)
    parts = [f"[0:v]split={len(views)}" + "".join(f"[i{n}]" for n in range(len(views)))]
    for n, v in enumerate(views):
        a = -math.radians(v["angle"])  # FFmpeg turns clockwise
        lines = ",drawgrid=w=iw/3:h=ih/3:t=1:c=white@0.6" if grid else ""
        parts.append(f"color=black:s={w}x{h}[b{n}]")
        # 2 px of bleed hides rounding at the edges
        parts.append(f"[i{n}]scale={math.ceil(fw * v['zoom'] * k) + 2}:{math.ceil(fh * v['zoom'] * k) + 2},format=rgb24,"
                     f"rotate={a:.6f}:ow=rotw({a:.6f}):oh=roth({a:.6f}):c=black[s{n}]")
        parts.append(f"[b{n}][s{n}]overlay=x=(W-w)/2+{v['pan'] * k:.3f}:y=(H-h)/2-({v['tilt'] * k:.3f}):format=rgb{lines}"
                     + (f",{last_filter},format=rgb24" if last_filter and n == len(views) - 1 else "") + f"[o{n}]")
    names = "".join(f"[o{n}]" for n in range(len(views)))
    parts.append(f"{names}hstack={len(views)}[out]" if len(views) > 1 else f"{names}null[out]")
    proc = subprocess.run([M._binary("ffmpeg", "FFMPEG"), "-nostdin", "-v", "error", "-i", frame, "-filter_complex", ";".join(parts),
                           "-map", "[out]", "-frames:v", "1", "-q:v", "4", "-f", "mjpeg", "-"], capture_output=True, timeout=60)
    if proc.returncode or not proc.stdout:
        raise RuntimeError(proc.stderr.decode("utf-8", "replace")[-1000:] or "FFmpeg made no preview")
    return proc.stdout


def shrink(path):
    """A picture file as small JPEG bytes."""
    proc = subprocess.run([M._binary("ffmpeg", "FFMPEG"), "-nostdin", "-v", "error", "-i", path, "-vf", f"scale={WIDTH}:-2", "-frames:v", "1",
                           "-q:v", "4", "-f", "mjpeg", "-"], capture_output=True, timeout=60)
    if proc.returncode or not proc.stdout:
        raise RuntimeError("the exported frame could not be read")
    return proc.stdout
