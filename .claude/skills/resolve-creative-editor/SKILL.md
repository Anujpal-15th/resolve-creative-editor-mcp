---
name: resolve-creative-editor
description: Use when the user wants anything done in DaVinci Resolve - cutting, trimming or moving clips, a reel or rough cut, recreating a reference video, colour grading, film looks or LUTs, framing, effects, titles, captions, transitions, audio levels or checking a render - when they want ideas, a creative direction or a film from raw footage, a reference studied, music or shots chosen, or an edit reviewed - or when the Resolve bridge isn't running or an edit__ or legacy__ call fails.
---

# Editing in DaVinci Resolve

Look first, change a little, look again. A call that returns success is not proof: the read-back and the frames are.

**Edit in one timeline.** Footage, pictures, text, effects, sound and music all go on tracks of the timeline the user has open;
no separate timelines for scenes, sections or versions unless the user asks. The only extras are one backup, and the small
containers Resolve needs for captions and pictures: say what they are.

## Connect
Start with `edit__timeline_summary`. If the bridge isn't running, ask the user to open their project, then
**Workspace > Console > Lua**, paste one line and press Enter (again each time Resolve opens):

- 21.2 and newer: `fusion:RunScript(os.getenv("USERPROFILE").."\\resolve-claude-bridge\\resolve_bridge.lua")`
- 21.1 and older: `dofile(os.getenv("USERPROFILE").."\\resolve-claude-bridge\\resolve_bridge.lua")`

Still failing? `edit__doctor` says what is missing. No `edit__` tools at all? If they worked before,
ask the user to start a new session: the client dropped the connection. If they never did, the server isn't registered or its path is wrong: see the project README.

## Pick the tool
| Job | Tool |
|---|---|
| Item ids, speed, fades, whether a clip has an effect | `edit__inspect_range`, `details=true`; take start and end from the summary |
| Is a clip graded? | `edit__review_color` |
| What was done here earlier, with which settings | `edit__audit_log` (raise `limit`) |
| Open another project | `legacy__list_projects`, then `legacy__open_project` when the user asks for it (it saves the open one first) |
| Start from a folder | `media__make_contact_sheet` per file, `legacy__import_media`, `legacy__create_timeline`, `edit__place_clips` |
| Cut | `edit__trim_item`, `edit__move_item`; pauses: `edit__rough_cut` (makes a new timeline, so only to start an edit; in an open edit use `edit__place_clips` with the ranges to keep) |
| Hide a clip | `edit__set_enabled` (reversible; prefer it to deleting) |
| Replace a shot | Put the new one on the track above with `edit__place_clips` (no such track? `legacy__add_track` first), then disable the old one |
| Turn a clip filmed sideways | `legacy__set_item_properties`: `RotationAngle` 90 or -90, then `ZoomX` and `ZoomY` until it fills the frame (1.78 for 9:16 footage in a 16:9 timeline) |
| Darken a background under text or pictures | Put it on track 1 and lower its `Opacity` with `legacy__set_item_properties` |
| Sound, transitions | `edit__set_audio`, `edit__normalize_audio`, `edit__set_fades`, `edit__add_transition` |
| Framing | `edit__review_framing`, then `edit__fix_framing` |
| Colour | `edit__review_color`, `edit__grade` (`match_to` matches a neighbour), then `edit__film_look` |
| Colour the user wants to adjust node by node | `edit__node_grade`, instead of those two; says what to do if the template still is missing |
| Movement, effects | `edit__add_effect`; take off with `edit__remove_look` |
| Text on the picture | `edit__add_captions` |
| Real subtitle track | `edit__export_srt`; the user imports it: File > Import > Subtitle |
| See a frame | `legacy__export_frame` |
| Render, when asked | `legacy__list_render_presets`, `legacy__queue_render`, `legacy__start_render`; repeat `legacy__render_status` until the job is complete, then `edit__qc_file` |
| Several changes | `edit__batch` |

## Creative work: be the director
For a reel, a film from raw footage, a reference to learn from or "something good", don't wait for instructions. `create__project` keeps every decision,
so work can stop and continue. An exact recreation, or one named change ("trim this clip"), skips this section.

1. **start** with the brief. It returns lessons that fit, the user's taste and what this computer can do. Obey rejected choices.
2. **Look:** `create__analyze` on the reference, `create__choose_assets` on footage (roles) and music (energy curve). Judge the sheets yourself.
3. **blueprint:** eight aspects, each with what is there, why it works, and the principle. List what may not be copied.
4. **concepts:** three that differ in story, feeling and opening. Show them with your pick. **choose** with `chosen_by_user=true` only if the user picked;
   if they said "you decide", decide and say why.
5. Unsure which way? `create__previews` with 2-4 real alternatives.
6. Open the timeline, or import the clips and create one, **before** planning. **plan:** `edit__` steps, each with a purpose, `needs` (abilities) and a `fallback`. Cut to the music's changes and phrases before any effect.
   Then **run** (preview) and, after a yes, **run** with `confirm=true`. It makes the one backup itself (no `edit__snapshot_timeline`), stops at a failure and continues from there.
7. Export a small file when the user agrees to a render, `create__critique` it, answer its story questions, fix, look again.
8. **finish** with lessons; ask what they liked, and save it with `create__library action=feedback`.

