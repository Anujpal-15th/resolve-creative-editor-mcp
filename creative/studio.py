"""The studio: a job board for one production. It holds no model and calls none. Whoever connects - one assistant playing every part, or
several working side by side - claims a task, reads its brief and hands in a report and the changes it wants. Only run() touches the timeline.

Roles and kinds of content are data: knowledge/studio.json, and studio.json in the bridge folder for your own."""
import json
import os
import time

import mcp_server as M

from . import analysis, capabilities, executor, library, projects, store

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "knowledge", "studio.json")
LEASE = 45 * 60  # a worker that says nothing for this long has gone
TRIES = 3
OPEN = ("ready", "waiting", "claimed", "submitted", "accepted")
# Cutting gives clips new ids and refuses clips with effects, so it comes first.
ORDER = {"edit__set_speed": 1, "edit__add_transition": 2, "edit__set_fades": 5, "edit__set_audio": 5, "edit__normalize_audio": 6, "edit__fix_framing": 3,
         "edit__grade": 4, "edit__node_grade": 4, "edit__copy_grade": 4, "edit__film_look": 4.5, "edit__add_effect": 7, "edit__apply_recipe": 7,
         "edit__add_captions": 8, "legacy__add_track": -1}
HANDS = {"add_track", "set_item_properties", "add_text_plus", "style_text_plus"}  # legacy__ tools a production may use
NEW_IDS = {"edit__move_item", "edit__trim_item"}


def data():
    with open(DATA, encoding="utf-8") as f:
        d = json.load(f)
    own = os.path.join(M.DIR, "studio.json")
    if os.path.isfile(own):
        with open(own, encoding="utf-8") as f:
            try:
                mine = json.load(f)
            except ValueError as exc:
                raise ValueError(f"{own} is not valid JSON: {exc}")
        for part in ("roles", "profiles"):
            d[part].update(mine.get(part) or {})
    wrong = faults(d)
    if wrong:
        raise ValueError("studio.json: " + "; ".join(wrong))
    return d


def faults(d):
    """What would make a production get stuck: unknown roles, tasks that wait for nothing real, or in a circle."""
    out = []
    for name, r in d["roles"].items():
        out += [f"role {name} needs {k}" for k in ("does", "topics", "tools") if k not in r]
        out += [f"role {name}: a production can't run {t}" for t in r.get("tools", []) if not t.startswith("edit__") and t.removeprefix("legacy__") not in HANDS]
    for name, p in d["profiles"].items():
        lacking = [k for k in ("about", "signs", "emphasis", "techniques", "limits", "tasks", "questions") if k not in p]
        if lacking:
            out.append(f"profile {name} needs {', '.join(lacking)}")
            continue
        done, left = set(), list(p["tasks"])
        while left:
            now = [t for t in left if set(t["after"]) <= done]
            if not now:
                out.append(f"profile {name}: {', '.join(t['id'] for t in left)} can never start")
                break
            done |= {t["id"] for t in now}
            left = [t for t in left if t not in now]
        if len({t["id"] for t in p["tasks"]}) != len(p["tasks"]):
            out.append(f"profile {name} uses a task id twice")
        out += [f"profile {name}: task {t['id']} has the unknown role {t['role']}" for t in p["tasks"] if t["role"] not in d["roles"]]
        if [t["role"] for t in p["tasks"]].count("quality_reviewer") != 1:
            out.append(f"profile {name} needs exactly one quality_reviewer task")
        else:  # or work could finish that the last look never saw
            after = {t["id"]: set(t["after"]) for t in p["tasks"]}
            last = next(t["id"] for t in p["tasks"] if t["role"] == "quality_reviewer")
            seen, look = set(), [last]
            while look:
                look += (new := after.get(look.pop(), set()) - seen)
                seen |= new
            if set(after) - seen - {last}:
                out.append(f"profile {name}: {last} must come after {', '.join(sorted(set(after) - seen - {last}))}")
    return out


