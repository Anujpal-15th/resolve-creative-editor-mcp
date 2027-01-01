"""The create__ tools: one door to the creative modules. Editing itself stays with edit__, so previews, backups and checks are the same."""
import contextlib
import hashlib
import json
import time

import editor_tools as E
import mcp_server as M

from . import analysis, capabilities, cleanup, critic, executor, library, previews, projects, recipes, store, studio

S, N, I, B = {"type": "string"}, {"type": "number"}, {"type": "integer"}, {"type": "boolean"}
O, LIST = {"type": "object"}, {"type": "array", "items": S}


def P(about, kind=S):
    return {**kind, "description": about}


def T(name, about, props, req=()):
    return {"name": name, "description": about, "inputSchema": {"type": "object", "properties": props, "required": list(req)}}


TOOLS = [
    T("project", "The creative director's notebook; everything is saved. Order: start (brief, footage, optional reference; returns fitting lessons, the user's taste and what this "
      "computer can do) -> blueprint (why it works, as principles) -> concepts (3 different original ideas) -> choose -> plan (edit__ steps, each with a purpose) -> run (preview; confirm=true does "
      "it, stops at a failure and continues from there next time) -> finish (lessons). Also: step (mark or change one step), note, show, list.",
      {"action": {"type": "string", "enum": ["start", "blueprint", "concepts", "choose", "plan", "run", "step", "note", "finish", "show", "list"]}, "id": P("the project id that start returned, like C1a2b3c4d, not its name"), "name": S,
       "brief": P("story, feeling, audience, length, where it will be shown"), "footage": P("folders or files", LIST), "reference": P("file the principles come from, if any"),
       "blueprint": P("{summary, aspects: {" + ", ".join(projects.ASPECTS) + ": {observed, why_it_works, principle}}, do_not_copy: [what belongs to the reference alone]}", O),
       "concepts": P("exactly 3 of {" + ", ".join(projects.CONCEPT) + ", principles: [aspects used]}", {"type": "array", "items": O}), "number": P("concept 1-3, or step number", I),
       "reason": S, "chosen_by_user": P("true only if the user picked it", B), "steps": P("[{tool, args, purpose, needs: [abilities], fallback}]; transitions need a story reason", {"type": "array", "items": O}),
       "status": {"type": "string", "enum": ["pending", "done", "skipped"]}, "args": P("new arguments for one step", O), "what": P("a decision worth keeping"), "details": P("settings that make it repeatable", O),
       "lessons": P("[{topic, technique, why, use_when, avoid, tags}], general craft only", {"type": "array", "items": O}), "confirm": E.CONFIRM}, ["action"]),
    T("studio", "A production team for a whole video. open finds the kind of content (gaming, reel, story, documentary, general) and sets up only the tasks it needs, with what depends on what; board says what "
      "to do next and which tasks can go in parallel here; claim gives one worker a role's brief with lessons and the others' reports; submit hands in a report and wanted changes; review by somebody else; run previews "
      "all accepted changes and confirm=true makes them. run is the only way to the timeline: while a production works, other edits there are refused until pause or finish. settle after looking at a step "
      "in doubt; reopen a task; finish with lessons. One assistant can play all roles, or give each claimed task to a helper.",
      {"action": {"type": "string", "enum": ["open", "board", "claim", "submit", "review", "run", "settle", "reopen", "pause", "finish", "kinds"]}, "id": P("the production's id"), "name": S,
       "brief": P("story, feeling, audience, length, where it will be shown"), "footage": P("folders or files", LIST), "reference": S, "type": P("set it when the guess is wrong; action=kinds lists them"),
       "task": S, "worker": P("your name on the board; the reviewer's name for review"), "report": P("what was found or decided and why, with timecodes"),
       "changes": P("[{tool, args, purpose, needs, fallback}]", {"type": "array", "items": O}), "checks": P("quality reviewer: [{question, ok, evidence, fix_task}]", {"type": "array", "items": O}),
       "verdict": {"type": "string", "enum": ["good", "again"]}, "reason": P("why; for settle, what you saw"), "number": P("settle: the step", I), "happened": P("settle: did the step happen", B),
       "lessons": P("[{topic, technique, why, use_when, avoid, tags}], general craft only", {"type": "array", "items": O}), "confirm": E.CONFIRM}, ["action"]),
    T("library", "What was learned from every earlier edit. search before planning (describe footage, story, mood, music); learn after analysing or finishing (repeats are merged); feedback records what "
      "the user approved or rejected, kept apart from general lessons; forget removes one entry; share lists new general lessons that could go into the project on GitHub.",
      {"action": {"type": "string", "enum": ["search", "learn", "feedback", "forget", "share"]}, "query": S, "topic": {"type": "string", "enum": list(library.TOPICS)}, "limit": I,
       "technique": S, "why": S, "use_when": S, "avoid": S, "tags": LIST, "choice": P("what the user liked or turned down, in general words"), "verdict": {"type": "string", "enum": ["approved", "rejected"]},
       "reason": S, "context": P("where it applies, such as travel or titles; empty = always", LIST), "id": S}, ["action"]),
    T("capabilities", "What this Resolve and this computer can do. check before planning (edition, Fusion tools, fonts, LUTs, FFmpeg, memory); need=... gives a tested or practical way, or says that there "
      "is none; gap records something missing and where the edit stopped; solved closes it with the test that proved the new solution.",
      {"action": {"type": "string", "enum": ["check", "need", "gap", "solved", "gaps"]}, "needs": P("plain words, such as noise reduction, tracking, stabilisation, particles", LIST), "font": P("is a font like this installed"), "why": S, "project": S, "step": I, "id": S, "solution": S, "evidence": S, "refresh": B},
      ["action"]),
    T("analyze", "Study a reference video or photo (shots, pace, camera movement, light, colours, cuts against music, a sheet of its shots) or a song (tempo, sections, changes, phrases, places where a "
      "cut has a reason). Measurements only: look at the sheet and judge why it works yourself. Remembered per file.",
      {"path": S, "kind": {"type": "string", "enum": ["reference", "music"]}, "voice": P("also find sung or spoken phrases (slow)", B), "start": P("where the video begins in the song, seconds", {"type": "number", "minimum": 0}),
       "seconds": P("length of the video", {"type": "number", "minimum": 0})}, ["path", "kind"]),
    T("choose_assets", "Rank material for the job. footage: give roles from the concept and get the best clips and moments with a sheet; music: against a wanted energy curve and tempo, with its licence; "
      "sounds: by name and shape; fonts: installed ones for a mood.",
      {"kind": {"type": "string", "enum": ["footage", "music", "sounds", "fonts"]}, "paths": P("folders or files", LIST), "need": P("mood for fonts, description for sounds"),
       "roles": {"type": "array", "items": {"type": "object", "properties": {"role": S, "seconds": N, "motion": {"type": "string", "enum": ["calm", "lively"]}, "light": {"type": "string", "enum": ["dark", "bright"]},
                                                                           "colour": {"type": "string", "enum": ["warm", "cool"]}}, "required": ["role"]}},
       "energy": P("0-1 values from opening to end, such as [0.2, 0.5, 1, 0.4]", {"type": "array", "items": N}), "bpm": P("[low, high]", {"type": "array", "items": N}), "seconds": N, "upright": P("the video is upright", B)}, ["kind"]),
    T("recipes", "Fusion recipes for edit__apply_recipe: what each does, its controls, when to use it, when not to, its cost, and how it went on this computer before.", {"name": S, "worked": P("record how it looked in Resolve", B), "note": S}),
    T("previews", "Try 2-4 different approaches as short small videos (up to 30 s, cuts and dips only) made outside Resolve, checked by the critic. For choosing a direction, not for delivery.",
      {"options": {"type": "array", "items": {"type": "object", "properties": {"name": S, "approach": P("what makes this one different"), "segments": {"type": "array", "items": {"type": "object", "properties": {
          "path": S, "start": {"type": "number", "minimum": 0}, "seconds": N, "transition": {"type": "string", "enum": ["cut", "dip"]}, "why": S}, "required": ["path", "seconds"]}}}, "required": ["name", "approach", "segments"]}},
       "music": {"type": "object", "properties": {"path": S, "start": {"type": "number", "minimum": 0}}, "required": ["path"]}, "upright": B}, ["options"]),
    T("critique", "Strict review of an exported video and/or the open timeline: opening, rhythm, cuts against music and phrases, near-identical cuts, dark or soft shots, too many effects, loudness. Each finding "
      "has the time, the reason and a suggestion. Then answer its story questions from the sheet.",
      {"path": S, "timeline": P("also check the open timeline", B), "music": P("the song, if it is known"), "music_start": {"type": "number", "minimum": 0}, "voice": B, "project": P("creative project to save the review in")}),
    T("clean_clip", "Repair a clip into a NEW file, in place of Studio-only tools: picture noise, steady hiss, camera shake, wandering frame rate. Shows three seconds first; confirm=true makes the whole file.",
      {"path": S, "clean": {"type": "array", "items": {"type": "string", "enum": ["picture", "sound", "shake", "frame_rate"]}}, "strength": {"type": "string", "enum": ["light", "medium", "strong"]},
       "at": P("second to look at", N), "fps": P("with frame_rate: the timeline's rate", N), "confirm": E.CONFIRM}, ["path", "clean"]),
]
SCHEMAS = {t["name"]: t["inputSchema"] for t in TOOLS}


