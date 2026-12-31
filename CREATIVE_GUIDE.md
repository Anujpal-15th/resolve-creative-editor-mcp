# Cinematic edits: a working guide

Lessons from real edits made with this connector. Read it before making a reel or recreating a reference.

## Before cutting
1. **"Something amazing" means feeling, not gimmicks.** Real footage, a strong opening picture, movement that lands on the
   beat and one consistent grade. If there is a reference, follow its structure and timing closely, with the user's own footage.
2. **Measure the reference.** Note each cut to the frame, each layer (box, blur, title, flash) and the grade: how dark the blacks
   are, the colour of shadows and highlights, how strong the greens are. Ignore any app screen around the picture.
3. **Give each shot a job:** opening person, movement, texture, structure, wide view, closing sky. Match footage to the job,
   not to the subject. Look at frames across the whole clip, not only its first one.
   **One place or one day beats the prettiest mix.** Unrelated good shots feel random; people, hands, objects and rooms from
   the same outing tell a story. Look for an album of one trip first, and ask which story the user wants before polishing.
4. **Leave out** adverts, documents, phone numbers and name signs in the picture, and anything the user has turned down before. Prefer shots without strangers' faces.
   Never place a real person somewhere they were not.
5. **Pick the song by fit:** quiet over the opening, a rise at the title, loudest at the end, and hits near the cuts. The
   assistant can't hear it, so say so. Check the licence, or cut to a reel's timing so its own sound can be added in the app.

6. **Keep the whole edit in one timeline**, one track per kind of layer: footage, pictures, text, effects, voices, music. The user
   can then see and change everything in one place.

## A shape that works in 20 seconds
| Seconds | Picture |
|---|---|
| 0-1.5 | One still, dark, strong picture. Then something breaks it (light passing, glitch) |
| 1.6-5 | Flash into the title, over the same shot, darker. Then black for half a second |
| 6-11 | Each shot arrives as a half-size box over the last one, then fills the picture on the beat |
| 11-14 | One shot grows in steps, in two colours with dots, then bursts into full colour |
| 14-20 | Wide shots, a hard cut every 0.8-0.9 s, each landing with a short zoom blur. End on the strongest sky |

Vary the lengths. A long calm shot is what makes the fast ones feel fast.

## Layers and Fusion
- `edit__add_effect` has the pieces: `box`, `flash`, `zoom_blur`, `glitch`, `halftone`, `glow`, `grain`, `vignette`, `push_in`.
- A box must be on a **higher track** than the shot it covers. Check a frame while the box is small: a wrong track order hides it silently.
- A flash is a few frames, on the cut. More than one or two strong ones in a row is tiring, and can harm viewers sensitive to flashing.
- **Title:** one very heavy word, wide-spaced small lines, everything centred. Darken the picture behind it to about 40 % so
  white text reads over a bright shirt or sky, and darken behind the small lines too, not only the big word. Never split a word.
- **Let the effect come from the shot.** Light a drawing up through a luminance mask, or pass light behind someone standing in
  the dark. An effect that suited the old shot rarely suits its replacement.
- **Behind a person:** let light through only where the background is dark (a luminance mask), and take the head out with a soft ellipse.
- Fusion traps: the Custom tool's `sin()` takes **degrees**, and powers are written `a^b`. A picture zoomed inside Fusion keeps the
  parts outside the frame, which reappear when it is made smaller: add a Crop to the frame first.

## Colour, in this order
1. **Exposure and balance** for each shot, until they look like one day filmed by one camera.
2. **Shape the light with masks:** lift the subject with a soft window, let the edges fall off a little. Strong dark edges suit
   night and interiors; on skies they look dirty. A dull sky takes a soft graduated blue-teal filter from the top.
   Tint a sky through a mask of what is **bright and above the horizon**, or the filter hazes the trees: peach low, blue high.
   Phone cameras turn street lamps violet; push only that violet to teal and keep the road warm. When dusk makes the whole
   picture pink, leave the colour in the sky and clean it out of the ground.
   A replaced shot needs its own balance: the numbers of the old shot never fit.
3. **One look over everything.** `travel_film` in `edit__film_look`: cool blacks, cream highlights, teal skies, olive greens.
4. **Little glow and grain.** `edit__add_effect` works before the Color page, so the look also colours grain, glow, flashes and
   dots: judge them with the look on. Grain that shows in a small preview is too strong.
5. Check skin, whites and the darkest shot. A warm look turns pure white flashes yellow, so start hand-made ones slightly blue.

## Checks that found real mistakes
- Look at the frame **on** every cut and one or two after it, and at every layer while it is partly covering another.
- Look at every shot about four times a second before using it: a hand or passer-by can cross it for half a second.
- Blur hides in thumbnails. Compare sharpness between clips and between moments of one clip, and use the sharpest upright moment.
- Phone clips often change frame rate as they play, and a Fusion composition runs at its clip's rate, so movement drifts. Make steady
  copies at the timeline's rate first; the originals stay untouched.
- In a wall of small moving pictures, keep the background darker than the pictures and check the title over every background shot.
- Look for names on uniforms, ID straps and signs before anything is posted, and tell the user.
- Look at one frame at full size: dots, grain and mask edges can't be judged in thumbnails.
- Confirm there are no gaps or overlaps on each track, and that the last frame is what you meant.
- Before replacing many shots, keep a copy of the timeline so the earlier version is never lost.
- Say plainly what was not checked: sound by ear, and playback in real time.

## Long game recordings, funny or scary
- **Find the moments from pictures first.** One small picture per keyframe, brightened, shows hours of play in a few sheets; then
  look four times a second around each find. Loudness peaks help, but the scariest scenes can be almost silent.
- Speech recognition on several people over game sound invents text. Never caption or quote from it unchecked.
- Look for calls, chats and desktops in the recording and keep them out.
- **Give it a running joke:** a made-up rule on a black card, the rule being broken, the result, a counter. The dry caption comes just
  after the picture, never before it. Silence or a calm shot before a scare makes it land.
- Memes last 0.5-2.5 seconds. Use public domain or CC0 pictures and sounds; famous meme clips and songs usually belong to someone.
- Turn each scene's own sound up or down to one level first, then keep music well under it, and add up the peaks to check for clipping.
- Zoom in on small on-screen text that carries the joke, and keep captions off name tags and the game's own messages.

## Learning from each edit
Note what went wrong and why. Fix the tool if the tool was at fault, with a test; otherwise add a line here. Write the general
lesson only: never footage, frames, song or project names, folders, or anything about the person.