# ---------- what kind of piece is this ----------
def detect(brief, footage=()):
    """Scores each kind by the words of the brief (and file names, weaker) and the shape of the footage. A guess with its reasons, not a verdict."""
    profiles, facts, notes = data()["profiles"], [], []
    try:
        paths, more = analysis.files(footage, analysis.VIDEO, 60) if footage else ([], 0)
        for p in paths[:4]:  # enough to see the shape; probing everything would be slow on a small computer
            facts.append(analysis.facts(p))
    except (ValueError, RuntimeError, OSError) as exc:
        paths = []
        notes.append(f"the footage could not be looked at: {exc}")
    said, names = library.words(brief), library.words(" ".join(os.path.basename(p) for p in paths))
    low, rows = " " + brief.lower() + " ", {}
    for name, p in profiles.items():
        signs = {s: library.words(s) for s in p["signs"]}
        hits = [s for s, w in signs.items() if (w and w <= said) or (not w and s in low)]
        soft = [s for s, w in signs.items() if s not in hits and w and w <= names]
        # "trip" and "journey" are one word to the library, so they count once
        rows[name] = [2 * len({frozenset(signs[s]) or s for s in hits}) + min(2, len(soft)), [f"the brief says {s!r}" for s in hits[:5]] + [f"a file name says {s!r}" for s in soft[:2]]]
    upright = [f for f in facts if (f.get("height") or 0) > (f.get("width") or 0)]
    if facts and len(upright) == len(facts) and "reel" in rows:
        rows["reel"][0] += 1
        rows["reel"][1].append("the footage is upright")
    ranked = sorted(((s, n, why) for n, (s, why) in rows.items() if n != "general"), key=lambda r: -r[0])
    best = ranked[0] if ranked else (0, "general", [])
    sure = best[0] >= 2 and (len(ranked) < 2 or best[0] > ranked[1][0])
    kind = best[1] if best[0] >= 2 else "general"
    also = next((n for s, n, _ in ranked if n != kind and s >= 2), None) if kind != "general" else None
    return {"type": kind, "also": also, "sure": sure, "because": {n: why for s, n, why in ranked if s}, **({"notes": notes} if notes else {})}


# ---------- the board ----------
def _studio(doc):
    if not doc.get("studio"):
        raise ValueError(f"{doc['id']} is a creative project without a studio; start one with create__studio action=open")
    return doc["studio"]


def _task(st, tid):
    t = next((t for t in st["tasks"] if t["id"] == tid), None)
    if not t:
        raise ValueError(f"no task {tid}; there are {', '.join(t['id'] for t in st['tasks'])}")
    return t


def _refresh(doc):
    """Everything that follows from time and from finished steps. Derived each time, so a crash can't leave the board wrong."""
    st, now = doc["studio"], time.time()
    steps = {}
    for s in doc["plan"]:
        steps.setdefault(s.get("task"), []).append(s)
    for t in st["tasks"]:
        if t["status"] == "claimed" and t["until"] < now:
            t["notes"].append(f"{t['worker']} went silent; the task is free again")
            t.update(status="ready", worker=None)
        mine = [s for s in steps.get(t["id"], []) if s.get("round") == t["round"]]
        if t["status"] == "accepted" and (not t["changes"] or (mine and all(s["status"] in ("done", "skipped") for s in mine))):
            t["status"] = "done"
    done = {t["id"] for t in st["tasks"] if t["status"] == "done"}
    for t in st["tasks"]:
        if t["status"] in ("waiting", "ready"):
            t["status"] = "ready" if set(t["after"]) <= done else "waiting"


def _edit(key, change):
    """One atomic change of the board, whoever else is working on it."""
    box = {}

    def go(doc):
        _studio(doc)
        _refresh(doc)
        box["out"] = change(doc, doc["studio"])
        _refresh(doc)
    doc = projects._update(key, go)
    return doc, box["out"]


def _new(tid, role, do, after=()):
    return {"id": tid, "role": role, "do": do, "after": list(after), "status": "waiting", "worker": None, "until": 0, "tries": 0, "round": 0, "report": None,
            "changes": [], "notes": [], "waits_for": []}


def crew_size():
    """How many may work at once. Heavy tasks run FFmpeg over whole files, and 8 GB is shared with Resolve."""
    light = capabilities.computer()["profile"] == "light"
    return (3, 1) if light else (6, 2)


