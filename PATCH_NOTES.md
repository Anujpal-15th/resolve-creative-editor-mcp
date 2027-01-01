# Patch notes — DaVinci Resolve MCP

## First live test of the studio, and a limit for loudness (2027-01-01)

- **`edit__normalize_audio`** asked for +35 dB on a very quiet clip. Resolve stops at +30 dB without saying so, and the step ended in doubt. The plan now stops at the
  limit and says which loudness that reaches. It also warns when a clip needs more than 20 dB, because that brings up hiss. `edit__set_audio` refuses more than +30 dB.
  The messages name the clip and its timecode: each one that falls short, or the ones that hold back the rest when clips are leveled together. `edit__batch`, plans and the studio now pass these messages on.
- **Live-tested** on free Resolve 21.1: `create__studio` made one short reel from brief to finish (three clips, a correction, a title, loudness, fades). A lost answer
  stopped the work and nothing was placed twice, other `edit__` and `legacy__` calls were refused until the pause, and a failed quality answer was repaired.
  **Not live-tested:** this loudness fix, several helpers at once, recipes other than the title inside a production, and 21.2.

## The studio, and one door to the timeline (2027-01-01)

- `create__studio`: a job board with eleven roles and five kinds of content, each with its own tasks and review questions. See the README.
- `creative/executor.py`: every `edit__`, changing `legacy__` and changing `resolve__` call now goes through one door. One change at a time across all sessions, a journal
  of what began and ended, and a timeline that belongs to a running production is closed to everybody else.
- **Fixed in the plan runner:** a step that failed halfway was offered for another try and could be done twice; it is now `unknown` until somebody has looked. A step
  that never reached Resolve is tried once more. A planned `dry_run` counted as done. A partly done step counted as done.
- A preview counts only while the clips stay as they were: one added, removed, moved or trimmed in between asks for a new preview. After `action=pause` the next run makes a new backup.
- `create__critique` with a studio project uses the limits of that kind of piece: a documentary may open slowly, a reel may not.
- Sessions started before this version don't know the lock. Restart them.
- **Tested** on the fake Resolve only. **Not live-tested.**

## Fixes from the first live test, and one node per correction (2027-01-01)

The nine recipes and running a plan were tried on free Resolve 21.1. Most worked. Five things didn't, and each now has a test that fails without its fix:

- **Dust** was invisible: single points in a 3D scene. It is now built as round motes in a 2D picture, and a connection Fusion refuses is an error.
  **Not solved: a second live test still showed no dust at all.** Don't use this recipe yet.
- **`follow_window` with `effect=blur`** left the thing it should hide readable, because the soft edge was wider than the window. The whole box you ask for
  now gets the full blur. The window moves steadily between its points instead of slowing down at each.
- **Light sweep:** a wide or steep beam stayed on screen. It now starts and ends outside the picture at any width and angle.
- **`edit__normalize_audio`** said it had worked while Resolve had only raised the clip to its loudest peak, far below -14 LUFS. The sound is now measured
  with FFmpeg and the volume set from that; when a peak stops it, the answer is `partial` with the loudness it reaches.
- **Planar tracker** was reported missing: free Resolve knows it as `Dimension.PlanarTracker`.

New: `edit__node_grade` puts each correction in its own labelled node (Exposure, White Balance, Contrast, Skin, Look, Output), from a still you make once.
See [COLOR_GRADING.md](COLOR_GRADING.md). A still with other or used nodes is refused and the clip goes back to its old version.

- **Live-tested** on free Resolve 21.1, one clip each: `edit__node_grade` (each correction in its own node, Skin empty, the picture within 0.2 of 255 levels
  of the calculated one, a wrong still refused, undone with `edit__remove_look`), the hiding blur, a wide steep light sweep, both loudness outcomes and the
  planar tracker. **Not live-tested:** `neutral` and the simple looks in `edit__node_grade`, several clips at once, and 21.2.

## The creative director (2027-01-01)

- Nine `create__` tools in one package, `creative/`: projects from brief to lessons, a library that remembers, capability check, analysis of references
  and songs, choosing material, quick previews, a critic, clip repair and Fusion recipes. See the README for what each does.
