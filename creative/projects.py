"""A creative project: blueprint -> three concepts -> one choice -> a plan -> the work -> lessons. Every decision is kept, so
an edit can be explained, repeated or picked up again after a failure."""
import re
import time
import uuid

from . import library, store

ASPECTS = ("storytelling", "composition", "pacing", "camera_movement", "lighting", "typography", "transitions", "emotional_impact")
CONCEPT = ("title", "logline", "story", "emotion", "opening", "visual_approach", "pacing", "music_direction", "typography",
           "differs_from_reference")


def _need(doc, fields, what):
    short = [f for f in fields if len(str(doc.get(f) or "").strip()) < 3]
    if short:
        raise ValueError(f"{what} needs {', '.join(short)}")


def load(key):
    doc = store.get("project", key)
    if not doc:
        raise ValueError(f"no creative project {key}; use action=list")
    return doc


def _update(key, edit):
    def go(docs):
        if key not in docs:
            raise ValueError(f"no creative project {key}; use action=list")
        doc = docs[key]
        edit(doc)
        doc["changed"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        return [doc], [], doc
    return store.change("project", go)


def note(key, what, why="", **details):
    """Adds to the decision log."""
    return _update(key, lambda d: d["decisions"].append({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "what": what, "why": why,
                                                         **({"details": details} if details else {})}))


def start(name, brief, footage=(), reference=None):
    doc = {"id": "C" + uuid.uuid4().hex[:8], "name": name, "brief": brief, "footage": list(footage), "reference": reference, "stage": "blueprint",
           "blueprint": None, "concepts": [], "chosen": None, "plan": [], "decisions": [], "reviews": [], "created": time.strftime("%Y-%m-%dT%H:%M:%S")}
    return store.put("project", doc)


def set_blueprint(key, blueprint):
    """Principles, not pictures: each aspect says what was seen, why it works and the rule that can be used elsewhere."""
    lacking = [a for a in ASPECTS if a not in (blueprint.get("aspects") or {})]
    if lacking:
        raise ValueError(f"the blueprint needs {', '.join(lacking)}; if the source has none, say so and what that achieves")
    for name in ASPECTS:
        _need(blueprint["aspects"][name], ("observed", "why_it_works", "principle"), name)
    doc = load(key)
    never = [x.strip() for x in blueprint.get("do_not_copy") or [] if x.strip()]
    if doc.get("reference") and not never:
        raise ValueError("list in do_not_copy what belongs to the reference alone: its shots, wording, characters, logo, song, signature device")
    clean = {"aspects": {a: blueprint["aspects"][a] for a in ASPECTS}, "do_not_copy": never, "summary": blueprint.get("summary") or ""}
    return _update(key, lambda d: d.update(blueprint=clean, concepts=[], chosen=None, stage="concepts"))


def _text(concept):
    return " ".join(str(concept.get(f) or "") for f in CONCEPT if f != "differs_from_reference")


def check_concepts(concepts, blueprint):
    """Problems that make a set of concepts weak: missing parts, copies of the reference, or one idea told three times."""
    if len(concepts) != 3:
        return ["give exactly 3 concepts"]
    problems = []
    for i, c in enumerate(concepts, 1):
        short = [f for f in CONCEPT if len(str(c.get(f) or "").strip()) < 3]
        if short:
            problems.append(f"concept {i} needs {', '.join(short)}")
        used = c.get("principles") or []
        if len(set(used) & set(ASPECTS)) < 3:
            problems.append(f"concept {i} must name at least 3 blueprint aspects it applies, from {', '.join(ASPECTS)}")
        said = " " + " ".join(re.findall(r"\w+", _text(c).lower())) + " "
        for banned in (blueprint or {}).get("do_not_copy", []):
            phrase = " ".join(re.findall(r"\w+", banned.lower()))
            if phrase and f" {phrase} " in said:
                problems.append(f"concept {i} uses {banned!r}, which belongs to the reference")
    for i in range(3):
        for j in range(i + 1, 3):
            if library.alike(_text(concepts[i]), _text(concepts[j])) > 0.6:
                problems.append(f"concepts {i + 1} and {j + 1} are nearly the same; change the story or the feeling, not the wording")
            elif library.alike(str(concepts[i].get("opening")), str(concepts[j].get("opening"))) > 0.8:
                problems.append(f"concepts {i + 1} and {j + 1} open the same way")
    return problems


def set_concepts(key, concepts):
    doc = load(key)
    if not doc["blueprint"]:
        raise ValueError("write the blueprint first")
    problems = check_concepts(concepts, doc["blueprint"])
    if problems:
        raise ValueError("; ".join(problems))
    return _update(key, lambda d: d.update(concepts=concepts, chosen=None, stage="choose"))


def choose(key, number, reason, by_user):
    doc = load(key)
    if not 1 <= number <= len(doc["concepts"]):
        raise ValueError("choose 1, 2 or 3 after the concepts are saved")
    picked = doc["concepts"][number - 1]

    def edit(d):
        d.update(chosen=number, stage="plan", chosen_by="user" if by_user else "editor", plan=[])
        d["decisions"].append({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "what": f"chose concept {number}: {picked['title']}", "why": reason})
    out = _update(key, edit)
    if by_user:  # the two others were not rejected, only not picked
        library.feedback(f"{picked['visual_approach']}; {picked['pacing']}", "approved", reason, [picked["emotion"]])
    return out


def bare(args):
    """Arguments without the switches that belong to whoever runs the step: a planned dry run would count as done and change nothing."""
    return {k: v for k, v in (args or {}).items() if k not in ("confirm", "backup", "dry_run")}


def check_steps(steps, tools, blocked, first=1):
    """steps: [{tool, args, purpose, needs, fallback}]. tools: names that exist. blocked(need) -> why it can't be done here, or None."""
    problems, plan = [], []
    for i, s in enumerate(steps, first):
        if s.get("tool") not in tools:
            problems.append(f"step {i}: there is no tool {s.get('tool')}")
        if len(str(s.get("purpose") or "").strip()) < 8:
            problems.append(f"step {i}: say what it does for the story, or leave it out")
        for need in s.get("needs") or []:
            why = blocked(need)
            if why:
                problems.append(f"step {i}: {why}")
        plan.append({"n": i, "tool": s.get("tool"), "args": bare(s.get("args")), "purpose": s.get("purpose"), "needs": s.get("needs") or [],
                     "fallback": s.get("fallback"), "status": "pending", **({"task": s["task"]} if s.get("task") else {})})
    if problems:
        raise ValueError("; ".join(problems))
    return plan


def set_plan(key, steps, tools, blocked):
    doc = load(key)
    if not doc["chosen"]:
        raise ValueError("choose a concept first")
    if not steps:
        raise ValueError("the plan is empty")
    plan = check_steps(steps, tools, blocked)
    return _update(key, lambda d: d.update(plan=plan, stage="edit"))


def begin_step(key, step):
    """Marks a step unknown until it is proven done: a crash must not lead to doing it twice. False if somebody changed or took back the step meanwhile."""
    took = []

    def edit(d):
        now = next((s for s in d["plan"] if s["n"] == step["n"]), None)
        if now and now["status"] in ("pending", "failed") and (now["tool"], now["args"]) == (step["tool"], step["args"]):
            now["status"] = "unknown"
            took.append(now)
    _update(key, edit)
    return bool(took)


def set_step(key, n, **changes):
    def edit(d):
        step = next((s for s in d["plan"] if s["n"] == n), None)
        if not step:
            raise ValueError(f"the plan has no step {n}")
        step.update({k: v for k, v in changes.items() if v is not None})
        if all(s["status"] in ("done", "skipped") for s in d["plan"]):
            d["stage"] = "review"
    return _update(key, edit)


def add_review(key, review):
    return _update(key, lambda d: d["reviews"].append({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), **review}))


def finish(key, learned):
    doc = load(key)
    open_steps = [s["n"] for s in doc["plan"] if s["status"] not in ("done", "skipped")]
    if open_steps:
        raise ValueError(f"steps {open_steps} are not done; mark them done or skipped first")
    if not learned:
        raise ValueError("write at least one lesson: what worked or went wrong, why, when to use it and what to avoid")
    added = [library.learn(**{k: x.get(k) or ([] if k == "tags" else "") for k in ("topic", "technique", "why", "use_when", "avoid", "tags")}) for x in learned]
    _update(key, lambda d: d.update(stage="finished", lessons=[a["lesson"]["id"] for a in added]))
    return added


def brief_view(d):
    return {k: d.get(k) for k in ("id", "name", "stage", "chosen", "changed", "created") if d.get(k)}