def open_(name, brief, footage=(), kind=None, reference=None):
    d, guess = data(), detect(brief, footage)
    if kind and kind not in d["profiles"]:
        raise ValueError(f"type must be one of {', '.join(d['profiles'])}")
    kind = kind or guess["type"]
    p = d["profiles"][kind]
    also = guess["also"] if guess["also"] != kind else guess["type"] if guess["type"] not in (kind, "general") else None
    doc = projects.start(name, brief, footage, reference)
    questions = p["questions"] + (d["profiles"][also]["questions"][:3] if also else [])
    studio = {"type": kind, "also": also, "tasks": [_new(t["id"], t["role"], t["do"], t["after"]) for t in p["tasks"]], "questions": questions}
    doc = projects._update(doc["id"], lambda x: (x.update(studio=studio), _refresh(x)))
    return doc, guess


def board(doc):
    st, roles = _studio(doc), data()["roles"]
    many, heavy = crew_size()
    busy = [t for t in st["tasks"] if t["status"] == "claimed"]
    room, heavy_room, now, later = many - len(busy), heavy - sum(bool(roles[t["role"]].get("heavy")) for t in busy), [], []
    for t in (t for t in st["tasks"] if t["status"] == "ready"):
        h = bool(roles[t["role"]].get("heavy"))
        if room > 0 and (not h or heavy_room > 0):
            now.append(t)
            room, heavy_room = room - 1, heavy_room - h
        else:
            later.append(t["id"])
    row = lambda t: {"id": t["id"], "role": t["role"], "do": t["do"]}
    out = {"id": doc["id"], "name": doc["name"], "type": st["type"], "also": st["also"], "claim_now_in_parallel": [row(t) for t in now], "ready_when_there_is_room": later,
           "working": {t["id"]: t["worker"] for t in busy}, "to_review": [t["id"] for t in st["tasks"] if t["status"] == "submitted"],
           "to_run": [t["id"] for t in _runnable(doc)], "waiting": {t["id"]: [a for a in t["after"] if _task(st, a)["status"] != "done"] for t in st["tasks"] if t["status"] == "waiting"},
           "stuck": {t["id"]: t["notes"][-1:] for t in st["tasks"] if t["status"] == "stuck"}, "done": [t["id"] for t in st["tasks"] if t["status"] == "done"]}
    out["steps_in_doubt"] = [{k: s.get(k) for k in ("n", "tool", "status", "reason", "task")} for s in doc["plan"] if s["status"] in ("unknown", "failed")]
    out["next"] = ("If nobody is running it at this moment: look at the timeline, then action=settle." if any(s["status"] == "unknown" for s in out["steps_in_doubt"]) else
                   "Give the failed step's task back with action=review verdict=again and say why." if out["steps_in_doubt"] else
                   "A task failed three times. Ask the user, then action=reopen." if out["stuck"] else
                   "Review what was handed in, by somebody who did not make it." if out["to_review"] else
                   "action=run shows the changes; confirm=true makes them." if out["to_run"] else
                   "Claim these; they don't depend on each other." if now else
                   "Wait for the workers." if busy else "Everything is done and reviewed: action=finish with lessons." if all(t["status"] == "done" for t in st["tasks"]) else "")
    return {k: v for k, v in out.items() if v not in ([], {}, None)}


