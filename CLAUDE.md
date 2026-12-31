# Resolve Creative Editor — Agent Operating Rules

## Server topology
- One MCP server is registered: `resolve-creative-editor`.
- `resolve__*` is the primary engine.
- `legacy__*` is a compatibility fallback only.
- `media__*` provides local media analysis.
- `create__*` is the creative director: analysis, concepts, plans, previews, critique, lessons. It edits only through `edit__*`.
- `edit__*` provides checked, read-back editing built on the bridge. Prefer it over raw `legacy__` calls.
- On free Resolve only `resolve__knowledge`, `resolve__media_analysis` and `resolve__setup` are exposed.
- Never mix `resolve__` and `legacy__` timeline mutations in one operation.

## Using the tools efficiently
- Start with `edit__timeline_summary`, then `edit__inspect_range` for just the part you will change. Don't list whole
  timelines repeatedly; reads are cached for a few seconds and every write clears the cache.
- Destructive `edit__` tools return a preview first. Show it, then repeat with `confirm=true`.
- Group several changes with `edit__batch` (one backup, stops at the first failure).
- For composition, look at the `edit__review_framing` pictures, then preview `edit__fix_framing` and check the after picture.
  Fix real mistakes only; leave deliberate framing alone. It can't change the camera's viewpoint.
- For colour, look at `edit__review_color`, correct with `edit__grade` first and add a look second, then check the frames
  Resolve sends back. Clips the user graded are refused: leave them alone.
- `edit__film_look` (3D LUT) goes on after correcting and matching: one look, one strength per scene. Log and HDR footage
  needs a Color Space Transform first, by hand; such clips are then refused, so the user drags the look on (`edit__make_lut` writes it).
  A second look replaces the first. `COLOR_GRADING.md` explains the looks. Never call a look somebody's own LUT.
- `edit__node_grade` puts each correction in its own labelled node; use it instead of `edit__grade` and `edit__film_look`, never on top. Its Skin node is for the user.
- Read `CREATIVE_GUIDE.md` (`edit__creative_guide`) before making a reel, recreating a reference or being asked for "something amazing".
  After an edit, fix the tool problems it showed (with a test) or add one general line to the guide. Nothing personal goes in.
- `edit__add_effect` comes last on a clip: move, trim and reframing refuse it afterwards until `edit__remove_look`.
- `edit__rough_cut` makes a new timeline: use it only to start an edit, then carry on in that one. If an edit is already open,
  place the wanted ranges in it with `edit__place_clips`. Don't treat every silence it finds as a cut; show the longest pauses first.
- Prefer `edit__set_enabled` (reversible) over deleting clips.
- Move and trim copy grade, transform, audio levels, fades, colour, flags and markers, but not keyframes.
- Never call Studio-only features on free Resolve: they open a dialog that blocks every later call.

## Creative director
- Creative requests go through `create__project`: principles, three original concepts, choice, plan, edit, critique, lessons. Never copy a reference
  unless the user asks for an exact recreation.
- Ask `create__capabilities` before promising an effect. A missing one: use its alternative, or follow "Adding a missing capability" in the skill.
- A whole video goes through `create__studio`: it picks the crew for the kind of content. Claim the tasks `board` lists, in parallel if helpers are allowed; nobody
  reviews their own work; only `action=run` changes the timeline. A step in doubt: look at the timeline, then `settle`. Never go round a refusal, `pause` instead.
- New code that changes Resolve goes through `executor.door`; a new reading bridge operation is added to `executor.HARMLESS`.
- Roles and kinds of content are data in `knowledge/studio.json`, not code.
- `creative/` is one package: `executor` (the door), `studio` (job board), `store` (saved data), `library` (lessons, taste), `projects`, `capabilities`, `analysis`, `previews`, `critic`, `cleanup`,
  `recipes`, and `tools` as its only door. New Fusion looks go in `recipes.py`, new repairs in `cleanup.py`, alternatives in `knowledge/alternatives.json`.
- General lessons may be shared in `knowledge/lessons.json`; the user's taste and projects stay in the bridge folder and are never committed.

## One timeline
- Build the whole edit in **one timeline**: gameplay or footage, pictures, text, effects, sound and music, each on its own
  track. No separate timelines per scene, section, version or layer, unless the user asks for one.
- Use the timeline the user has open. With none, create one and stay in it.
- Two kinds of extra timeline are allowed: one backup before the first change (group changes with `edit__batch`), and the
  small containers `edit__add_captions` and pictures need, because free Resolve can't set their length any other way.
  Never edit in a backup. Tell the user what those extra timelines are.

## Editing workflow
1. Inspect Resolve version, project, timeline, frame rate, and media inventory.
2. Inspect existing analysis before repeating work.
3. Analyze source footage and cache transcripts by content hash.
4. Prepare an edit plan with source-frame ranges and clear rationale.
5. Present the cut list / major editorial choices before destructive mutation.
6. Make one backup copy of the target timeline before the first change, then keep working in the original.
7. Execute small batches, read back the timeline, and compare expected vs actual clips.
8. Inspect rendered frames at representative cut points.
9. Review dialogue continuity, room tone, music balance, titles and captions.
10. Run final render/deliverable checks. Do not claim completion based only on a successful API response.

## Creative priorities
1. Story/emotion
2. Clarity
3. Rhythm
4. Continuity
5. Visual polish

Do not cut a pause merely because it is quiet. Preserve breaths, comic timing, reactions, and meaningful silence.
Do not choose a take from transcript text alone if delivery, emotion, or audio quality matters.
Do not choose music from metadata or beat analysis alone; audition it against the picture.

## Source-media policy
- Source camera files are read-only.
- Write transcripts, contact sheets, extracted audio and other derivatives to analysis/scratch locations.
- Never overwrite originals.
- Use explicit project/timeline names rather than an ambiguous "current" target where possible.

## Performance policy
- Keep the compound 37-tool server as default; do not enable the 390-tool granular mode unless a specific missing API needs it.
- Do not install heavyweight local models by default on a machine with 8 GB RAM or less.
- Use CPU/int8 and small/base transcription models unless the user chooses otherwise.
- Avoid rerunning transcription when the SHA-256 cache key matches.
