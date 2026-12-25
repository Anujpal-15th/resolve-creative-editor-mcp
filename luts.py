"""Film-style looks as 3D LUTs for DaVinci Resolve. Standard library only.

A look is a handful of numbers, worked out per colour in OKLab (Bjorn Ottosson's public perceptual space), where
lightness, colourfulness and hue can be changed without dragging each other along. It takes a normal, already corrected
Rec.709 picture (gamma 2.4) and gives one back. Log footage needs a Color Space Transform to Rec.709 first.

The looks are original. The numbers were chosen by eye and tested; public work that suggested a direction is listed in
COLOR_GRADING.md. None of them is, or copies, anybody's LUT.
"""
import math
import statistics

GAMMA = 2.4
MID = 0.18 ** (1 / 3)  # OKLab lightness of 18% grey: contrast turns around it, so a look doesn't change the exposure
MID_CODE = 0.18 ** (1 / GAMMA)
SKIN = (52.0, 34.0)  # hue of skin of every tone in OKLab degrees, and how far the protection reaches
SIZE = 33  # points per side, as in Resolve's own film looks

# contrast  1 = unchanged, at middle grey          black/white  where pure black and white end up (matte prints)
# sat       colourfulness of soft colours          compress     holds back colours that are already strong
# density   strong colours get darker, as on film  shadows/highs  tint as OKLab (a, b): +a red, -a green, +b yellow, -b blue
# hues      [centre, reach, turn, strength, lightness]: moves one family of colours, in OKLab degrees
#           (red 29, orange 60, yellow 110, green 142, cyan 195, blue 264, magenta 328)
PLAIN = {"contrast": 1.0, "black": 0.0, "white": 1.0, "sat": 1.0, "compress": 0.0, "density": 0.0,
         "shadows": (0.0, 0.0), "highs": (0.0, 0.0), "hues": ()}


def _look(about, **numbers):
    return {**PLAIN, **numbers, "about": about}


LOOKS = {
    "clean_film": _look("neutral film contrast, dense colours, natural skin; the safe choice", contrast=1.15, white=0.985, sat=1.04,
                        compress=0.25, density=0.10, shadows=(-0.003, -0.004), highs=(0.002, 0.006),
                        hues=((142, 45, -8, 0.88, -0.03), (264, 45, -6, 1.0, -0.04))),
    "print_film": _look("projected-print feel: strong contrast, cool shadows, warm highlights", contrast=1.28, black=0.02, white=0.965,
                        sat=1.08, compress=0.45, density=0.18, shadows=(-0.010, -0.014), highs=(0.006, 0.020),
                        hues=((142, 45, -14, 0.80, -0.06), (264, 50, -16, 0.95, -0.06), (29, 30, 5, 1.05, -0.03))),
    "neon_night": _look("night streets: blue shadows, cyan light, vivid magenta and blue", contrast=1.22, white=0.97, sat=1.22, compress=0.2,
                        density=0.12, shadows=(0.004, -0.030), highs=(-0.018, -0.020),
                        hues=((142, 45, 22, 0.55, -0.05), (264, 60, -8, 1.20, 0.0), (340, 40, -8, 1.20, 0.0), (90, 35, -12, 0.80, 0.0))),
    "golden_hour": _look("late sun: amber highlights, brown shadows, rich reds", contrast=1.20, black=0.01, white=0.965, sat=1.12, compress=0.3,
                         density=0.16, shadows=(0.012, 0.012), highs=(0.010, 0.034),
                         hues=((142, 45, -26, 0.75, -0.05), (264, 50, -14, 0.70, -0.03), (35, 30, 4, 1.12, -0.03))),
    "soft_print": _look("gentle nostalgic print: open blacks, creamy whites, olive greens", contrast=0.96, black=0.085, white=0.95, sat=0.90,
                        compress=0.5, density=0.10, shadows=(0.008, 0.006), highs=(0.007, 0.014),
                        hues=((142, 50, -24, 0.72, -0.02), (264, 50, -20, 0.80, 0.0))),
    "milky_matte": _look("faded film: milky blacks, held-back whites, muted colour, green-yellow light", contrast=0.94, black=0.12, white=0.91,
                         sat=0.72, compress=0.6, density=0.08, shadows=(-0.012, -0.006), highs=(-0.006, 0.020),
                         hues=((264, 55, -34, 0.90, 0.0), (142, 45, -10, 0.80, 0.0))),
    "dark_steel": _look("moody: deep neutral blacks, quiet greens and blues, reds and oranges stand out", contrast=1.32, white=0.95, sat=0.84,
                        compress=0.0, density=0.14, shadows=(-0.004, -0.008), highs=(0.0, 0.004),
                        hues=((142, 55, 16, 0.50, -0.06), (240, 55, -8, 0.62, -0.04), (40, 35, 0, 1.28, 0.0))),
    "airy_cool": _look("bright travel: soft contrast, clean cool whites, light colours", contrast=0.92, black=0.045, sat=0.86, compress=0.4,
                       shadows=(-0.004, -0.008), highs=(-0.003, -0.010),
                       hues=((264, 55, -12, 1.08, 0.03), (142, 45, 6, 0.75, 0.02))),
    "desert_sun": _look("adventure: golden light against teal skies and sea", contrast=1.16, white=0.98, sat=1.02, compress=0.3, density=0.12,
                        shadows=(-0.012, -0.012), highs=(0.006, 0.030),
                        hues=((250, 60, -26, 1.05, -0.04), (142, 45, -20, 0.80, -0.03), (70, 35, -4, 1.12, 0.0))),
    "travel_film": _look("travel reels: cool deep blacks, cream highlights, teal skies, olive greens, strong orange", contrast=1.24, black=0.008,
                         white=0.955, sat=1.02, compress=0.3, density=0.15, shadows=(-0.013, -0.012), highs=(0.005, 0.030),
                         hues=((142, 50, -28, 0.62, -0.05), (250, 60, -38, 1.0, -0.04), (55, 30, 0, 1.18, 0.0), (328, 35, 24, 0.65, 0.0))),
    "honey_home": _look("sunlit rooms: yellow-gold middle tones, soft shadows, calm blues", contrast=1.10, black=0.03, white=0.965, sat=1.0,
                        compress=0.45, density=0.08, shadows=(0.002, 0.020), highs=(0.000, 0.034),
                        hues=((142, 50, -30, 0.80, 0.0), (264, 55, -22, 0.62, 0.0))),
    "product_pop": _look("adverts and food: crisp, bright, full colour with a clean white", contrast=1.20, sat=1.28, compress=0.35, density=0.05,
                         hues=((29, 30, 3, 1.08, 0.0), (264, 45, 4, 1.10, 0.0), (142, 40, -4, 1.05, 0.0))),
    "mono_film": _look("black and white film with deep blacks; reds light, blues dark", contrast=1.28, black=0.012, white=0.975, sat=0.0,
                       hues=((40, 45, 0, 1.0, 0.10), (250, 60, 0, 1.0, -0.16))),
}


