# Resolve Creative Editor

Edit video in **DaVinci Resolve** by talking to Claude. It works on your real project: it places and trims clips,
moves them without losing their grade, adds transitions, fades, captions and markers, sets audio levels, checks your
render, and shows you a preview before anything destructive. Give it raw footage or a reference and it works as a creative
director: it finds out why things work, proposes three original ideas, makes the edit, criticises it and remembers what it learned.

It works with the **free version** of Resolve and with **Studio**, through
[MCP](https://modelcontextprotocol.io), so it plugs into Claude Code, Claude Desktop and other MCP clients.

> **Tested on:** Windows 11 with DaVinci Resolve **21.1.0.17 free**. Studio, macOS and Linux have not been tested
> by this project. See the [compatibility matrix](#what-works) for exactly what was checked in real Resolve.

## Which version of Resolve do you have?

| | Resolve **free** | Resolve **Studio** |
|---|---|---|
| Main tools | `create__` (10), `edit__` (35), `legacy__` (31), `media__` (5) | the same, plus all 37 `resolve__` tools |
| One-time Resolve setting | None | Preferences > General > External scripting using > **Local** |
| Each time you open Resolve | Run one line in the Console ([step 3](#3-start-the-bridge)) | Nothing for `resolve__`; the line for `edit__` |

Blackmagic limits outside control of Resolve to Studio. On free, the server detects this and shows only the three
`resolve__` tools that work without it (`knowledge`, `media_analysis`, `setup`).

## What you need

- [DaVinci Resolve](https://www.blackmagicdesign.com/products/davinciresolve) 21.1 or newer (transitions, fades,
  speed and normalization need 21.1)
- [Python 3.10 or newer](https://www.python.org/downloads/), available as `python`
- [Git](https://git-scm.com/downloads)
- [FFmpeg](https://ffmpeg.org/download.html) on your PATH (for `media__`, audio markers and file QC)
- [Claude Code](https://claude.com/claude-code) or another MCP client

## Install (Windows)

### 1. Download

Open a normal PowerShell window (not one inside another app) where you want to keep the project:

```powershell
git clone https://github.com/Anujpal-15th/resolve-creative-editor-mcp.git Resolve-Creative-Editor
cd Resolve-Creative-Editor
```

### 2. Run setup

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\setup.ps1
```

Setup downloads the upstream engine at a pinned commit into `vendor\`, copies `resolve_bridge.lua` into Resolve's
scripts folder and into `%USERPROFILE%\resolve-claude-bridge`, registers the server with Claude Code if it's
installed, and finishes with a health check. Until you start the bridge, that check says `bridge: not running`.

| Option | Use it when |
|---|---|
| `.\setup.ps1 -Lite` | Free Resolve and you want a small, quick install without the upstream engine |
| `.\setup.ps1 -Studio` | You have Studio |
| `.\setup.ps1 -WithTranscription` | You want captions from speech (installs `faster-whisper`, which downloads a model on first use) |
| `.\setup.ps1 -NoRegister` | You'd rather register the server yourself |

**Claude Desktop** or other clients: add this to the MCP config (Settings > Developer > Edit Config), with your path:

```json
{
  "mcpServers": {
    "resolve-creative-editor": {
      "command": "python",
      "args": ["-X", "utf8", "C:\\path\\to\\Resolve-Creative-Editor\\unified_server.py"]
    }
  }
}
```

Register only this one server, and remove any other Resolve MCP server so two tools don't edit the same timeline.
Restart your client after setup.

**ChatGPT:** not tested with this project. This server speaks MCP over local stdio only, while OpenAI's
[custom MCP guide](https://developers.openai.com/api/docs/guides/custom-mcp-server) lists SSE and streaming HTTP for
ChatGPT on the web, so you can't add it there directly. OpenAI documents a
[Secure MCP Tunnel](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels) that can forward to a stdio
command, but that would let a remote service edit your project, and this project doesn't set it up.

### 3. Start the bridge

Do this **each time you open Resolve**:

1. Open a project in Resolve.
2. Open **Workspace > Console** and choose the **Lua** tab.
3. Paste the line for your Resolve version and press Enter.

Resolve 21.2 and newer (`dofile` and `loadfile` were removed from the free edition's Lua):

```lua
fusion:RunScript(os.getenv("USERPROFILE").."\\resolve-claude-bridge\\resolve_bridge.lua")
```

Resolve 21.1 and older:

```lua
dofile(os.getenv("USERPROFILE").."\\resolve-claude-bridge\\resolve_bridge.lua")
```

You should see `resolve_bridge: running`. Leave Resolve open. Running the line again restarts the bridge.

On 21.2 and newer the bridge also adds a **Claude Bridge** bin with a 16×16 `bridge_token.png` clip to the open
project. Replies travel through that clip's Comments metadata, because 21.2 has no other way to write a file.
Leave the bin in place while you work; it is skipped by the media tools and you can delete it afterwards.

### 4. Try it

Ask Claude **"Give me a timeline summary."** If it lists your timeline's tracks, you're connected.

## What to ask for

- "Summarize this timeline and list any gaps."
- "Show me what's between 01:00:20:00 and 01:00:30:00, with clip settings."
- "Move the clip at 01:00:42:10 to 01:01:05:00." (you'll see a preview first)
- "Trim 10 frames off the start of that clip."
- "Add a 12-frame cross dissolve at the end of the second clip."
- "Fade the music out over 2 seconds and turn it down 6 dB."
- "Normalize the dialogue clips to YouTube loudness."
- "Match the colours of these shots and warm them up a little." (before and after pictures first)
- "Slowly push in on my face in this clip, with a soft vignette."
- "Make a rough cut of interview.mp4 without the long pauses." (a new timeline; yours stays as it is)
- "Check the framing of my timeline and fix the bad shots." (you'll see before and after pictures first)
- "Correct my clips and give them a golden film look." or "Make a LUT from these photos of mine."
- "Here is a reel I like. Don't copy it: find out why it works and give me three ideas for my own footage."
- "Make a film from this folder. You decide the direction." (it shows its plan before editing)
- "Watch my export like a strict editor. What is weak?"
- "This clip is grainy and shaky. Fix it without Studio." (a new file; yours stays)
- "Remember that I don't like glitch effects."
- "Add captions from interview.mp4." (needs `-WithTranscription`)
- "Put markers on the beats of song.wav."
- "Export the timeline as OTIO" or "Check my render D:\Exports\final.mp4 for loudness and black frames."

Claude makes a backup copy of the timeline before every move or trim, and asks before anything destructive.

### The skill

[`SKILL.md`](.claude/skills/resolve-creative-editor/SKILL.md) teaches Claude how to work with these tools: connecting, which
tool to use, the order of an edit and what to check. Claude Code loads it by itself inside this folder. To use it in every
folder, copy it once, from the project folder:

```powershell
Copy-Item .claude\skills\resolve-creative-editor "$env:USERPROFILE\.claude\skills\resolve-creative-editor" -Recurse
```

## The creative director

`create__` tools think and remember; every change to your timeline still goes through `edit__`, with its previews, backup and checks.

| Tool | What it does |
|---|---|
| `create__project` | Brief, principles of a reference, three different original concepts, your choice, a plan with a reason for each step, the edit, lessons. Saved, so it continues after a failure |
| `create__library` | Lessons from every edit, searched before the next one. Your likes and dislikes are kept apart and never shared |
| `create__capabilities` | What your Resolve, fonts, LUTs, FFmpeg and computer can do, and a practical way round Studio-only features |
| `create__analyze` | A reference: shots, pace, camera, light, colour, cuts against the music. A song: tempo, sections, changes, phrases, places where a cut has a reason |
| `create__choose_assets` | Ranks footage for each role in the story, songs for an energy curve, sound effects and fonts |
| `create__previews` | Two to four rough versions with different approaches, small and quick, outside Resolve |
| `create__critique` | Weak openings, even rhythm, jump cuts, cuts off the music, dark or soft shots, too many effects, loudness |
| `create__clean_clip` | Less grain, less hiss, less shake or a steady frame rate, in a new file |
| `create__recipes` | Fusion recipes for `edit__apply_recipe`: spotlight, moving window, bloom, duotone, light sweep, dust, title, lower third, soft background |

### The studio

For a whole video, `create__studio` runs a production like a small team: production manager, creative director, media analyst, story writer, video
editor, music director, sound designer, Fusion artist, colorist, capability engineer and quality reviewer.

- **The work fits the content.** It reads the brief and the shape of your footage and picks gaming, reel, story, documentary or general. Each has its own tasks, order,
  techniques and questions for the final review. "Gameplay highlights as a reel" takes from both. The guess comes with its reasons, and you can overrule it.
- **Side by side where possible.** The board says which tasks don't depend on each other. On a small computer (under 12 GB of memory) at most three run at once, and only one that
  works through whole files.
- **One way to the timeline.** Specialists hand in reports and wanted changes. After somebody else has reviewed them, `action=run` previews them and then makes them, with one
  backup. Meanwhile other tools can't change that timeline, until `action=pause` or `finish`. On Studio, `resolve__` changes then need the bridge running, so the timeline can be checked.
- **Nothing twice.** A step that never reached Resolve is tried once more. One that may be half done stops the work until somebody has looked (`action=settle`).
- **Reviews.** The final reviewer answers every question with evidence; a failed one goes back to whoever can repair it. After three failures you are asked.
- **Any assistant.** The studio calls no AI model itself. One assistant can play every part, or several can claim tasks. It can't make your assistant start helpers.
- **Your own kinds and roles:** put them in `studio.json` in the bridge folder, in the form of [`knowledge/studio.json`](knowledge/studio.json).

It can't judge taste, and it can't know whether two names on the board are really two different reviewers.

Know the limits of all of this: it measures sound but can't hear, its camera-movement words are estimates, its score counts technical faults only, and
noise removal uses FFmpeg, not Studio's tools. Everything it remembers is in `creative.db` in the bridge folder on your computer.

## What works

**Live-tested** means it ran against real DaVinci Resolve 21.1.0.17 free on Windows (`tests/live_resolve.py`, 23
checks, all passing on 2026-12-22). Framing, colour, effects and rough cuts were checked live by
hand instead, in a test project. [PATCH_NOTES.md](PATCH_NOTES.md) says which newer fixes were checked live.
**Automated** means it is covered by tests with a fake Resolve, which prove the logic but not
Resolve's behaviour.

| Area | Tool | Free 21.1 | Studio |
|---|---|---|---|
| Inspect | `edit__timeline_summary`, `edit__inspect_range`, `edit__find_media` | Live-tested | Not tested |
| Backup | `edit__snapshot_timeline` | Live-tested | Not tested |
| Place clips | `edit__place_clips` (refuses overwrites) | Live-tested | Not tested |
| Move, trim | `edit__move_item`, `edit__trim_item` (keeps grade, transform, audio level, fades, colour, flags, markers, link) | Live-tested | Not tested |
| Disable | `edit__set_enabled` | Live-tested | Not tested |
| Fades | `edit__set_fades` | Live-tested | Not tested |
| Transitions | `edit__add_transition` | Native call live-tested (Cross Dissolve) | Upstream-tested |
| Audio level, pan | `edit__set_audio` | Live-tested (volume) | Not tested |
| Loudness | `edit__normalize_audio` (measured with FFmpeg, set as clip volume) | Live-tested | Upstream-tested |
| Speed | `edit__set_speed` | Native call live-tested | Upstream-tested |
| Grade | `edit__copy_grade`, `legacy__set_grade`, `legacy__set_lut` | Grade copy live-tested inside move | Not tested |
| Framing | `edit__review_framing`, `edit__fix_framing` (zoom, position, level horizon) | Live-tested (720p and 4K clips, 1080p timeline) | Not tested |
| Colour | `edit__review_color`, `edit__grade`, `edit__remove_look` (CDL in a new colour version) | Live-tested | Not tested |
| One node per correction | `edit__node_grade` ([needs a still you make once](COLOR_GRADING.md)) | Live-tested | Not tested |
| Film looks, LUTs | `edit__film_look`, `edit__make_lut` (thirteen looks, or one learned from your pictures; [guide](COLOR_GRADING.md)) | Live-tested | Not tested |
| Movement, effects | `edit__add_effect` (push, pan, punch, shake, vignette, blur, box, flash, zoom blur, glitch, halftone, glow, grain through Fusion) | Movement and vignette live-tested; the new effects through the bridge only | Not tested |
| Fusion recipes | `edit__apply_recipe` | Title, lower third, spotlight, light sweep and the hiding blur live-tested. **Dust doesn't show in real Resolve yet** | Not tested |
| Creative director | `create__*` | Files: tested with real FFmpeg. Running a plan live-tested | Not tested |
| Studio | `create__studio`, one executor for all changes | One short reel live-tested from brief to finish; several helpers at once: **automated only** | Automated only |
| Rough cut | `edit__rough_cut` (silences, scene changes or your ranges) | Live-tested | Not tested |
| Markers | `edit__add_markers`, `edit__add_audio_markers` | Live-tested | Not tested |
| Captions | `edit__add_captions` (exact length Text+ cards) | Live-tested | Not tested |
| Subtitles | `edit__export_srt`, then File > Import > Subtitle | SRT file tested; import is manual | Same |
| Export | `edit__export_timeline` | OTIO live-tested; others not | Not tested |
| Render | `legacy__queue_render`, `legacy__start_render` (needs confirm) | Live-tested earlier | Not tested |
| Final check | `edit__qc_file` (LUFS, true peak, black, frozen, silence) | Tested on local files | Same |
| Media analysis | `media__*`, `resolve__media_analysis` | Tested on local files | Same |
| Editing guidance | `resolve__knowledge` | Works offline | Same |
| Full Resolve API | 34 other `resolve__` tools | Not available on free | Not tested by this project |

### Not possible through Resolve's scripting

- **Changing the camera angle:** framing fixes crop, move and rotate the picture you filmed. They can't show another
  viewpoint, and each clip gets one fixed framing, so they can't follow someone walking.
- **Keyframes:** they can't be read, so a moved or trimmed clip loses them. Animated clips are better moved by hand.
- **Trimming in place:** free 21.1 has no `SetStart`/`SetEnd`, so move and trim rebuild the clip as described above.
- **Power windows, qualifiers, adding or naming nodes, reading a grade's values:** `edit__node_grade` brings its nodes in from a still. All colour tools change the
  whole picture on ungraded clips; do the rest by hand. [How to grade](COLOR_GRADING.md) explains it.
- **Log and HDR footage:** the looks expect Rec.709, so add a Color Space Transform to such clips by hand. `edit__grade` and
  `edit__film_look` then leave the clip alone, because they can't tell your transform from a grade: add the look by hand too, from
  *LUTs > Creative Editor* (`edit__make_lut` puts it there).
- **Subtitle tracks:** importing subtitles by script can crash Resolve 21, so you import the SRT yourself.
- **Fairlight effects and bus routing:** only clip volume, pan, fades and normalization are reachable.
- **Hearing audio:** Claude measures loudness, silence and beats but can't listen. Listen before final cuts.

## Safety

- Destructive `edit__` tools return a **preview** first and need `confirm=true` to run.
- Moves and trims make a **backup timeline**, build the replacement before removing the original, and put the clip
  back with its settings if anything fails.
- Every result says whether Resolve's read-back matched (`verification: passed`) or not.
- `legacy__delete_items` and `legacy__start_render` need `confirm=true`.
- Every change is logged in `%USERPROFILE%\resolve-claude-bridge\audit.jsonl` (`edit__audit_log`).
- `edit__batch` previews a step only if its tool has a preview. Other steps are listed with their arguments, not run.
- Several clients can share one bridge: requests wait their turn, so they can't overwrite each other. That protects
  single requests, not whole edits, so don't edit one timeline from two chats at once.
- Studio-only features are never called on free, because they open a dialog that blocks Resolve.
- **Keep `%USERPROFILE%\resolve-claude-bridge` private.** MCP clients can only ask for listed operations, but Resolve
  runs the Lua files in that folder, so anyone who can write there can run code in Resolve. Don't share or sync it.

## Recovery

| Situation | What to do |
|---|---|
| An edit went wrong | Press Ctrl+Z in Resolve, or open the `... before edit <time>` timeline Claude made |
| Too many backup timelines | Delete the old `before edit` timelines in the Media Pool |
| Captions need different text | Edit the caption timeline in the `Captions (Resolve Creative Editor)` bin; it updates on the timeline |
| Resolve stopped answering, or refuses every edit | A message box is open in Resolve, such as "GPU memory is full". Close it; if it was about GPU memory, restart Resolve and then the bridge (step 3) |
| Roll back this project | `git checkout <older commit>` in the project folder, then run `.\setup.ps1` again |

## Troubleshooting

| Problem | Fix |
|---|---|
| `Bridge not running` | Repeat [step 3](#3-start-the-bridge). The bridge stops when Resolve closes. If it is running, the PC may be too busy (Resolve still loading a project): wait and try again. |
| `Another session is using the Resolve bridge` | Another MCP client is mid-request. Wait for it, or close that client. |
| `Resolve did not answer ... may still finish it` | Look at the timeline before retrying, or the edit may happen twice. |
| `SCRIPTING_UNAVAILABLE` from `resolve__` tools | On free, use `edit__` tools. On Studio, set External scripting to Local and restart Resolve. |
| `resolve_bridge` does nothing from the Scripts menu | Use the Console line in step 3. |
| `dofile` says the file isn't found | Run `.\setup.ps1` again from a normal PowerShell window. |
| `attempt to call global 'dofile' (a nil value)` | You are on Resolve 21.2 or newer. Use the `fusion:RunScript(...)` line in step 3. |
| `reply failed: no project is open in Resolve` | Open a project; on 21.2+ replies need the project's **Claude Bridge** bin. |
| `Run setup.ps1 first` | Run `python unified_server.py --doctor`; all `_exists` values should be `true`. |
| `ffprobe was not found` | Install FFmpeg, add it to PATH, restart your client. |
| A move or trim is refused | Read the reason: speed changes, Fusion clips, transitions and mixed frame rates are refused on purpose. |
| New tools don't appear | Restart your MCP client. |

## How it works

```
Claude ──> unified_server.py ─┬─> resolve__  upstream engine ──────────────> Resolve Studio
                              ├─> legacy__   mcp_server.py ──┐
                              ├─> create__   creative/ (plans, studio) ──> edit__
                              ├─> edit__     editor_tools.py ─┴─ files ──> resolve_bridge.lua (inside Resolve)
                              └─> media__    FFmpeg / faster-whisper on your files
```

Free Resolve only runs scripts from inside the app, so `resolve_bridge.lua` runs in Resolve's Console and carries
out a fixed list of operations (there is no "run any code" tool). Requests travel as `request.lua` in
`%USERPROFILE%\resolve-claude-bridge`; Resolve's Lua can't write files, so replies come back through Resolve's own
`Fusion.prefs` (21.1 and older) or `reply.csv` (21.2 and newer). No network port is opened. `edit__` tools combine bridge calls with checks, previews and read-back.

Optional environment variables: `RESOLVE_MCP_REPO`, `RESOLVE_MCP_PYTHON`, `RESOLVE_MCP_SERVER`, `RESOLVE_BRIDGE_DIR`,
`RCE_UPSTREAM_TOOLS` (`auto`, `all` or `offline`), `FFMPEG`, `FFPROBE`.

## Tests

**Automated** (no Resolve needed):

```powershell
python -m pip install lupa
python -m unittest discover -s tests -v
python tests/smoke.py
```

`tests/test_creative.py` checks the creative modules on made-up films and songs, and one whole project from reference to lessons.
`tests/test_studio.py` checks the job board, and that changes reach the timeline once, in order, and only through the executor.
The others run every `edit__` and `legacy__` tool through the real Lua bridge and a fake Resolve, over both the 21.1 and
21.2 reply paths, and the `media__` tools on small files made with FFmpeg. Tests that need `lupa` or FFmpeg are skipped
if it's missing. Transcription uses a fake model. A pass shows our code is consistent, not that Resolve agrees.

**Live** (needs Resolve open with a project and the bridge running; works only on a new `_RCE_LIVE_` scratch
timeline, checks your current timeline is unchanged, then deletes the scratch timeline):

```powershell
python tests/live_resolve.py
```

## Credits and license

MIT licensed, see [LICENSE](LICENSE). The upstream engine is
[samuelgursky/davinci-resolve-mcp](https://github.com/samuelgursky/davinci-resolve-mcp) (MIT), downloaded by setup
at a pinned commit and left unmodified. The result-envelope design, the nested-timeline title route and the Resolve
21.1 API notes come from that project. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Optional
`faster-whisper` is MIT; FFmpeg is LGPL/GPL and is used as a separate program, not bundled. DaVinci Resolve is a
trademark of Blackmagic Design; this project is not affiliated with them.