def brief_for(doc, t):
    st, d = doc["studio"], data()
    role, p, second = d["roles"][t["role"]], d["profiles"][st["type"]], d["profiles"].get(st["also"] or "")
    chosen = doc["concepts"][doc["chosen"] - 1] if doc.get("chosen") else None
    known = [library.search(f"{doc['brief']} {t['do']}", 3, topic) for topic in role["topics"]]
    out = {"task": t["id"], "role": t["role"], "you": role["does"], "do": t["do"], "brief": doc["brief"], "footage": doc["footage"], "reference": doc["reference"],
           "emphasis": p["emphasis"] + (second["emphasis"] if second else []), "techniques": p["techniques"] + (second["techniques"][:2] if second else []),
           "concept": chosen, "from_the_others": {a: _task(st, a)["report"] for a in t["after"]}, "sent_back_because": t["notes"][-3:],
           "lessons": [{k: x[k] for k in ("technique", "why", "avoid")} for k_ in known for x in k_["lessons"]][:8], "user_taste": known[0]["user_taste"] if known else None,
           "may_change_the_timeline_with": role["tools"] or "nothing: hand in a report",
           "hand_in": "action=submit with worker, report and changes [{tool, args, purpose, needs, fallback}]. Reading tools are free to use; the timeline changes only through action=run."}
    there = [{k: s[k] for k in ("n", "tool", "args", "purpose")} for s in doc["plan"] if s.get("task") == t["id"] and s["status"] == "done"]
    if there:
        out["already_on_the_timeline"] = there
        out["careful"] = "Those steps were done and stay done. Hand in only what is still missing or has to change."
    if p.get("sources"):
        out["sources"] = "Every fact in your report needs its source. Say 'unproven' where there is none; never fill a gap with a guess."
    if t["role"] == "quality_reviewer":
        out["answer_all"] = st["questions"]
        out["hand_in"] = ("action=submit with worker, report and checks [{question, ok, evidence, fix_task}]: one for each question, evidence with a time or a number. "
                          "Use create__critique with this project first. fix_task is the task that has to repair a failed one.")
    if t["role"] == "capability_engineer":
        out["how"] = ("First ask whether a simpler idea serves the story. Otherwise follow 'Adding a missing capability' in the editing skill: original code or a licence that fits MIT, "
                      "named in THIRD_PARTY_NOTICES.md; a test that fails without it; no live try and no merge without the user's yes. Close the gap with create__capabilities action=solved. "
                      "If it can't be done well, say what to do instead: your report goes to whoever asked.")
    return {k: v for k, v in out.items() if v not in (None, [], {}, "")}


def claim(key, tid, worker):
    roles = data()["roles"]
    many, heavy = crew_size()

    def go(doc, st):
        t = _task(st, tid)
        busy = [x for x in st["tasks"] if x["status"] == "claimed" and x is not t]
        if t["status"] == "claimed" and t["worker"] == worker:
            t["until"] = time.time() + LEASE  # still here
            return t
        if t["status"] != "ready":
            raise ValueError(f"{tid} is {t['status']}" + (f" by {t['worker']}" if t["status"] == "claimed" else ""))
        if len(busy) >= many:
            raise ValueError(f"{many} tasks are being worked on, which is enough for this computer")
        if roles[t["role"]].get("heavy") and sum(bool(roles[x["role"]].get("heavy")) for x in busy) >= heavy:
            raise ValueError("another heavy task is running; take a light one or wait")
        if t["role"] == "quality_reviewer" and any(worker in x.get("makers", []) for x in st["tasks"]):
            raise ValueError("the quality reviewer must not have made any part of it; let another worker do this one")
        t.update(status="claimed", worker=worker, until=time.time() + LEASE)
        return t
    doc, t = _edit(key, go)
    return brief_for(doc, t)


def submit(key, tid, worker, report, changes, checks, check_step, tool_names):
    d, have = data(), capabilities.scan()
    role = d["roles"][_task(_studio(projects.load(key)), tid)["role"]]
    if len(str(report or "").strip()) < 20:
        raise ValueError("the report must say what you found or decided and why, for the people who build on it")
    for i, s in enumerate(changes, 1):
        if s.get("tool") not in role["tools"]:
            raise ValueError(f"change {i}: this role may use {', '.join(role['tools']) or 'no editing tools'}, not {s.get('tool')}")
        check_step(s)
    if changes:
        projects.check_steps(changes, tool_names, lambda need: None)
    missing = {n: None for s in changes for n in s.get("needs") or [] if capabilities.blocked(n, have)}
    for n in missing:
        missing[n] = capabilities.gap(n, f"{tid}: {report[:120]}", key)["id"]

    def go(doc, st):
        t = _task(st, tid)
        if t["status"] != "claimed" or t["worker"] != worker:
            raise ValueError(f"{tid} is {t['status']}" + (f" by {t['worker']}" if t["worker"] else "") + f", not claimed by {worker}")
        if t["role"] == "quality_reviewer":
            return _verdict(st, t, report, checks)
        t.update(status="submitted", report=report, changes=[{**s, "args": projects.bare(s.get("args"))} for s in changes], made_by=worker, waits_for=[],
                 makers=sorted({*t.get("makers", []), worker}))
        for n, gid in missing.items():
            cap = "ability-" + gid
            if not any(x["id"] == cap and x["status"] in OPEN for x in st["tasks"]):
                st["tasks"] = [x for x in st["tasks"] if x["id"] != cap]
                st["tasks"].append({**_new(cap, "capability_engineer", f"Make this possible, or find another way: {n}"), "need": n})
            if cap not in t["waits_for"]:  # two ways of saying the same need
                t["waits_for"].append(cap)
        return t
    return _edit(key, go)