def _need(a, *names):
    lacking = [n for n in names if a.get(n) in (None, "", [], {})]
    if lacking:
        raise ValueError(f"{a.get('action') or 'this'} needs {', '.join(lacking)}")
    return [a[n] for n in names]


# ---------- project ----------
def _check_step(step):
    """An edit__ step must fit its tool now, not halfway through the edit."""
    tool = str(step.get("tool") or "")
    if tool.startswith("edit__") and tool[6:] in E.SCHEMAS:
        E._clean(E.SCHEMAS[tool[6:]], {k: v for k, v in (step.get("args") or {}).items() if k not in ("confirm", "backup", "dry_run")})


def _tool_names():
    return {"edit__" + t for t in E.HANDLERS if t != "batch"} | {"create__" + t["name"] for t in TOOLS if t["name"] != "project"} | {
        "legacy__" + t["name"] for t in M.TOOLS} | {"media__" + n for n in ("probe_media", "extract_audio", "detect_silence", "transcribe_audio", "make_contact_sheet")} | {"by_hand"}


def _open_timeline():
    where = E.here()
    if not where:
        raise RuntimeError("no timeline is open")
    return where


def _do_step(s):
    """-> (status, reason): done, failed (nothing changed, may be tried again) or unknown (somebody has to look)."""
    before = executor.sent()
    for again in (True, False):
        try:
            if s["tool"].startswith("legacy__"):
                r = E.run_bridge(s["tool"][8:], s["args"])
            else:
                r = E.run(s["tool"][6:], {**projects.bare(s["args"]), "confirm": True, "backup": False})
            op = r.get("_operation", {})
            status, reason, touched = op.get("status", "success"), r.get("reason") or "; ".join(op.get("warnings") or []), executor.sent() > before
            if status == "success" or (status == "partial" and op.get("verification") == "passed"):  # done as far as it can be, such as loudness stopped by a peak
                return "done", reason if status == "partial" else "", r
            if status == "partial" or (status == "failed" and touched):
                return "unknown", f"only partly done: {reason or 'the read-back did not match'}", r
            return "failed", reason or f"the tool answered {status}", r
        except Exception as exc:
            if executor.half_done(exc, executor.sent() - before):
                return "unknown", f"{type(exc).__name__}: {exc}", {}
            if not (again and isinstance(exc, ConnectionError)):
                return "failed", f"{type(exc).__name__}: {exc}", {}
            time.sleep(1)  # Resolve never picked it up, so asking once more is safe


