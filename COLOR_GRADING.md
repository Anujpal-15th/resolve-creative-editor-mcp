# Colour grading: how it works, and the looks in this project

A plain guide in three parts: how to grade in DaVinci Resolve, the colour theory behind it, and the thirteen looks this
project can make as `.cube` LUTs.

## 1. Grading in DaVinci, in the right order

Everything happens on the **Color** page. Work in this order on every clip. Each step makes the next one easier.

1. **Convert log and HDR footage first.** Flat, grey-looking footage (S-Log, V-Log, C-Log) and HDR phone video need a *Color
   Space Transform* to Rec.709 on the first node. Newer iPhones record HDR unless *HDR Video* is off in the camera settings.
   Other phone video is mostly Rec.709 already, so skip this. Claude's tools can't tell your transform from a grade of yours, so
   they leave a converted clip alone: correct it by hand, and drag the look onto a later node.
2. **Exposure.** Use the wheels: **Lift** moves the shadows, **Gamma** the middle, **Gain** the highlights. Get the face or
   the subject to the right brightness before you touch colour.
3. **Contrast.** Raise *Contrast*, then move *Pivot*: lower for dark pictures, so the shadows don't get crushed.
4. **White balance.** Something white or grey should look white or grey. Use *Temp* and *Tint*.
5. **Match the shots** of one scene. Right-click the viewer > *Grab Still*, then compare the next clip with that still.
   A look can't hide two shots that don't match: it makes the difference bigger.
6. **Fix parts of the picture** (skin, sky, a distracting colour) with a qualifier, a power window or the Hue curves.
7. **The look, last.** One look, at one strength, for the whole scene.
8. **Check.** Turn the grade off and on with Shift-D, watch it moving, and look at it on a phone too.

**Read the scopes, not only your eyes** (your eyes get used to a colour cast within a minute):

| Scope | What to look for |
|---|---|
| Waveform | Brightness. The bottom is black, the top is white. Detail squashed flat at either end is gone |
| Parade | Red, green and blue apart. On something grey, all three should be equally high |
| Vectorscope | Colour. Further from the centre is stronger. Skin of every tone sits close to the *Skin Tone Indicator* line |

**Put a look on by hand:** open **LUTs** (top left of the Color page) > *Creative Editor*, then drag a look onto a node.
If the folder is missing, right-click in the LUT list and choose *Refresh*. Too strong? If the look has a node to itself, select
that node, open the **Key** palette and lower *Key Output Gain*. This fades everything the node does, corrections too. So if Claude
put the look on, ask for a lower strength instead.

A LUT is always the *last* thing a node does. So the wheels on the same node change the picture **before** the look, which
is exactly what you want for small corrections.

**One node per correction.** `edit__node_grade` writes exposure, white balance, contrast, look and saturation to separate labelled nodes, so you can change or
switch off one without touching the others. Free Resolve can't add or name nodes by script, so make the empty tree once:

1. Color page, on a clip without a grade: six nodes in a row (Alt+S adds one). Right-click each > *Node Label*: `Exposure`, `White Balance`, `Contrast`, `Skin`,
   `Look`, `Output`. Leave them all empty.
2. Right-click the picture > *Grab Still*. In the Gallery right-click the still > *Export*, and save it as `.drx` in the project's `templates` folder. A still also
   holds a picture of your video, so that folder is never committed.

Skin stays empty: a script can't select skin, and a correction there would change the whole picture. Use a qualifier on that node by hand.

## 2. Colour theory in five minutes

- **Every colour has three parts:** hue (which colour), saturation (how strong) and brightness. Decide which of the three is
  wrong before you change anything.
- **Contrast comes first.** The eye sees brightness more sharply than colour. A picture that works in black and white nearly
  always works in colour.
- **Warm comes forward, cool goes back.** Orange, red and yellow feel close and alive. Blue and teal feel far and calm.
- **Opposites pull apart.** Skin is orange, and its opposite is blue-teal. That's why films cool the shadows and leave
  the people warm: the person stands out without any trick.
- **Neighbours feel calm.** Yellow, orange and red together look like one warm memory. Good for homes and sunsets.
- **One main colour, one accent.** If everything is strong, nothing is. Quieten the colours that don't matter.
- **Memory colours.** Everyone knows how skin, grass and sky look. Move them a little and it's a style. Move them a lot
  and it looks like a mistake.
- **Why film looks rich, not loud.** On film, stronger colours block more light, so they get **darker**. Video saturation makes
  them brighter, which looks cheap. Most looks here darken strong colours the way film does. `airy_cool` and `product_pop` keep
  them light, and `neon_night` lets blue glow.
- **Black doesn't have to be black.** Raised blacks feel like a memory or an old print. Deep blacks feel serious and sharp.

## 3. The thirteen looks

| Look | Good for | What it does |
|---|---|---|
| `clean_film` | Everything; start here | Gentle film contrast, natural skin |
| `print_film` | Stories, drama | Strong contrast, cool shadows, warm highlights |
| `neon_night` | Streets and screens at night | Blue shadows, cyan light, vivid blue and magenta |
| `golden_hour` | Late sun | Amber light, brown shadows |
| `soft_print` | Memories, family | Open blacks, creamy whites, olive greens |
| `milky_matte` | Quiet diary films | Faded blacks and whites, soft colour |
| `dark_steel` | Serious, moody | Deep blacks, quiet greens and blues, warm things stand out |
| `airy_cool` | Bright travel, cities | Low contrast, clean cool whites |
| `desert_sun` | Adventure, sea | Golden light against teal |
| `travel_film` | Travel reels, mixed footage | Cool blacks, cream highlights, teal skies, olive greens |
| `honey_home` | Sunny rooms | Yellow-gold middle, soft shadows |
| `product_pop` | Adverts, food | Crisp, full colour, clean white |
| `mono_film` | Black and white | Deep blacks, light skin, dark skies |

