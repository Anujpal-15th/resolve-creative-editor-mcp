"""The look engine: colour maths, .cube files and learning from pictures. No Resolve; one check needs FFmpeg."""
import math, os, pathlib, random, shutil, subprocess, sys, tempfile, unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("RESOLVE_BRIDGE_DIR", tempfile.mkdtemp())
import luts as L

GREYS = [i / 64 for i in range(65)]
# Google's Monk Skin Tone scale (CC BY 4.0), without the two almost white and two almost black ends, where hue means little.
SKIN = [tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)) for h in ("f7ead0", "eadaba", "d7bd96", "a07e56", "825c43", "604134")]
FREE = {"neon_night", "mono_film"}  # looks that are meant to colour everything
hue = lambda p: math.degrees(math.atan2(*L.to_lab(p)[:0:-1])) % 360
apart = lambda a, b: abs((a - b + 180) % 360 - 180)


class Science(unittest.TestCase):
    def test_known_oklab_values(self):  # from the published reference table, for linear light 1,0,0 and white
        for got, want in zip(L.to_lab((1, 0, 0)), (0.628, 0.225, 0.126)):
            self.assertAlmostEqual(got, want, 3)
        for got, want in zip(L.to_lab((1, 1, 1)), (1, 0, 0)):
            self.assertAlmostEqual(got, want, 4)

    def test_there_and_back(self):
        r = random.Random(1)
        for _ in range(500):
            p = tuple(r.random() for _ in range(3))
            self.assertLess(max(abs(a - b) for a, b in zip(p, L.from_lab(*L.to_lab(p)))), 1 / 1023)  # one 10-bit step


class Looks(unittest.TestCase):
    def test_strength_zero_changes_nothing(self):
        self.assertEqual(L.color((0.2, 0.5, 0.7), L.LOOKS["neon_night"], 0), (0.2, 0.5, 0.7))

    def test_every_look_keeps_greys_in_order_and_exposure_in_place(self):
        for name, look in L.LOOKS.items():
            light = [L.to_lab(L.color((g,) * 3, look))[0] for g in GREYS]
            self.assertTrue(all(b > a for a, b in zip(light, light[1:])), f"{name}: tones fold over")
            grey = L.MID_CODE
            self.assertLess(abs(L.to_lab(L.color((grey,) * 3, look))[0] - L.to_lab((grey,) * 3)[0]), 0.01, name)

    def test_black_and_white_stay_free_of_colour(self):
        for name, look in L.LOOKS.items():
            for end in (0.0, 1.0):
                p = L.color((end,) * 3, look)
                self.assertLess(max(p) - min(p), 0.004, name)

    def test_skin_keeps_its_hue(self):
        for name, look in L.LOOKS.items():
            if name not in FREE:
                for p in SKIN:
                    self.assertLess(apart(hue(p), hue(L.color(p, look))), 9, f"{name} {p}")

    def test_no_steps_that_would_band_or_flicker(self):
        """Neighbouring colours stay neighbours: a small visible difference never comes out more than 3 times as big."""
        r = random.Random(2)
        for name, look in L.LOOKS.items():
            for _ in range(1500):
                p = [r.random() * 0.99 for _ in range(3)]
                c = r.randrange(3)
                q = list(p)
                q[c] += 0.004
                step = math.dist(L.to_lab(L.color(p, look)), L.to_lab(L.color(q, look))) / math.dist(L.to_lab(p), L.to_lab(q))
                self.assertLess(step, 3, f"{name} {p}")

    def test_saturated_colours_get_denser_like_film(self):
        look = {**L.PLAIN, "density": 0.2}
        dull, rich = (0.45, 0.45, 0.55), (0.1, 0.1, 0.9)
        drop = lambda p: L.to_lab(p)[0] - L.to_lab(L.color(p, look))[0]
        self.assertGreater(drop(rich), 3 * drop(dull))

    def test_looks_are_distinct(self):
        probe = [(0.1, 0.12, 0.15), (0.8, 0.75, 0.7), (0.7, 0.2, 0.15), (0.2, 0.5, 0.2), (0.2, 0.35, 0.8), (0.7, 0.5, 0.4)]
        seen = {n: [L.to_lab(L.color(p, k)) for p in probe] for n, k in L.LOOKS.items()}
        names = list(seen)
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                gap = sum(math.dist(x, y) for x, y in zip(seen[a], seen[b])) / len(probe)
                self.assertGreater(gap, 0.015, f"{a} and {b} are nearly the same")