def _run_plan(a, hands=False):
    if not a.get("confirm"):
        return _plan_steps(a, hands)
    try:
        with executor.door("create__project", E.here()):  # nobody else gets in between two steps
            return _plan_steps(a, hands)
    except executor.Refused as exc:
        return E._blocked(str(exc))


def _picture():
    """What the timeline looks like now, short enough to store: a preview is only good for the timeline it was made on."""
    rows = sorted([i["id"], i["track_type"], i["track"], i["start"], i["duration"]] for i in E._items())
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()[:16]


def _plan_steps(a, hands):
    """Previews or performs the steps still open. One backup, saved progress, and no blind repeats."""
    key, = _need(a, "id")
    doc = projects.load(key)
    left = [s for s in doc["plan"] if s["status"] not in ("done", "skipped")]
    if not left:
        return E._blocked("no steps are left; use critique, then finish" if doc["plan"] else "there is no plan yet")
    unsure = next((s for s in left if s["status"] == "unknown"), None)
    if unsure:
        return E._blocked(f"step {unsure['n']} may or may not have happened. Look at the timeline, then set it with action=step status=done or status=pending")
    here = _open_timeline()
    if doc.get("timeline") and doc["timeline"] != here:
        return E._blocked(f"this plan was started on {doc['timeline']}, but {here} is open")
    if not a.get("confirm"):
        shown, picture = [], _picture()
        for s in left:
            row = {"n": s["n"], "tool": s["tool"], "purpose": s["purpose"]}
            if hands and s["tool"].startswith("legacy__") and s["tool"][8:] in studio.HANDS:
                row["preview"] = {"will_run_with": s["args"]}
            elif s["tool"].startswith("edit__"):
                try:
                    r = E._preview_step(s["tool"][6:], s["args"])
                    op = r.get("_operation", {}) if isinstance(r, dict) else {}
                    row["preview"] = {"status": op.get("status"), "reason": r.get("reason")} if op.get("status") in ("blocked", "failed") else r
                except Exception as exc:  # a step can depend on one before it that hasn't happened yet
                    row["preview"] = {"status": "can't be previewed yet", "reason": str(exc)[:300]}
            else:
                row["preview"] = "not an edit__ tool: call it yourself when the plan stops there, then mark the step done"
            shown.append(row)
        projects._update(key, lambda d: d.update(previewed=here, previewed_picture=picture, previewed_steps=[[s["n"], s["tool"], s["args"]] for s in left]))
        return E._preview({"steps": shown}, ["a step that builds on an earlier one may look blocked in this preview"])
    seen = {n: [t, x] for n, t, x in doc.get("previewed_steps") or []}
    if doc.get("previewed") != here or doc.get("previewed_picture") != _picture() or any(seen.get(s["n"]) != [s["tool"], s["args"]] for s in left):
        return E._blocked("the plan or the timeline changed since the last preview; preview it again")
    snapshot, did = doc.get("snapshot"), []
    def ours(s):
        return s["tool"].startswith("edit__") or (hands and s["tool"][8:] in studio.HANDS and s["tool"].startswith("legacy__"))
    if not snapshot and any(ours(s) and s["tool"][6:] not in E.READ_ONLY for s in left):
        snapshot = E.run("snapshot_timeline", {"label": "before " + doc["name"][:30]}).get("snapshot")
        projects._update(key, lambda d: d.update(snapshot=snapshot, timeline=here))
    for s in left:
        if not ours(s):
            return E._op("partial", None, {"steps_done": len(did)}, [f"step {s['n']} ({s['tool']}) is yours: do it, then use action=step status=done, preview, and run again"], done=did, waiting_for=s, snapshot=snapshot)
        if not projects.begin_step(key, s):
            return E._op("partial", None, {"steps_done": len(did)}, [f"step {s['n']} was changed or sent back while this was running, so it was not done; preview again"],
                         done=did, stopped_at=s["n"], snapshot=snapshot)
        status, reason, r = _do_step(s)
        projects.set_step(key, s["n"], status=status, reason=str(reason)[:300], **({"result": "success"} if status == "done" else {}))
        images = r.pop("_images", [])
        if status == "unknown":
            return E._op("partial", None, {"steps_done": len(did)}, ["this step may have happened, or only half of it. Look at the timeline before trying again."],
                         done=did, stopped_at=s["n"], reason=reason, answer=r, snapshot=snapshot, _images=images)
        if status == "failed":
            return E._op("partial", False, {"steps_done": len(did)}, ["earlier steps are done and saved; change this step with action=step args=..., preview, and run again to continue here"],
                         done=did, stopped_at=s["n"], reason=reason, fallback=s.get("fallback"), snapshot=snapshot)
        did.append({"n": s["n"], "tool": s["tool"], "status": "success", **({"note": reason} if reason else {})})
    return E._op("success", True, {"steps_done": len(did)}, done=did, snapshot=snapshot, next="look at frames, export a small file, then create__critique")


