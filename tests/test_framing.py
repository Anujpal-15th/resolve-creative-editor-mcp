"""Framing: the maths, the FFmpeg preview checked pixel by pixel, and both tools against a small fake.

The preview renderer and the maths are written separately, so a mark landing where the maths says is a real check.
Whether Resolve itself moves and rotates the same way needs a real Resolve.
"""
import base64, os, pathlib, random, shutil, subprocess, sys, tempfile, unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["RESOLVE_BRIDGE_DIR"] = tempfile.mkdtemp()
import editor_tools as E
import framing as F
import mcp_server as M
import unified_server as U

HD = (1920, 1080)
NEUTRAL = {"zoom": 1.0, "pan": 0.0, "tilt": 0.0, "angle": 0.0}
FOLDER = tempfile.mkdtemp()


def show(source, view, point):
    """Where a point of the current picture ends up after the new framing."""
    return F.to_picture(F.to_source(point, HD, NEUTRAL), HD, view)


class Maths(unittest.TestCase):
    def test_nothing_to_fix_changes_nothing(self):
        view, notes = F.solve(HD, HD, NEUTRAL)
        self.assertEqual((view, notes), (NEUTRAL, []))

    def test_subject_reaches_the_target_without_black_edges(self):
        view, notes = F.solve(HD, HD, NEUTRAL, subject=(0.5, 0.45), target=(1 / 3, 1 / 3), max_zoom=2)
        x, y = show(HD, view, (0.5, 0.45))
        self.assertAlmostEqual(x, 1 / 3, 3)
        self.assertAlmostEqual(y, 1 / 3, 3)
        self.assertTrue(F.covers(HD, HD, view))
        self.assertEqual(notes, [])

    def test_default_target_uses_thirds_and_lead_room(self):
        self.assertEqual(F.default_target((0.45, 0.6)), (0.5, 1 / 3))
        self.assertEqual(F.default_target((0.7, 0.6)), (2 / 3, 1 / 3))
        self.assertEqual(F.default_target((0.5, 0.6), "left"), (2 / 3, 1 / 3))
        self.assertEqual(F.default_target((0.5, 0.6), "right"), (1 / 3, 1 / 3))

    def test_zoom_limit_gets_as_close_as_it_can(self):
        view, notes = F.solve(HD, HD, NEUTRAL, subject=(0.9, 0.5), target=(0.5, 0.5), max_zoom=1.2)
        self.assertEqual(view["zoom"], 1.2)
        self.assertTrue(F.covers(HD, HD, view))
        x, _ = show(HD, view, (0.9, 0.5))
        self.assertTrue(0.5 < x < 0.9)
        self.assertTrue(notes)

    def test_level_line_becomes_horizontal_or_vertical(self):
        for line in ((0.1, 0.5, 0.9, 0.56), (0.5, 0.1, 0.53, 0.9)):
            view, _ = F.solve(HD, HD, NEUTRAL, level=line)
            (ax, ay), (bx, by) = show(HD, view, line[:2]), show(HD, view, line[2:])
            self.assertAlmostEqual(min(abs(ax - bx) * 1920, abs(ay - by) * 1080), 0, 1)
            self.assertTrue(F.covers(HD, HD, view))

    def test_big_tilt_is_refused(self):
        with self.assertRaisesRegex(ValueError, "deliberate"):
            F.solve(HD, HD, NEUTRAL, level=(0.1, 0.1, 0.6, 0.9))

    def test_vertical_clip_in_wide_timeline_is_refused_not_blown_up(self):
        with self.assertRaisesRegex(ValueError, "max_zoom"):
            F.solve((1080, 1920), HD, NEUTRAL, subject=(0.5, 0.5), target=(0.5, 0.4))

    def test_starts_from_the_framing_already_on_the_clip(self):
        now = {"zoom": 1.3, "pan": 100.0, "tilt": -40.0, "angle": 2.0}
        view, _ = F.solve(HD, HD, now, subject=(0.6, 0.5), target=(0.5, 0.4), max_zoom=2)
        x, y = F.to_picture(F.to_source((0.6, 0.5), HD, now), HD, view)
        self.assertAlmostEqual(x, 0.5, 3)
        self.assertAlmostEqual(y, 0.4, 3)
        self.assertGreaterEqual(view["zoom"], 1.3)

    def test_never_leaves_black_edges(self):
        rnd = random.Random(7)
        for _ in range(2000):
            source = rnd.choice([HD, (3840, 2160), (1440, 1080), (4096, 2160)])
            args = {"subject": (rnd.uniform(.02, .98), rnd.uniform(.02, .98)), "target": (rnd.uniform(.2, .8), rnd.uniform(.2, .8)),
                    "level": (0.2, 0.5, 0.8, 0.5 + rnd.uniform(-.1, .1)), "zoom": rnd.uniform(1, 1.3), "max_zoom": rnd.uniform(1.3, 3)}
            try:
                view, _ = F.solve(source, HD, NEUTRAL, **args)
            except ValueError:
                continue
            self.assertTrue(F.covers(source, HD, view), (source, args, view))
            self.assertLessEqual(view["zoom"], args["max_zoom"] + 1e-9)