- A reference is turned into principles. Concepts that copy it, or that are one idea told three times, are refused.
- Plans run through `edit__` with one backup. A failed step stops the plan and it continues from there; a step during which Resolve went silent is
  never repeated without someone looking.
- `edit__apply_recipe`: nine recipes built from Fusion's own nodes, removed again with `edit__remove_look`. `edit__review_color` can add scopes and says how far
  skin colours lean from the skin line.
- Studio-only features get a tested or practical alternative, or an honest "not possible". Gaps are recorded with a way to close them.
- **Tested** with real FFmpeg on made-up films and songs, and on the fake Resolve. **Not live-tested yet:** the nine recipes, the capability check
  and running a plan in real Resolve.

## Flying cards, and a tidier repo (2027-01-01)

- Bridge operations `add_canvas_fx` (a clip as a card flying towards the camera, growing titles, or a plain colour fade, all editable in
  Fusion) and `stop_render`. No `edit__` or `legacy__` tool offers them yet.
- The editing skill and `CREATIVE_GUIDE.md` cover sideways clips, darker backgrounds, slow timelines, stale frames, uneven phone frame
  rates and names on uniforms.
- `test_smoke.py` is now `tests/smoke.py`, the bridge folder page is in `docs/`, and `.mcp.json.example` has correct Windows paths.
- **Live-tested** on free Resolve 21.1: cards, titles and the colour fade, in a 12-second reel of 56 cards. **Not live-tested:** the
  card's `crop` option, and 21.2. `stop_render` has no automated test.

## Lessons from a cinematic reel (2026-12-26)

- `CREATIVE_GUIDE.md`, also served by `edit__creative_guide`: choosing shots, rhythm, layers, Fusion traps, the order of a grade and
  the frame checks that caught mistakes. It grows with each edit.
- `edit__add_effect` gains `box` (small over the track below, then full), `flash`, `zoom_blur`, `glitch`, `halftone`, `glow` and `grain`.
  The calculated preview says which effects it can't show; Resolve's own frames come back after confirming.
- New look `travel_film`: cool blacks, cream highlights, teal skies, olive greens.
- **Live-tested** on free Resolve 21.1: all seven effects through the bridge, and the look on eleven clips. **Fake Resolve only:** the whole
  `edit__add_effect` call with the new effects, and 21.2.

## Fixes to the film looks after review (2026-12-24)

- `edit__make_lut` can learn from normal JPEG photos. FFmpeg gave no picture for them, and the old test used a photo too small to
  show it. Previews of photos on the timeline had the same fault.
- An even number of reference pictures no longer pulls the learned look towards red and yellow.
- `edit__remove_look` refuses when nodes, curves or a LUT were added by hand since, instead of hiding them. A look put on by hand
  over `edit__grade` counts as the user's: versions made by `edit__film_look` now have "look" in their name.
- `edit__remove_look` says for each clip whether it takes off a look or a grade, and `edit__film_look` says when it replaces a look.
- LUTs are found again under the name they were given ("Mum's kitchen", "v1.5 warm", Hindi names), and `edit__make_lut` writes its
  files while Resolve is closed.
- If Resolve gives no picture after a grade, look or effect, the result says why.
- The guide is corrected: HDR phone video needs converting, converted clips are refused by the tools, *Key Output Gain* fades
  corrections too, and two sources are described as they are.

## Film looks and LUTs (2026-12-24)

- `edit__film_look` puts one of twelve original film-style looks on clips, on top of `edit__grade`: preview, backup, new colour
  version, read-back and Resolve's own frames. `edit__remove_look` takes the look off. Clips the user graded are refused.
- `edit__make_lut` writes looks as 33-point `.cube` files into a *Creative Editor* folder in Resolve's LUT list, or learns a gentle
  look from the user's own pictures and videos. It never replaces a file with other contents.
- `luts.py` holds the colour maths, in plain Python. [COLOR_GRADING.md](COLOR_GRADING.md) explains grading, colour theory, the looks,
  the checks and which public work suggested a direction.