def project(a):
    act = a["action"]
    if act == "list":
        return {"projects": [projects.brief_view(d) for d in store.every("project")][:40], "open_gaps": [g for g in store.every("gap") if g["status"] == "open"]}
    if act == "start":
        name, brief = _need(a, "name", "brief")
        doc, have = projects.start(name, brief, a.get("footage") or [], a.get("reference")), capabilities.scan()
        return {"project": projects.brief_view(doc), "from_the_library": library.search(brief, 6), "computer": have["computer"], "resolve": have["resolve"],
                "next": ("Run create__analyze on the reference, look at its sheet, then write the blueprint." if a.get("reference") else
                         "Run create__choose_assets on the footage and look at the sheet. Write the blueprint from what the footage itself offers: its strongest feeling and how to serve it.")}
    key, = _need(a, "id")
    if act in ("plan", "run", "step", "finish", "blueprint", "choose") and (d := projects.load(key)).get("studio") and (act not in ("blueprint", "choose") or d["plan"]):
        return E._blocked("a studio works on this project: use create__studio (submit, run, settle, finish)" if act not in ("blueprint", "choose") else
                          "the studio has already changed the timeline for this concept; start a new production for another one")
    if act == "run":
        return _run_plan(a)
    if act == "show":
        return projects.load(key)
    if act == "blueprint":
        doc = projects.set_blueprint(key, *_need(a, "blueprint"))
        return {"project": projects.brief_view(doc), "next": "Write 3 concepts that use these principles for a different story, picture and opening. None may use anything in do_not_copy."}
    if act == "concepts":
        doc = projects.set_concepts(key, *_need(a, "concepts"))
        taste = library.search(" ".join(projects._text(c) for c in doc["concepts"]), 1)["user_taste"]
        return {"project": projects.brief_view(doc), "titles": [c["title"] for c in doc["concepts"]], "user_taste": taste,
                "next": "Show the user all three with your recommendation. If they left the choice to you, choose and say why."}
    if act == "choose":
        number, reason = _need(a, "number", "reason")
        doc = projects.choose(key, number, reason, bool(a.get("chosen_by_user")))
        chosen = doc["concepts"][number - 1]
        return {"project": projects.brief_view(doc), "chosen": chosen, "recipes_that_fit": library.search(projects._text(chosen), 5)["lessons"],
                "next": "Pick assets and music, try 2-4 previews if the direction is unsure, then save the plan. Cut to the music's sections and phrases first, effects last."}
    if act == "plan":
        steps, = _need(a, "steps")
        for i, s in enumerate(steps, 1):
            try:
                _check_step(s)
            except ValueError as exc:
                raise ValueError(f"step {i}: {exc}")
        have = capabilities.scan()
        doc = projects.set_plan(key, steps, _tool_names(), lambda need: capabilities.blocked(need, have))
        needs = [capabilities.solve(n, have) for n in dict.fromkeys(n for s in steps for n in s.get("needs") or [])]
        return {"project": projects.brief_view(doc), "steps": len(doc["plan"]), "how_needs_are_met": needs, "next": "action=run shows a preview of every step"}
    if act == "step":
        n, = _need(a, "number")
        old = next((s for s in projects.load(key)["plan"] if s["n"] == n), None)
        if a.get("args") is not None and old:
            _check_step({**old, "args": a["args"]})
        doubt = old and old["status"] == "unknown"
        with executor.still() if doubt else contextlib.nullcontext():  # a running step looks just like one in doubt
            doc = projects.set_step(key, n, args=a.get("args"), status=a.get("status") or ("pending" if a.get("args") is not None else None), reason=a.get("reason"))
        return next(s for s in doc["plan"] if s["n"] == n)
    if act == "note":
        doc = projects.note(key, *_need(a, "what"), a.get("reason") or "", **(a.get("details") or {}))
        return doc["decisions"][-1]
    return {"learned": projects.finish(key, *_need(a, "lessons")), "next": "Ask the user what they liked and did not like, and save it with create__library action=feedback."}


