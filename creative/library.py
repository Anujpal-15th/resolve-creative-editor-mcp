"""What the editor has learned. Two shelves that never mix:

- lessons: general craft (technique, why it works, when to use it, what to avoid). Starts with knowledge/lessons.json.
- preferences: what this user approved or rejected. Never shared, never turned into a general lesson."""
import json
import os
import re
import time
import uuid

from . import store

SEEDS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "knowledge", "lessons.json")
TOPICS = ("storytelling", "composition", "pacing", "camera", "lighting", "colour", "typography", "transitions", "music", "sound",
          "effects", "emotion", "workflow")
STOP = set("a an and are as at be but by for from has have in into is it its of on or so than that the their them then there these they "
           "this to was when where which while with your you use using not no one over only every each before after".split())
SAME = 0.6  # share of words in common that makes two entries the same lesson
# Words people use for the same thing, so a search for "sad" finds a lesson tagged "melancholy".
KIN = [("sad", "melancholy", "sorrow", "grief", "nostalgic", "nostalgia", "wistful"), ("happy", "joy", "joyful", "upbeat", "cheerful", "fun", "playful"),
       ("calm", "quiet", "slow", "gentle", "peaceful", "soft"), ("fast", "energetic", "energy", "hype", "intense", "action"),
       ("scary", "horror", "tense", "tension", "suspense", "eerie"), ("epic", "cinematic", "grand", "dramatic"),
       ("travel", "trip", "journey", "vacation", "holiday"), ("face", "portrait", "person", "people", "skin"), ("beat", "rhythm", "tempo", "drop"),
       ("dark", "night", "lowlight"), ("text", "title", "typography", "font"), ("cut", "transition", "edit"), ("sky", "landscape", "wide")]
KIN = {w: group[0] for group in KIN for w in group}
PERSONAL = re.compile(r"[A-Za-z]:\\|/(?:home|Users)/|https?://|www\.|\S+@\S+\.\w+|\b[\w-]+\.(?:mp4|mov|mkv|avi|jpe?g|png|heic|mp3|wav|m4a|drp)\b", re.I)


def words(text):
    out = set()
    for w in re.findall(r"[^\W_]+", str(text).lower()):
        if w in STOP or len(w) < 3:
            continue
        w = KIN.get(w, w)
        for end in ("ing", "es", "ed", "s"):
            if w.endswith(end) and len(w) - len(end) >= 4:
                w = w[:-len(end)]
                break
        out.add(KIN.get(w, w))
    return out


def alike(a, b):
    a, b = words(a), words(b)
    return len(a & b) / max(1, min(len(a), len(b))) if min(len(a), len(b)) >= 3 else float(a == b and bool(a))


def seeds():
    with open(SEEDS, encoding="utf-8") as f:
        return json.load(f)


def lessons():
    """Shipped lessons plus learned ones. A learned copy of a shipped lesson replaces it."""
    learned = store.every("lesson")
    taken = {x["id"] for x in learned}
    return learned + [x for x in seeds() if x["id"] not in taken]


def learn(topic, technique, why, use_when, avoid, tags=(), source="edit"):
    if topic not in TOPICS:
        raise ValueError(f"topic must be one of {', '.join(TOPICS)}")
    new = {"topic": topic, "technique": technique.strip(), "why": why.strip(), "use_when": use_when.strip(), "avoid": avoid.strip()}
    for k, v in new.items():
        if len(v) < 8 and k != "topic":
            raise ValueError(f"{k} is too short to be useful later")
        if PERSONAL.search(v):
            raise ValueError(f"{k} has a file name, folder, link or address in it; write the general lesson only")
    tags = sorted({t.strip().lower() for t in tags if t.strip()})
    if any(PERSONAL.search(t) for t in tags):
        raise ValueError("tags must be general words")
    shipped = {x["id"]: x for x in seeds()}

    def edit(docs):
        pool = {**shipped, **docs}
        best = max((x for x in pool.values() if x["topic"] == topic), key=lambda x: alike(x["technique"], technique), default=None)
        if best and alike(best["technique"], technique) >= SAME:
            merged = {**best, "times_seen": best.get("times_seen", 1) + 1, "tags": sorted({*best.get("tags", []), *tags}),
                      "sources": sorted({*best.get("sources", []), source}), "last_seen": time.strftime("%Y-%m-%d")}
            for k in ("why", "use_when", "avoid"):  # keep what the second time taught, unless it says the same again
                if alike(best[k], new[k]) < SAME and new[k] not in best[k] and len(best[k]) < 600:
                    merged[k] = f"{best[k].rstrip('.')}. {new[k]}"
            return [merged], [], {"lesson": merged, "merged_with_existing": True}
        doc = {"id": "L" + uuid.uuid4().hex[:8], **new, "tags": tags, "sources": [source], "times_seen": 1, "last_seen": time.strftime("%Y-%m-%d")}
        return [doc], [], {"lesson": doc, "merged_with_existing": False}
    return store.change("lesson", edit)


