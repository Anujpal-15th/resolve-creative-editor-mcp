"""Looks at a finished picture the way a strict editor would. It measures what can be measured, points at the exact second, says why it
matters and what to try. Whether the story works is asked, not claimed."""
import statistics
import subprocess

import editor_tools as E
import effects

from . import analysis as A

STORY = ["Watch the sheet in order without sound: what is this about, and who is it about? If you can't say, the opening is the problem.",
         "Which shot could be removed without anybody noticing? Remove it.",
         "What changes between the first and the last picture? If nothing does, there is a mood but no story.",
         "Does every title say something the picture does not?",
         "Is there one moment to remember, and does everything before it lead there?"]


def _find(out, level, at, what, why, tried, tool=None):
    out.append({"severity": level, "at": round(at, 2) if at is not None else None, "what": what, "why": why, "suggestion": tried, **({"tool": tool} if tool else {})})


def structure(shots, music=None, start_in_music=0.0, expect=None):
    """Problems visible in the cut list alone: shots = [[start, end], ...] in seconds."""
    expect = expect or {}
    out, lengths = [], [b - a for a, b in shots]
    end, middle = shots[-1][1], statistics.median(lengths)
    if len(shots) >= 6 and statistics.pstdev(lengths) / statistics.mean(lengths) < 0.18:
        _find(out, 2, None, f"every shot lasts about {middle:.1f} s", "an even beat turns shots into slides", "hold the shot that matters twice as long and shorten the ones around it", "edit__trim_item")
    if len(shots) > 1 and lengths[0] > max(expect.get("first_shot", 4.0), 1.8 * middle):
        _find(out, 2, 0, f"the first shot lasts {lengths[0]:.1f} s", "people decide in the first seconds whether to stay", "open on the strongest moment, or start this shot later", "edit__trim_item")
    for (a, b), n in zip(shots, lengths):
        if n < 0.12:
            _find(out, 3, a, f"a picture shows for only {n * 1000:.0f} ms", "it reads as a mistake", "remove it, or make it long enough to be a deliberate flash", "edit__trim_item")
        elif len(shots) > 3 and n > max(expect.get("hold", 6.0), 4 * middle):
            _find(out, 1, a, f"this shot lasts {n:.1f} s, others about {middle:.1f} s", "a long hold needs something happening in it", "check that it earns its length", "edit__trim_item")
    if len(shots) > 3 and lengths[-1] < 0.6 * middle and lengths[-1] < 1.2:
        _find(out, 1, shots[-1][0], f"the last shot lasts {lengths[-1]:.1f} s", "the ending has no time to land", "let the last picture breathe", "edit__trim_item")
    cuts = [a for a, _ in shots[1:]]
    if music and cuts:
        heard = [c + start_in_music for c in cuts]
        if music.get("steady_beat") and len(cuts) >= 4:
            near = A.on_beat(heard, music["beats"])
            chance = min(1, 0.16 / music["tempo"]["beat_seconds"])
            if near < max(0.4, 1.3 * chance):
                _find(out, 2, None, f"{round(100 * near)} percent of the cuts are on a beat, {round(100 * chance)} would be by chance", "picture and music pull apart", "move the important cuts onto the suggested cut points; not all of them", "create__analyze")
        for t in music.get("changes", []):
            if start_in_music + 0.5 < t < start_in_music + end - 0.5 and not any(abs(h - t) < 0.25 for h in heard):
                _find(out, 2, t - start_in_music, "the music changes here and the picture does not", "the biggest moment of the song is unused", "put a cut, a title or the strongest shot here", "edit__trim_item")
        for p in music.get("phrases") or []:
            for c, h in zip(cuts, heard):
                if p["start"] + 0.25 < h < p["end"] - 0.25 and p["end"] - p["start"] < 6:
                    _find(out, 1, c, "this cut falls inside a sung or spoken phrase", "it can break the thought", "keep it if both shots carry the same thought, else move it to the end of the phrase", "edit__trim_item")
                    break
    return out