# ---------- studio ----------
def _check_change(s):
    _check_step(s)
    if str(s.get("tool")).startswith("legacy__"):
        E._clean(next(t for t in M.TOOLS if t["name"] == s["tool"][8:])["inputSchema"], s.get("args") or {})


def studio_tool(a):
    act = a["action"]
    if act == "kinds":
        d = studio.data()
        return {"kinds": {k: {"about": p["about"], "emphasis": p["emphasis"], "tasks": [f"{t['id']} ({t['role']})" for t in p["tasks"]]} for k, p in d["profiles"].items()},
                "roles": {k: r["does"] for k, r in d["roles"].items()}, "your_own": f"add roles or profiles in the same form as knowledge/studio.json to {M.DIR}/studio.json",
                "productions": [{**projects.brief_view(x), "type": x["studio"]["type"]} for x in store.every("project") if x.get("studio")][:20]}
    if act == "open":
        name, brief = _need(a, "name", "brief")
        doc, guess = studio.open_(name, brief, a.get("footage") or [], a.get("type"), a.get("reference"))
        return {"detected": guess, "crew_at_once": studio.crew_size()[0], "board": studio.board(doc),
                **({} if a.get("type") or guess["sure"] else {"check_the_type": "This is a guess. Tell the user which kind you took; if it is wrong, open again with type."})}
    key, = _need(a, "id")
    if act == "claim":
        return studio.claim(key, *_need(a, "task", "worker"))
    if act == "submit":
        doc, _ = studio.submit(key, *_need(a, "task", "worker", "report"), a.get("changes") or [], a.get("checks"), _check_change, _tool_names())
    elif act == "review":
        doc, _ = studio.review(key, *_need(a, "task", "verdict", "reason", "worker"))
    elif act == "reopen":
        doc, _ = studio.reopen(key, *_need(a, "task", "reason"))
    elif act == "settle":
        seen, = _need(a, "reason")
        doc, closed = studio.settle(key, a.get("number"), a.get("happened"), seen, _open_timeline())
        return {"journal_entries_closed": closed, "board": studio.board(doc)}
    elif act == "run":
        return _run_studio(key, a.get("confirm") is True)
    elif act == "pause":
        # The next run starts fresh on the open timeline, with a backup of its own: by then the user may have edited or renamed it.
        old = projects._update(key, lambda d: (d["decisions"].append({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "what": f"paused on {d.get('timeline')}", "why": f"backup so far: {d.get('snapshot')}"}),
                                               d.update(timeline=None, snapshot=None, previewed=None)))
        executor.leave_floor(key)
        return {"paused": old["id"], "timeline": "free for changes from anywhere. The next run works on whichever timeline is open then, previews again and makes a new backup. Clips may have moved or have new ids."}
    elif act == "finish":
        studio.ready_to_finish(projects.load(key))
        learned = projects.finish(key, *_need(a, "lessons"))
        executor.leave_floor(key)
        return {"learned": learned, "next": "Ask the user what they liked and did not like, and save it with create__library action=feedback."}
    else:  # board: also brings leases and finished steps up to date
        doc, _ = studio._edit(key, lambda d, st: None)
    return studio.board(doc)