# ---------- colour science ----------
def to_lab(p):
    r, g, b = (max(0.0, v) ** GAMMA for v in p)
    l = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    m = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    s = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    return (0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s,
            1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s,
            0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s)


def _linear(light, a, b):
    l = (light + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m = (light - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s = (light - 0.0894841775 * a - 1.2914855480 * b) ** 3
    return (4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
            -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
            -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s)


def from_lab(light, a, b):
    return tuple(min(1.0, max(0.0, v)) ** (1 / GAMMA) for v in _linear(light, a, b))


def _into_gamut(rgb):
    """Eases linear colours the screen can't show back inside, keeping their hue, instead of clipping them. The idea is
    the ACES gamut compressor's: how far each channel sits below the strongest one is squeezed, from 85% on."""
    top = max(rgb)
    if top <= 1e-6:
        return 0.0, 0.0, 0.0
    out = []
    for v in rgb:
        far = 1 - v / top
        if far > 0.85:
            u = (far - 0.85) / 0.15
            far = 0.85 + 0.15 * u / (1 + u ** 4) ** 0.25  # smooth, and never reaches past 1
        out.append(min(top, 1.0) * (1 - far))
    return out


def _bump(x):
    """0 at both ends, 1 a third of the way in."""
    return 6.75 * x * (1 - x) ** 2 if 0 < x < 1 else 0.0


def color(p, look, strength=1.0):
    """One Rec.709 colour, 0-1, through a look."""
    if not strength:
        return tuple(p)
    x, a, b = to_lab(p)
    y = x + (look["contrast"] - 1) * (x - MID) * x * (1 - x) / (MID * (1 - MID))
    if y < MID:
        y += look["black"] * ((MID - y) / MID) ** 3
    else:
        y -= (1 - look["white"]) * ((y - MID) / (1 - MID)) ** 3
    k = (y + 0.1) / (x + 0.1)  # a brighter colour is also a stronger one, as with real light
    a, b = a * k, b * k
    c, h = math.hypot(a, b), math.degrees(math.atan2(b, a))
    solid = min(1.0, c / 0.05) ** 2 * (3 - 2 * min(1.0, c / 0.05))  # greys have no hue to act on
    skin = solid * _near(h, *SKIN)
    turn, gain, light = 0.0, look["sat"] / (1 + look["compress"] * (c / 0.3) ** 2), 0.0
    for centre, reach, by, strong, bright in look["hues"]:
        w = solid * _near(h, centre, reach)
        turn += w * by * (1 - 0.8 * skin)
        gain *= 1 + w * (strong - 1)
        light += w * bright * min(1.0, c / 0.15)
    y = max(0.0, min(1.0, y * (1 - look["density"] * min(1.0, c / 0.3) ** 1.5) + light * y))
    s, t = math.sin(math.radians(turn)) * gain, math.cos(math.radians(turn)) * gain
    a, b = a * t - b * s, a * s + b * t
    low, high = _bump(x / MID) * (1 - 0.7 * skin), _bump((1 - x) / (1 - MID)) * (1 - 0.7 * skin)
    a += low * look["shadows"][0] + high * look["highs"][0]
    b += low * look["shadows"][1] + high * look["highs"][1]
    out = [v ** (1 / GAMMA) for v in _into_gamut(_linear(y, a, b))]
    return tuple(i + (o - i) * strength for i, o in zip(p, out))


def _near(h, centre, reach):
    d = abs((h - centre + 180) % 360 - 180)
    return math.cos(math.pi / 2 * d / reach) ** 2 if d < reach else 0.0


# ---------- .cube files, as in Resolve's Developer/LUT/README.txt ----------
# LUT_3D_INPUT_RANGE is left out: 0-1 is what everything assumes, and FFmpeg can't read a file that has it.
def cube(look, strength=1.0, size=SIZE, title="Look"):
    steps = [i / (size - 1) for i in range(size)]
    rows = ["%.6f %.6f %.6f" % color((r, g, b), look, strength) for b in steps for g in steps for r in steps]
    return "\n".join([f'TITLE "{title}"', "# Resolve Creative Editor. In and out: Rec.709, gamma 2.4, data range 0-1.",
                      f"LUT_3D_SIZE {size}", "", *rows, ""])


def read_cube(text):
    size, rows = 0, []
    for line in text.splitlines():
        word = line.split()
        if word[:1] == ["LUT_3D_SIZE"]:
            size = int(word[1])
        elif word and (word[0][0].isdigit() or word[0][0] in "-."):
            rows.append(tuple(float(v) for v in word))
    if not size or len(rows) != size ** 3 or any(len(r) != 3 or not all(map(math.isfinite, r)) for r in rows):
        raise ValueError(f"not a complete 3D LUT: size {size}, {len(rows)} rows")
    return size, rows


def lut_filter(path):
    """The LUT as an FFmpeg filter, read the way Resolve reads it."""
    path = path.replace("\\", "/")
    for ch in ("'", ":"):
        path = path.replace(ch, "\\" + ch)
    return "lut3d=file='" + path.replace("'", "'\\''") + "':interp=tetrahedral"


# ---------- learning from pictures ----------
def learn(pictures):
    """A gentle look in the direction of some reference pictures, each a list of 0-1 colours.

    ponytail: it reads tones, tint and colourfulness only, and can't tell a grade from what was in front of the camera.
    Several pictures of different things help. Per-hue matching would need the ungraded originals."""
    rows = []
    for px in pictures:
        labs = sorted(to_lab(p) for p in px)
        n = len(labs)
        light = [v[0] for v in labs]
        mean = sum(light) / n
        tint = lambda part: [sum(v[i] for v in part) / len(part) for i in (1, 2)]
        rows.append([light[n // 100], light[-1 - n // 100], math.sqrt(sum((v - mean) ** 2 for v in light) / n),
                     sum(math.hypot(v[1], v[2]) for v in labs) / n, *tint(labs[n // 20:n // 3]), *tint(labs[2 * n // 3:-n // 20])])
    black, white, spread, colour, sa, sb, ha, hb = (statistics.median(c) for c in zip(*rows))
    clamp = lambda v, low, high: max(low, min(high, v))

    def tint(a, b):
        a, b = a / 2, b / 2  # half: the rest is probably the scene
        k = min(1.0, 0.03 / (math.hypot(a, b) or 1))
        return (round(a * k, 4), round(b * k, 4))
    grey = colour < 0.004
    return {**PLAIN, "contrast": round(clamp(1 + 1.2 * (spread - 0.23), 0.88, 1.3), 3), "black": round(clamp(0.7 * (black - 0.1), 0, 0.12), 3),
            "white": round(1 - clamp(0.6 * (0.95 - white), 0, 0.1), 3), "sat": 0.0 if grey else round(clamp((colour / 0.05) ** 0.5, 0.6, 1.25), 3),
            "compress": 0.3, "density": 0.1, "shadows": (0.0, 0.0) if grey else tint(sa, sb), "highs": (0.0, 0.0) if grey else tint(ha, hb),
            "about": "learned from reference pictures"}