def _verdict(st, t, report, checks):
    """The last look. A failed answer opens a repair and another look; after three rounds the user decides."""
    answered = {str(c.get("question")): c for c in checks or []}
    lacking = [q for q in st["questions"] if q not in answered or len(str(answered[q].get("evidence") or "").strip()) < 8]
    if lacking:
        raise ValueError("answer with evidence: " + " | ".join(lacking))
    bad = [answered[q] for q in st["questions"] if answered[q].get("ok") is not True]
    for c in bad:
        fix = _task(st, str(c.get("fix_task") or ""))
        if fix is t:
            raise ValueError("fix_task must be the task that repairs it, not the review")
    t.update(report=report, checks=checks, tries=t["tries"] + 1)
    if not bad:
        t.update(status="accepted")
        return t
    if t["tries"] >= TRIES:
        t.update(status="stuck", worker=None)
        t["notes"].append("still not right after three rounds: " + "; ".join(c["question"] for c in bad))
        return t
    for c in bad:
        _send_back(_task(st, c["fix_task"]), f"{c['question']} {c['evidence']}")
    t.update(status="waiting", worker=None, after=sorted({*t["after"], *(c["fix_task"] for c in bad)}))
    return t


def _send_back(t, why):
    if t["status"] != "ready":
        t.update(status="ready", worker=None, round=t["round"] + 1)
    t["changes"], t["waits_for"] = [], []
    t["notes"].append(why)


def review(key, tid, verdict, reason, reviewer):
    if verdict not in ("good", "again"):
        raise ValueError("verdict is good or again")
    if len(str(reason or "").strip()) < 8:
        raise ValueError("say why; the maker learns nothing from a bare verdict")

    need = _task(_studio(projects.load(key)), tid).get("need")
    still_missing = bool(need) and verdict == "good" and capabilities.blocked(need)  # asked before the board is locked: it may write

    def go(doc, st):
        t = _task(st, tid)
        failed = [s for s in doc["plan"] if s.get("task") == tid and s.get("round") == t["round"] and s["status"] in ("failed", "pending")]
        if t["status"] == "accepted" and verdict == "again" and any(s["status"] == "unknown" for s in doc["plan"] if s.get("task") == tid):
            raise ValueError("a step of this task may or may not have happened; settle it first")
        if t["status"] != "submitted" and not (t["status"] == "accepted" and verdict == "again"):
            raise ValueError(f"{tid} is {t['status']}; there is nothing to review")
        if reviewer == t.get("made_by") and verdict == "good":
            raise ValueError("somebody else must review it; a fresh pair of eyes, or at least a fresh look under another name after reading it again")
        if verdict == "good":
            t.update(status="accepted")
            for x in st["tasks"] if need else []:  # an ability is there now, or there is another way
                if tid in x["waits_for"]:
                    x["waits_for"].remove(tid)
                    if still_missing:
                        _send_back(x, f"{need} is not possible here. Instead: {t['report']}")
        else:
            for s in failed:
                s.update(status="skipped", reason=f"sent back: {reason}")
            t["tries"] += 1
            _send_back(t, reason)
            if t["tries"] >= TRIES:
                t.update(status="stuck")
        doc["decisions"].append({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "what": f"{tid}: {verdict}", "why": reason})
        return t
    return _edit(key, go)