def _run_studio(key, confirm):
    """The production's only way to the timeline."""
    studio.data()  # a fault in the user's own studio.json must show now, not after the changes are made
    doc = projects.load(key)
    where = _open_timeline()
    if doc.get("timeline") and doc["timeline"] != where:
        return E._blocked(f"this production works on {doc['timeline']}, but {where} is open. Open that one, or, if it was renamed or the work should go on here, action=pause first")
    lost = executor.unknown(where)
    if lost or any(s["status"] == "unknown" for s in doc["plan"]):
        return E._op("blocked", reason="a change may be half done. Look at the timeline, then action=settle with what you saw (and number, happened for a step)",
                     changes_in_doubt=[{k: w[k] for k in ("tool", "reason")} for w in lost][:10], steps=[s for s in doc["plan"] if s["status"] == "unknown"])
    doc, wrong = studio.gather(key)
    if wrong:
        return E._op("blocked", reason="two people want to change the same clip; send one back with action=review verdict=again", clashes=wrong)
    if not any(s["status"] not in ("done", "skipped") for s in doc["plan"]):
        return E._blocked("no accepted changes are waiting")
    if confirm:
        executor.take_floor(where, key, doc["name"])
    try:
        with executor.acting(key):
            r = _run_plan({"id": key, "confirm": confirm}, hands=True)
    finally:
        if confirm and not projects.load(key).get("timeline"):
            executor.leave_floor(key)  # it never began, so nobody has to be kept out
    doc, _ = studio._edit(key, lambda d, st: None)
    return {**r, "board": studio.board(doc)}