def _cut_checks(path, shots, out):
    """What happens across each cut: near-identical pictures, reversed movement, jumps in light."""
    grey = A._grey(path)
    moves, pairs = [], []
    for a, b in shots:
        frames = grey[int(a * A.RATE + 1):max(int(a * A.RATE + 1), int(b * A.RATE))]
        moves.append(A.movement(frames)["camera"] if len(frames) > 2 else "")
    for i, ((_, cut), (_, _)) in enumerate(zip(shots, shots[1:])):
        try:
            before, after = A._picture(path, max(0, cut - 0.12)), A._picture(path, cut + 0.08)
        except RuntimeError:
            continue
        gap = statistics.mean(abs(x - y) for p, q in zip(before[::3], after[::3]) for x, y in zip(p, q))
        ma, mb = effects.measure(before), effects.measure(after)
        bad = 0
        if 0.004 < gap < 0.075:
            bad = 2
            _find(out, 2, cut, "both sides of this cut look almost the same", "it feels like a jump, not a cut", "use a clearly different size or angle, put another shot between them, or remove the cut", "create__choose_assets")
        elif abs(ma["brightness"] - mb["brightness"]) > 0.38:
            bad = 1
            _find(out, 1, cut, "the light jumps strongly here", "eyes need a moment to adjust, so the next picture is missed", "fine on a hard hit in the music; otherwise bring the two shots closer", "edit__review_color")
        elif {moves[i], moves[i + 1]} == {"pans left", "pans right"}:
            bad = 1
            _find(out, 1, cut, "the camera turns the other way after this cut", "movement that reverses feels like bouncing", "swap one of the shots, or cut on a still moment")
        if bad:
            pairs.append((bad, cut))
    return [c for _, c in sorted(pairs, key=lambda p: (-p[0], p[1]))[:6]]


def _shot_checks(path, shots, out):
    rows = []
    for a, b in shots[:80]:
        try:
            px = A._picture(path, (a + b) / 2)
        except RuntimeError:
            continue
        rows.append((a, A.sharpness(px), effects.measure(px)))
    if not rows:
        return
    middle = statistics.median(r[1] for r in rows)
    for a, sharp, m in rows:
        if m["brightness"] < 0.07 and m["white"] < 0.3:
            _find(out, 2, a, "this shot is almost black", "on a phone in daylight nothing will be seen", "lift it, or leave it out if it is not meant to be dark", "edit__grade")
        elif len(rows) > 3 and sharp < 0.35 * middle:
            _find(out, 1, a, "this shot is much softer than the others", "a blurred shot looks like an accident between sharp ones", "use a sharper moment of the clip, unless it is meant to be soft", "create__choose_assets")
        if m["clipped_white_percent"] > 12:
            _find(out, 1, a, f"{m['clipped_white_percent']:.0f} percent of this shot is pure white", "detail there can't come back", "lower the brightness, or choose another moment", "edit__grade")


def _timeline(out):
    """Effects and structure of the open timeline."""
    items = [i for i in E._items() if i["track_type"] == "video"]
    if not items:
        return None
    base, fps = min(i["start"] for i in items), float(E._clock()[0])
    names, on = {}, 0
    for k in range(0, len(items), 40):
        for row in E._list(E._b("fx_info", item_ids=[i["id"] for i in items[k:k + 40]])):
            mine = [c["name"][len(E.OURS):].split(" [")[0] for c in row["comps"] if c["name"].startswith(E.OURS)]
            on += bool(mine)
            for n in mine:
                names[n] = names.get(n, 0) + 1
    if len(items) >= 4 and on > 0.5 * len(items):
        _find(out, 2, None, f"{on} of {len(items)} clips have an effect", "when everything is special, nothing is", "keep effects where the story turns and remove the rest", "edit__remove_look")
    for n, count in names.items():
        if count > 3 and n not in ("grain", "vignette", "soft_background"):
            _find(out, 1, None, f"the effect {n} is used {count} times", "the viewer notices the trick instead of the moment", "keep the strongest one or two", "edit__remove_look")
    return {"clips": len(items), "with_effects": on, "effects": names, "cuts": sorted({(i["start"] - base) / fps for i in items})}