def reopen(key, tid, reason):
    def go(doc, st):
        t = _task(st, tid)
        if t["status"] not in ("stuck", "done"):
            raise ValueError(f"{tid} is {t['status']}")
        t["tries"] = 0
        for s in doc["plan"]:
            if s.get("task") == tid and s["status"] in ("failed", "pending"):
                s.update(status="skipped", reason=f"reopened: {reason}")
        _send_back(t, reason)
        if t["role"] != "quality_reviewer":  # what was changed has to be looked at again
            for q in st["tasks"]:
                if q["role"] == "quality_reviewer" and q["id"] != tid:
                    q.update(status="waiting", worker=None, after=sorted({*q["after"], tid}), tries=0)  # also one that is being done: it looks at the old version
        return t
    return _edit(key, go)


# ---------- running ----------
def _runnable(doc):
    planned = {(s.get("task"), s.get("round")) for s in doc["plan"] if s["status"] not in ("done", "skipped")}
    return [t for t in doc["studio"]["tasks"] if t["status"] == "accepted" and t["changes"] and not t["waits_for"]
            and ((t["id"], t["round"]) in planned or not any(s.get("task") == t["id"] and s.get("round") == t["round"] for s in doc["plan"]))]


def _clips(value, key=""):
    """Every clip id somewhere in a step's arguments."""
    if isinstance(value, dict):
        return {x for k, v in value.items() for x in _clips(v, k)}
    if isinstance(value, list):
        return {x for v in value for x in _clips(v, key)}
    return {value} if isinstance(value, str) and (key.endswith("_id") or key.endswith("_ids") or key == "match_to") else set()


def clashes(tasks):
    """Changes by different people that can't both be right: the same kind of change to one clip, or a change to a clip somebody else is recutting."""
    out, rows = [], [(t["id"], s["tool"], _clips(s["args"])) for t in tasks for s in t["changes"]]
    for i, (a, tool, ids) in enumerate(rows):
        for b, other, theirs in rows[i + 1:]:
            if a != b and ids & theirs and (tool == other or {tool, other} & NEW_IDS):
                out.append(f"{a} ({tool}) and {b} ({other}) both change clip {sorted(ids & theirs)[0]}")
    return list(dict.fromkeys(out))


def gather(key):
    """Puts accepted changes into the plan, in an order that works. -> (doc, clashes)"""
    def go(doc, st):
        tasks = _runnable(doc)
        wrong = clashes(tasks)
        if wrong:
            return wrong
        there = {(s.get("task"), s.get("round")) for s in doc["plan"]}
        fresh = [{**s, "task": t["id"], "round": t["round"]} for t in tasks if (t["id"], t["round"]) not in there for s in t["changes"]]
        fresh.sort(key=lambda s: ORDER.get(s["tool"], 0))
        first = len(doc["plan"]) + 1
        doc["plan"] += [{"n": first + i, "tool": s["tool"], "args": s["args"], "purpose": s.get("purpose"), "needs": s.get("needs") or [], "fallback": s.get("fallback"),
                         "status": "pending", "task": s["task"], "round": s["round"]} for i, s in enumerate(fresh)]
        if fresh:
            doc["stage"] = "edit"
        return []
    return _edit(key, go)


def settle(key, number, happened, seen, where):
    """Somebody looked. The step is closed or free again, and the journal's open questions about this timeline with it. Refused while a change is running:
    a running step looks just like one in doubt."""
    if number is not None and happened is None:
        raise ValueError("say happened=true or false, from looking at the timeline")

    def go(doc, st):
        if number is None:
            return None
        s = next((s for s in doc["plan"] if s["n"] == number), None)
        if not s or s["status"] != "unknown":
            raise ValueError(f"step {number} is not in doubt")
        s.update(status="done" if happened else "pending", reason=f"looked: {seen}")
        return s
    with executor.still():
        doc, _ = _edit(key, go)
        return doc, executor.settle(where)


def limits(doc):
    """What the critic should expect of this kind of piece; of two kinds, the stricter."""
    st, profiles = doc.get("studio"), data()["profiles"]
    both = [profiles[k]["limits"] for k in (st["type"], st["also"]) if k in profiles] if st else []
    return {k: min(x[k] for x in both) for k in ("first_shot", "hold", "loudness")} if both else {}


def ready_to_finish(doc):
    left = [t["id"] for t in _studio(doc)["tasks"] if t["status"] != "done"]
    if left:
        raise ValueError(f"not finished: {', '.join(left)}")
