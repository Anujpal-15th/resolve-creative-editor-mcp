"""Every legacy__ and edit__ tool, end to end: real Python tools -> real resolve_bridge.lua -> tests/fake_resolve.lua.

Runs once per reply path (21.1 Fusion.prefs, 21.2 RunScript + CSV). Needs `lupa`; skipped without it.
It proves our code calls and reads the API as written in the fake. It can't prove Resolve behaves like the fake.
"""
import csv, json, os, pathlib, shutil, subprocess, sys, tempfile, threading, time, unittest
from unittest import mock

try:
    import lupa.luajit21 as lua_mod
except ImportError:
    try:
        import lupa as lua_mod
    except ImportError:
        lua_mod = None

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["RESOLVE_BRIDGE_DIR"] = tempfile.mkdtemp()
import editor_tools as E
import mcp_server as M

MEDIA = {"probe_media", "extract_audio", "detect_silence", "transcribe_audio", "make_contact_sheet"}
START = 108000
CALLED = {"legacy": set(), "edit": set()}


class Host(threading.Thread):
    def __init__(self, folder, version, extra=""):
        super().__init__(daemon=True)
        self.extra = extra  # Lua added to the fake, to make it misbehave
        self.folder, self.version, self.data, self.notes, self.error = folder, version, {}, [], None

    def noted(self, key):
        return [v for k, v in self.notes if k == key]

    def save_prefs(self, *_):
        with open(os.path.join(self.folder, "Fusion.prefs"), "w", encoding="utf-8") as f:
            f.write("".join(f'  {k} = "{v}",\n' for k, v in self.data.items()))

    @staticmethod
    def export_csv(path, comments):
        with open(path, "w", encoding="utf-16", newline="") as f:
            csv.writer(f).writerows([["File Name", "Comments"], ["bridge_token.png", comments]])

    def run(self):
        try:
            lua = lua_mod.LuaRuntime()
            g = lua.globals()
            g.BRIDGE_DIR = self.folder + "\\"
            g.note = lambda k, v: self.notes.append((k, v))
            g.touch = lambda p: open(p, "wb").close()
            g.export_csv = self.export_csv
            lua.execute("io = nil; require = nil; bmd = {}; fusion = {}; print = function() end")
            g.bmd.wait = lambda s: time.sleep(min(s, 0.01))
            g.fusion.SetData = lambda _, k, v: self.data.__setitem__(k, v)
            g.fusion.GetData = lambda _, k: self.data.get(k)
            if self.version == "21.1":
                g.fusion.SavePrefs = self.save_prefs
            else:
                lua.execute("loadfile = nil; dofile = nil")
                g.bmd.fileexists = os.path.exists
                g.fusion.RunScript = lambda _, p: lua.execute(pathlib.Path(p).read_text(encoding="utf-8"))
            lua.execute((ROOT / "tests" / "fake_resolve.lua").read_text(encoding="utf-8") + "\n" + self.extra)
            lua.execute((ROOT / "resolve_bridge.lua").read_text(encoding="utf-8"))
        except Exception as exc:
            self.error = exc


