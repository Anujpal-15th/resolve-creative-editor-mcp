"""Fusion recipes: small node graphs with a few safe controls. Each knows what it is for, what it costs and when not to use it.

A node is {id, tool, inputs, keys, from: {input: id}}. "clip" is the picture coming in. Positions here are 0-1 from the top left, like
every other tool of this server; Fusion counts up from the bottom, so y is turned over in one place, up()."""
import math

GRAPH_TOOLS = ("Transform", "Blur", "BrightnessContrast", "EllipseMask", "RectangleMask", "SoftGlow", "Custom", "Merge", "Background",
               "TextPlus", "pEmitter", "pRender")


def up(p):
    return [round(p[0], 5), round(1 - p[1], 5)]


def _ease(points):
    return [[int(f), *v] for f, *v in points]


def _plate(id, size, rgb, alpha=1.0):
    return {"id": id, "tool": "Background", "inputs": {"Width": size[0], "Height": size[1], "TopLeftRed": rgb[0] * alpha, "TopLeftGreen": rgb[1] * alpha,
                                                      "TopLeftBlue": rgb[2] * alpha, "TopLeftAlpha": alpha}}


def _over(id, back, front, blend=1.0, mode=None):
    return {"id": id, "tool": "Merge", "inputs": {"Blend": blend, **({"ApplyMode": mode} if mode else {})}, "from": {"Background": back, "Foreground": front}}


def spotlight(p, frames, size, canvas):
    shape = {"Center": up(p["at"]), "Width": p["width"], "Height": p["width"] * p["tall"], "SoftEdge": p["soft"]}
    return [{"id": "inside", "tool": "EllipseMask", "inputs": shape}, {"id": "outside", "tool": "EllipseMask", "inputs": {**shape, "Invert": 1}},
            {"id": "lift", "tool": "BrightnessContrast", "inputs": {"Gain": 1 + 0.5 * p["lift"]}, "from": {"Input": "clip", "EffectMask": "inside"}},
            {"id": "fall", "tool": "BrightnessContrast", "inputs": {"Gain": 1 - 0.7 * p["darken"]}, "from": {"Input": "lift", "EffectMask": "outside"}}]


def follow_window(p, frames, size, canvas):
    path = p["path"]
    if len(path) < 2 or any(len(k) != 3 for k in path):
        raise ValueError("path needs at least two [frame, x, y] points")
    path = sorted(path)
    if path[0][0] < 0 or path[-1][0] >= frames or any(a[0] == b[0] for a, b in zip(path, path[1:])):
        raise ValueError(f"path frames must be different and inside the clip, 0 to {frames - 1}")
    if any(not 0 <= v <= 1 for _, x, y in path for v in (x, y)):
        raise ValueError("path positions go from 0 to 1")
    outside = p["effect"] in ("blur_outside", "darken_outside")
    width, height, soft, strength = p["width"], p["width"] * p["tall"], p["soft"], 4 + 36 * p["amount"]
    if p["effect"] == "blur":  # hiding: the whole width x height box gets the full blur, corners too, and the soft edge lies outside it
        soft, strength = min(soft, 0.15 * width), min(100, 20 + 60 * p["amount"] + 150 * width)
        width, height = 1.42 * width + 2 * soft, 1.42 * height + 2 * soft
    mask = {"id": "window", "tool": "EllipseMask", "inputs": {"Width": width, "Height": height, "SoftEdge": soft, "Invert": int(outside)},
            "keys": {"Center": _ease([[f, *up((x, y))] for f, x, y in path])}, "steady": True}  # easing at every point would trail behind the subject
    if p["effect"].startswith("blur"):
        node = {"id": "effect", "tool": "Blur", "inputs": {"XBlurSize": strength}}
    else:
        node = {"id": "effect", "tool": "BrightnessContrast", "inputs": {"Gain": 1 + 0.5 * p["amount"] if p["effect"] == "lighten" else 1 - 0.7 * p["amount"]}}
    return [mask, {**node, "from": {"Input": "clip", "EffectMask": "window"}}]