| Job | Tool |
|---|---|
| Is this possible here, and how | `create__capabilities action=need` **before** promising it |
| Title, lower third, spotlight, hide a name, dust, bloom, light sweep, blur around a subject (`follow_window`), blurred bars beside an upright clip (`soft_background`) | `create__recipes`, then `edit__apply_recipe` with the settings in `controls`; record how it looked with `worked` |
| Grain, hiss, shake, wandering frame rate | `create__clean_clip` on the source file (path: `legacy__list_media`): preview first. Then `legacy__import_media` the new file and replace the shot with it, same source frames |
| Font for a mood, sound for a moment | `create__choose_assets` |

"Registered" means Resolve has the tool, not that a result was seen. "Unknown" means Resolve wasn't there to ask.

### A whole video: the studio
Use `create__studio` when a video needs several crafts; for one change or a short edit, the steps above are enough. Do the plan and concepts as above, but hand changes in here.

1. **open** with the brief and footage. Tell the user which kind it took and why.
2. **board** lists what can be claimed now. **claim** each under its own worker name and follow the brief it returns. Allowed to use helpers? Give each one a task and its brief; helpers never run changes.
3. **submit** a report with timecodes and the wanted `changes`. Take clip ids from the timeline as it is now: after a cut has run, they are new.
4. **review** as somebody who didn't make it: look at the evidence, then `good` or `again` with the reason.
5. **run** shows the changes; after a yes, `confirm=true`. Later tasks open once their cut has run.
6. `quality` answers every question with a time or a number. Export a small file for it if the user agrees to a render.
7. **finish** with lessons. **pause** whenever the user wants to edit by hand or with other tools.

"Is working on this timeline" means a production holds it: hand the change in, or `pause`. "In doubt" means look first, then `settle`.

### Adding a missing capability
When `need` says `gap` and no simpler idea serves the story as well:
1. **Record** it: `create__capabilities action=gap` with the project and step.
2. **Build** the smallest original solution: a recipe in `creative/recipes.py`, a filter in `creative/cleanup.py`, or a bridge operation. Reuse code only under a licence
   compatible with MIT and name it in `THIRD_PARTY_NOTICES.md`. Never unlock, imitate a licence for, or work around Studio features. Ask before installing anything.
3. **Test** it: an automated test that fails without it, then real pictures from Resolve in a test project. Not live-tested? Write that down.
4. **Share** it only if this folder is the user's own repository and they agreed: a branch, tests, a pull request; never straight to `main`, never footage or names.
5. **Close** it: `action=solved` with the test as evidence, then `create__project action=run` continues the edit. New code needs a new session of the server first.
If it can't be built well in reasonable time, say so and use the fallback. An honest simpler edit beats a broken effect.

## Order of work
1. **Ask once** for what you can't see: which story or day, length, wide or vertical, which clips. Then start.
2. **Reel, reference or "something amazing":** read `edit__creative_guide` before choosing shots (it works without Resolve).
3. **Show the plan** (cut list or main choices), then keep a copy with `edit__snapshot_timeline`.
4. **Cut, framing, colour, one look, effects**, in that order. Finish cutting before you colour: after a move or trim
   the grade is still there, but the tools treat it as the user's and won't change or remove it.
5. **Preview, get a yes, then `confirm=true`.** One yes to the plan covers every step in it; ask again only if a preview
   shows something the plan didn't. If the user said not to ask, show it and continue. Tools without `confirm` act at once.
6. **Look** at the frame on each cut, just after it, and wherever layers overlap. Fix and look again.
7. **Finish:** `edit__timeline_summary` for gaps and overlaps, then `legacy__save_project`.

## What catches people out
| Situation | Do this |
|---|---|
| Trim or move leaves a gap | Nothing ripples. Move the later clips, or tell the user |
| Clip has an effect and needs trimming, moving or reframing | Find its settings in `edit__audit_log` (anything not listed was the default, or was changed by hand and will be lost); `edit__remove_look` with `what="effect"`; change it; add the effect again. The grade stays |
| Clip ids after a move or trim | They change. Inspect again |
| `box` effect | The clip must sit on a track **above** the shot it covers (`legacy__add_track` if there is none). `at` counts from that clip's first frame |
| Clip the user graded | Leave it alone. `edit__grade` and `edit__film_look` refuse it, but `edit__copy_grade` would overwrite it |
| Flat, grey log or HDR footage | Not detected, so look for it. The user adds a Color Space Transform by hand; after that `edit__grade` and `edit__film_look` refuse the clip, so write the look with `edit__make_lut` for them to drag on |
| "Same colours as before" | Find the old look and strength in `edit__audit_log`, balance the new shot by eye against its neighbours, then add that look. Old correction numbers rarely fit new footage |
| Call timed out | It may still finish. Inspect the timeline first, even if the user is in a hurry |
| Resolve stops answering or refuses every edit | Probably a message box open in Resolve. Ask the user to close it, then try the bridge line again |
| Every change is slow on a busy timeline | Resolve redraws the frame under the playhead each time. Park it on a simple frame with `legacy__goto_timecode` first |
| The same picture comes back for different timecodes | Resolve is on the Deliver page or behind. Ask the user to open the Edit page, then export the frame again |
| Subtitles for a trimmed clip | Times follow the source file, not the cut. Transcribe the finished audio, or pass corrected `segments` |
| Power windows, tracking, your own keyframes | `edit__apply_recipe` spotlight or follow_window covers simple cases. Exact tracking and Color page windows: give the user the steps |
| `create__project` step is `unknown` | Resolve stopped answering in the middle. Look at the timeline, then set the step to `done` or `pending`. Never just run it again |

## Limits
- Source footage is read-only. Delete clips or timelines only when the user named them.
- You can't hear audio or watch playback. Say so, and ask the user to play it once.

## Report
What changed and at which timecodes, where the backup is, what you checked, and what you didn't.
