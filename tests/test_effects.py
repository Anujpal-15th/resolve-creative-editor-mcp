"""Colour maths, Fusion recipes and cut ranges. No Resolve; the picture checks need FFmpeg."""
import os, pathlib, re, shutil, subprocess, sys, tempfile, unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["RESOLVE_BRIDGE_DIR"] = tempfile.mkdtemp()
import effects as X
import framing as F

SIZE = 160 * 90
RAMP = [((i % 160) / 159, (i % 160) / 159 * 0.9, (i % 160) / 159 * 0.7) for i in range(SIZE)]  # a warm cast


class Colour(unittest.TestCase):
    def test_neutral_point_becomes_grey_and_keeps_its_brightness(self):
        before = RAMP[45 * 160 + 80]
        after = X.apply(X.grade(RAMP, neutral=(0.5, 0.5)), before)
        self.assertLess(max(after) - min(after), 0.01)
        luma = lambda p: sum(c * w for c, w in zip(p, X.LUMA))
        self.assertAlmostEqual(luma(before), luma(after), 2)

    def test_bad_neutral_points_are_refused(self):
        with self.assertRaisesRegex(ValueError, "too dark"):
            X.grade(RAMP, neutral=(0.0, 0.5))
        with self.assertRaisesRegex(ValueError, "not a neutral"):
            X.grade([(0.8, 0.2, 0.2)] * SIZE, neutral=(0.5, 0.5))

    def test_nothing_asked_changes_nothing(self):
        self.assertEqual(X.grade(RAMP), X.NEUTRAL)
        self.assertEqual(X.grade(RAMP, look="punchy", exposure=1, strength=0), X.NEUTRAL)

    def test_controls_go_the_way_they_say(self):
        grey = (0.5, 0.5, 0.5)
        self.assertGreater(X.apply(X.grade(RAMP, exposure=0.3), grey)[0], 0.5)
        r, _, b = X.apply(X.grade(RAMP, warmth=1), grey)
        self.assertGreater(r, b)
        g = X.grade(RAMP, contrast=0.3)
        self.assertLess(X.apply(g, (0.2,) * 3)[0], 0.2)
        self.assertGreater(X.apply(g, (0.8,) * 3)[0], 0.8)
        r, g_, b = X.apply(X.grade(RAMP, saturation=0), (0.8, 0.4, 0.2))
        self.assertTrue(r == g_ == b)

    def test_match_moves_one_shot_to_the_other(self):
        target = [(0.2 + 0.5 * p[0], 0.25 + 0.5 * p[1], 0.3 + 0.5 * p[2]) for p in RAMP]
        g = X.grade(RAMP, match=X.measure(target))
        want, got = X.measure(target), X.measure([X.apply(g, p) for p in RAMP])
        for a, b in zip(want["mean"], got["mean"]):
            self.assertAlmostEqual(a, b, 1)

    def test_outliers(self):
        rows = [{"brightness": b, "warm_cool": 0, "green_magenta": 0, "saturation": 0.2} for b in (0.4, 0.42, 0.8, 0.41)]
        self.assertEqual(list(X.outliers(rows)), [2])
        self.assertEqual(X.outliers(rows[:2]), {})

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs FFmpeg")
    def test_preview_filter_is_the_same_grade(self):
        frame = os.path.join(tempfile.mkdtemp(), "f.png")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "gradients=s=160x90:c0=0x203040:c1=0xe0b080:x0=0:y0=0:x1=159:y1=89:d=1", "-frames:v", "1", frame], check=True)
        plain = X.pixels(frame)
        for args in ({"exposure": 0.3, "warmth": 1}, {"look": "teal_orange", "contrast": 0.2}, {"look": "night", "saturation": 0.5}):
            g, out = X.grade(plain, **args), frame + "g.png"
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", frame, "-vf", X.cdl_filter(g) + ",format=rgb24", out], check=True)
            worst = max(abs(a - b) for p, q in zip(X.pixels(out), plain) for a, b in zip(p, X.apply(g, q)))
            self.assertLess(worst, 0.02, args)