def bloom(p, frames, size, canvas):
    t = p["threshold"]
    lit = lambda c, tint: f"{tint}*min(1,max(0,({c}1-{t:.3f})/{1 - t:.3f}))"
    w = p["warmth"]
    return [{"id": "lights", "tool": "Custom", "inputs": {"RedExpression": lit("r", 1), "GreenExpression": lit("g", round(1 - 0.35 * w, 3)),
                                                        "BlueExpression": lit("b", round(1 - 0.6 * w, 3)), "AlphaExpression": "a1"}, "from": {"Image1": "clip"}},
            {"id": "spread", "tool": "Blur", "inputs": {"XBlurSize": 8 + 40 * p["size"]}, "from": {"Input": "lights"}},
            _over("glow", "clip", "spread", p["amount"], "Screen")]


def duotone(p, frames, size, canvas):
    grey = "(.2126*r1+.7152*g1+.0722*b1)"
    mix = lambda c, i: f"{c}1+{p['amount']:.3f}*(({p['dark'][i]:.4f}+{grey}*{p['light'][i] - p['dark'][i]:.4f})-{c}1)"
    return [{"id": "tones", "tool": "Custom", "inputs": {"RedExpression": mix("r", 0), "GreenExpression": mix("g", 1), "BlueExpression": mix("b", 2),
                                                       "AlphaExpression": "a1"}, "from": {"Image1": "clip"}}]


def light_sweep(p, frames, size, canvas):
    end = min(frames - 1, p["at"] + p["frames"])
    if not 0 <= p["at"] < end - 2:
        raise ValueError("at must leave a few frames of the clip for the sweep")
    # Travel across the beam, not along the picture, from where its soft edge misses every corner to the same place on the other side.
    # Fusion measures sizes in picture widths, positions in fractions of each side, and turns counter-clockwise.
    turn, tall, soft = math.radians(p["angle"]), size[1] / size[0], p["width"] * 0.6
    far = 0.5 * math.cos(turn) + 0.5 * tall * abs(math.sin(turn)) + p["width"] / 2 + soft
    dx, dy = round(far * math.cos(turn), 5), round(far * math.sin(turn) / tall, 5)
    return [_plate("light", size, p["colour"]),
            {"id": "beam", "tool": "RectangleMask", "inputs": {"Width": p["width"], "Height": 6, "Angle": p["angle"], "SoftEdge": soft},
             "keys": {"Center": _ease([[p["at"], 0.5 - dx, 0.5 - dy], [end, 0.5 + dx, 0.5 + dy]])}},
            {**_over("sweep", "clip", "light", p["amount"], "Screen"), "from": {"Background": "clip", "Foreground": "light", "EffectMask": "beam"}}]


def dust(p, frames, size, canvas):
    return [{"id": "motes", "tool": "pEmitter", "inputs": {"Number": p["density"], "Lifespan": 120, "Velocity": 0.002 + 0.02 * p["speed"], "VelocityVariance": 0.005,
                                                         "Angle": p["direction"], "AngleVariance": 60,
                                                         # small round motes born all over the picture; the defaults are single points from one spot
                                                         "Style": "ParticleStyleBlob", "ParticleStyle.Size": 0.015, "ParticleStyle.SizeVariance": 0.01,
                                                         "Region": "RectRgn", "RectRgn.Width": 1, "RectRgn.Height": round(size[1] / size[0], 5)}},
            {"id": "drawn", "tool": "pRender", "inputs": {"Width": size[0], "Height": size[1], "PreGenerateFrames": 60, "OutputMode": "TwoD"}, "from": {"Input": "motes"}},
            {"id": "soft", "tool": "Blur", "inputs": {"XBlurSize": 2 + 6 * p["blur"]}, "from": {"Input": "drawn"}},
            _over("air", "clip", "soft", p["amount"], "Screen")]