# ---------- the rest ----------
def library_tool(a):
    act = a["action"]
    if act == "search":
        return library.search(a.get("query") or "", max(1, min(20, a.get("limit") or 6)), a.get("topic"))
    if act == "learn":
        return library.learn(*_need(a, "topic", "technique", "why", "use_when", "avoid"), a.get("tags") or [])
    if act == "feedback":
        return {"saved": library.feedback(*_need(a, "choice", "verdict"), a.get("reason") or "", a.get("context") or [])}
    if act == "forget":
        return {"forgotten": library.forget(*_need(a, "id"))}
    shipped = {x["id"] for x in library.seeds()}
    return {"new_lessons": [{k: x[k] for k in ("topic", "technique", "why", "use_when", "avoid", "tags")} for x in store.every("lesson") if x["id"] not in shipped],
            "before_sharing": "Read each one: nothing about a person, project, place, file or song. Preferences are never shared. Add them to knowledge/lessons.json on a branch and open a pull request, "
            "only in a repository the user owns or asked for."}


def capabilities_tool(a):
    act = a["action"]
    if act == "check":
        have = capabilities.scan(bool(a.get("refresh")))
        fonts = have.pop("fonts")
        out = {**have, "fonts_installed": len(fonts) or "unknown", "open_gaps": [g for g in store.every("gap") if g["status"] == "open"]}
        if a.get("font"):
            out["fonts_like_that"] = [f for f in fonts if a["font"].lower() in f.lower()][:15]
        return out
    if act == "need":
        have = capabilities.scan()
        return {"answers": [capabilities.solve(n, have) for n in _need(a, "needs")[0]]}
    if act == "gap":
        return {"gap": capabilities.gap(_need(a, "needs")[0][0], a.get("why") or "", a.get("project"), a.get("step")),
                "next": "Is there a simpler idea that serves the story as well? Use it. Otherwise follow 'Adding a missing capability' in the editing skill: build it, test it, "
                "share it by pull request if allowed, close the gap with action=solved, and continue the plan at that step."}
    if act == "solved":
        return {"gap": capabilities.solved(*_need(a, "id", "solution", "evidence")), "next": "continue the waiting projects with create__project action=run"}
    return {"gaps": store.every("gap")}