def feedback(choice, verdict, reason="", context=(), said_by_user=True):
    """An approved or rejected choice. Only the user's own words count: a guess about taste is not taste."""
    if verdict not in ("approved", "rejected"):
        raise ValueError("verdict must be approved or rejected")
    if not said_by_user:
        raise ValueError("record only what the user really said or chose")
    if len(choice.strip()) < 4:
        raise ValueError("say what the choice was")
    context = sorted({c.strip().lower() for c in context if c.strip()})

    def edit(docs):
        same = max(docs.values(), key=lambda x: alike(x["choice"], choice), default=None)
        if same and alike(same["choice"], choice) >= SAME and (set(same["context"]) == set(context) or not context):
            changed = same["verdict"] != verdict
            doc = {**same, "verdict": verdict, "times": 1 if changed else same["times"] + 1, "last_seen": time.strftime("%Y-%m-%d"),
                   "reason": reason or ("" if changed else same["reason"])}  # the newest word wins; people change their mind
            if changed:
                doc["changed_mind"] = True
        else:
            doc = {"id": "P" + uuid.uuid4().hex[:8], "choice": choice.strip(), "verdict": verdict, "reason": reason, "context": context,
                   "times": 1, "last_seen": time.strftime("%Y-%m-%d")}
        return [doc], [], doc
    return store.change("preference", edit)


def forget(key):
    kind = {"L": "lesson", "P": "preference"}.get(key[:1])
    if not kind:
        raise ValueError("give the id of a learned lesson (L...) or a preference (P...)")
    return store.change(kind, lambda docs: ([], [key], key in docs))


def search(query, limit=6, topic=None):
    """Lessons that fit a description of the footage, story, mood and music, with the user's own taste kept beside them."""
    asked = words(query)
    taste = store.every("preference")

    def match(p):  # a preference with a context counts only there
        return not p["context"] or asked & words(" ".join(p["context"]))
    active = [p for p in taste if match(p)]
    found = []
    for x in lessons():
        if topic and x["topic"] != topic:
            continue
        head, tags = words(f"{x['technique']} {x['use_when']}"), words(f"{x['topic']} {' '.join(x.get('tags', []))}")
        score = 2 * len(asked & tags) + len(asked & head) + 0.5 * len(asked & words(x["why"]))
        if asked and not score:
            continue
        clash = next((p for p in active if p["verdict"] == "rejected" and alike(p["choice"], x["technique"]) >= SAME), None)
        liked = next((p for p in active if p["verdict"] == "approved" and alike(p["choice"], x["technique"]) >= SAME), None)
        score += min(1.0, 0.2 * (x.get("times_seen", 1) - 1)) + (2 if liked else 0)
        found.append((bool(clash), -score, {**x, **({"user_rejected_this": clash["reason"] or clash["choice"]} if clash else {}),
                                            **({"user_likes_this": True} if liked else {})}))
    found.sort(key=lambda r: r[:2])
    return {"lessons": [x for _, _, x in found[:limit]], "more": max(0, len(found) - limit),
            "user_taste": {v: [{k: p[k] for k in ("id", "choice", "reason", "context", "times") if p.get(k)} for p in active if p["verdict"] == v][:15]
                           for v in ("approved", "rejected")}}