class Files(unittest.TestCase):
    def test_cube_follows_resolves_own_specification(self):
        text = L.cube(L.LOOKS["golden_hour"], size=5, title="Golden")
        size, rows = L.read_cube(text)
        self.assertEqual((size, len(rows)), (5, 125))
        self.assertIn('TITLE "Golden"', text)
        # red changes fastest: row 1 is a little red, row 5 a little green, row 25 a little blue
        for row, p in ((1, (0.25, 0, 0)), (5, (0, 0.25, 0)), (25, (0, 0, 0.25)), (124, (1, 1, 1))):
            for got, want in zip(rows[row], L.color(p, L.LOOKS["golden_hour"])):
                self.assertAlmostEqual(got, want, 5)

    def test_damaged_cubes_are_refused(self):
        with self.assertRaisesRegex(ValueError, "rows"):
            L.read_cube("LUT_3D_SIZE 2\n0 0 0\n1 1 1\n")

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs FFmpeg")
    def test_a_real_picture_through_the_file_matches_the_maths(self):
        folder = tempfile.mkdtemp(prefix="it's ")  # quotes and spaces in the path
        frame, out, lut = (os.path.join(folder, n) for n in ("f.png", "o.png", "l.cube"))
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "gradients=s=160x90:c0=0x182848:c1=0xf0c090:x0=0:y0=0:x1=159:y1=89:d=1",
                        "-frames:v", "1", frame], check=True)
        import effects as X
        look = L.LOOKS["neon_night"]
        pathlib.Path(lut).write_text(L.cube(look))
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", frame, "-vf", L.lut_filter(lut) + ",format=rgb24", out], check=True)
        worst = max(abs(a - b) for p, q in zip(X.pixels(out), X.pixels(frame)) for a, b in zip(p, L.color(q, look)))
        self.assertLess(worst, 0.02)


class Learning(unittest.TestCase):
    @staticmethod
    def scene(look=None):
        r = random.Random(3)
        px = [tuple(min(1, max(0, g + r.gauss(0, 0.06))) for _ in range(3)) for g in (r.random() for _ in range(3000))]
        return [L.color(p, look) for p in px] if look else px

    def test_a_learned_look_goes_towards_the_reference(self):
        for name in ("neon_night", "golden_hour", "milky_matte"):
            got = L.learn([self.scene(L.LOOKS[name])])
            for part in ("shadows", "highs"):
                want = L.LOOKS[name][part]
                if math.hypot(*want) > 0.01:
                    self.assertGreater(sum(a * b for a, b in zip(got[part], want)), 0, f"{name} {part} leans the wrong way")
        self.assertGreater(L.learn([self.scene(L.LOOKS["milky_matte"])])["black"], L.learn([self.scene()])["black"])

    def test_two_opposite_references_meet_in_the_middle(self):
        cool, warm = [self.scene({**L.PLAIN, "shadows": (0, b), "highs": (0, b)}) for b in (-0.03, 0.03)]
        for order in ([cool, warm], [warm, cool]):
            self.assertLess(abs(L.learn(order)["shadows"][1]), 0.003)
        self.assertLess(L.learn([cool])["shadows"][1], -0.003)

    def test_learned_looks_stay_inside_safe_limits(self):
        for px in ([(1, 0, 0)] * 3000, [(0, 0, 0)] * 3000, [(0, 0.1, 1)] * 1500 + [(1, 1, 0)] * 1500):
            look = L.learn([px])
            light = [L.to_lab(L.color((g,) * 3, look))[0] for g in GREYS]
            self.assertTrue(all(b > a for a, b in zip(light, light[1:])))
            self.assertLessEqual(math.hypot(*look["shadows"]), 0.0301)

    def test_black_and_white_references_give_a_black_and_white_look(self):
        r, g, b = L.color((0.8, 0.3, 0.2), L.learn([[(v, v, v) for v in (random.Random(4).random() for _ in range(3000))]]))
        self.assertLess(max(r, g, b) - min(r, g, b), 0.02)


if __name__ == "__main__":
    unittest.main()