def _text(id, size, text, font, style, at, big, rgb, spacing=1.0):
    return {"id": id, "tool": "TextPlus", "inputs": {"Width": size[0], "Height": size[1], "StyledText": text, "Font": font, "Style": style, "Size": big, "Center": up(at),
                                                    "CharacterSpacing": spacing, "Red1": rgb[0], "Green1": rgb[1], "Blue1": rgb[2]}}


def _fade(frames, start, end, rise=10):
    end = min(end, frames - 1)
    if not 0 <= start or end - start < 2 * rise + 2:
        raise ValueError(f"the text needs at least {2 * rise + 2} frames inside the clip")
    return [*([[0, 0.0]] if start else []), [start, 0.0], [start + rise, 1.0], [end - rise, 1.0], [end, 0.0], *([[frames - 1, 0.0]] if end < frames - 1 else [])]


def title(p, frames, size, canvas):
    if not p["text"].strip():
        raise ValueError("give the text")
    start, end = p["start"], p["end"] or frames - 1
    fade = _fade(frames, start, end)
    last = min(end, frames - 1)
    word = _text("word", size, p["text"], p["font"], p["style"], p["at"], p["size"], p["colour"])
    word["keys"] = {"Opacity1": fade, "CharacterSpacing": [[start, 1.0 + 0.5 * p["drift"]], [last, 1.0 + 0.62 * p["drift"]]] if p["drift"] else [[start, 1.0], [last, 1.0]]}
    return [{"id": "dim", "tool": "BrightnessContrast", "inputs": {}, "keys": {"Gain": [[f, round(1 - p["dim"] * v, 4)] for f, v in fade]}, "from": {"Input": "clip"}},
            word, _over("titled", "dim", "word")]


def lower_third(p, frames, size, canvas):
    if not p["text"].strip():
        raise ValueError("give the text")
    start, end = p["start"], p["end"] or frames - 1
    fade, (x, y) = _fade(frames, start, end), p["at"]
    grow = [*([[0, 0.0]] if start else []), [start, 0.0], [start + 9, p["width"]], [min(end, frames - 1) - 9, p["width"]], [min(end, frames - 1), 0.0]]
    first = _text("line1", size, p["text"], p["font"], p["style"], (x, y - 0.03), p["size"], p["colour"])
    first["keys"] = {"Opacity1": fade}
    out = [_plate("bar", size, p["accent"]), {"id": "strip", "tool": "RectangleMask", "inputs": {"Height": 0.006, "Center": up((x, y))}, "keys": {"Width": grow}},
           {**_over("barred", "clip", "bar"), "from": {"Background": "clip", "Foreground": "bar", "EffectMask": "strip"}}, first, _over("named", "barred", "line1")]
    if p["second"].strip():
        under = _text("line2", size, p["second"], p["font"], p["style"], (x, y + 0.035), p["size"] * 0.62, p["colour"])
        under["keys"] = {"Opacity1": fade}
        out += [under, _over("both", "named", "line2")]
    return out


def soft_background(p, frames, size, canvas):
    cover, fit = max(canvas[0] / size[0], canvas[1] / size[1]), min(canvas[0] / size[0], canvas[1] / size[1])
    if cover / fit < 1.05:
        raise ValueError("this clip already fills the frame")
    return [_plate("canvas", canvas, (0, 0, 0)),
            {"id": "fill", "tool": "Merge", "inputs": {"Size": cover * 1.08}, "from": {"Background": "canvas", "Foreground": "clip"}},
            {"id": "blurred", "tool": "Blur", "inputs": {"XBlurSize": 15 + 45 * p["blur"]}, "from": {"Input": "fill"}},
            {"id": "darker", "tool": "BrightnessContrast", "inputs": {"Gain": 1 - 0.7 * p["darken"]}, "from": {"Input": "blurred"}},
            {"id": "sharp", "tool": "Merge", "inputs": {"Size": fit * p["size"]}, "from": {"Background": "darker", "Foreground": "clip"}}]