def analyze(a):
    path = M._media_path(a["path"])
    if a["kind"] == "reference":
        numbers, picture = analysis.reference(path)
        return {**numbers, "judge_yourself": {k: "what did you see, why does it work on a viewer, and what rule could another film use?" for k in projects.ASPECTS},
                "_images": [{"label": "the reference, in order", "data": picture}]}
    m = analysis.music(path, bool(a.get("voice")))
    points = analysis.cut_points(m, a.get("start") or 0.0, a.get("seconds"))
    return {**{k: v for k, v in m.items() if k != "beats"}, "suggested_cuts": points[:150], "more_cuts": max(0, len(points) - 150),
            "use": "Cut where there is a reason. Skipping most of these is normal; the section changes matter most."}


def choose_assets(a):
    kind, wide = a["kind"], not a.get("upright")
    if kind == "fonts":
        return analysis.pick_fonts(*_need(a, "need"), capabilities.scan()["fonts"])
    paths, = _need(a, "paths")
    if kind == "music":
        if a.get("bpm") and len(a["bpm"]) != 2:
            raise ValueError("bpm is [low, high]")
        return analysis.rank_music(paths, {"energy": a.get("energy"), "bpm": a.get("bpm")}, a.get("seconds"))
    if kind == "sounds":
        return analysis.rank_sounds(paths, *_need(a, "need"))
    result, shots = analysis.rank_clips(paths, a.get("roles") or [], wide)
    return {**result, "_images": [{"label": "best clips, in order", "data": analysis.sheet(shots)}] if shots else []}


def recipes_tool(a):
    all_, tried = recipes.about(), {r["id"]: r for r in store.every("recipe")}
    name = a.get("name")
    if name and name not in all_:
        raise ValueError(f"recipe must be one of {', '.join(all_)}")
    if a.get("worked") is not None:
        _need({**a, "action": "a record"}, "name", "note")
        def add(docs):
            doc = docs.get(name) or {"id": name, "results": []}
            doc["results"] = [*doc["results"], {"worked": a["worked"], "note": a["note"], "on": time.strftime("%Y-%m-%d"), "resolve": (store.get("scan", "resolve") or {}).get("version")}][-10:]
            return [doc], [], doc
        return store.change("recipe", add)
    return {"recipes": {k: {**v, "results_here": tried[k]["results"] if k in tried else "not tried on this computer yet"} for k, v in all_.items() if not name or k == name},
            "use": "edit__apply_recipe. Afterwards record with worked=true/false and a note how it looked."}


def critique(a):
    if not a.get("path") and not a.get("timeline"):
        raise ValueError("give the path of an exported video, or timeline=true")
    r = critic.review(M._media_path(a["path"]) if a.get("path") else None, M._media_path(a["music"]) if a.get("music") else None, a.get("music_start") or 0.0, bool(a.get("timeline")), voice=bool(a.get("voice")),
                      expect=studio.limits(projects.load(a["project"])) if a.get("project") else None)
    if a.get("project"):
        projects.add_review(a["project"], {"score": r["technical_score"], "findings": [f["what"] for f in r["findings"]]})
    return r


HANDLERS = {"project": project, "studio": studio_tool, "library": library_tool, "capabilities": capabilities_tool, "analyze": analyze, "choose_assets": choose_assets, "recipes": recipes_tool,
            "previews": lambda a: previews.make(a["options"], a.get("music"), not a.get("upright")), "critique": critique,
            "clean_clip": lambda a: cleanup.clean(a["path"], a["clean"], a.get("strength") or "medium", a.get("at"), a.get("fps"), a.get("confirm") is True)}


def run(name, args):
    """Checked like the edit__ tools. A refusal is an answer, not a crash."""
    args = dict(args)
    confirm = args.pop("confirm", None) is True
    try:
        args = E._clean(SCHEMAS[name], args)
        return HANDLERS[name]({**args, **({"confirm": True} if confirm else {})})
    except (ValueError, FileNotFoundError) as exc:
        return E._blocked(str(exc))