def ffmpeg(*args):
    return subprocess.run(["ffmpeg", "-nostdin", "-v", "error", *args], check=True, capture_output=True, timeout=30).stdout


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs FFmpeg")
class Picture(unittest.TestCase):
    """A grey frame with a white mark at (0.7, 0.6) of 1280x720; black can only come from uncovered edges."""

    @classmethod
    def setUpClass(cls):
        cls.frame = os.path.join(FOLDER, "mark.png")
        ffmpeg("-y", "-f", "lavfi", "-i", "color=gray:s=1280x720", "-vf", "drawbox=x=881:y=417:w=30:h=30:c=white:t=fill",
               "-frames:v", "1", cls.frame)
        cls.clip = os.path.join(FOLDER, "clip.mp4")
        ffmpeg("-y", "-loop", "1", "-i", cls.frame, "-t", "3", "-r", "30", "-c:v", "libx264", "-pix_fmt", "yuv420p", cls.clip)

    def pixels(self, jpeg):
        path = os.path.join(FOLDER, "out.jpg")
        pathlib.Path(path).write_bytes(jpeg)
        s = M.run_media_tool("probe_media", {"path": path})["streams"][0]
        return ffmpeg("-i", path, "-f", "rawvideo", "-pix_fmt", "gray", "-"), s["width"], s["height"]

    def mark(self, raw, w, x0, x1):
        hits = [(i % w, i // w) for i, v in enumerate(raw) if v > 215 and x0 <= i % w < x1]
        return sum(x for x, _ in hits) / len(hits) - x0, sum(y for _, y in hits) / len(hits)

    def test_preview_matches_the_maths(self):
        size = (1280, 720)
        for level in (None, (0.1, 0.5, 0.9, 0.58), (0.1, 0.58, 0.9, 0.5)):
            view, _ = F.solve(size, HD, NEUTRAL, subject=(0.7, 0.6), target=(0.5, 1 / 3), level=level, max_zoom=3)
            raw, w, h = self.pixels(F.render(self.frame, size, HD, [NEUTRAL, view], grid=False))
            self.assertEqual((w, h), (1280, 360))
            for x0, (tx, ty) in ((0, (0.7, 0.6)), (640, (0.5, 1 / 3))):
                x, y = self.mark(raw, w, x0, x0 + 640)
                self.assertAlmostEqual(x / 640, tx, delta=0.01, msg=level)
                self.assertAlmostEqual(y / 360, ty, delta=0.01, msg=level)
            self.assertGreater(min(v for i, v in enumerate(raw) if i % w >= 642), 60, "black edge in the new framing")

    def test_reads_the_right_frame_and_size(self):
        path, size = F.source_frame(self.clip, 1.0)
        self.assertEqual(size, (1280, 720))
        os.remove(path)
        with self.assertRaises(RuntimeError):
            F.source_frame(self.clip, 99)


class FakeClips:
    """Two clips and a title. refuse makes one property silently fail to change, like Resolve clamping it."""

    def __init__(self, refuse=None, scaling="scaleToFit", **props):
        base = {"Pan": 0, "Tilt": 0, "ZoomX": 1, "ZoomY": 1, "RotationAngle": 0, "Pitch": 0, "Yaw": 0, "FlipX": False, "FlipY": False}
        self.props = {i: dict(base) for i in ("a", "b", "t")}
        self.props["a"].update(props)
        self.refuse, self.scaling, self.calls, self.timelines = refuse, scaling, [], ["T"]

    def __call__(self, op, args, **_):
        if op == "batch":
            return {"ok": True, "result": [self(c["op"], c["args"]) for c in args["calls"]]}
        self.calls.append(op)
        r = {"ok": True}
        if op == "get_state":
            r = {"timeline": "T", "timeline_fps": 30, "timeline_start_frame": 0, "timeline_end_frame": 180, "timeline_drop_frame": "0"}
        elif op == "list_timeline_items":
            r = [{"id": i, "name": n, "start": s, "end": s + 60, "duration": 60, "source_start": 0, "track": 1, "track_type": "video",
                  "type": "video"} for i, n, s in (("a", "a.mp4", 0), ("b", "b.mp4", 60), ("t", "Text+", 120))] if args["track_type"] == "video" else []
        elif op == "list_media":
            r = [{"id": "m" + i, "name": i + ".mp4", "fps": 30, "frames": "90", "path": "C:\\v\\" + i + ".mp4"} for i in "ab"]
        elif op == "item_details":
            r = [{"id": i, "media_id": "m" + i if i != "t" else None, "properties": dict(self.props[i]), "speed": {"Percentage": 100}}
                 for i in args["item_ids"]]
        elif op == "set_timeline_settings":
            assert not args["settings"], "framing must not change timeline settings"
            r = {"applied": {}, "width": "1920", "height": "1080", "scaling": self.scaling}
        elif op == "set_item_properties":
            self.props[args["item_id"]].update({k: v for k, v in args["properties"].items() if k != self.refuse})
        elif op == "duplicate_timeline":
            self.timelines.append(args["name"])
        elif op == "list_timelines":
            r = list(self.timelines)
        return {"ok": True, "result": r}


class Tools(unittest.TestCase):
    FIX = {"item_id": "a", "subject": [0.5, 0.45], "target": [0.4, 0.36]}

    def use(self, fake):
        frame = os.path.join(FOLDER, "x.png")

        def source_frame(path, seconds):
            pathlib.Path(frame).write_bytes(b"x")
            return frame, HD
        for target, name, value in ((M, "call_bridge", fake), (F, "source_frame", source_frame),
                                    (F, "render", lambda *a, **k: b"jpeg")):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        E.invalidate()
        self.addCleanup(E.invalidate)
        return fake

    def test_review_returns_a_picture_per_clip_and_skips_titles(self):
        f = self.use(FakeClips(Pan=50))
        r = E.run("review_framing", {})
        self.assertEqual([c["id"] for c in r["clips"]], ["a", "b"])
        self.assertEqual(r["skipped"][0]["id"], "t")
        self.assertEqual(r["clips"][0]["framing"]["pan"], 50)
        self.assertEqual(len(r["_images"]), 2)
        self.assertFalse({"set_item_properties", "duplicate_timeline"} & set(f.calls))

    def test_picture_is_taken_at_the_right_moment_of_a_slower_clip(self):
        # Real Resolve 21.1 gives source_start in timeline frames: 45 frames into a 15 fps clip reads as 90 at 30 fps.
        clip = {"path": "x", "fps": 15}
        with mock.patch.object(F, "source_frame", return_value=("f", HD)) as frame:
            self.use_clock()
            E._framing_shot({"source_start": 90, "duration": 60}, {"speed": {"Percentage": 100}}, clip, 0.5)
        self.assertAlmostEqual(frame.call_args[0][1], (4 * 15 - 0.5) / 15)

    def test_a_photo_is_read_from_its_only_frame(self):
        self.use_clock()
        for photo in ({"path": "x", "fps": ""}, {"path": "x", "fps": 30, "type": "Still"}):
            with mock.patch.object(F, "source_frame", return_value=("f", HD)) as frame:
                E._framing_shot({"source_start": 0, "duration": 60}, {"speed": {"Percentage": 100}}, photo, 0.5)
            self.assertEqual(frame.call_args[0][1], 0)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs FFmpeg")
    def test_each_frame_of_a_clip_can_be_pictured_even_the_last(self):
        path = os.path.join(FOLDER, "count.mkv")  # frame n is grey level 2n
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=black:s=64x36:r=30:d=4", "-vf",
                        "format=gray,geq=lum='2*N'", "-c:v", "ffv1", path], check=True)
        self.use_clock()
        for n in (0, 1, 2, 50, 99, 119):
            frame, _ = E._framing_shot({"source_start": 20 if n >= 20 else 0, "duration": 100}, {"speed": {"Percentage": 100}},
                                       {"path": path, "fps": 30}, (n - 20 if n >= 20 else n) / 100)
            level = subprocess.run(["ffmpeg", "-v", "error", "-i", frame, "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True).stdout[0]
            os.remove(frame)
            self.assertAlmostEqual(level / 2, n, delta=0.6)

    def use_clock(self):
        p = mock.patch.object(E, "_clock", return_value=(30, False, {}))
        p.start()
        self.addCleanup(p.stop)

    def test_review_pages_through_long_timelines(self):
        self.use(FakeClips())
        r = E.run("review_framing", {"limit": 1})
        self.assertEqual((len(r["clips"]), r["next_offset"]), (1, 1))
        r = E.run("review_framing", {"limit": 1, "offset": 1})
        self.assertEqual([c["id"] for c in r["clips"]], ["b"])

    def test_fix_previews_then_applies_with_a_backup(self):
        f = self.use(FakeClips())
        r = E.run("fix_framing", {"fixes": [self.FIX]})
        self.assertEqual(r["_operation"]["status"], "preview")
        self.assertEqual(len(r["_images"]), 1)
        self.assertNotIn("set_item_properties", f.calls)
        r = E.run("fix_framing", {"fixes": [self.FIX], "confirm": True})
        self.assertEqual(r["_operation"]["verification"], "passed", r)
        self.assertIn(r["snapshot"], f.timelines)
        self.assertGreater(f.props["a"]["ZoomX"], 1)
        self.assertEqual(f.props["a"]["ZoomX"], f.props["a"]["ZoomY"])
        self.assertEqual(f.props["b"]["ZoomX"], 1)

    def test_one_bad_fix_blocks_all_before_any_change(self):
        f = self.use(FakeClips(Yaw=5))
        for bad, word in ((dict(self.FIX), "yaw"), ({"item_id": "t", "zoom": 1.2}, "title"), ({"item_id": "zz"}, "not found"),
                          ({"item_id": "b", "subject": [900, 500]}, "0 to 1")):
            good = [{"item_id": "b", "zoom": 1.1}] if bad["item_id"] != "b" else []
            r = E.run("fix_framing", {"fixes": good + [bad], "confirm": True})
            self.assertEqual(r["_operation"]["status"], "blocked", r)
            self.assertIn(word, r["reason"])
        self.assertFalse({"set_item_properties", "duplicate_timeline"} & set(f.calls))

    def test_unusual_scaling_is_refused(self):
        self.use(FakeClips(scaling="centerCrop"))
        self.assertIn("scaling", E.run("fix_framing", {"fixes": [self.FIX]})["reason"])

    def test_clip_is_put_back_if_resolve_does_not_take_the_change(self):
        f = self.use(FakeClips(refuse="Tilt"))
        r = E.run("fix_framing", {"fixes": [self.FIX, {"item_id": "b", "zoom": 1.1}], "confirm": True})
        self.assertEqual(r["_operation"]["status"], "partial", r)
        self.assertEqual((f.props["a"]["ZoomX"], f.props["a"]["Pan"]), (1, 0))
        self.assertEqual(f.props["b"]["ZoomX"], 1.1)

    def test_gateway_sends_pictures_and_batch_leaves_them_out(self):
        self.use(FakeClips())
        r = U._run_edit_tool("review_framing", {})
        self.assertEqual([c["type"] for c in r["content"]], ["text", "text", "image", "text", "image"])
        self.assertEqual(base64.b64decode(r["content"][2]["data"]), b"jpeg")
        self.assertNotIn("_images", r["content"][0]["text"])
        r = U._run_edit_tool("batch", {"operations": [{"tool": "fix_framing", "args": {"fixes": [self.FIX]}}]})
        self.assertNotIn("_images", r["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