WHITE = [1.0, 1.0, 1.0]
N = lambda default, low, high, about="": {"default": default, "low": low, "high": high, "about": about}
FRAME = lambda default, about: {"default": default, "low": 0, "high": 10 ** 6, "whole": True, "about": about}
FONT = {"font": {"default": "Arial", "about": "must be installed: see create__capabilities"}, "style": {"default": "Bold", "about": "a style the font has"}}
RGB = lambda default, about="[red, green, blue], 0-1": {"default": default, "count": 3, "about": about}
AT = lambda x, y: {"default": [x, y], "count": 2, "about": "[x, y], 0-1 from the top left"}
RECIPES = {
    "spotlight": (spotlight, {"at": AT(0.5, 0.45), "width": N(0.4, 0.05, 1.5), "tall": N(1.3, 0.3, 3, "height against width"), "soft": N(0.25, 0.02, 0.8), "lift": N(0.3, 0, 1), "darken": N(0.3, 0, 1)},
                  "A soft window lifts the subject and lets the rest fall away.", "The eye should go to one person in a flat or busy picture.", "Bright skies: a dark edge looks dirty there.", "light"),
    "follow_window": (follow_window, {"path": {"default": None, "about": "[[frame, x, y], ...] where the subject is: frames from the clip's first, x and y 0-1 from the top left"}, "effect": {"default": "blur_outside", "one_of": ["blur", "blur_outside", "lighten", "darken_outside"], "about": "blur hides what is inside, such as a name or number plate"},
                                      "width": N(0.25, 0.02, 1.5, "share of the picture's width"), "tall": N(1.2, 0.3, 3, "height against width"), "soft": N(0.15, 0, 0.8), "amount": N(0.5, 0, 1)},
                      "A window that moves between the points you give, in place of motion tracking.", "Hiding a name or number plate, or keeping attention on someone moving slowly.", "Fast or jerky movement, unless you give a point every few frames. For privacy check every frame.", "light"),
    "bloom": (bloom, {"threshold": N(0.75, 0.3, 0.95), "size": N(0.4, 0, 1), "warmth": N(0.4, 0, 1), "amount": N(0.4, 0, 1)},
              "Only the brightest parts spill light, slightly warm, like film halation.", "Night lights, sunsets and memories.", "Bright skies and white walls: they turn to fog.", "medium"),
    "duotone": (duotone, {"dark": RGB([0.05, 0.05, 0.2]), "light": RGB([1.0, 0.85, 0.7]), "amount": N(1.0, 0, 1)},
                "Two colours replace the whole range.", "One chapter or a title that must feel apart from the rest.", "Every shot: it stops meaning anything.", "light"),
    "light_sweep": (light_sweep, {"at": FRAME(0, "first frame"), "frames": {"default": 18, "low": 4, "high": 300, "whole": True, "about": "how long it takes"}, "width": N(0.12, 0.02, 0.6), "angle": N(20, -60, 60), "colour": RGB([1.0, 0.95, 0.85]), "amount": N(0.5, 0, 1)},
                    "A band of light passes once.", "A reveal, on a strong sound.", "Twice in one edit: it becomes a logo advert.", "light"),
    "dust": (dust, {"density": N(3, 0.2, 20, "new particles each frame"), "speed": N(0.2, 0, 1), "direction": N(80, -180, 180, "degrees, 90 is up"), "blur": N(0.4, 0, 1), "amount": N(0.35, 0, 1)},
             "Slow particles float in the air.", "Quiet shots with visible light: a window, a torch, a sunset.", "Fast cuts, and long clips on a slow computer.", "heavy"),
    "title": (title, {"text": {"default": "", "about": "short; a new line with \\n"}, **FONT, "size": N(0.1, 0.01, 0.6), "at": AT(0.5, 0.5), "colour": RGB(WHITE), "dim": N(0.4, 0, 0.9, "how much the picture darkens behind it"),
                      "drift": N(0.3, 0, 1, "letters slowly move apart"), "start": FRAME(0, "first frame"), "end": FRAME(0, "last frame, 0 = end of the clip")},
              "A title over a darkened picture that fades in and slowly opens.", "One idea the viewer has to keep.", "Explaining what the picture already shows.", "light"),
    "lower_third": (lower_third, {"text": {"default": "", "about": "name or place"}, "second": {"default": "", "about": "small line under it"}, **FONT, "size": N(0.045, 0.01, 0.2), "at": AT(0.22, 0.82), "width": N(0.3, 0.05, 0.9), "colour": RGB(WHITE), "accent": RGB([1.0, 0.75, 0.3]),
                                  "start": FRAME(0, "first frame"), "end": FRAME(0, "last frame, 0 = end of the clip")},
                    "A thin line grows, then a name appears over it.", "The first time a person or place matters.", "Over busy ground without a spotlight or darker area behind it.", "light"),
    "soft_background": (soft_background, {"blur": N(0.6, 0, 1), "darken": N(0.4, 0, 1), "size": N(1.0, 0.3, 1.0)},
                        "The clip sits on a dark, blurred copy of itself.", "An upright phone clip in a wide video, or the other way round.", "Many clips in a row: turn or crop some instead.", "medium"),
}