- Stills from Resolve are tried again for a few seconds: the first LUT of a session keeps it too busy to answer.
- Checked live on Resolve 21.1.0.17 free: preview, look on a plain and on a graded clip, second look, refusal, undo, learning from
  a photo and a video, all twelve files. **Fake Resolve only:** 21.2.
- Update the bridge too (run setup again): the look needs its new `apply_lut` operation.

## Colour, Fusion effects and rough cuts (2026-12-22)

- `edit__review_color` measures brightness, clipping, cast and saturation, and says which clips differ from the rest.
- `edit__grade` builds one CDL from a neutral point, exposure, contrast, warmth, saturation, a look or a clip to match. It
  goes into a new colour version, refuses clips that already have a grade, and returns Resolve's own frames afterwards.
- `edit__add_effect` animates clips through Fusion: push, pull, pan, punch, shake, vignette, blur and a focus pull. Movement
  stays inside the zoom it adds, so no edge shows. `edit__remove_look` undoes either, and only what these tools made.
- `edit__rough_cut` makes a new timeline without a clip's silences, or split at scene changes.
- `edit__add_captions` can fade or pop.
- Checked live on Resolve 21.1.0.17 free: grade, undo, push, pull, pan, punch, shake, vignette, focus pull, effect removal,
  rough cut and the caption fade. **Fake Resolve only:** caption pop, matching to another clip, plain blur, and all of it on
  21.2. Move and trim keep only the active colour version of a clip.
- Learned from real Resolve 21.1.0.17 free: grades can be detected with `GetToolsInNode`, colour versions and Fusion
  compositions can be scripted, a clip's last composition can't be deleted (an empty one is left, which move and trim accept),
  and `SetKeyFrames` handles are measured from their key.

## About three times faster (2026-12-22)

- On real Resolve a read went from 182 to 62 ms and a timeline summary from about 550 to 77 ms. Both sides look more often
  just after a request and relax when idle, reads are combined, and operations that change nothing skip the separate ack.
  Most of what is left is Resolve saving its reply file, about 35 ms each time.
- A request sent while the bridge reloads is no longer lost. On 21.2, replies over about 64 KB (long timelines) are no
  longer mistaken for "Bridge not running".

## Edits can no longer lose or misplace work (2026-12-22)

Found by an adversarial review, each reproduced on a misbehaving fake Resolve first (`tests/test_edit_safety.py`).

- Every edit now names its project and timeline. If another timeline was opened meanwhile, the bridge goes back before
  acting; in another project it refuses. A confirm is refused if the preview was made on a different timeline.
- Moving a clip with two linked audio tracks mixed them up or lost one. Each clip now gets its own temporary track.
- A timeout, a lost grade, a refused track or a refused link during a move is now rolled back or reported, never "success".
  Clean-up removes clips from calls that failed late, and says so if anything is left. Errors name the backup timeline.
- The bridge skips a request whose caller has already given up, so "not running" really means nothing was done.
- `set_fades` keeps the fade you don't mention. `copy_grade`, `set_speed` and `normalize_audio` make a backup first.
- A move can't target a track that doesn't exist yet, and every tool checks its arguments against its schema first:
  misspelled options, negative fades or speeds and text for numbers are refused instead of ignored.
- Only a real `true` confirms. One unknown id stops an edit before it changes anything.
- Also: moves before the timeline start or onto a linked clip's track, missing sound in a placement, drop-frame Text+
  positions, track locks that were already on, captions at 24 and 60 fps, frozen clips in framing, torn audit lines,
  a user's clip in the "Claude Bridge" bin on 21.2, and `setup.sh` stopping before it copied the bridge.

## Framing tools (2026-12-22)

- `edit__review_framing` returns a picture of each clip as framed now, with a rule-of-thirds grid.
- `edit__fix_framing` puts a subject where it should be, levels a crooked line and tightens the shot, with the least zoom
  that leaves no black edges. It shows before and after pictures, then makes a backup and reads the result back.