Ask Claude, for example: "correct my clips, then put `golden_hour` on them at half strength" or "make a LUT from these three
photos of mine". The tools are `edit__film_look` and `edit__make_lut`. You see before and after first, your clip gets a new
colour version, and `edit__remove_look` takes the look off. A second look replaces the first.

**Learning from your own pictures** reads their tones, tint and colour strength, then makes a careful look in that direction. It
can't know what was a grade and what was simply in front of the camera. Give it several normal pictures; dark ones make the
look flat. Only use pictures you're allowed to use.

## How the engine works

`luts.py` uses only Python. For each of 33 x 33 x 33 colours: Rec.709 (gamma 2.4) to linear light, then to
[OKLab](https://bottosson.github.io/posts/oklab/); a contrast curve around 18% grey, so exposure stays put; black and white
levels; saturation with a brake on strong colours; density; hue changes with skin held back; a shadow and a highlight tint;
colours the screen can't show are eased back in (the idea of the ACES gamut compressor) and not cut off. Red changes fastest
in the file, as Resolve's own LUT description says.

The tests check that greys stay in order, middle grey keeps its brightness, black and white stay neutral, skin tones
keep their hue (not in `neon_night` and `mono_film`, which colour everything on purpose), a small difference never becomes more than three times as big (no banding, no jumping), and that FFmpeg
reading the file gives the same picture as the maths.

Checked on 2026-12-24 in Resolve 21.1.0.17 free: three looks on a full-size frame matched the maths to 0.4% on average and
0.8% for 99% of the picture. On moving footage, frame-to-frame change stayed between 0.74 and 1.11 times the original, so the
looks add no flicker. A LUT is the same for every frame; flicker that's already in a clip stays.

## Where the ideas came from

**None of these looks is anybody's LUT, and none claims to match one.** Nobody publishes their exact settings, and they can't be
read from a finished picture. Public work suggested a direction; the numbers were then chosen by eye on other footage. No picture was
saved into this project.

*Advice we could read:*

- [Juan Melara](https://juanmelara.com.au/), in his own
  [article on print LUTs](https://juan-melara.squarespace.com/blog/print-film-emulation-luts-for-download): they need the right log
  input, so convert and prepare the picture before the LUT. Used for step 1. He calls greens turning yellow-brown and reds turning
  orange a weakness of a print LUT on digital footage, and advises copying the negative film first. `print_film` has a mild turn of
  that kind on purpose; that choice is ours, not his advice.
- [Cullen Kelly](https://www.youtube.com/@CullenKelly), in his own
  [article for Frame.io](https://blog.frame.io/2023/04/03/cinematic-color-saturation-resolve-hsv/): balance first, avoid plain saturation,
  make strong colours darker. [SMPTE's summary](https://www.smpte.org/blog/the-present-and-the-future-of-digital-print-stock-design) of
  his work names the parts of a film look: curve, black and white point, split tone, and exposure that stays put.
- [Waqas Qazi](https://www.youtube.com/@theqazman): an
  [article on his three rules](https://thepostvillage.squarespace.com/blog/three-rules-every-colorist-should-know-davinci-resolve):
  know the intention, list what stands in its way, then solve it with a node order you can repeat. No settings were taken from it.

*Finished public pictures, measured as shown on the page (small samples of small pictures, so only a direction):*

| Source | Pictures | What stood out | Look |
|---|---|---|---|
| [Liam Wong](https://www.instagram.com/liamwong/) | 5 | Three quarters of the colour is blue, in shadows and lights | `neon_night` |
| [Samuel Elkins](https://www.instagram.com/samuelelkins/) | 8 | Half orange; every tone is warm | `golden_hour` |
| [Joe Greer](https://www.instagram.com/ioegreer/) | 7 | Open blacks, warm middle, orange | `soft_print` |
| [Northborders](https://www.instagram.com/northborders/) | 6 | Deep neutral blacks, red and orange accents | `dark_steel` |
| [Pat Kay](https://www.instagram.com/pat_kay/) | 4 | Raised blacks, very soft colour, cool lights | `airy_cool` |
| [Sam Kolder](https://www.instagram.com/samkolder/) | 5 | Neutral shadows, warm lights, some blue | `desert_sun` |
| [Peter McKinnon](https://www.instagram.com/petermckinnon/) | 6 | Warm middle, many different colours | `desert_sun` |
| [Life of Riza](https://www.youtube.com/@LifeOfRiza) | 2 | Two thirds yellow | `honey_home` |
| [Daniel Schiffer](https://www.instagram.com/daniel.schiffer/) | 4 | The strongest colour of all | `product_pop` |
| [Gawx Art](https://www.youtube.com/@GawxArt) | 2 | Soft, low colour, yellowish lights | `milky_matte` |
| [Brandon Woelfel](https://www.instagram.com/brandonwoelfel/) | 5 | Today's pictures are clean and warm; the neon style is older | (the older style only suggested `neon_night`'s magenta) |
| [FilmGrab](https://film-grab.com/) | 5 | Neutral to cool, restrained colour | `clean_film` |

*Opened, but nothing technical used:* [Darren Mostyn](https://www.youtube.com/@DarrenMostyn) (only summaries by others),
[DeMystify Color](https://www.demystify-color.com/) (nothing technical on its front page),
[filmcolors.org](https://filmcolors.org/) (history of film colour).
*Could not be checked:* [ShotDeck](https://shotdeck.com/) refuses automated visits.

*Facts:* the DaVinci Resolve 21.1 manual (chapter *Introduction to Color Grading*, *LUTs Are the Last Operation Within a Node*, the
curves and scopes chapters) and the LUT description installed with Resolve.