@unittest.skipUnless(lua_mod, "needs lupa")
class On211(unittest.TestCase):
    version = "21.1"

    def setUp(self):
        self.start()

    def start(self, extra=""):
        folder = tempfile.mkdtemp()
        for name, value in (("DIR", folder), ("PREFS", os.path.join(folder, "Fusion.prefs")),
                            ("REPLY_CSV", os.path.join(folder, "reply.csv")),
                            ("TOKEN_PNG", os.path.join(folder, "bridge_token.png"))):
            patch = mock.patch.object(M, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.host = Host(folder, self.version, extra)
        self.host.start()
        self.addCleanup(self.host.join, 3)
        self.addCleanup(self.host.data.__setitem__, "claude_bridge_inst", "stopped")
        for _ in range(100):
            if self.host.error or "claude_bridge_inst" in self.host.data:
                break
            time.sleep(0.02)
        self.assertIsNone(self.host.error)
        E.invalidate()

    def legacy(self, tool, /, error=None, **args):
        CALLED["legacy"].add(tool)
        r = M.run_tool(tool, args)
        E.invalidate()
        body = r["content"][0]
        if error:
            self.assertTrue(r.get("isError"), r)
            self.assertIn(error, body["text"])
            return None
        self.assertFalse(r.get("isError"), r)
        return json.loads(body["text"]) if body["type"] == "text" else body

    def edit(self, tool, status="success", **args):
        CALLED["edit"].add(tool)
        r = E.run(tool, args)
        if status:
            self.assertEqual(r["_operation"]["status"], status, r)
        return r

    def place(self, record=START, frames=60, clip="a.mp4"):
        self.edit("place_clips", clips=[{"clip": clip, "start_frame": 30, "end_frame": 30 + frames, "record": record}], confirm=True)
        return next(x for x in E._items() if x["start"] == record and x["track_type"] == "video")

    # ---------- legacy ----------
    def test_legacy_read_and_navigation(self):
        self.assertEqual(self.legacy("get_state")["timeline"], "Main")
        self.legacy("create_timeline", name="Two", clips=["a.mp4"])
        self.assertEqual(self.legacy("list_timelines"), ["Main", "Two"])
        self.legacy("create_timeline", name="Two", error="refused")
        self.legacy("duplicate_timeline", name="Copy")
        self.legacy("set_current_timeline", name="Main")
        self.assertEqual(self.legacy("get_state")["timeline"], "Main")
        self.legacy("set_current_timeline", name="Nope", error="not found")
        self.assertTrue(self.legacy("goto_timecode", timecode="01:00:02:00")["ok"])
        self.legacy("open_page", page="color")
        self.legacy("open_page", page="nope", error="unknown page")
        self.legacy("save_project")
        self.assertEqual((self.host.noted("page"), self.host.noted("saved")), (["color"], [1]))

    def test_open_project_saves_first(self):
        here = self.legacy("get_state")["project"]
        self.assertIn("Holiday", self.legacy("list_projects")["projects"])
        self.legacy("open_project", name="Nope", error="no project named Nope")
        self.legacy("open_project", name=here)  # already open: nothing to save or load
        self.assertEqual((self.host.noted("saved"), self.host.noted("loaded")), ([], []))
        self.legacy("open_project", name="Locked", error="could not open")
        self.assertEqual(self.legacy("get_state")["project"], here)
        self.assertEqual(self.legacy("open_project", name="Holiday")["project"], "Holiday")
        self.assertEqual((self.host.noted("saved"), self.host.noted("loaded")), ([1, 1], ["Holiday"]))

    def test_legacy_media_and_tracks(self):
        got = self.legacy("import_media", paths=["C:\\v\\caf\u00e9 \u65e5.mp4"])
        self.assertEqual(got[0]["name"], "caf\u00e9 \u65e5.mp4")
        self.assertIn("caf\u00e9 \u65e5.mp4", [m["name"] for m in self.legacy("list_media")])
        self.assertEqual(self.legacy("add_track", track_type="video")["count"], 2)
        self.legacy("append_clips", clips=[{"clip": "a.mp4", "start_frame": 0, "end_frame": 30, "record_frame": START, "track_index": 2, "media_type": 1}])
        items = self.legacy("list_timeline_items", track_type="video")
        self.assertEqual([(x["track"], x["start"], x["duration"]) for x in items], [(2, START, 30)])
        self.legacy("append_clips", clips=[{"clip": "a.mp4", "end_frame": 999}], error="exceeds source")
        before = self.legacy("get_state")["timeline"]
        photos = self.legacy("append_clips", clips=[  # a picture can be held for any length, short or long, more than once
            {"clip": "photo.jpg", "end_frame": n, "record_frame": START + at, "track_index": 2, "media_type": 1}
            for n, at in ((90, 100), (400, 200))])
        self.assertEqual([(x["start"], x["duration"]) for x in photos], [(START + 100, 90), (START + 200, 400)])
        self.assertEqual(self.legacy("get_state")["timeline"], before)
        self.legacy("append_clips", clips=[{"clip": "photo.jpg", "end_frame": 90, "track_index": 9}], error="does not exist")
        self.legacy("delete_items", item_ids=[x["id"] for x in photos])
        self.legacy("delete_items", item_ids=[items[0]["id"]])
        self.assertEqual(self.legacy("list_timeline_items", track_type="video"), [])

    def test_legacy_look(self):
        i = self.place()["id"]
        self.assertEqual(self.legacy("set_item_properties", item_id=i, properties={"ZoomX": 1.5}), {"ZoomX": True})
        self.legacy("set_item_properties", item_id=i, properties={"Evil": 1}, error="not allowed")
        self.legacy("set_grade", item_ids=[i], slope="1.1 1 0.9", saturation=1.2)
        self.legacy("set_lut", item_ids=[i], path="C:\\luts\\x.cube")
        self.assertTrue(self.legacy("refresh_luts")["ok"])
        self.assertEqual(self.legacy("probe_color", item_id=i)["item_nodes"], 1)
        self.assertEqual((self.host.noted("cdl"), self.host.noted("lut")), (["1.1 1 0.9|1.2"], ["C:\\luts\\x.cube"]))

    def test_legacy_text_plus(self):
        r = self.legacy("add_text_plus", items=[{"text": "Hi", "record_frame": START + 90}], size=0.1, lock_video_tracks=[1], list_inputs=True)
        self.assertEqual(r["items"][0]["start"], START + 90)
        self.assertEqual(self.host.noted("lock"), ["true", "false"])
        self.legacy("style_text_plus", item_ids=[r["items"][0]["id"]], font="Arial", inputs={"Tracking": 2})
        self.assertEqual((self.host.noted("StyledText"), self.host.noted("Font"), self.host.noted("Tracking")), (["Hi"], ["Arial"], [2]))

    def test_text_position_keeps_the_axis_not_given(self):
        i = self.legacy("add_text_plus", items=[{"text": "Hi", "record_frame": START}])["items"][0]["id"]  # sits at 0.3, 0.7
        self.legacy("style_text_plus", item_ids=[i], x=0.25)
        self.legacy("style_text_plus", item_ids=[i], y=0.1)
        self.assertEqual(self.host.noted("Center"), ["0.25,0.7", "0.25,0.1"])

    def test_legacy_markers(self):
        self.assertTrue(self.legacy("add_marker", frame=1, name="caf\u00e9")["ok"])
        self.assertEqual(self.legacy("list_markers")["1"]["name"], "caf\u00e9")  # keyed by frame, even for frame 1 alone
        self.assertTrue(self.legacy("delete_marker", frame=1)["ok"])
        self.assertFalse(self.legacy("delete_marker", frame=1)["ok"])

    def test_legacy_export_frame_refuses_a_timecode_it_cannot_reach(self):
        self.place(frames=60)
        self.assertEqual(self.legacy("export_frame", timecode="01:00:01:29")["type"], "image")
        self.legacy("export_frame", timecode="00:00:00:00", error="could not move")
        # Real Resolve 21.1 accepts times past the end and shows black.
        self.legacy("export_frame", timecode="01:00:02:00", error="past the end")

    def test_export_frame_end_check_in_drop_frame(self):
        self.place(frames=60)  # ends at frame 108060, which is 01:00:05;18 in drop frame
        for flag in ("1", "true"):
            with self.subTest(flag):
                E._b("set_timeline_settings", settings={"timelineFrameRate": "29.97", "timelineDropFrameTimecode": flag})
                self.assertEqual(self.legacy("export_frame", timecode="01:00:05:17")["type"], "image")
                self.legacy("export_frame", timecode="01:00:05:18", error="past the end")

    def test_batch_preview_shows_detected_audio_markers(self):
        ops = [{"tool": "add_audio_markers", "args": {"path": "x", "kind": "beats"}}]
        with mock.patch.object(E, "_beats", return_value=[1.5]):
            r = self.edit("batch", "preview", operations=ops)
        self.assertEqual(r["plan"][0]["preview"].get("times"), [[1.5, 1.5]])
        self.assertEqual(self.legacy("list_markers"), [])

    def test_failed_dry_run_is_not_logged_as_an_edit(self):
        with mock.patch.object(E, "_beats", side_effect=RuntimeError("bad file")), mock.patch.object(E, "log_audit") as log:
            with self.assertRaises(RuntimeError):
                self.edit("add_audio_markers", path="x", kind="beats", dry_run=True)
            log.assert_not_called()
            with self.assertRaises(RuntimeError):
                self.edit("add_audio_markers", path="x", kind="beats")
            log.assert_called_once()

    def test_legacy_render(self):
        self.assertEqual(self.legacy("list_render_presets"), ["H.264 Master"])  # without Resolve's __flags
        self.legacy("queue_render", target_dir="D:\\out", name="x", preset="none", error="preset not found")
        job = self.legacy("queue_render", target_dir="D:\\out", name="x", preset="H.264 Master")["job_id"]
        self.assertEqual(self.legacy("render_status")["jobs"], [{"JobStatus": "Ready", "job": job}])
        self.assertTrue(self.legacy("start_render", job_ids=[job])["ok"])

    # ---------- edit ----------
    def test_edit_inspection(self):
        i = self.place()["id"]
        self.assertEqual(self.edit("timeline_summary", None)["tracks"], {"V1": 1, "A1": 1})
        r = self.edit("inspect_range", None, start="01:00:00:00", end=START + 10, details=True)
        self.assertEqual((r["count"], r["items"][0]["speed"]), (2, 100))
        self.assertIn(i, [x["id"] for x in r["items"]])
        self.assertEqual([m["name"] for m in self.edit("find_media", None, query="SLOW")["media"]], ["slow.mp4"])
        with mock.patch.object(E.shutil, "which", return_value=None):
            self.assertEqual(self.edit("doctor", None)["bridge"], "connected")

    def test_edit_snapshot_returns_to_the_original(self):
        r = self.edit("snapshot_timeline", label="x")
        self.assertEqual(E._b("get_state")["timeline"], "Main")
        self.assertIn(r["snapshot"], E._b("list_timelines"))

    def test_edit_place_uses_real_length_of_slower_clips(self):
        self.place(START + 150)
        self.edit("place_clips", "blocked", clips=[{"clip": "slow.mp4", "start_frame": 0, "end_frame": 100, "record": START}])
        self.edit("place_clips", clips=[{"clip": "slow.mp4", "start_frame": 0, "end_frame": 75, "record": START}], confirm=True)

    def test_edit_move_then_trim_keeps_settings_and_link(self):
        i = self.place()["id"]
        self.legacy("set_item_properties", item_id=i, properties={"ZoomX": 1.5})
        self.legacy("set_grade", item_ids=[i], slope="2 2 2")
        self.edit("set_fades", item_ids=[i], fade_in=6)
        r = self.edit("move_item", item_id=i, record=START + 200, confirm=True)
        r = self.edit("trim_item", item_id=r["_operation"]["changes"]["replaced"][0]["new_id"], head_frames=5, tail_frames=10, confirm=True)
        items = E._items()
        self.assertEqual(sorted((x["track_type"], x["track"], x["start"], x["duration"], x["source_start"]) for x in items),
                         [("audio", 1, START + 205, 45, 35), ("video", 1, START + 205, 45, 35)])
        d = E._b("item_details", item_ids=[r["_operation"]["changes"]["replaced"][0]["new_id"]])[0]
        self.assertEqual((d["properties"]["ZoomX"], d["fades"]["FadeIn"], len(d["linked"])), (1.5, 6, 1))
        self.assertEqual(set(self.host.noted("grade_copied")), {"2 2 2"})

    def test_edit_clip_settings(self):
        v = self.place()["id"]
        a = next(x["id"] for x in E._items() if x["track_type"] == "audio")
        self.edit("set_enabled", item_ids=[v], enabled=False)
        self.edit("set_audio", item_ids=[a], volume_db=-6, pan=10)
        self.edit("set_audio", "partial", item_ids=[v], volume_db=-6)  # a video item has no volume
        self.edit("normalize_audio", "blocked", item_ids=[a], mode="nope")
        self.edit("normalize_audio", "preview", item_ids=[a], mode="YouTube")
        self.assertEqual(self.host.noted("normalize"), [])
        r = self.edit("normalize_audio", "partial", item_ids=[a], mode="YouTube", independent=True, confirm=True)  # no real file to measure
        self.assertIn("Resolve's own", r["_operation"]["warnings"][0])
        self.assertEqual(self.host.noted("normalize"), ["YouTube|independent"])
        self.edit("set_speed", "preview", item_id=v, percentage=50)
        self.edit("set_speed", item_id=v, percentage=50, confirm=True)
        self.assertIn("speed", self.edit("move_item", "blocked", item_id=v, record=START + 300)["reason"])

    def sound(self, wave):
        """A real 2 second file on the timeline: a tone, or a quiet tone with one loud click like the clip of the live test."""
        path = os.path.join(tempfile.mkdtemp(), "voice.wav")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"aevalsrc='{wave}|{wave}':d=2", path], check=True)
        self.legacy("import_media", paths=[path])
        self.edit("place_clips", clips=[{"clip": "voice.wav", "start_frame": 0, "end_frame": 60, "record": START, "media_type": 2}], confirm=True)
        return next(x["id"] for x in E._items() if x["track_type"] == "audio")

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_loudness_target_is_reached_or_said_to_be_missed(self):
        volume = lambda i: E._b("item_details", item_ids=[i])[0]["properties"]["AudioVolume"]
        i = self.sound("0.06*sin(2513*t)")
        loud = E._sound_of(E._b("list_media")[-1]["path"], 0, 2)["lufs"]
        for target in (-14, -32):  # live, both gave the same volume
            r = self.edit("normalize_audio", item_ids=[i], mode="YouTube", target_loudness=target, target_level=0, confirm=True)
            self.assertAlmostEqual(loud + volume(i), target, delta=0.2)
            self.assertAlmostEqual(r["reaches_lufs"], target, delta=0.2)
            self.assertEqual(r["_operation"]["verification"], "passed")

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_a_loud_peak_that_blocks_the_target_is_not_a_success(self):
        i = self.sound("(0.01+0.94*between(t,1,1.002))*sin(2513*t)")
        for call in ({"mode": "YouTube"}, {"target_loudness": -14}):
            shown = self.edit("normalize_audio", "preview", item_ids=[i], **call)
            self.assertLess(shown["plan"]["reaches_lufs"], -20)
            r = self.edit("normalize_audio", "partial", item_ids=[i], confirm=True, **call)
            self.assertLess(r["reaches_lufs"], -20)
            self.assertIn("peak", " ".join(r["_operation"]["warnings"]))

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_a_very_quiet_clip_stops_at_resolves_own_limit(self):
        i = self.sound("0.001*sin(2513*t)")
        for independent in (True, False):  # live, 35.1 dB was asked for, 30 was set and the step ended in doubt
            shown = self.edit("normalize_audio", "preview", item_ids=[i], target_loudness=-14, independent=independent)
            self.assertEqual(shown["plan"]["volume_db"], {i: 30})
            r = self.edit("normalize_audio", "partial", item_ids=[i], target_loudness=-14, independent=independent, confirm=True)
            self.assertEqual((r["_operation"]["verification"], r["reaches_lufs"]), ("passed", shown["plan"]["reaches_lufs"]))
            said = " ".join(r["_operation"]["warnings"])
            self.assertIn("+30 dB", said)
            self.assertIn("hiss", said)
            self.assertNotIn("peak stops", said)

    def test_volume_above_resolves_limit_is_refused(self):
        i = next(x["id"] for x in [self.place(), *E._items()] if x["track_type"] == "audio")
        volume = lambda: E._b("item_details", item_ids=[i])[0]["properties"]["AudioVolume"]
        self.assertIn("at most 30", self.edit("set_audio", "blocked", item_ids=[i], volume_db=35)["reason"])
        steps = [{"tool": "set_audio", "args": {"item_ids": [i], "volume_db": v}} for v in (3, 35)]
        self.assertIn("at most 30", self.edit("batch", "blocked", operations=steps, confirm=True)["reason"])
        self.assertEqual(volume(), 0)  # refused as a whole, not halfway
        self.edit("set_audio", item_ids=[i], volume_db=30)

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_loudness_that_falls_short_names_the_clip_also_in_a_batch_and_a_plan(self):
        from creative import tools
        quiet = self.sound("0.001*sin(2513*t)")
        self.legacy("add_track", type="audio")
        E.invalidate()
        loud = E.run("place_clips", {"clips": [{"clip": "voice.wav", "start_frame": 0, "end_frame": 60, "record": START + 90, "media_type": 2}], "confirm": True})
        self.assertEqual(loud["_operation"]["status"], "success")
        ids = [x["id"] for x in E._items() if x["track_type"] == "audio"]
        real = E._sound_of(E._b("list_media")[-1]["path"], 0, 2)
        tone = [real, {"lufs": -20.0, "peak": -17.0, "seconds": 2.0}]
        step = {"tool": "normalize_audio", "args": {"item_ids": ids, "target_loudness": -14, "independent": True}}
        for run in (lambda: self.edit("normalize_audio", "partial", **step["args"], confirm=True)["_operation"]["warnings"],
                    lambda: [self.batch_reason([step])],
                    lambda: [tools._do_step({"tool": "edit__normalize_audio", "args": step["args"]})[1]]):
            with mock.patch.object(E, "_sound_of", side_effect=list(tone)):
                said = " ".join(run())
            self.assertIn(f"voice.wav ({E._tc(START)}) at about {real['lufs'] + 30:.1f} LUFS", said)  # its own loudness, not the average of both
            self.assertIn("hiss", said)
        with mock.patch.object(E, "_sound_of", return_value={"lufs": -40.0, "peak": -37.0, "seconds": 2.0}):  # target reached, still worth saying
            self.assertIn("hiss", tools._do_step({"tool": "edit__normalize_audio", "args": {"item_ids": [quiet], "target_loudness": -18}})[1])

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_loudness_warnings_tell_cuts_of_one_file_apart(self):
        self.sound("0.001*sin(2513*t)")
        for n in (1, 2):
            E.run("place_clips", {"clips": [{"clip": "voice.wav", "start_frame": 0, "end_frame": 60, "record": START + 90 * n, "media_type": 2}], "confirm": True})
        ids = [x["id"] for x in sorted(E._items(), key=lambda x: x["start"]) if x["track_type"] == "audio"]
        at = [f"voice.wav ({E._tc(START + 90 * n)})" for n in range(3)]
        quiet, peaky, normal = ({"lufs": l, "peak": p, "seconds": 2.0} for l, p in ((-50.0, -47.0), (-30.0, -3.0), (-20.0, -17.0)))

        def said(sounds, **args):
            with mock.patch.object(E, "_sound_of", side_effect=sounds):
                return self.edit("normalize_audio", "preview", item_ids=ids, target_loudness=-14, **args)["_operation"]["warnings"]
        warnings = said([quiet, peaky, normal], independent=True)
        peak, limit, hiss = (next(w for w in warnings if word in w) for word in ("loud peak", "+30 dB", "hiss"))
        for text, clip in ((peak, 1), (limit, 0), (hiss, 0)):
            self.assertEqual([a in text for a in at], [n == clip for n in range(3)], text)
        # leveled together, one clip holds all of them back: the one with the peak, or the one already near +30 dB
        text = next(w for w in said([normal, peaky, normal]) if "loud peak" in w)
        self.assertEqual([a in text for a in at], [False, True, False], text)
        # equally quiet clips reach the limit together, so none of them is to blame; two equal ones are both named
        text = next(w for w in said([quiet, quiet, quiet]) if "+30 dB" in w)
        self.assertEqual(([a in text for a in at], "held back" in text, "all 3 clips" in text), ([False] * 3, False, True), text)
        text = next(w for w in said([peaky, normal, peaky]) if "loud peak" in w)
        self.assertEqual([a in text for a in at], [True, False, True], text)
        self.edit("set_audio", item_ids=[ids[2]], volume_db=10)  # the peak of one and the limit of another stop at the same point: +20 dB
        said_all = said([{**peaky, "peak": -21.0, "lufs": -40.0}, quiet, quiet])
        text = next(w for w in said_all if "loud peak" in w)  # the peak is the one with something to do about it
        self.assertEqual([a in text for a in at], [True, False, True], text)
        self.edit("set_audio", item_ids=[ids[2]], volume_db=28)
        text = next(w for w in said([normal, normal, {**quiet, "lufs": -60.0, "peak": -57.0}]) if "+30 dB" in w)
        self.assertEqual([a in text for a in at], [False, False, True], text)

    def batch_reason(self, steps):
        r = self.edit("batch", "partial", operations=steps, confirm=True)
        self.assertEqual(r["_operation"]["verification"], "passed")  # every volume is what it was meant to be
        return r["results"][0]["reason"]

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_normal_sound_gets_no_hiss_warning(self):
        i = self.sound("0.06*sin(2513*t)")
        shown = self.edit("normalize_audio", "preview", item_ids=[i], target_loudness=-14, target_level=0)
        self.assertNotIn("hiss", " ".join(shown["_operation"]["warnings"]))

    def test_edit_framing(self):
        i = self.place()["id"]
        frame = os.path.join(tempfile.mkdtemp(), "f.png")

        def source_frame(path, seconds):
            open(frame, "wb").close()
            return frame, (1920, 1080)
        with mock.patch.object(E.framing, "source_frame", source_frame), mock.patch.object(E.framing, "render", return_value=b"x"):
            self.assertEqual([c["id"] for c in self.edit("review_framing", None)["clips"]], [i])
            fix = {"item_id": i, "level": [0.1, 0.5, 0.9, 0.55], "subject": [0.5, 0.5], "target": [0.5, 0.45]}
            self.edit("fix_framing", "preview", fixes=[fix])
            self.edit("fix_framing", fixes=[fix], confirm=True)
        p = E._b("item_details", item_ids=[i])[0]["properties"]
        self.assertTrue(p["ZoomX"] == p["ZoomY"] > 1 and p["RotationAngle"] != 0 and p["Tilt"] != 0, p)

    def picture(self, seconds=[], colour=(0.5, 0.4, 0.3)):
        """Source frames without a real file: every frame is one flat colour."""
        frame = os.path.join(tempfile.mkdtemp(), "f.png")

        def source_frame(path, at):
            seconds.append(at)
            open(frame, "wb").close()
            return frame, (1920, 1080)
        for name, value in (("source_frame", source_frame), ("render", lambda *a, **k: b"x"), ("shrink", lambda p: b"real")):
            p = mock.patch.object(E.framing, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(E.effects, "pixels", lambda f, *a: [colour] * (160 * 90))
        p.start()
        self.addCleanup(p.stop)

    def test_edit_colour(self):
        self.picture()
        a, b = self.place()["id"], self.place(START + 60)["id"]
        r = self.edit("review_color", None)
        self.assertEqual([(c["id"], c["already_graded"]) for c in r["clips"]], [(a, None), (b, None)])
        fix = {"item_id": a, "neutral": [0.5, 0.5], "contrast": 0.1}
        self.edit("grade", "preview", fixes=[fix])
        self.assertEqual(self.host.noted("cdl"), [])
        r = self.edit("grade", fixes=[fix], confirm=True)
        self.assertEqual((r["_operation"]["verification"], r["_images"][0]["data"]), ("unverified", b"real"))
        info = E._b("grade_info", item_ids=[a])["items"][0]
        self.assertTrue(info["version"].startswith("RCE ") and "Version 1" in info["versions"])
        self.edit("grade", fixes=[{**fix, "contrast": 0.2}], confirm=True)  # our own grade may be redone
        self.edit("remove_look", "preview", item_ids=[a], what="grade")
        self.edit("remove_look", item_ids=[a], what="grade", confirm=True)
        self.assertEqual(E._b("grade_info", item_ids=[a])["items"][0]["version"], "Version 1")
        for tools, lut in ((["Primary Balance", "Curves"], ""), (["Primary Balance"], "x.cube")):  # work added to our own version
            self.assertIn("already has", E._graded({"known": True, "version": "RCE 1 from Version 1", "nodes": [{"tools": tools, "lut": lut}]}))
        self.legacy("set_grade", item_ids=[b], slope="2 2 2")  # the user's own grade
        self.assertIn("already has a grade", self.edit("grade", "blocked", fixes=[{"item_id": b, "look": "warm"}], confirm=True)["reason"])
        self.edit("remove_look", "blocked", item_ids=[b], what="grade", confirm=True)

    def test_edit_node_grade(self):
        folder, empty = tempfile.mkdtemp(), "{ label = '%s' }"
        labels = ["Exposure", "White Balance ", "Contrast", "Skin", "Look", "Output"]  # the space was in a real template
        nodes = ", ".join(empty % x for x in labels)
        self.start(f"""STILLS["Mine v2_1.9.1.drx"] = {{ {nodes} }}
STILLS["Mine_1.4.1.drx"] = {{ {{ label = "Exposure", lut = "x.cube" }}, {", ".join(empty % x for x in labels[1:5])} }}""")
        self.picture()
        a, b = self.place()["id"], self.place(START + 60)["id"]
        fix = {"item_id": a, "exposure": 0.3, "neutral": [0.5, 0.5], "contrast": 0.1, "saturation": 0.9, "look": "mono_film"}
        info = lambda i: E._b("grade_info", item_ids=[i])["items"][0]
        with mock.patch.object(E, "TEMPLATES", folder), mock.patch.dict(os.environ, {"RESOLVE_LUT_DIR": tempfile.mkdtemp()}):
            self.assertIn("no node template", self.edit("node_grade", "blocked", fixes=[fix])["reason"])
            for name in ("Mine_1.4.1.drx", "Mine v2_1.9.1.drx", "notes.txt"):
                open(os.path.join(folder, name), "wb").close()
            shown = self.edit("node_grade", "preview", fixes=[fix])
            self.assertEqual((shown["plan"]["template"], len(shown["_images"]), self.host.noted("still")), ("Mine v2_1.9.1", 1, []))
            r = self.edit("node_grade", fixes=[fix], confirm=True)
            self.assertIn(r["snapshot"], E._b("list_timelines"))
            wrote = dict(x.split("=", 1) for x in self.host.noted("node"))
            self.assertEqual([x.strip() for x in wrote], ["Exposure", "White Balance", "Contrast", "Output", "Look"])  # each its own, Skin none
            self.assertIn("mono_film", wrote["Look"])
            self.assertTrue(wrote["Output"].endswith("|0.9") and wrote["Contrast"].startswith("1.1 1.1 1.1|"), wrote)
            e, w = ([float(v) for v in wrote[k].split("|")[0].split()] for k in ("Exposure", "White Balance "))
            grey = [c * x * y for c, x, y in zip((0.5, 0.4, 0.3), e, w)]
            self.assertAlmostEqual(e[0], 2 ** 0.3, places=3)
            self.assertLess(max(grey) - min(grey), 0.001)  # measured after the exposure node, so grey really comes out grey
            self.assertEqual([n["label"].strip() for n in info(a)["nodes"]], [x.strip() for x in labels])
            for tool, args in (("grade", {"fixes": [{"item_id": a, "warmth": 1}]}), ("film_look", {"item_ids": [a], "look": "clean_film"}), ("node_grade", {"fixes": [fix]})):
                self.assertIn("edit__remove_look", self.edit(tool, "blocked", confirm=True, **args)["reason"])  # they would write to the wrong node
            ours = info(a)
            ours["nodes"][3]["tools"] = ["Qualifier"]
            self.assertIn("Skin", E._added(ours))  # skin work by hand on top is never hidden
            self.edit("remove_look", item_ids=[a], what="grade", confirm=True)
            self.assertEqual((info(a)["version"], len(info(a)["nodes"])), ("Version 1", 1))
            r = self.edit("node_grade", "failed", fixes=[{"item_id": b, "exposure": 0.1}], template="Mine_1.4.1", confirm=True)
            self.assertIn("six empty nodes", r["_operation"]["warnings"][0])
            self.assertEqual((info(b)["version"], len(info(b)["nodes"])), ("Version 1", 1))
            self.edit("node_grade", "blocked", fixes=[{"item_id": b, "exposure": 0.1}], template="../secret")
            self.edit("node_grade", "blocked", fixes=[{"item_id": b}])  # nothing to change

    def test_node_grade_that_stops_half_way_goes_back(self):
        labels = ", ".join("{ label = '%s' }" % x for x in ("Exposure", "White Balance", "Contrast", "Skin", "Look", "Output"))
        self.start(f"""STILLS["Mine v2.drx"] = {{ {labels} }}
local set = Item.SetCDL
function Item:SetCDL(c) if c.NodeIndex == "3" then return false end; return set(self, c) end""")
        self.picture()
        i, folder = self.place()["id"], tempfile.mkdtemp()
        open(os.path.join(folder, "Mine v2.drx"), "wb").close()
        with mock.patch.object(E, "TEMPLATES", folder):
            r = self.edit("node_grade", "failed", fixes=[{"item_id": i, "exposure": 0.1, "contrast": 0.1}], confirm=True)
        self.assertIn("Contrast", r["_operation"]["warnings"][0])
        self.assertEqual(E._b("grade_info", item_ids=[i])["items"][0]["version"], "Version 1")

    def test_edit_looks(self):
        self.picture()
        with mock.patch.dict(os.environ, {"RESOLVE_LUT_DIR": tempfile.mkdtemp()}):
            made = self.edit("make_lut", look="all")["luts"]
            self.assertEqual(len(made), len(E.luts.LOOKS))
            i = self.place()["id"]
            self.assertEqual(len(self.edit("film_look", "preview", item_ids=[i], look="mono_film")["_images"]), 1)
            self.assertEqual(self.host.noted("lut"), [])
            r = self.edit("film_look", item_ids=[i], look="mono_film", confirm=True)
            self.assertEqual((r["_operation"]["verification"], r["_images"][0]["data"]), ("passed", b"real"))
            self.edit("remove_look", item_ids=[i], what="grade", confirm=True)
            self.assertEqual(E._b("grade_info", item_ids=[i])["items"][0]["version"], "Version 1")

    def test_edit_effects(self):
        self.picture()
        i = self.place()["id"]
        fx = {"item_id": i, "effects": [{"type": "push_in", "amount": 1}, {"type": "vignette"}], "focus": [0.3, 0.4]}
        self.assertEqual(len(self.edit("add_effect", "preview", **fx)["_images"]), 3)
        self.assertEqual(E._b("fx_info", item_ids=[i])[0]["comps"], [])
        r = self.edit("add_effect", **fx, confirm=True)
        self.assertEqual(r["_operation"]["verification"], "passed", r)
        self.assertEqual(E._b("get_state")["current_timecode"], "01:00:00:00", "playhead put back")
        self.edit("add_effect", "blocked", **fx, confirm=True)
        self.assertIn("Fusion", self.edit("move_item", "blocked", item_id=i, record=START + 200)["reason"])
        self.edit("remove_look", item_ids=[i], what="effect", confirm=True)
        self.assertEqual(E._b("item_details", item_ids=[i])[0]["fusion_tools"], 0)
        self.edit("remove_look", "blocked", item_ids=[i], what="effect", confirm=True)
        self.edit("add_effect", item_id=i, effects=[{"type": "pan_left"}], confirm=True)  # over the empty composition left behind
        self.edit("remove_look", item_ids=[i], what="effect", confirm=True)
        self.edit("move_item", item_id=i, record=START + 200, confirm=True)

    def test_canvas_fx(self):
        i = self.place()["id"]
        card = {"angle": 90, "pixels": 960, "source_width": 544, "source_height": 960, "k": 12.5, "t0": 137, "x": -1, "y": 0.5, "white": [2, 8]}
        E._b("add_canvas_fx", item_id=i, name="card", card=card,
             texts=[{"text": "2026", "font": "Arial", "k": 27, "t0": 566, "stop": 315, "x": 0.5, "y": 0.5}])
        comp = E._b("fx_info", item_ids=[i])[0]["comps"]
        self.assertEqual(len(comp), 1)
        for tool in ("Background", "Merge", "TextPlus"):
            self.assertIn(tool, comp[0]["tools"])
        with self.assertRaises(Exception):
            E._b("add_canvas_fx", item_id=i, name="again", card=card)
        self.edit("remove_look", item_ids=[i], what="effect", confirm=True)
        with self.assertRaises(Exception):  # only numbers reach the formulas, and a refused card leaves nothing behind
            E._b("add_canvas_fx", item_id=i, name="card", card={**card, "t0": "137) os.exit("})
        self.assertEqual(E._b("item_details", item_ids=[i])[0]["fusion_tools"], 0)
        with self.assertRaises(Exception):
            E._b("add_canvas_fx", item_id=i, name="nothing")
        E._b("add_canvas_fx", item_id=i, name="plain", fill={"top": [0.3, 0.3, 0.3], "bottom": [0, 0, 0]})

    def test_edit_accents(self):
        self.picture()
        i = self.place()["id"]
        for kind in E.effects.FX_NAMES:
            r = self.edit("add_effect", item_id=i, effects=[{"type": kind, **({"at": 5} if kind in E.effects.STARTS else {})}], confirm=True)
            if kind == "glitch":
                self.assertIn("frame 6", str([p["label"] for p in r["_images"]]), "shown while it happens")
            self.assertEqual(r["_operation"]["verification"], "passed", (kind, r))
            self.edit("remove_look", item_ids=[i], what="effect", confirm=True)
        note = self.edit("add_effect", "preview", item_id=i, effects=[{"type": "halftone"}, {"type": "focus_in"}])
        self.assertIn("halftone, focus_in", str(note["_operation"]["warnings"]))

    def test_edit_recipe(self):  # every recipe: tests/test_creative.py
        self.picture()
        i = self.place()["id"]
        look = {"item_id": i, "recipe": "title", "controls": {"text": "Home"}}
        self.assertEqual(self.edit("apply_recipe", "preview", **look)["plan"]["controls"]["text"], "Home")
        self.assertEqual(E._b("fx_info", item_ids=[i])[0]["comps"], [])
        self.assertEqual(self.edit("apply_recipe", **look, confirm=True)["_operation"]["verification"], "passed")
        self.edit("apply_recipe", "blocked", **look, confirm=True)
        self.edit("remove_look", item_ids=[i], what="effect", confirm=True)
        for bad in ("Saver", "Fuse.x", "RunScript"):  # nothing that writes files or runs code
            with self.assertRaises(Exception):
                E._b("add_graph", item_id=i, name="x", nodes=[{"id": "a", "tool": bad, "from": {"Input": "clip"}}])
        with self.assertRaises(Exception):  # a graph that can't be finished leaves nothing behind
            E._b("add_graph", item_id=i, name="x", nodes=[{"id": "a", "tool": "Blur", "from": {"Input": "missing"}}])
        self.assertEqual(E._b("item_details", item_ids=[i])[0]["fusion_tools"], 0)

    def test_creative_guide(self):
        self.assertIn("Cinematic", self.edit("creative_guide", status=None)["guide"])

    def test_edit_rough_cut(self):
        quiet = {"silence_intervals": [{"start": 2.0, "end": 4.0}, {"start": 9.0, "end": None}]}
        self.place()
        with mock.patch.object(M, "run_media_tool", return_value=quiet):
            r = self.edit("rough_cut", "preview", clip="a.mp4", padding=0)
            self.assertEqual((r["plan"]["pieces"], r["plan"]["keeps_seconds"]), (2, 7.0))
            r = self.edit("rough_cut", clip="a.mp4", padding=0, name="cut", confirm=True)
        self.assertEqual(r["_operation"]["verification"], "passed", r)
        self.assertEqual((E._b("get_state")["timeline"], len(E._items())), ("Main", 2), "the open timeline is untouched")
        self.legacy("set_current_timeline", name="cut")
        self.assertEqual([(x["start"] - START, x["duration"], x["source_start"]) for x in E._items() if x["track_type"] == "video"], [(0, 60, 0), (60, 150, 120)])
        self.edit("rough_cut", "blocked", clip="a.mp4", keep=[[0, 1]], name="cut", confirm=True)
        self.edit("rough_cut", "blocked", clip="slow.mp4", keep=[[0, 1]])

    def test_edit_animated_captions(self):
        self.edit("add_captions", segments=[{"start": 0, "end": 7, "text": "x"}], animation="fade", confirm=True)
        self.assertEqual(self.host.noted("keys Opacity1"), ["0=0 6=1 149=1", "0=1 53=1 59=0"])
        self.edit("add_captions", segments=[{"start": 8, "end": 9, "text": "x"}], animation="pop", size=0.1, confirm=True)
        self.assertEqual(len(self.host.noted("keys Size")), 1)

    def test_edit_transition_and_grade_copy(self):
        a, b = self.place()["id"], self.place(START + 60)["id"]
        self.edit("copy_grade", "preview", from_id=a, to_ids=[b])
        self.assertEqual(self.host.noted("grade_copied"), [])
        self.edit("copy_grade", from_id=a, to_ids=[b], confirm=True)
        self.assertEqual(self.edit("add_transition", item_id=a, duration=12)["_operation"]["changes"]["frames"], 12)
        r = self.edit("timeline_summary", None)
        self.assertEqual((r["transitions"], r["overlaps"]["count"]), (1, 0))

    def test_edit_markers(self):
        self.edit("add_markers", markers=[{"at": START + 5, "name": "a"}, {"at": "01:00:01:00", "name": "b"}])
        self.assertEqual(set(self.legacy("list_markers")), {"5", "30"})
        self.edit("add_markers", "partial", markers=[{"at": START + 5}])
        with mock.patch.object(E, "_beats", return_value=[1.5, 2.0]):
            self.edit("add_audio_markers", "planned", path="x", kind="beats", dry_run=True)
            self.edit("add_audio_markers", path="x", kind="beats")
        self.assertEqual(set(self.legacy("list_markers")), {"5", "30", "45", "60"})

    def test_edit_captions(self):
        self.place()
        segs = [{"start": 0.5, "end": 2, "text": "One"}, {"start": 2.2, "end": 9, "text": "Two"}]
        self.edit("add_captions", segments=segs, confirm=True)
        cards = [x for x in E._items() if x["track"] == 2]
        self.assertEqual([(x["start"] - START, x["duration"]) for x in cards], [(15, 45), (66, 150), (216, 54)])
        self.assertEqual(E._b("get_state")["timeline"], "Main")
        self.assertEqual(self.host.noted("StyledText"), ["One", "Two", "Two"])

    def test_edit_exports(self):
        out = tempfile.mkdtemp()
        for f in ("OTIO", "FCPXML", "EDL", "AAF", "DRT"):
            self.edit("export_timeline", format=f, output=os.path.join(out, "x." + f.lower()))
        self.assertEqual(self.host.noted("export"), ["otio", "fcpxml", "edl", "aaf", "drt"])
        with self.assertRaises(FileExistsError):
            self.edit("export_timeline", format="OTIO", output=os.path.join(out, "x.otio"))
        self.edit("export_srt", segments=[{"start": 0, "end": 1, "text": "caf\u00e9"}], output=os.path.join(out, "x.srt"))

    def test_edit_batch_and_audit(self):
        i = self.place()["id"]
        ops = [{"tool": "set_enabled", "args": {"item_ids": [i], "enabled": False}},
               {"tool": "move_item", "args": {"item_id": i, "record": START + 100}}]
        self.edit("batch", "preview", operations=ops)
        self.assertTrue(E._b("item_details", item_ids=[i])[0]["enabled"])
        r = self.edit("batch", operations=ops, confirm=True)
        self.assertEqual([x["status"] for x in r["results"]], ["success", "success"])
        self.assertEqual(sum(1 for t in E._b("list_timelines") if t.startswith("Main before")), 1)
        self.assertEqual(self.edit("audit_log", None, limit=1)["entries"][0]["tool"], "edit__batch")


class On212(On211):
    version = "21.2"


@unittest.skipUnless(lua_mod, "needs lupa")
class ZCoverage(unittest.TestCase):  # runs last in this file
    def test_every_tool_was_exercised(self):
        if not CALLED["legacy"]:
            self.skipTest("run the whole file")
        self.assertEqual({t["name"] for t in M.TOOLS} - MEDIA - CALLED["legacy"], set())
        self.assertEqual(E.NAMES - CALLED["edit"], {"qc_file"})  # needs FFmpeg: tests/test_media_tools.py


if __name__ == "__main__":
    unittest.main()