- Refused: titles, compound clips, tilts over 15 degrees, and clips already using crop, flip, pitch, yaw or uneven zoom.
- `framing.py` holds the maths and pictures and needs only FFmpeg. The Lua bridge now also reports the scaling mode.
- Checked in real Resolve 21.1.0.17 free with marked 720p and 4K clips on a 1080p timeline: position, zoom and levelling
  both ways landed within 3 pixels of the maths at 1080p, with no black edges. Not checked: clips with a speed change,
  phone clips with rotation data, timelines that aren't 1080p, and other scaling modes.

## Bridge and batch safety (2026-12-21)

Each fix below has an isolated test. On Resolve 21.1.0.17 free (Windows), `tests/live_resolve.py` passed 23 of 23, last
run on 2026-12-22 on commit `e34c439`. These fixes were also checked live: batch preview (including audio markers) and
failed-batch report, mixed frame rates, three processes sharing the bridge, waiting for another client's slow request,
`export_frame` without drop frame, the lone marker, title `x`, and the preset list. **Fake Resolve only:** `export_frame`
on drop-frame timelines, a refused delete or failed rebuild during a move, a failed `SavePrefs`, and everything on 21.2.
The running bridge changes only after the new `resolve_bridge.lua` is copied (`setup.ps1` does it) and restarted.

- `edit__batch` without `confirm` really ran steps whose tool has no preview (`set_enabled`, `set_fades`, `set_audio`,
  `add_transition`, `add_markers`...), and a `confirm` inside a step was honoured. Previews no longer change anything.
- A batch step that raised an error hid which steps had been applied and the backup's name. Both are now reported.
- Move and trim reported success, leaving a duplicate, if Resolve refused to delete the original. They now check the
  timeline. If a rebuild also fails, the result names the backup and keeps the staged copies.
- `place_clips` measured clips in source frames, so it could miss an overlap when the clip's frame rate is lower than
  the timeline's.
- Two MCP clients could overwrite or delete each other's request. A file lock (`bridge.lock`) now makes them take turns.
  A waiting request gives up only after its own full timeout, normally 120 seconds.
- One failed `SavePrefs` ended the whole bridge on 21.1. Replies are now tried three times, then logged.
- A timeout says the edit may still finish. Edits that raise an error are now in the audit log.
- If a child server crashes, the call fails at once instead of after 30 minutes, and the next call restarts it. The
  failed request is never sent again.
- Non-English names were garbled when Python ran without `-X utf8`, which included every `legacy__` call.
- Silence at the very start of a file shifted all the detected intervals.
- A failed `export_srt` left an empty file that blocked the retry.
- `export_frame` returned the current frame when the playhead couldn't move to the requested time, and a black one for a
  time past the end of the timeline, which real Resolve accepts. Both are now errors.
- `detect_silence` reported "no silence" for a file with no audio. It is now an error.
- Text+ `x` alone was ignored, and `y` alone reset `x` to the centre. The axis you leave out is now kept.
- `list_markers` lost the frame number of a lone marker at frame 1; preset lists carried Resolve's internal `__flags`.
- The transcription tool said no model is downloaded automatically. `faster-whisper` downloads one on first use, so the
  description now says so.

## Stage-two audit (2026-11-11)

Found and fixed, each confirmed in a real Resolve 21.1 (free) on a scratch timeline:
- Move and trim deleted the clip first and re-added it, losing grade, transform, audio levels and fades, and a failed
  re-add could lose the clip. They now build the replacement on a temporary track, copy grade (`CopyGrades`),
  properties, fades, colour, flags and markers, verify, and only then remove the original. Linked audio/video moves
  with it and is relinked. Keyframes still can't be copied: the API has no way to read them.
- Speed-changed clips, Fusion clips, take clips, mixed frame rates and clips touching a transition are refused
  instead of being replaced with the wrong source range.