class Fusion(unittest.TestCase):
    def test_movement_never_uncovers_an_edge(self):
        for kind in ("push_in", "pull_out", "pan_left", "pan_right", "punch_in", "shake"):
            for amount in (0, 0.5, 1):
                for focus in ((0.5, 0.5), (0, 0), (1, 0.2)):
                    _, view = X.fx_nodes([{"type": kind, "amount": amount}], 97, focus)
                    for f in range(97):
                        z, x, y = view(f)
                        self.assertTrue(F.covers((1920, 1080), (1920, 1080), {"zoom": z, "pan": x * 1920, "tilt": y * 1080, "angle": 0.0}), (kind, amount, focus, f))

    def test_zoom_keeps_the_focus_still(self):
        _, view = X.fx_nodes([{"type": "push_in", "amount": 1}], 90, (0.3, 0.4))
        z, x, y = view(89)
        self.assertEqual(round(z, 3), 1.3)
        got = F.to_picture(F.to_source((0.3, 0.4), (100, 100), F.PLAIN), (100, 100), {"zoom": z, "pan": x * 100, "tilt": y * 100, "angle": 0.0})
        self.assertAlmostEqual(got[0], 0.3)
        self.assertAlmostEqual(got[1], 0.4)

    def test_one_movement_per_clip(self):
        with self.assertRaises(ValueError):
            X.fx_nodes([{"type": "push_in"}, {"type": "shake"}], 50)
        with self.assertRaises(ValueError):
            X.fx_nodes([{"type": "punch_in", "at": 500}], 50)

    def test_box_grows_in_steps_to_the_full_picture(self):
        nodes, view = X.fx_nodes([{"type": "box", "amount": 0.5, "at": 40}], 60)
        self.assertEqual([view(f)[0] for f in (0, 39, 40, 59)], [0.5, 0.5, 1.0, 1.0])
        self.assertEqual(nodes[0]["keys"]["Size"], [[0, 0.5], [39, 0.5], [40, 1.0], [59, 1.0]])
        with self.assertRaises(ValueError):
            X.fx_nodes([{"type": "box"}, {"type": "push_in"}], 60)

    def test_accents_end_inside_the_clip(self):
        for kind in ("flash", "zoom_blur", "glitch"):
            for frames in (4, 5, 12, 90):
                node, = X.fx_nodes([{"type": kind}], frames)[0]
                for keys in node["keys"].values():
                    at = [k[0] for k in keys]
                    self.assertTrue(at == sorted(set(at)) and 0 <= at[0] and at[-1] < frames, (kind, frames, at))
                name = {"flash": "Brightness", "zoom_blur": "Length", "glitch": "NumberIn1"}[kind]
                self.assertEqual(node["keys"][name][-1][1], 0, "gone at the end")
        with self.assertRaises(ValueError):
            X.fx_nodes([{"type": "glitch", "at": 90}], 90)

    def test_box_shrinks_the_finished_picture(self):
        for kind in ("halftone", "glitch", "flash", "vignette"):
            self.assertEqual(X.fx_nodes([{"type": "box"}, {"type": kind}], 60)[0][-1]["tool"], "Transform", kind)

    def test_timing_is_used_or_refused(self):
        for kind in ("flash", "zoom_blur"):
            node, = X.fx_nodes([{"type": kind, "at": 40}], 90)[0]
            (keys,) = node["keys"].values()
            self.assertEqual([k[0] for k in keys][:2], [39, 40])
            self.assertEqual((keys[0][1], keys[-1][1]), (0, 0))
        for kind in ("push_in", "grain", "vignette"):
            with self.assertRaises(ValueError):
                X.fx_nodes([{"type": kind, "at": 5}], 90)

    def test_dots_are_round_on_vertical_clips(self):
        node, = X.fx_nodes([{"type": "halftone"}], 30, size=(1080, 1920))[0]
        self.assertIn("x*1080+y*1920", node["inputs"]["RedExpression"])

    def test_fusion_angles_are_degrees(self):
        node, = X.fx_nodes([{"type": "halftone"}], 30)[0]
        step = float(re.search(r"x\*1920\+y\*1080\)\*([\d.]+)", node["inputs"]["RedExpression"]).group(1))
        self.assertTrue(8 < 360 / step < 40, "dots a few pixels apart, not blobs")


class Cuts(unittest.TestCase):
    def test_keep_ranges(self):
        gaps = [{"start": 0, "end": 1}, {"start": 3, "end": 5}, {"start": 9, "end": None}]
        self.assertEqual(X.keep_ranges(10, gaps, 0), [[1, 3], [5, 9]])
        self.assertEqual(X.keep_ranges(10, gaps, 0.5), [[0.5, 3.5], [4.5, 9.5]])
        self.assertEqual(X.keep_ranges(10, [], 0.2), [[0.0, 10]])
        self.assertEqual(X.keep_ranges(4, [{"start": 0, "end": None}]), [])
        self.assertEqual(X.keep_ranges(10, [{"start": 4, "end": 4.2}], 0.5), [[0.0, 10]], "padding swallows a short gap")

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs FFmpeg")
    def test_scene_changes(self):
        clip = os.path.join(tempfile.mkdtemp(), "c.mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=160x90:d=1", "-f", "lavfi", "-i", "color=blue:s=160x90:d=1", "-filter_complex", "concat=n=2", clip], check=True)
        self.assertEqual([round(t, 1) for t in X.scene_changes(clip)], [1.0])


if __name__ == "__main__":
    unittest.main()