def about():
    return {name: {"does": r[2], "use_when": r[3], "avoid": r[4], "cost": r[5],
                   "controls": {k: {x: v[x] for x in ("default", "low", "high", "one_of", "about") if v.get(x) not in (None, "")} for k, v in r[1].items()}}
            for name, r in RECIPES.items()}


def settings(name, given):
    """The controls with defaults filled in. Raises ValueError for anything unknown or out of range."""
    spec = RECIPES[name][1]
    wrong = [k for k in given if k not in spec]
    if wrong:
        raise ValueError(f"{name} has no control {', '.join(wrong)}; it has {', '.join(spec)}")
    out = {}
    for k, s in spec.items():
        v = given.get(k, s["default"])
        number = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)
        if v is None:
            raise ValueError(f"{name} needs {k}: {s['about']}")
        if "low" in s:
            if not number(v) or not s["low"] <= v <= s["high"]:
                raise ValueError(f"{k} must be a number from {s['low']} to {s['high']}")
            v = int(v) if s.get("whole") else float(v)
        elif "count" in s:
            if not isinstance(v, list) or len(v) != s["count"] or not all(number(x) and 0 <= x <= 1 for x in v):
                raise ValueError(f"{k} must be {s['about']}")
        elif "one_of" in s:
            if v not in s["one_of"]:
                raise ValueError(f"{k} must be one of {', '.join(s['one_of'])}")
        elif k == "path":
            if not isinstance(v, list) or not all(isinstance(x, list) and all(number(y) for y in x) for x in v):
                raise ValueError(f"path must be {s['about']}")
        elif not isinstance(v, str) or len(v) > 200:
            raise ValueError(f"{k} must be text of up to 200 letters")
        out[k] = v
    return out


def build(name, given, frames, size, canvas):
    """Nodes for the bridge and the moments worth looking at."""
    if name not in RECIPES:
        raise ValueError(f"recipe must be one of {', '.join(RECIPES)}")
    p = settings(name, given)
    nodes = RECIPES[name][0](p, frames, size, canvas)
    moments = {0, frames // 2, frames - 1}
    for n in nodes:
        for keys in n.get("keys", {}).values():
            moments |= {(a[0] + b[0]) // 2 for a, b in zip(keys, keys[1:])}
    moments = sorted(m for m in moments if 0 <= m < frames)
    return nodes, p, [moments[round(i * (len(moments) - 1) / min(3, len(moments) - 1))] for i in range(min(4, len(moments)))] if len(moments) > 1 else moments