- Text+ captions were always 5 s long (the API can't resize titles) and drifted at 29.97/23.976 because the frame
  rate was rounded down. Captions now use upstream's nested-timeline route for exact frames and lengths; long lines
  are split and overlaps trimmed. Timecode maths is exact, including drop frame.
- Timeline reports counted transitions as overlaps and returned every gap; they are now compact with timecodes.
- Duplicating a timeline makes Resolve switch to the copy, sometimes after the script switched back. Timeline
  switching is now verified and retried, and every confirmed edit checks the timeline didn't change underneath it.
- The bridge path in the README didn't work when setup ran inside a sandboxed app; the bridge now also lives in
  `%USERPROFILE%\resolve-claude-bridge`, and the bridge can reload itself.

Added: previews before destructive edits, `edit__batch`, read caching with invalidation, `place_clips`,
`inspect_range`, `find_media`, native fades, transitions, speed, audio volume/pan, loudness normalization,
grade copy, batch markers, timeline export (OTIO/FCPXML/EDL/AAF/DRT), SRT export and file QC.
Not added because the API can't do it: keyframes, power windows, node creation, subtitle-track placement
(scripted subtitle import crashes Resolve 21), Fairlight effects and bus routing.

## Fixed
- `add_track` now uses an explicit branch. The previous Lua `and/or` idiom could call `AddTrack("video")` when adding an audio track returned false/nil.
- `append_clips` validates source ranges, track indexes, record positions and media type before calling Resolve.
- `AppendToTimeline` ranges are treated as half-open `[start_frame, end_frame)`. `end_frame` is exclusive; default full-clip end is the source frame count. This prevents one-frame trims/gaps from inclusive-bound assumptions.
- Lua JSON decoding now handles four-byte UTF-8 code points and UTF-16 surrogate pairs, and rejects malformed unicode/control escapes.
- Smoke tests now cover the exclusive end-frame behavior and invalid zero-length ranges.

## Added
- `probe_media`: ffprobe metadata inspection.
- `extract_audio`: WAV extraction for auditioning / downstream analysis.
- `detect_silence`: FFmpeg silence intervals (not automatic edit decisions).
- `transcribe_audio`: optional faster-whisper transcription with word timestamps.
- `make_contact_sheet`: contact-sheet image for visual shot review.

## Verification performed here
- Python syntax compilation passed.
- MCP tool registration reports 32 tools.
- FFmpeg integration smoke-tested against a generated sample: metadata probe, WAV extraction, silence detection and contact-sheet generation passed.
- Full Lua-to-Resolve smoke test was not run: `lupa` is not installed in this environment and DaVinci Resolve is not available here.
- No live timeline edit, Fairlight operation, color grade or render was performed.

## Still missing for a genuinely professional autonomous editor
This remains a safer Resolve bridge plus media-analysis helpers, not a complete AI editor. It still needs:
- a real audio audition/perception path (transcription and waveform statistics are not listening);
- take comparison and dialogue assembly logic;
- deeper Resolve/Fairlight operations verified against the installed Resolve version;
- title/subtitle and transition workflows;
- visual grading analysis and node-level grade execution;
- render playback review and iterative correction.

Do not claim the AI listened to a file unless an audio-capable model or human actually auditioned it.

## Unified integration (2026-11-11)
- Added `unified_server.py`: one MCP stdio gateway for the upstream 37-tool compound server, the original Lua bridge, and local media-analysis tools.
- Namespaced tool families (`resolve__`, `legacy__`, `media__`) to prevent collisions.
- Retained the legacy bridge as a fallback rather than mixing two timeline controllers silently.
- Added SHA-256 + model + language keyed transcription caching; source media remains read-only.
- Added Windows setup that pins the upstream repository revision, installs its dependencies without registering a second MCP, copies the Lua bridge with backup, and writes one `.mcp.json` entry.
- Gateway routing tested against fake MCP child processes. Live Resolve validation is still required.

## Editor upgrade (2026-11-11)
- Added `editor_tools.py`: `edit__` tools with pre-checks, read-back verification, rollback and an audit log. The result envelope idea comes from upstream.
- Gateway keeps running if the upstream engine is missing, hides upstream tools that cannot work on free Resolve, and sends agent instructions at startup.
- `delete_items` and `start_render` now need `confirm=true`.
- Setup registers the server itself and adds `-Lite`, `-Studio`, `-WithTranscription` and `-NoRegister`.
