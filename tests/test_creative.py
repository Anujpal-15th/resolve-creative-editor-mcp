"""The creative modules with real FFmpeg on made-up pictures and sound, and the whole path from reference to finished edit on the fake Resolve."""
import json
import math
import os
import pathlib
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
os.environ.setdefault("RESOLVE_BRIDGE_DIR", tempfile.mkdtemp())
import editor_tools as E
import mcp_server as M
from creative import analysis, capabilities, critic, library, projects, recipes, store, tools

import test_bridge_ops as Ops

WORK = tempfile.mkdtemp()


def ffmpeg(*args):
    subprocess.run([M._binary("ffmpeg", "FFMPEG"), "-nostdin", "-v", "error", "-y", *args], check=True, timeout=120)


def song(path, bpm=120, seconds=24, loud_from=12):
    """Clicks on the beat over a tone; quiet first, then with bass and much louder."""
    rate, beat, data = 11025, 60 / bpm, []
    for i in range(int(rate * seconds)):
        t = i / rate
        full = t >= loud_from
        since = t % beat
        v = (0.75 if full else 0.15) * math.exp(-since * 30) * math.sin(6.283 * 1200 * t) + (0.25 if full else 0.02) * math.sin(6.283 * 220 * t)
        if full:
            v += 0.35 * math.exp(-since * 12) * math.sin(6.283 * 70 * t)
        data.append(int(max(-1, min(1, v * 0.7)) * 32000))
    with wave.open(path, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(rate)
        w.writeframes(struct.pack(f"<{len(data)}h", *data))
    return path


def film(path, shots, sound=None, size="320x180"):
    """shots: [(lavfi source, seconds)]"""
    inputs = [x for s, n in shots for x in ("-f", "lavfi", "-t", str(n), "-i", s)]
    graph = "".join(f"[{i}:v]scale={size.replace('x', ':')},setsar=1,fps=25,format=yuv420p[v{i}];" for i in range(len(shots))) + "".join(f"[v{i}]" for i in range(len(shots))) + f"concat=n={len(shots)}[v]"
    ffmpeg(*inputs, *(["-i", sound] if sound else []), "-filter_complex", graph, "-map", "[v]", *(["-map", f"{len(shots)}:a", "-shortest"] if sound else []), path)
    return path


ASPECT = {"observed": "one person is held in the frame", "why_it_works": "the viewer has somebody to follow", "principle": "keep one subject from start to end"}
BLUEPRINT = {"summary": "calm then release", "aspects": {k: ASPECT for k in projects.ASPECTS}, "do_not_copy": ["red umbrella"]}


def concepts():
    base = {"principles": ["storytelling", "pacing", "lighting"], "typography": "one thin word", "differs_from_reference": "other people, place and question"}
    return [
        {**base, "title": "Last bus", "logline": "A driver finishes the final route of a career", "story": "Empty seats tell who used to ride", "emotion": "bittersweet", "opening": "hands on a steering wheel in the dark",
         "visual_approach": "night windows, amber lamps, reflections", "pacing": "long holds, one quick burst of faces", "music_direction": "solo piano that stops before the end"},
        {**base, "title": "Kitchen race", "logline": "Two sisters cook against the clock", "story": "Rivalry turns into a shared dinner", "emotion": "joyful", "opening": "a knife hits the board on the first drum",
         "visual_approach": "bright overhead shots, saturated vegetables", "pacing": "fast from the start, sudden stillness at the table", "music_direction": "claps and hand drums"},
        {**base, "title": "Snow map", "logline": "Footprints lead a child to a hidden pond", "story": "Following something unknown becomes courage", "emotion": "wonder", "opening": "a single footprint filling with snow",
         "visual_approach": "wide white landscapes, tiny figure, blue shadows", "pacing": "slow growth, each shot wider than the last", "music_direction": "soft strings rising by layers"}]


class Memory(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(M, "DIR", tempfile.mkdtemp())
        patch.start()
        self.addCleanup(patch.stop)

    def test_shipped_lessons_are_complete_and_different(self):
        rows = library.seeds()
        self.assertEqual(len({r["id"] for r in rows}), len(rows))
        for i, r in enumerate(rows):
            self.assertIn(r["topic"], library.TOPICS)
            self.assertTrue(all(len(r[k]) > 8 for k in ("technique", "why", "use_when", "avoid")), r)
            for other in rows[i + 1:]:
                if other["topic"] == r["topic"]:
                    self.assertLess(library.alike(r["technique"], other["technique"]), library.SAME, (r["technique"], other["technique"]))

    def test_the_same_lesson_is_counted_not_repeated(self):
        a = library.learn("camera", "Track a bicycle wheel through tall grass", "Foreground passing by gives speed", "cycling or running footage", "Grass that hides the rider", ["sport"])
        b = library.learn("camera", "Track the bicycle wheel through the tall grass", "Foreground passing by gives speed", "cycling or running footage", "Grass that hides the rider", ["outdoor"])
        self.assertFalse(a["merged_with_existing"])
        self.assertTrue(b["merged_with_existing"])
        self.assertEqual(len(store.every("lesson")), 1)
        self.assertEqual(store.every("lesson")[0]["times_seen"], 2)
        self.assertEqual(store.every("lesson")[0]["tags"], ["outdoor", "sport"])

    def test_general_lessons_hold_nothing_personal(self):
        for text in (r"the clip in D:\holiday worked best", "ask me@example.com first", "holiday_01.mp4 was the best opening", "see https://example.com/x"):
            with self.assertRaises(ValueError):
                library.learn("pacing", text, "because it was calm", "calm openings", "loud openings")
        self.assertEqual(store.every("lesson"), [])

    def test_taste_steers_the_advice_and_can_change(self):
        before = library.search("sad memory film, goodbye")["lessons"]
        self.assertTrue(before)
        first = before[0]
        library.feedback(first["technique"], "rejected", "too slow for me")
        after = library.search("sad memory film, goodbye", 20)
        self.assertNotEqual(after["lessons"][0]["id"], first["id"])
        self.assertEqual(after["lessons"][-1]["user_rejected_this"], "too slow for me")
        self.assertEqual(len(after["user_taste"]["rejected"]), 1)
        self.assertEqual(library.feedback(first["technique"], "approved")["changed_mind"], True)
        self.assertEqual(len(store.every("preference")), 1)
        self.assertEqual(store.every("lesson"), [])  # taste never becomes a general lesson
        self.assertNotIn("preference", json.dumps(tools.run("library", {"action": "share"})["new_lessons"]))

    def test_taste_in_one_context_stays_there(self):
        library.feedback("handwritten titles", "rejected", "", ["wedding"])
        self.assertEqual(library.search("game montage")["user_taste"]["rejected"], [])
        self.assertEqual(len(library.search("wedding film")["user_taste"]["rejected"]), 1)

    def test_weak_blueprints_and_copies_are_refused(self):
        p = projects.start("t", "a calm film", reference="ref.mp4")["id"]
        with self.assertRaisesRegex(ValueError, "lighting"):
            projects.set_blueprint(p, {"aspects": {k: ASPECT for k in projects.ASPECTS if k != "lighting"}, "do_not_copy": ["x"]})
        with self.assertRaisesRegex(ValueError, "do_not_copy"):
            projects.set_blueprint(p, {**BLUEPRINT, "do_not_copy": []})
        projects.set_blueprint(p, BLUEPRINT)
        good = concepts()
        for change, message in (({2: {**good[0], "title": "Other name"}}, "nearly the same"), ({1: {**good[1], "opening": "a red umbrella opens"}}, "belongs to the reference"),
                                ({0: {**good[0], "principles": ["pacing"]}}, "at least 3")):
            with self.assertRaisesRegex(ValueError, message):
                projects.set_concepts(p, [change.get(i, c) for i, c in enumerate(good)])
        projects.set_concepts(p, good)
        projects.choose(p, 2, "most energy", True)
        self.assertEqual([x["verdict"] for x in store.every("preference")], ["approved"])  # the other two were not rejected

    def test_plans_need_real_tools_purposes_and_abilities(self):
        p = projects.start("t", "a calm film")["id"]
        projects.set_blueprint(p, BLUEPRINT), projects.set_concepts(p, concepts()), projects.choose(p, 1, "fits", False)
        self.assertEqual(store.every("preference"), [])  # the editor's own choice is not the user's taste
        run = lambda *steps: tools.run("project", {"action": "plan", "id": p, "steps": list(steps)})["reason"]
        self.assertIn("no tool", run({"tool": "edit__make_it_nice", "purpose": "make it nicer to watch"}))
        self.assertIn("unknown argument", run({"tool": "edit__set_fades", "args": {"item_ids": ["x"], "fade": 3}, "purpose": "end the chapter softly"}))
        self.assertIn("story", run({"tool": "by_hand", "purpose": ""}))
        self.assertIn("can't be done", run({"tool": "by_hand", "purpose": "show the hologram city", "needs": ["holographic volumetric capture"]}))

    def test_gaps_are_kept_until_a_test_closes_them(self):
        need = "underwater caustic projection"
        self.assertEqual(capabilities.solve(need)["status"], "gap")
        g = capabilities.gap(need, "the pool scene needs it", "C1", 4)
        self.assertEqual(capabilities.gap(need, "again", "C1", 4)["id"], g["id"])
        with self.assertRaises(ValueError):
            capabilities.solved(g["id"], "a noise node", "works")
        capabilities.solved(g["id"], "recipe caustics", "test_caustics passed and three frames were compared")
        self.assertEqual(capabilities.solve(need)["status"], "available")

    def test_studio_features_get_an_honest_answer(self):
        have = capabilities.scan()
        self.assertEqual(have["resolve"]["edition"], "unknown")  # nobody answered, so nothing is claimed
        self.assertEqual(capabilities.solve("denoise this grainy clip", have)["use"]["tool"], "create__clean_clip")
        without = {**have, "ffmpeg_filters": None}
        self.assertNotEqual(capabilities.solve("denoise this grainy clip", without)["use"].get("tool"), "create__clean_clip")
        with_fusion = lambda ok: {**have, "fusion_tools": {t: ok for t in capabilities.FUSION}}
        self.assertEqual(capabilities.solve("particles", with_fusion(True))["status"], "available")
        self.assertEqual(capabilities.solve("particles", with_fusion(False))["status"], "gap")
        for word in ("denoise", "stabilize", "particles", "tracking"):
            self.assertIsNotNone(capabilities.find(word), word)
        self.assertIsNone(capabilities.find("hologram"))
        for name, row in capabilities.table().items():
            for o in row["options"]:
                if o.get("tool"):
                    self.assertIn(o["tool"], tools._tool_names(), name)
                self.assertLessEqual(set(o.get("filters", [])), set(capabilities.FILTERS))
                self.assertLessEqual(set(o.get("fusion", [])), set(capabilities.FUSION))


class Recipes(unittest.TestCase):
    NEEDS = {"follow_window": {"path": [[0, 0.2, 0.3], [40, 0.6, 0.5]]}, "title": {"text": "Hello"}, "lower_third": {"text": "Name", "second": "Place"}}

    def test_every_recipe_builds_a_connected_graph(self):
        for name in recipes.RECIPES:
            nodes, used, moments = recipes.build(name, self.NEEDS.get(name, {}), 90, (1080, 1920), (1920, 1080))
            made = {"clip"}
            for n in nodes:
                self.assertIn(n["tool"], recipes.GRAPH_TOOLS)
                self.assertLessEqual(set(n.get("from", {}).values()), made, name)
                for keys in n.get("keys", {}).values():
                    at = [k[0] for k in keys]
                    self.assertEqual(at, sorted(set(at)), name)
                    self.assertTrue(0 <= at[0] and at[-1] < 90, name)
                made.add(n["id"])
            used_by_others = {i for n in nodes for i in n.get("from", {}).values()}
            self.assertEqual({n["id"] for n in nodes} - used_by_others, {nodes[-1]["id"]}, name)  # nothing hangs loose
            self.assertIn("clip", used_by_others)
            self.assertTrue(moments and all(0 <= m < 90 for m in moments))

    def test_controls_are_checked(self):
        for name, bad in (("spotlight", {"width": 9}), ("spotlight", {"glow": 1}), ("title", {}), ("follow_window", {}), ("follow_window", {"path": [[0, 0.5, 0.5], [500, 0.5, 0.5]]}),
                          ("duotone", {"dark": [0, 0]}), ("light_sweep", {"at": 89})):
            with self.assertRaises(ValueError, msg=(name, bad)):
                recipes.build(name, bad, 90, (1920, 1080), (1920, 1080))

    def test_the_default_blur_really_covers_what_it_should_hide(self):
        """Live, the default left a window readable: its soft edge was wider than the window itself."""
        for width, tall, soft in ((0.06, 1.2, None), (0.02, 0.3, None), (0.25, 1.2, 0.8), (0.12, 3, 0.02)):
            controls = {"path": [[0, 0.5, 0.5], [89, 0.5, 0.5]], "effect": "blur", "width": width, "tall": tall, **({} if soft is None else {"soft": soft})}
            window, blur = recipes.build("follow_window", controls, 90, (1920, 1080), (1920, 1080))[0]
            full = [window["inputs"][k] / 2 - window["inputs"]["SoftEdge"] for k in ("Width", "Height")]  # inside this the blur is at full strength
            self.assertGreater(min(full), 0, controls)
            self.assertLessEqual((width / 2 / full[0]) ** 2 + (width * tall / 2 / full[1]) ** 2, 1, controls)  # the corners too
            self.assertGreaterEqual(blur["inputs"]["XBlurSize"], 40, controls)
        outside = recipes.build("follow_window", {"path": [[0, 0.5, 0.5], [89, 0.5, 0.5]]}, 90, (1920, 1080), (1920, 1080))[0][0]
        self.assertEqual((outside["inputs"]["Invert"], outside["inputs"]["Width"]), (1, 0.25))  # keeping a subject sharp is as before

    def test_light_sweep_is_out_of_the_picture_before_and_after(self):
        """Live, a wide steep beam stayed on screen for the whole clip."""
        for w, h in ((1920, 1080), (1080, 1920)):
            for width in (0.02, 0.12, 0.6):
                for angle in (-60, 0, 20, 60):
                    _, beam, _ = recipes.build("light_sweep", {"width": width, "angle": angle}, 90, (w, h), (1920, 1080))[0]
                    nx, ny, reach = math.cos(math.radians(angle)), math.sin(math.radians(angle)), width / 2 + beam["inputs"]["SoftEdge"]
                    sides = []
                    for _, x, y in beam["keys"]["Center"]:  # how far each corner of the picture is from the middle of the beam, in picture widths
                        far = [(cx - x) * nx + (cy - y) * h / w * ny for cx in (0, 1) for cy in (0, 1)]
                        self.assertGreaterEqual(min(map(abs, far)), reach - 1e-4, (w, width, angle))
                        sides.append(far[0] > 0)
                    self.assertNotEqual(*sides)  # and it crosses in between


class Seeing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        patch = mock.patch.object(M, "DIR", tempfile.mkdtemp())
        patch.start()
        cls.addClassCleanup(patch.stop)
        cls.song = song(os.path.join(WORK, "song.wav"))
        cls.film = film(os.path.join(WORK, "film.mp4"), [("testsrc2=s=320x180", 2), ("color=c=0x883311:s=320x180", 1), ("mandelbrot=s=320x180", 3), ("color=c=0x113388:s=320x180", 2)], cls.song)

    def test_song_tempo_sections_and_change(self):
        m = analysis.music(self.song)
        self.assertAlmostEqual(m["tempo"]["bpm"], 120, delta=1.5)
        self.assertTrue(m["steady_beat"])
        self.assertLess(max(min(abs(b - k * 0.5) for k in range(60)) for b in m["beats"]), 0.06)  # still on the beat at the end
        self.assertTrue(any(abs(t - 12) < 1.1 for t in m["changes"]), m["sections"])
        self.assertLess(m["sections"][0]["energy"], 0.35)
        points = analysis.cut_points({**m, "phrases": [{"start": 13.1, "end": 15.9, "text": "la"}]}, 6, 12)
        self.assertTrue(any("music changes" in p["why"] and abs(p["at"] - 6) < 1.1 for p in points))
        early, late = [p for p in points if p["at"] < 5], [p for p in points if p["at"] > 7]
        self.assertLess(len(early), len(late))  # calm music, fewer cuts
        self.assertTrue(any(p.get("careful") for p in points))

    def test_uneven_sound_has_no_beat(self):
        path = os.path.join(WORK, "wind.wav")
        ffmpeg("-f", "lavfi", "-t", "15", "-i", "anoisesrc=c=pink:a=0.3:seed=4,tremolo=f=0.13:d=0.6", path)
        self.assertFalse(analysis.music(path)["steady_beat"])

    def test_reference_video(self):
        r, picture = analysis.reference(self.film)
        self.assertEqual(r["rhythm"]["shots"], 4)
        for cut, want in zip([s["start"] for s in r["shot_list"][1:]], (2, 3, 6)):
            self.assertAlmostEqual(cut, want, delta=0.08)
        self.assertEqual(picture[:2], b"\xff\xd8")
        with mock.patch.object(analysis, "_video", side_effect=AssertionError("measured twice")):
            self.assertEqual(analysis.reference(self.film)[0]["rhythm"], r["rhythm"])

    def test_camera_movement(self):
        still = os.path.join(WORK, "wide.png")
        ffmpeg("-f", "lavfi", "-i", "cellauto=s=80x45:rule=110:seed=3:scroll=1,scale=1280x720:flags=bicubic", "-frames:v", "1", still)
        for move, want in (("crop=640:360:x='t*80':y=180", "pans right"), ("crop=640:360:x='400-t*80':y=180", "pans left"), ("crop=640:360:x=300:y=180", "still"),
                           ("zoompan=z='1+on*0.006':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d=1:s=640x360:fps=25", "pushes in")):
            path = os.path.join(WORK, "move.mp4")
            ffmpeg("-loop", "1", "-framerate", "25", "-t", "4", "-i", still, "-vf", move + ",format=yuv420p", path)
            self.assertIn(want, analysis.movement(analysis._grey(path))["camera"], move)

    def test_reference_photo(self):
        path = os.path.join(WORK, "photo.png")
        ffmpeg("-f", "lavfi", "-i", "color=c=0xcc6622:s=400x300", "-frames:v", "1", path)
        r = tools.run("analyze", {"path": path, "kind": "reference"})
        self.assertEqual((r["kind"], r["palette"]["harmony"], r["light"]["temperature"]), ("photo", "one hue", "warm"))
        self.assertEqual(len(r["_images"]), 1)

    def test_choosing_material(self):
        folder = tempfile.mkdtemp()
        film(os.path.join(folder, "dark_blur.mp4"), [("testsrc2=s=320x180,eq=brightness=-0.45,gblur=sigma=12", 3)])
        film(os.path.join(folder, "bright_sharp.mp4"), [("testsrc2=s=320x180", 3)])
        film(os.path.join(folder, "upright.mp4"), [("testsrc2=s=180x320", 3)], size="180x320")
        r = tools.run("choose_assets", {"kind": "footage", "paths": [folder], "roles": [{"role": "opening", "seconds": 1, "light": "bright"}, {"role": "too long", "seconds": 30}]})
        self.assertIn("bright_sharp", r["roles"][0]["choices"][0]["path"])
        self.assertEqual(len(r["clips"]), 3)
        self.assertTrue(any("upright" in c for row in r["clips"] if "upright" in row["path"] for c in row["concerns"]))
        calm = song(os.path.join(folder, "calm_to_loud.wav"))
        flat = os.path.join(folder, "flat.wav")
        ffmpeg("-f", "lavfi", "-t", "24", "-i", "sine=f=220", flat)
        with open(os.path.join(folder, "flat.licence.txt"), "w") as f:
            f.write("CC0")
        r = tools.run("choose_assets", {"kind": "music", "paths": [folder], "energy": [0, 0, 1, 1], "bpm": [110, 130], "seconds": 20})
        self.assertEqual(r["songs"][0]["path"], calm)
        self.assertIn("unknown", r["songs"][0]["licence"])
        self.assertEqual(r["songs"][1]["licence"]["says"], "CC0")
        r = tools.run("choose_assets", {"kind": "sounds", "paths": [folder], "need": "calm"})
        self.assertEqual([s["path"] for s in r["sounds"]], [calm])
        self.assertEqual(analysis.pick_fonts("epic", ["Impact", "Arial"])["fonts"][0]["installed"], ["Impact"])

    def test_critic_finds_planted_faults_and_leaves_a_good_cut_alone(self):
        same = "testsrc2=s=320x180"
        bad = film(os.path.join(WORK, "bad.mp4"), [("mandelbrot=s=320x180", 6), (same, 1), (same.replace("testsrc2=", "testsrc2=d=1:"), 1), ("color=c=black:s=320x180", 1), ("smptebars=s=320x180", 1), ("rgbtestsrc=s=320x180", 0.08), ("smptehdbars=s=320x180", 1)])
        r = critic.review(bad, cuts=[6, 7, 8, 9, 10, 10.08])
        said = " | ".join(f["what"] for f in r["findings"])
        for fault in ("first shot lasts", "almost the same", "black", "shows for only", "no sound"):
            self.assertIn(fault, said)
        jump = next(f for f in r["findings"] if "almost the same" in f["what"])
        self.assertEqual(jump["at"], 7)
        good = critic.structure([[0, 1.5], [1.5, 2], [2, 4.5], [4.5, 5], [5, 6], [6, 9]])
        self.assertEqual(good, [])
        even = critic.structure([[i, i + 1] for i in range(8)])
        self.assertIn("every shot lasts", even[0]["what"])
        m = analysis.music(self.song)
        off = critic.structure([[0, 1.25], [1.25, 3.77], [3.77, 5.24], [5.24, 7.26], [7.26, 8.73], [8.73, 24]], m)
        self.assertTrue(any("on a beat" in f["what"] for f in off))
        self.assertTrue(any("music changes here" in f["what"] for f in off))

    def test_previews_compare_approaches(self):
        seg = lambda start, seconds, **k: {"path": self.film, "start": start, "seconds": seconds, **k}
        calm = {"name": "Calm", "approach": "long holds", "segments": [seg(0, 1.5), seg(6, 1.9, transition="dip", why="a new chapter begins")]}
        r = tools.run("previews", {"options": [calm, {"name": "Quick", "approach": "starts in the middle", "segments": [seg(3, 0.6), seg(0, 0.4), seg(4, 1.5)]}], "music": {"path": self.song, "start": 12}})
        self.assertEqual({p["name"] for p in r["previews"]}, {"Calm", "Quick"})
        for p in r["previews"]:
            f = analysis.facts(p["path"])
            self.assertAlmostEqual(f["seconds"], p["seconds"], delta=0.15)
            self.assertTrue(f["sound"])
        self.assertEqual(len(r["_images"]), 2)
        calm["segments"][1].pop("why")
        self.assertIn("say why", tools.run("previews", {"options": [calm, calm]})["reason"])

    def test_cleaning_makes_a_better_new_file(self):
        noisy = os.path.join(WORK, "noisy.mp4")
        ffmpeg("-f", "lavfi", "-t", "4", "-i", "smptebars=s=640x360:r=25", "-f", "lavfi", "-t", "4", "-i", "sine=f=300,volume='if(lt(mod(t,2),1),0.5,0)':eval=frame[a];anoisesrc=a=0.03:seed=2[n];[a][n]amix=2:normalize=0",
               "-vf", "noise=alls=24:allf=t,format=yuv420p", "-c:v", "libx264", "-crf", "8", noisy)
        before = pathlib.Path(noisy).read_bytes()
        shown = tools.run("clean_clip", {"path": noisy, "clean": ["picture", "sound"]})
        self.assertEqual(shown["_operation"]["status"], "preview")
        self.assertNotIn("path", shown)
        r = tools.run("clean_clip", {"path": noisy, "clean": ["picture", "sound", "shake", "frame_rate"], "fps": 30, "confirm": True})
        self.assertEqual(r["_operation"]["status"], "success", r)
        self.assertLess(r["picture_noise"]["after"], 0.6 * r["picture_noise"]["before"])
        self.assertLess(r["quiet_parts_db"]["after"], r["quiet_parts_db"]["before"] - 5)
        self.assertEqual(analysis.facts(r["path"])["fps"], 30)
        self.assertEqual(pathlib.Path(noisy).read_bytes(), before)

    def test_scopes_and_skin(self):
        import effects
        path = os.path.join(WORK, "skin.png")
        ffmpeg("-f", "lavfi", "-i", "color=c=0xc68863:s=160x90", "-frames:v", "1", path)
        self.assertEqual(effects.scopes(path)[:2], b"\xff\xd8")
        seen = effects.skin(effects.pixels(path))
        self.assertLess(abs(seen["skin_line_off_degrees"]), 12)
        self.assertEqual(effects.skin([(0.1, 0.3, 0.8)] * 100), {})


@unittest.skipUnless(Ops.lua_mod, "needs lupa")
class WholeWorkflow(unittest.TestCase):
    """Reference -> principles -> concepts -> choice -> plan -> edit in (fake) Resolve -> lessons."""
    edit, place, start = Ops.On211.edit, Ops.On211.place, Ops.On211.start
    version = "21.1"

    def setUp(self):
        capabilities._memo.clear()
        self.start()

    def call(self, **a):
        return tools.run("project", a)

    def planned(self, steps):
        p = self.call(action="start", name="Bus", brief="sad goodbye, night, slow piano", reference="ref.mp4")
        self.assertTrue(p["from_the_library"]["lessons"])
        i = p["project"]["id"]
        self.call(action="blueprint", id=i, blueprint=BLUEPRINT)
        self.call(action="concepts", id=i, concepts=concepts())
        self.call(action="choose", id=i, number=1, reason="closest to the feeling", chosen_by_user=True)
        r = self.call(action="plan", id=i, steps=steps)
        self.assertEqual(r.get("steps"), len(steps), r)
        return i

    def test_scan_reads_resolve(self):
        have = capabilities.scan(True)
        self.assertEqual((have["resolve"]["edition"], have["resolve"]["answered_now"]), ("free", True))
        self.assertIn("Arial", have["fonts"])
        self.assertTrue(have["fusion_tools"]["Merge"])
        self.assertEqual([k for k, v in have["fusion_tools"].items() if not v], ["RemoveNoise"])  # the planar tracker is there on free Resolve

    def test_every_recipe_goes_onto_a_clip_and_off_again(self):
        def spare(*_):
            handle, path = tempfile.mkstemp()
            os.close(handle)
            return path, (1920, 1080)
        for n, name in enumerate(recipes.RECIPES):
            if name == "soft_background":
                continue
            item = self.place(Ops.START + n * 200, 90)
            controls = Recipes.NEEDS.get(name, {})
            with mock.patch.object(E, "_framing_shot", side_effect=spare):
                self.edit("apply_recipe", "preview", item_id=item["id"], recipe=name, controls=controls)
                r = self.edit("apply_recipe", None, item_id=item["id"], recipe=name, controls=controls, confirm=True)
            self.assertEqual(r["_operation"]["status"], "success", (name, r))
            made, quarter = self.host.noted("comp"), self.host.noted("quarter")
            self.host.notes.clear()
            self.assertIn("uses MediaIn", made, name)  # the output leads back to the clip
            self.assertGreater(len([x for x in made if "=" in x or x.endswith(" moves")]), 0, name)
            if name == "dust":  # live, it was invisible: a 3D scene of single points
                for setting in ("pRender.OutputMode=TwoD", "pEmitter.Style=ParticleStyleBlob", "pEmitter.Region=RectRgn", "pEmitter.RectRgn.Width=1"):
                    self.assertIn(setting, made)
            if name == "follow_window":  # a steadily moving subject must stay inside the window between two points
                a, b = controls["path"][0][1], controls["path"][1][1]
                self.assertAlmostEqual(float(quarter[-1]), a + (b - a) / 4, places=4)
            self.edit("remove_look", item_ids=[item["id"]], what="effect", confirm=True)
            self.assertFalse([c for c in E._b("fx_info", item_ids=[item["id"]])[0]["comps"] if c["name"].startswith(E.OURS)], name)

    def test_from_reference_to_lessons(self):
        clip = {"clip": "a.mp4", "start_frame": 0, "end_frame": 60, "record": Ops.START}
        i = self.planned([{"tool": "edit__place_clips", "args": {"clips": [clip]}, "purpose": "the empty bus opens the story"},
                          {"tool": "by_hand", "purpose": "record the driver's voice", "fallback": "use a title"},
                          {"tool": "edit__place_clips", "args": {"clips": [{**clip, "record": Ops.START + 30}]}, "purpose": "the first passenger appears"},
                          {"tool": "edit__add_markers", "args": {"markers": [{"at": Ops.START + 10, "name": "piano stops"}]}, "purpose": "remember where the music stops"}])
        self.assertIn("preview it again", self.call(action="run", id=i, confirm=True)["reason"])
        self.assertEqual(self.call(action="run", id=i)["_operation"]["status"], "preview")
        self.assertEqual(E._items(), [])  # a preview edits nothing
        r = self.call(action="run", id=i, confirm=True)
        self.assertEqual(r["waiting_for"]["n"], 2)
        self.assertEqual(len([x for x in E._items() if x["track_type"] == "video"]), 1)
        self.call(action="step", id=i, number=2, status="done")
        self.call(action="run", id=i)
        r = self.call(action="run", id=i, confirm=True)  # step 3 lands on step 1's clip
        self.assertEqual(r["stopped_at"], 3)
        self.call(action="step", id=i, number=3, args={"clips": [{**clip, "record": Ops.START + 60}]})
        self.assertIn("preview it again", self.call(action="run", id=i, confirm=True)["reason"])
        self.call(action="run", id=i)
        r = self.call(action="run", id=i, confirm=True)
        self.assertEqual(r["_operation"]["status"], "success", r)
        E.invalidate()
        self.assertEqual(sorted(x["start"] for x in E._items() if x["track_type"] == "video"), [Ops.START, Ops.START + 60])
        backups = [t for t in E._b("list_timelines") if t != "Main"]
        self.assertEqual(len(backups), 1)  # one backup for the whole plan
        look = tools.run("critique", {"timeline": True, "project": i})
        self.assertEqual(look["timeline"]["clips"], 2)
        done = self.call(action="finish", id=i, lessons=[{"topic": "storytelling", "technique": "Let empty seats stand for absent people", "why": "Absence is felt when its place is seen",
                                                         "use_when": "goodbye and loss", "avoid": "Explaining it with a title", "tags": ["sad"]}])
        self.assertEqual(len(done["learned"]), 1, done)
        self.assertEqual(projects.load(i)["stage"], "finished")
        self.assertIn("Let empty seats stand for absent people", [x["technique"] for x in library.search("sad goodbye loss", 10)["lessons"]])

    def test_a_silent_resolve_is_never_asked_twice(self):
        clip = {"clip": "a.mp4", "start_frame": 0, "end_frame": 60, "record": Ops.START}
        i = self.planned([{"tool": "edit__place_clips", "args": {"clips": [clip]}, "purpose": "the empty bus opens the story"}])
        self.call(action="run", id=i)
        real = E.run
        with mock.patch.object(E, "run", side_effect=lambda n, a: real(n, a) if n == "snapshot_timeline" else (_ for _ in ()).throw(TimeoutError("no answer"))):
            r = self.call(action="run", id=i, confirm=True)
        self.assertEqual(r["stopped_at"], 1)
        self.assertIn("may or may not", self.call(action="run", id=i, confirm=True)["reason"])


if __name__ == "__main__":
    unittest.main()