def review(path=None, music_path=None, music_start=0.0, timeline=False, cuts=None, voice=False, expect=None):
    """expect: the limits of this kind of piece (first_shot, hold, loudness), from the studio."""
    out, images, result = [], [], {}
    if timeline:
        result["timeline"] = _timeline(out)
        cuts = cuts or (result["timeline"] or {}).pop("cuts", None)
    if path:
        f = A.facts(path)
        if not f.get("width"):
            raise ValueError("this file has no picture")
        end = f["seconds"]
        shots = [[a, b] for a, b in zip([0.0, *cuts], [*cuts, end]) if b - a > 0.001] if (cuts := sorted({c for c in cuts or [] if 0.01 < c < end - 0.01})) else A.shots_of(path, end)
        song = A.music(music_path, voice) if music_path else None
        if not song and f["sound"]:
            try:
                song = A.music(path, voice)
            except ValueError:
                song = None
        out += structure(shots, song, music_start if music_path else 0.0, expect)
        worst = _cut_checks(path, shots, out)
        _shot_checks(path, shots, out)
        qc = E.qc_file({"path": path})["qc"]
        for a, b in qc["black_segments"]:
            _find(out, 2, a, f"the picture is black for {b - a:.1f} s", "a hole, unless the sound carries it", "close the gap, or keep it on purpose before a big moment")
        for t in qc["frozen_at_seconds"]:
            _find(out, 1, t, "the picture stands still for 2 s or more", "nothing keeps the eye", "fine for a title; give a photo a slow move", "edit__add_effect")
        if not f["sound"]:
            _find(out, 1, None, "there is no sound", "half of the feeling is missing", "add music or the scene's own sound, or say that it is meant to be silent")
        elif (qc["true_peak_dbfs"] or -99) > -1:
            _find(out, 2, None, f"the sound peaks at {qc['true_peak_dbfs']} dBFS", "it can crackle after uploading", "lower the loudest track by 2 dB", "edit__set_audio")
        aim, is_ = (expect or {}).get("loudness"), qc["integrated_lufs"]
        if f["sound"] and aim is not None and is_ is not None and abs(is_ - aim) > 3:
            _find(out, 1, None, f"the whole piece is at {is_} LUFS, {aim} is usual for this kind", "it will sound weaker or harsher than what plays before it", "bring the loudness closer", "edit__normalize_audio")
        result.update(seconds=end, rhythm=A.rhythm(shots), loudness=qc["integrated_lufs"])
        few = shots if len(shots) <= 20 else [shots[round(i * (len(shots) - 1) / 19)] for i in range(20)]
        images.append({"label": f"{len(few)} shots in order", "data": A.sheet([(path, (a + b) / 2) for a, b in few])})
        if worst:
            images.append({"label": "just before | just after the weakest cuts, at " + ", ".join(f"{c:.1f} s" for c in worst),
                           "data": A.sheet([(path, t) for c in worst for t in (max(0, c - 0.12), c + 0.08)], columns=2)})
    elif result.get("timeline") and cuts:
        ends = [*cuts[1:], cuts[-1] + 1]
        out += [x for x in structure([[a, b] for a, b in zip(cuts, ends)], expect=expect) if x["what"][:13] != "the last shot"]
        result["note"] = "Only the structure was checked. Export a small file and pass its path to have the picture and sound checked."
    out.sort(key=lambda x: (-x["severity"], x["at"] or 0))
    score = max(0, 100 - sum({3: 12, 2: 7, 1: 2}[x["severity"]] for x in out))
    return {**result, "technical_score": score, "findings": out[:25], "more_findings": max(0, len(out) - 25), "answer_these_yourself": STORY,
            "limits": "The score counts measurable faults only. A fault made on purpose is not a fault: say so and keep it.", "_images": images}
