---
name: resolve-creative-editor
description: Edit video in DaVinci Resolve (free or Studio) through the resolve-creative-editor MCP server. Use when the user asks to cut, trim or move clips, make a reel or rough cut, recreate a reference video, grade colour or add a film look or LUT, fix framing, add effects, titles, captions, transitions or markers, set audio levels, or check a render in DaVinci Resolve.
---

# Editing in DaVinci Resolve

Needs the `resolve-creative-editor` MCP server and, for `edit__` and `legacy__` tools, its bridge running inside Resolve.

## 1. Connect
Call `edit__timeline_summary`. If it says the bridge isn't running, ask the user to open their project, go to
**Workspace > Console > Lua**, paste the line for their version and press Enter. It is needed again each time Resolve opens.

- Resolve 21.2 and newer: `fusion:RunScript(os.getenv("USERPROFILE").."\\resolve-claude-bridge\\resolve_bridge.lua")`
- Resolve 21.1 and older: `dofile(os.getenv("USERPROFILE").."\\resolve-claude-bridge\\resolve_bridge.lua")`

If the tools themselves are missing, the server isn't registered or its path is wrong: see the project's README.

## 2. Choose the tools
| Job | Tools |
|---|---|
| Look | `edit__timeline_summary`, `edit__inspect_range`, `edit__find_media` |
| Place and cut | `edit__place_clips`, `edit__move_item`, `edit__trim_item`, `edit__rough_cut`, `edit__set_speed` |
| Framing | `edit__review_framing`, then `edit__fix_framing` |
| Colour | `edit__review_color`, then `edit__grade`, then `edit__film_look` (or `edit__make_lut`) |
| Movement and effects | `edit__add_effect`; `edit__remove_look` undoes it |
| Finish | `edit__add_transition`, `edit__set_fades`, `edit__set_audio`, `edit__add_captions` |
| Check | `edit__qc_file` on a finished render |

Prefer `edit__` over `legacy__`. `resolve__` timeline tools need Studio; never mix them with `legacy__` in one operation.

## 3. Edit
1. **Read `edit__creative_guide` first** for a reel, a reference to recreate, or "something amazing".
2. Ask which story, place or day the video is about if it isn't clear. Look through the footage before choosing shots.
3. Show the cut list or main choices before changing the user's timeline, and keep a copy with `edit__snapshot_timeline`.
4. Work in this order: cut, framing, correct colour, one look, effects. After an effect, move, trim and reframing are
   refused until `edit__remove_look`.
5. Destructive tools preview first. Show the preview, then repeat with `confirm=true`. Group changes with `edit__batch`.
6. Look at the returned frames: on each cut, just after it, and wherever layers overlap. Fix what is wrong and look again.
7. Read the timeline back for gaps and wrong lengths, then save with `legacy__save_project`.

## Rules
- Source footage is read-only. Never delete clips or timelines without asking; `edit__set_enabled` hides a clip reversibly.
- Leave clips the user graded alone.
- Render only when asked. Many people export themselves.
- You can't hear audio or watch playback in real time. Say so, and ask the user to play it once.
- Never call Studio-only features on free Resolve: the dialog they open blocks every later call.
- If a call times out, look at the timeline before retrying, or the edit may happen twice.
- "Done" means the read-back and the frames were checked, not that a call returned success.

## After an edit
Tell the user what changed, where it is and what wasn't checked. When working in this project's repository, turn a mistake
into a fix with a test, or one general line in `CREATIVE_GUIDE.md`. Never add footage, names, folders or anything personal.
