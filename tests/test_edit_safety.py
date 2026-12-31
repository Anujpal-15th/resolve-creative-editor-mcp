"""Ways an edit used to lose or misplace work, each reproduced through the real bridge on a misbehaving fake Resolve."""
import json, os, shutil, subprocess, tempfile, unittest
from unittest import mock

import test_bridge_ops as T

E, M, START = T.E, T.M, T.START
status = lambda r: r["_operation"]["status"]
OVERWRITE = """local ap = Pool.AppendToTimeline
function Pool:AppendToTimeline(specs)  -- a new clip replaces what is under it on its track
  local before = {}; for _, x in ipairs(project.current.items) do before[x] = true end
  local out = ap(self, specs)
  for _, n in ipairs(out) do for i = #project.current.items, 1, -1 do local o = project.current.items[i]
    if before[o] and o.kind == n.kind and o.track == n.track and o.start < n:GetEnd() and n.start < o:GetEnd() then
      table.remove(project.current.items, i) end end end
  return out end
"""


@unittest.skipUnless(T.lua_mod, "needs lupa")
class Safety(unittest.TestCase):
    version = "21.1"
    start, legacy, edit, place = (vars(T.On211)[n] for n in ("start", "legacy", "edit", "place"))

    def layout(self):
        E.invalidate()
        return sorted((x["track_type"][0] + str(x["track"]), x["start"] - START, x["duration"]) for x in E._items())

    def nth(self, op, n, act):
        """Replaces the nth call of one bridge operation with act(do_it_really)."""
        real, seen = M.call_bridge, [0]

        def call(name, args, **kw):
            if name == op:
                seen[0] += 1
                if seen[0] == n:
                    return act(lambda: real(name, args, **kw))
            return real(name, args, **kw)
        p = mock.patch.object(M, "call_bridge", call)
        p.start()
        self.addCleanup(p.stop)

    @staticmethod
    def then_raise(exc):
        def act(do):
            do()
            raise exc
        return act

    def two_timelines(self):
        self.legacy("create_timeline", name="B")
        self.place(START, 60)
        self.legacy("set_current_timeline", name="Main")

    # ---------- the right timeline ----------
    def test_edit_after_switching_timeline_sees_the_new_timeline(self):
        self.start()
        self.two_timelines()
        self.edit("timeline_summary", None)
        M.run_tool("set_current_timeline", {"name": "B"})  # without clearing the cache, as another program would
        self.edit("place_clips", "blocked", clips=[{"clip": "a.mp4", "end_frame": 30, "record": START + 10}], confirm=True)
        self.assertTrue(self.edit("snapshot_timeline")["snapshot"].startswith("B "))

    def test_timeline_opened_by_the_user_mid_move_is_left_alone(self):
        self.start("""local dc = Timeline.DeleteClips
function Timeline:DeleteClips(l) local ok = dc(self, l)
  if fusion:GetData("sw") then for _, t in ipairs(project.timelines) do if t.name == "B" then project.current = t end end end
  return ok end""")
        self.legacy("create_timeline", name="B")
        self.legacy("set_current_timeline", name="Main")
        i = self.place()["id"]
        self.host.data["sw"] = "1"
        self.edit("move_item", item_id=i, record=START + 200, confirm=True)
        del self.host.data["sw"]
        self.assertEqual(self.layout(), [("a1", 200, 60), ("v1", 200, 60)])
        self.legacy("set_current_timeline", name="B")
        self.assertEqual(self.layout(), [])

    def test_edit_for_another_project_is_refused(self):
        self.start()
        r = M.call_bridge("add_track", {"track_type": "video"}, target={"project": "other", "timeline": "Main"})
        self.assertIn("is open, but this edit is for other", r["error"])

    def test_confirm_on_another_timeline_than_the_preview_is_refused(self):
        self.start()
        self.legacy("create_timeline", name="B")
        self.legacy("set_current_timeline", name="Main")
        a = {"clips": [{"clip": "a.mp4", "end_frame": 30, "record": START}]}
        self.edit("place_clips", "preview", **a)
        self.legacy("set_current_timeline", name="B")
        for _ in range(2):  # asking again doesn't get around it
            self.assertIn("previewed on demo / Main", self.edit("place_clips", "blocked", **a, confirm=True)["reason"])
        c = {"segments": [{"start": 0, "end": 1, "text": "x"}]}
        self.legacy("set_current_timeline", name="Main")
        self.edit("add_captions", "preview", **c, dry_run=True)
        self.legacy("set_current_timeline", name="B")
        self.edit("add_captions", "blocked", **c, confirm=True)
        self.assertEqual(self.layout(), [])

    # ---------- move and trim ----------
    def linked_pair(self):
        """A video clip linked to audio on A1 (-3 dB) and A2 (-20 dB)."""
        v = self.place()["id"]
        self.legacy("add_track", track_type="audio")
        self.legacy("append_clips", clips=[{"clip": "a.mp4", "start_frame": 30, "end_frame": 90, "record_frame": START, "track_index": 2, "media_type": 2}])
        E._b("link_items", item_ids=[x["id"] for x in E._items()])
        for x in E._items():
            if x["track_type"] == "audio":
                self.edit("set_audio", item_ids=[x["id"]], volume_db={1: -3, 2: -20}[x["track"]])
        return v

    def test_two_linked_audio_tracks_survive_a_move(self):
        dedupe = """function Item:GetLinkedItems() local s, r = {}, {}
  for _, x in ipairs(self.linked) do if not s[x] then s[x] = true; r[#r + 1] = x end end; return list(r) end
"""
        for extra in (dedupe, dedupe + OVERWRITE):
            with self.subTest(overwrites=extra != dedupe):
                self.start(extra)
                self.edit("move_item", item_id=self.linked_pair(), record=START + 200, confirm=True)
                self.assertEqual(self.layout(), [("a1", 200, 60), ("a2", 200, 60), ("v1", 200, 60)])
                items = {x["id"]: x["track"] for x in E._items() if x["track_type"] == "audio"}
                self.assertEqual({items[d["id"]]: d["properties"]["AudioVolume"] for d in E._b("item_details", item_ids=list(items))}, {1: -3, 2: -20})

    def test_timeout_on_a_delete_that_happened_still_finishes(self):
        self.start()
        i = self.place()["id"]
        self.nth("delete_items", 1, self.then_raise(TimeoutError("late")))
        self.edit("move_item", item_id=i, record=START + 200, confirm=True)
        self.assertEqual(self.layout(), [("a1", 200, 60), ("v1", 200, 60)])

    def test_late_failures_leave_the_original_and_nothing_else(self):
        for op, n in (("append_clips", 1), ("copy_settings", 1), ("copy_settings", 3), ("append_clips", 3)):
            with self.subTest(op=op, call=n):
                self.start()
                i = self.place()["id"]
                self.nth(op, n, self.then_raise(TimeoutError("late")))
                r = self.edit("move_item", "failed", item_id=i, record=START + 200, confirm=True)
                self.assertTrue(r["snapshot"])
                self.assertEqual(self.layout(), [("a1", 0, 60), ("v1", 0, 60)])
                self.assertEqual(E._b("add_track", track_type="video")["count"], 2, "temporary tracks removed")

    def test_grade_lost_in_the_final_copy_is_not_a_success(self):
        self.start("""local cg, k = Item.CopyGrades, 0
function Item:CopyGrades(to) k = k + 1; if k == 2 then return false end; return cg(self, to) end
function Item:GetNumNodes() return self.nodes[1].grade or "none" end""")
        i = self.place()["id"]
        self.legacy("set_grade", item_ids=[i], slope="2 2 2")
        self.edit("move_item", "failed", item_id=i, record=START + 200, confirm=True)
        v = next(x["id"] for x in E._items() if x["track_type"] == "video")
        self.assertEqual(self.legacy("probe_color", item_id=v)["item_nodes"], "2 2 2")

    def test_refused_track_stops_before_touching_the_users_track(self):
        self.start("function Timeline:AddTrack() return false end")
        i = self.place()["id"]
        self.assertIn("did not add", self.edit("trim_item", "failed", item_id=i, tail_frames=10, confirm=True)["reason"])
        self.assertEqual(self.layout(), [("a1", 0, 60), ("v1", 0, 60)])

    def test_leftovers_and_lost_links_are_reported(self):
        self.start("""local dc, k = Timeline.DeleteClips, 0
function Timeline:DeleteClips(l) k = k + 1; if k == 2 then return false end; return dc(self, l) end""")
        r = self.edit("move_item", "partial", item_id=self.place()["id"], record=START + 200, confirm=True)
        self.assertIn("may be left on V2, A2", " ".join(r["_operation"]["warnings"]))
        self.start()
        i = self.place()["id"]
        self.nth("link_items", 1, lambda do: {"ok": True, "result": {"ok": False}})
        r = self.edit("move_item", "partial", item_id=i, record=START + 200, confirm=True)
        self.assertIn("link", " ".join(r["_operation"]["warnings"]))

    def test_moving_to_a_track_that_is_not_there_yet_never_loses_the_clip(self):
        for counts in (True, False):  # also with an older bridge that doesn't report track counts
            for target in (2, 7):
                with self.subTest(track=target, counts=counts):
                    self.start("" if counts else "function Timeline:GetTrackCount(k) return self.tracks[k] or 0 end")
                    i = self.place()["id"]
                    if not counts:
                        real = M.call_bridge

                        def old_bridge(op, args, **kw):
                            r = real(op, args, **kw)
                            for part in [r] if op == "get_state" else r["result"][:1] if op == "batch" else []:
                                part["result"].pop("tracks", None)
                            return r
                        p = mock.patch.object(M, "call_bridge", old_bridge)
                        p.start()
                    try:
                        r = E.run("move_item", {"item_id": i, "record": START + 100, "track_index": target, "confirm": True})
                    finally:
                        if not counts:
                            p.stop()
                    self.assertEqual(r["_operation"]["status"], "blocked" if counts else "failed", r)
                    self.assertEqual(self.layout(), [("a1", 0, 60), ("v1", 0, 60)])
                    self.assertIn(i, [x["id"] for x in E._items()], "the very same clip, so its keyframes are safe")
        self.start()
        i = self.place()["id"]
        self.legacy("add_track", track_type="video")
        self.edit("move_item", item_id=i, record=START + 100, track_index=2, confirm=True)
        self.assertEqual(self.layout(), [("a1", 100, 60), ("v2", 100, 60)])

    def test_text_for_a_number_does_not_get_past_the_overwrite_check(self):
        self.start()
        i = self.place()["id"]
        clip = {"clip": "a.mp4", "end_frame": 30, "record": START}
        for bad in ("1", 0, -1, True, 1.5):
            self.assertIn("track_index", self.edit("place_clips", "blocked", clips=[{**clip, "track_index": bad}], confirm=True)["reason"])
            self.edit("move_item", "blocked", item_id=i, record=START + 5, track_index=bad, confirm=True)
        self.assertIn("missing", self.edit("move_item", "blocked", item_id=i)["reason"])
        r = self.edit("batch", "blocked", confirm=True, operations=[{"tool": "set_enabled", "args": {"item_ids": [i], "enabled": False}},
                                                                    {"tool": "move_item", "args": {"item_id": i, "record": START + 90, "track_index": "2"}}])
        self.assertIn("track_index", r["reason"])
        self.assertEqual(self.layout(), [("a1", 0, 60), ("v1", 0, 60)])

    def test_misspelled_or_impossible_arguments_change_nothing(self):
        self.start()
        i = self.place()["id"]
        before = self.layout()
        for tool, args, why in (
                ("move_item", {"item_id": i, "record": START + 90, "track": 2, "confirm": True}, "track"),  # was moved, but not to V2
                ("set_enabled", {"item_ids": [i], "enabled": False, "dry_run": True}, "dry_run"),  # would have happened at once
                ("set_enabled", {"item_ids": [i], "enabled": False, "confirm": False}, "confirm"),
                ("grade", {"fixes": [{"item_id": i, "exposre": 1}], "confirm": True}, "exposre"),
                ("set_fades", {"item_ids": [i], "fade_in": -5}, "at least 0"),
                ("set_speed", {"item_id": i, "percentage": -500, "confirm": True}, "at least 0"),
                ("add_captions", {"segments": [{"start": -9, "end": 1, "text": "x"}], "confirm": True}, "at least 0")):
            with self.subTest(tool=tool, why=why):
                self.assertIn(why, self.edit(tool, "blocked", **args)["reason"])
                self.assertIn(why, self.edit("batch", "blocked", operations=[{"tool": tool, "args": {
                    k: v for k, v in args.items() if k != "confirm"}}], confirm=True)["reason"]) if why != "confirm" else None
        self.assertEqual(self.layout(), before)
        self.assertTrue(all(x["enabled"] for x in E._list(E._b("item_details", item_ids=[i]))))

    def test_whole_decimals_and_nulls_are_understood(self):
        self.start()
        i = self.place()["id"]
        self.edit("move_item", item_id=i, record=float(START + 90), track_index=1.0, include_linked=None, confirm=True)
        self.assertEqual(self.layout(), [("a1", 90, 60), ("v1", 90, 60)])
        new = next(x["id"] for x in E._items() if x["track_type"] == "video")
        self.edit("batch", operations=[{"tool": "move_item", "args": {"item_id": new, "record": float(START), "track_index": None}}], confirm=True)
        self.assertEqual(self.layout(), [("a1", 0, 60), ("v1", 0, 60)])
        with mock.patch.object(M, "run_media_tool", return_value={"silence_intervals": []}) as media:
            E.run("add_audio_markers", {"path": "x", "kind": "silence", "noise_db": None, "dry_run": True})
        self.assertNotIn(None, media.call_args[0][1].values())

    def test_impossible_destinations_are_refused(self):
        self.start()
        i = self.place()["id"]
        self.edit("move_item", "blocked", item_id=i, record=5, confirm=True)
        self.edit("place_clips", "blocked", clips=[{"clip": "a.mp4", "record": 5}], confirm=True)
        self.legacy("add_track", track_type="video")
        self.legacy("append_clips", clips=[{"clip": "a.mp4", "end_frame": 60, "record_frame": START, "track_index": 2, "media_type": 1}])
        E._b("link_items", item_ids=[x["id"] for x in E._items() if x["track_type"] == "video"])
        self.assertIn("same track", self.edit("move_item", "blocked", item_id=i, record=START + 200, track_index=2)["reason"])

    def test_errors_after_the_swap_keep_the_result_and_clean_up(self):
        for op, n in (("link_items", 1), ("item_details", 3)):
            with self.subTest(op=op):
                self.start()
                i = self.place()["id"]
                self.nth(op, n, self.then_raise(TimeoutError("late")))
                r = self.edit("move_item", "partial", item_id=i, record=START + 200, confirm=True)
                self.assertIn("late", " ".join(r["_operation"]["warnings"]))
                self.assertEqual(self.layout(), [("a1", 200, 60), ("v1", 200, 60)])

    def test_unreadable_timeline_after_the_delete_says_where_the_copies_are(self):
        self.start()
        i = self.place()["id"]
        real, dead = M.call_bridge, []

        def call(op, args, **kw):
            if dead and op == "batch":
                raise TimeoutError("late")
            r = real(op, args, **kw)
            dead.extend([1] if op == "delete_items" else [])
            return r
        with mock.patch.object(M, "call_bridge", call):
            r = self.edit("move_item", "failed", item_id=i, record=START + 200, confirm=True)
        self.assertIn("temporary tracks V2, A2", " ".join(r["_operation"]["warnings"]))
        self.assertTrue(r["snapshot"])

    def test_a_clip_the_user_adds_during_a_move_is_kept(self):
        self.start()
        i = self.place()["id"]
        real = M.call_bridge

        def user_adds(do):
            r = do()
            real("append_clips", {"clips": [{"clip": "slow.mp4", "end_frame": 40, "record_frame": START + 200, "track_index": 2, "media_type": 1}]})
            return r
        self.nth("link_items", 1, user_adds)
        self.edit("move_item", "partial", item_id=i, record=START + 200, confirm=True)
        self.assertIn(("v2", 200, 80), self.layout())

    def test_finished_edit_is_not_turned_into_an_error(self):
        self.start()
        self.nth("get_state", 1, self.then_raise(TimeoutError("late")))  # place_clips reads the state in a batch first
        r = self.edit("place_clips", clips=[{"clip": "a.mp4", "end_frame": 30, "record": START}], confirm=True)
        self.assertIn("could not be checked", " ".join(r["_operation"]["warnings"]))

    # ---------- grades, effects, cuts and captions ----------
    picture = vars(T.On211)["picture"]

    def test_nodes_the_user_adds_to_an_effect_are_never_deleted(self):
        self.start("""function Item:GetNumNodes() self.comps[1]:AddTool("Blur"); return 1 end""")  # probe_color stands in for the user
        self.picture()
        i = self.place()["id"]
        self.edit("add_effect", item_id=i, effects=[{"type": "blur"}], confirm=True)
        self.legacy("probe_color", item_id=i)
        r = self.edit("remove_look", "failed", item_ids=[i], what="effect", confirm=True)
        self.assertIn("added to or taken", r["_operation"]["warnings"][0])
        self.assertEqual(E._b("fx_info", item_ids=[i])[0]["comps"][0]["tools"], ["Blur", "Blur"])

    def test_undo_goes_back_to_the_version_that_was_active(self):
        self.start()
        self.picture()
        i = self.place()["id"]
        E._b("apply_cdl", item_id=i, version="mine", slope="1 1 1", offset="0 0 0", power="1 1 1", saturation="1")
        E._b("load_version", item_id=i, name="Version 1")
        self.edit("grade", fixes=[{"item_id": i, "look": "warm"}], confirm=True)
        self.edit("grade", fixes=[{"item_id": i, "look": "cool"}], confirm=True)
        self.edit("remove_look", item_ids=[i], what="grade", confirm=True)
        self.assertEqual(E._b("grade_info", item_ids=[i])["items"][0]["version"], "Version 1")

    def test_grade_that_stops_half_way_says_what_was_done(self):
        self.start("""local av, k = Item.AddVersion, 0
function Item:AddVersion(name) k = k + 1; if k == 2 then return false end; return av(self, name) end""")
        self.picture()
        ids = [self.place()["id"], self.place(START + 60)["id"]]
        r = self.edit("grade", "partial", fixes=[{"item_id": i, "look": "warm"} for i in ids], confirm=True)
        self.assertEqual(r["_operation"]["changes"]["clips_graded"], 1)
        self.assertIn("stopped at", r["_operation"]["warnings"][0])

    def luts(self):
        folder = tempfile.mkdtemp()
        p = mock.patch.dict(os.environ, {"RESOLVE_LUT_DIR": folder})
        p.start()
        self.addCleanup(p.stop)
        return os.path.join(folder, E.LUT_FOLDER)

    def info(self, i):
        g = E._b("grade_info", item_ids=[i])["items"][0]
        node = g["nodes"][0]
        return g["version"], node["lut"].replace("\\", "/"), [t for t in E._list(node["tools"]) if not t.startswith("LUT")]

    def test_look_goes_over_a_grade_and_comes_off_first(self):
        self.start()
        self.picture()
        folder, i = self.luts(), self.place()["id"]
        self.edit("grade", fixes=[{"item_id": i, "warmth": 1}], confirm=True)
        graded = self.info(i)
        self.edit("film_look", "preview", item_ids=[i], look="golden_hour")
        self.assertFalse(os.path.exists(folder), "a preview left a file in Resolve's folder")
        self.assertEqual(self.info(i), graded)
        r = self.edit("film_look", item_ids=[i], look="golden_hour", strength=0.5, confirm=True)
        version, lut, tools = self.info(i)
        self.assertEqual(lut, E.LUT_FOLDER + "/golden_hour 50.cube")
        self.assertEqual(tools, graded[2], "the grade under the look was lost")
        E.luts.read_cube(open(os.path.join(folder, "golden_hour 50.cube")).read())
        self.edit("film_look", item_ids=[i], look="neon_night", confirm=True)  # a second look replaces the first
        self.edit("remove_look", item_ids=[i], what="grade", confirm=True)
        self.assertEqual(self.info(i), graded)
        self.edit("remove_look", item_ids=[i], what="grade", confirm=True)
        self.assertEqual(self.info(i)[0], "Version 1")

    def test_look_refuses_work_the_user_did(self):
        self.start()
        self.picture()
        self.luts()
        i = self.place()["id"]
        self.legacy("set_lut", item_ids=[i], path="Mine/special.cube")
        r = self.edit("film_look", "blocked", item_ids=[i], look="clean_film", confirm=True)
        self.assertIn("already has a grade", r["reason"])
        self.assertEqual(self.info(i)[:2], ("Version 1", "Mine/special.cube"))

    def test_grading_under_a_look_says_what_to_do(self):
        self.start()
        self.picture()
        self.luts()
        i = self.place()["id"]
        self.edit("film_look", item_ids=[i], look="clean_film", confirm=True)
        self.assertIn("edit__remove_look", self.edit("grade", "blocked", fixes=[{"item_id": i, "warmth": 1}], confirm=True)["reason"])

    def test_look_resolve_refuses_leaves_the_old_version_active(self):
        self.start("function Item:SetLUT() return false end")
        self.picture()
        self.luts()
        i = self.place()["id"]
        r = self.edit("film_look", "failed", item_ids=[i], look="clean_film", confirm=True)
        self.assertEqual(self.info(i)[:2], ("Version 1", ""))
        self.assertIn("did not load", r["_operation"]["warnings"][0])

    def test_new_version_that_drops_the_grade_is_reported(self):
        self.start("""local av = Item.AddVersion
function Item:AddVersion(name) av(self, name); self.nodes[1].grade = nil; return true end""")
        self.picture()
        self.luts()
        i = self.place()["id"]
        self.edit("grade", fixes=[{"item_id": i, "warmth": 1}], confirm=True)
        before = self.info(i)
        self.edit("film_look", "failed", item_ids=[i], look="clean_film", confirm=True)
        self.assertEqual(self.info(i), before)

    def test_lut_files_in_use_are_never_overwritten(self):
        self.start()
        folder = self.luts()
        a = E.run("make_lut", {"look": "clean_film", "name": "My look"})
        b = E.run("make_lut", {"look": "clean_film", "name": "My look"})
        c = E.run("make_lut", {"look": "neon_night", "name": "My look"})
        self.assertEqual([x["luts"][0]["lut"] for x in (a, b, c)], [f"{E.LUT_FOLDER}/My look.cube"] * 2 + [f"{E.LUT_FOLDER}/My look v2.cube"])
        self.assertEqual(len(os.listdir(folder)), 2)
        self.picture()
        r = self.edit("film_look", item_ids=[self.place()["id"]], look="clean_film", strength=1, confirm=True)
        self.assertEqual(r["lut"], E.run("make_lut", {"look": "clean_film"})["luts"][0]["lut"], "one look, two files")
        d = E.run("make_lut", {"look": "clean_film", "name": "../../evil"})["luts"][0]["file"]
        self.assertEqual(os.path.dirname(d), folder)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs FFmpeg")
    def test_reference_lut_reads_real_photos_and_videos(self):
        """The photo must be a detailed one: FFmpeg reads tiny, flat JPEGs in another way, which hid that no real one worked."""
        folder = tempfile.mkdtemp()
        for name, picture in (("photo.jpg", "testsrc2=s=1600x1200:d=0.04"), ("film.mp4", "color=0x204080:s=320x180:r=25:d=2")):
            path = os.path.join(folder, name)
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", picture, path], check=True)
            shots = E._reference_pixels(path)
            self.assertEqual([len(s) for s in shots], [96 * 54] * (1 if name == "photo.jpg" else 3))
        self.assertGreater(shots[0][0][2], shots[0][0][0])  # blue

    def test_look_learned_from_pictures(self):
        self.start()
        self.picture(colour=(0.1, 0.2, 0.5))
        self.luts()
        i = self.place()["id"]
        with mock.patch.object(E, "_reference_pixels", lambda path: [[(0.1, 0.2, 0.5)] * 500]):
            r = E.run("make_lut", {"pictures": ["a.jpg", "b.jpg"], "name": "From my photos"})
        self.assertEqual(status(r), "success", r)
        self.assertLess(r["luts"][0]["look"]["shadows"][1], 0)  # towards blue
        self.edit("film_look", item_ids=[i], lut="From my photos", confirm=True)
        self.assertEqual(self.info(i)[1], f"{E.LUT_FOLDER}/From my photos.cube")
        self.edit("film_look", "blocked", item_ids=[i], lut="Not there", confirm=True)
        for wrong in ({"name": "nothing"}, {"look": "all", "name": "one name"}, {"look": "clean_film", "pictures": ["a.jpg"]}):
            self.assertEqual(status(E.run("make_lut", wrong)), "blocked", wrong)

    def test_lut_is_found_again_under_the_name_it_was_given(self):
        self.start()
        self.picture()
        self.luts()
        i = self.place()["id"]
        for name in ("Mum's kitchen", "warm.cube", "v1.5 warm", "My look!", "मेरी फिल्म", "My look\n2024 trip", "AC/DC", "..", 'say "hi"'):
            made = E.run("make_lut", {"look": "clean_film", "name": name})["luts"][0]
            for asked in (name, made["lut"], made["file"]):
                self.edit("film_look", "preview", item_ids=[i], lut=asked)

    def test_lut_is_written_while_resolve_is_closed(self):
        folder = self.luts()
        with mock.patch.object(M, "call_bridge", side_effect=ConnectionError("Bridge not running")):
            r = E.run("make_lut", {"look": "clean_film"})
        self.assertEqual((status(r), os.listdir(folder)), ("success", ["clean_film.cube"]))
        self.assertIn("Resolve wasn't reached", r["_operation"]["warnings"][-1])

    def test_nothing_hides_what_the_user_added_on_top(self):
        self.start("""local graph = Item.GetNodeGraph
function Item:GetNodeGraph()
  local g = graph(self); local tools = g.GetToolsInNode
  g.GetToolsInNode = function(...) local t = tools(...); t[#t + 1] = fusion:GetData("by_hand"); return t end
  return g
end""")
        self.picture()
        self.luts()
        for at, tool, args in ((0, "grade", lambda i: {"fixes": [{"item_id": i, "look": "warm"}]}),
                               (60, "film_look", lambda i: {"item_ids": [i], "look": "golden_hour"})):
            i = self.place(START + at)["id"]
            self.edit(tool, confirm=True, **args(i))
            before = self.info(i)
            self.host.data["by_hand"] = "Custom Curves"
            self.assertIn("Custom Curves", self.edit("remove_look", "blocked", item_ids=[i], what="grade", confirm=True)["reason"])
            self.assertIn("grade of its own", self.edit("film_look", "blocked", item_ids=[i], look="neon_night", confirm=True)["reason"])
            self.assertIn("grade of its own", self.edit("grade", "blocked", fixes=[{"item_id": i, "warmth": 1}], confirm=True)["reason"])
            del self.host.data["by_hand"]
            self.assertEqual(self.info(i), before)
            self.edit("remove_look", item_ids=[i], what="grade", confirm=True)
            self.assertEqual(self.info(i)[0], "Version 1")

    def test_look_put_on_by_hand_over_our_grade_is_the_users(self):
        self.start()
        self.picture()
        self.luts()
        i = self.place()["id"]
        self.edit("grade", fixes=[{"item_id": i, "warmth": 1}], confirm=True)
        self.legacy("set_lut", item_ids=[i], path=E.LUT_FOLDER + "/golden_hour.cube")
        before = self.info(i)
        self.edit("film_look", "blocked", item_ids=[i], look="clean_film", confirm=True)
        self.assertNotIn("edit__remove_look", self.edit("grade", "blocked", fixes=[{"item_id": i, "warmth": 1}], confirm=True)["reason"])
        self.edit("remove_look", "blocked", item_ids=[i], what="grade", confirm=True)
        self.assertEqual(self.info(i), before)

    def test_undo_says_which_clips_lose_a_look_and_which_a_grade(self):
        self.start("""local av, k = Item.AddVersion, 0
function Item:AddVersion(name) k = k + 1; if k == 4 then return false end; return av(self, name) end""")
        self.picture()
        self.luts()
        ids = [self.place()["id"], self.place(START + 60)["id"]]
        self.edit("grade", fixes=[{"item_id": i, "look": "warm"} for i in ids], confirm=True)
        self.edit("film_look", "partial", item_ids=ids, look="clean_film", confirm=True)
        undo = self.edit("remove_look", "preview", item_ids=ids, what="grade")
        self.assertEqual([t["removes"] for t in undo["plan"]], ["look", "grade"])

    def test_second_look_says_it_replaces_the_first(self):
        self.start()
        self.picture()
        self.luts()
        i = self.place()["id"]
        says = lambda: any("replaces" in w for w in self.edit("film_look", "preview", item_ids=[i], look="neon_night")["_operation"]["warnings"])
        self.assertFalse(says())
        self.edit("film_look", item_ids=[i], look="golden_hour", confirm=True)
        self.assertTrue(says())
        self.assertFalse(self.edit("film_look", "preview", item_ids=[i], look="neon_night")["plan"]["clips"][0]["over_a_grade"])

    def test_missing_pictures_are_explained(self):
        self.start("function project:ExportCurrentFrameAsStill() return false end\nsleep = function() end")
        self.picture()
        self.luts()
        i = self.place()["id"]
        for tool, args in (("grade", {"fixes": [{"item_id": i, "look": "warm"}]}), ("film_look", {"item_ids": [i], "look": "clean_film"}),
                           ("add_effect", {"item_id": i, "effects": [{"type": "blur"}]})):
            r = self.edit(tool, confirm=True, **args)
            self.assertEqual(r["_images"], [])
            self.assertIn("Edit or Color page", r["_operation"]["warnings"][-1], tool)

    def test_picture_from_resolve_waits_while_it_is_busy(self):
        """The first LUT of a session keeps Resolve busy, and it refuses stills meanwhile."""
        self.start("""local n = 0
function project:ExportCurrentFrameAsStill(path) n = n + 1; return n > 2 end""")
        self.place()
        self.assertIn("path", E._b("export_frame", timecode=E._tc(START + 5)))

    def test_playhead_trouble_does_not_hide_a_finished_grade(self):
        self.start()
        self.picture()
        i = self.place()["id"]
        self.nth("goto_timecode", 1, self.then_raise(TimeoutError("late")))
        self.edit("grade", fixes=[{"item_id": i, "look": "warm"}], confirm=True)

    def test_effect_that_cannot_be_finished_is_taken_away_again(self):
        self.start("""local del = Item.DeleteFusionCompByName
function Item:DeleteFusionCompByName(name) if name:find("^Composition") and #self.comps == 2 and not self.once then self.once = true; return false end
  return del(self, name) end""")
        self.picture()
        i = self.place()["id"]
        self.edit("add_effect", item_id=i, effects=[{"type": "blur"}], confirm=True)
        E._b("remove_fx", item_id=i)
        with self.assertRaisesRegex(RuntimeError, "could not replace"):
            self.edit("add_effect", item_id=i, effects=[{"type": "blur"}], confirm=True)
        self.assertEqual(E._b("item_details", item_ids=[i])[0]["fusion_tools"], 0)

    def test_rough_cut_refuses_a_project_with_other_settings(self):
        self.start("""local make = Pool.CreateEmptyTimeline
function Pool:CreateEmptyTimeline(name) local t = make(self, name); t.settings.timelineFrameRate = "24"; return t end
function Timeline:SetSetting() return false end""")
        with self.assertRaisesRegex(RuntimeError, "timelineFrameRate"):
            self.edit("rough_cut", clip="a.mp4", keep=[[0, 1]], name="cut", confirm=True)
        self.assertEqual((E._b("list_timelines"), E._b("get_state")["timeline"]), (["Main"], "Main"))

    def test_rough_cut_lists_only_pauses_it_removes(self):
        self.start()
        with mock.patch.object(M, "run_media_tool", return_value={"silence_intervals": [{"start": 3, "end": 3.9}, {"start": 6, "end": 8}]}):
            plan = self.edit("rough_cut", "preview", clip="a.mp4", padding=0.5)["plan"]
        self.assertEqual((plan["longest_pauses_removed"], plan["removes_seconds"]), ([{"at": 6.5, "seconds": 1.0}], 1.0))

    def test_caption_problems_show_in_the_preview(self):
        self.start()
        self.place()
        c = {"segments": [{"start": 0, "end": 1, "text": "x"}]}
        self.edit("add_captions", "blocked", **c, track_index=1)
        self.assertIn("size", self.edit("add_captions", "blocked", **c, animation="pop", size="0.1")["reason"])
        self.assertEqual(E._b("list_timelines"), ["Main"], "no backup or track for an edit that never started")
        names = [x["name"] for x in E.caption_cards([{"start": k, "end": k + 1, "text": "x"} for k in range(3)], 30, 0, "T" * 200, "1")]
        self.assertEqual(len({n[:120] for n in names}), 3)

    def test_slow_lists_are_acknowledged(self):
        self.start("function Timeline:GetTrackCount(k) return k == 'video' and 1 or 0 end\nlocal g = Timeline.GetItemListInTrack\n"
                   "function Timeline:GetItemListInTrack(k, i) if fusion:GetData('big') then local r = {}; for n = 1, 500 do r[n] = self.items[1] end; return r end; return g(self, k, i) end")
        E._b("append_clips", clips=[{"clip": "a.mp4", "end_frame": 9, "record_frame": START}])
        sent = self.watch_replies()
        self.host.data["big"] = "1"
        self.assertEqual(len(E._b("list_timeline_items", track_type="video")), 500)
        self.assertEqual(sent, [True, False] if self.version == "21.1" else [], "the ack came first")

    # ---------- settings ----------
    def test_the_fade_you_do_not_mention_is_kept(self):
        self.start()
        i = self.place()["id"]
        self.edit("set_fades", item_ids=[i], fade_in=6)
        self.edit("set_fades", item_ids=[i], fade_out=8)
        self.assertEqual(E._b("item_details", item_ids=[i])[0]["fades"], {"FadeIn": 6, "FadeOut": 8})
        self.edit("set_fades", "blocked", item_ids=[i])

    def test_only_true_confirms(self):
        self.start()
        self.edit("place_clips", "preview", clips=[{"clip": "a.mp4", "end_frame": 30, "record": START}], confirm="false")
        self.assertEqual(self.layout(), [])
        i = self.place()["id"]
        self.edit("set_enabled", "blocked", item_ids=[i], enabled="false")

    def test_one_unknown_id_changes_nothing(self):
        self.start()
        a, b = self.place()["id"], self.place(START + 60)["id"]
        for tool, args in (("set_enabled", {"enabled": False}), ("set_fades", {"fade_in": 5}), ("set_audio", {"volume_db": -9})):
            with self.assertRaisesRegex(RuntimeError, "not found"):
                E.run(tool, {"item_ids": [a, "gone", b], **args})
        self.edit("set_enabled", "blocked", item_ids=[a, None, b], enabled=False)
        with self.assertRaisesRegex(ValueError, "list of ids"):
            M.call_bridge("set_enabled", {"item_ids": [a, None, b], "enabled": False})
        d = E._b("item_details", item_ids=[a])[0]
        self.assertEqual((d["enabled"], d["fades"]["FadeIn"]), (True, 0))

    def test_grade_copy_speed_and_loudness_make_a_backup(self):
        self.start()
        a, b = self.place()["id"], self.place(START + 60)["id"]
        sound = next(x["id"] for x in E._items() if x["track_type"] == "audio")
        for tool, args in (("copy_grade", {"from_id": a, "to_ids": [b]}), ("normalize_audio", {"item_ids": [sound]}), ("set_speed", {"item_id": b, "percentage": 50})):
            self.assertIn(self.edit(tool, None, **args, confirm=True)["snapshot"], E._b("list_timelines"))

    def test_error_half_way_names_the_backup(self):
        self.start()
        ids = [self.place()["id"], self.place(START + 60)["id"]]
        frame = os.path.join(tempfile.mkdtemp(), "f.png")

        def source_frame(path, seconds):
            open(frame, "wb").close()
            return frame, (1920, 1080)
        self.nth("set_item_properties", 2, self.then_raise(TimeoutError("late")))
        with mock.patch.object(E.framing, "source_frame", source_frame), self.assertRaisesRegex(TimeoutError, "Backup timeline: Main before reframe"):
            E.run("fix_framing", {"fixes": [{"item_id": i, "zoom": 1.2} for i in ids], "confirm": True})

    def test_placement_checks_the_sound_too(self):
        self.start()
        self.legacy("add_track", track_type="video")
        r = self.edit("place_clips", "blocked", clips=[{"clip": "a.mp4", "end_frame": 30, "record": START, "track_index": 2}], confirm=True)
        self.assertIn("no audio track 2", r["reason"])
        self.assertEqual(self.layout(), [])

    def test_bad_batch_is_refused_before_the_first_step(self):
        self.start()
        i = self.place()["id"]
        self.edit("batch", "blocked", confirm=True, operations=[
            {"tool": "set_enabled", "args": {"item_ids": [i], "enabled": False}}, {"tool": "set_fades", "args": "oops"}])
        self.assertTrue(E._b("item_details", item_ids=[i])[0]["enabled"])

    def test_torn_audit_line_is_skipped(self):
        self.start()
        self.place()
        with open(E.AUDIT, "a", encoding="utf-8") as f:
            f.write('{"time": "2026\n')
        self.assertEqual(self.edit("audit_log", None, limit=1)["entries"][0]["tool"], "edit__place_clips")

    def test_captions_never_outlast_a_five_second_title(self):
        card = [{"start": 0, "end": 7, "text": "x"}]
        self.assertEqual([c["frames"] for c in E.caption_cards(card, 24, 0, "T")], [120, 48])
        self.assertEqual([c["frames"] for c in E.caption_cards(card, 60, 0, "T")], [300, 120])

    def test_frozen_and_fusion_clips_in_framing(self):
        with mock.patch.object(E, "_clock", return_value=(30, False, {})), mock.patch.object(E.framing, "source_frame") as f:
            E._framing_shot({"source_start": 90, "duration": 60}, {"speed": {"Percentage": 0}}, {"path": "x", "fps": 30}, 0.5)
        self.assertAlmostEqual(f.call_args[0][1], 89.5 / 30)
        why = E._framing_problem({"id": "x"}, {"media_id": "m", "fusion_comps": 1, "properties": {}}, {"path": "x"})
        self.assertIn("Fusion", why)

    # ---------- the bridge itself ----------
    def test_request_sent_during_a_reload_is_answered(self):
        self.start()
        with open(os.path.join(self.host.folder, "resolve_bridge.lua"), "w", encoding="utf-8") as f:
            f.write((T.ROOT / "resolve_bridge.lua").read_text(encoding="utf-8"))
        for _ in range(4):
            self.assertTrue(M.call_bridge("reload_bridge", {})["ok"])
            self.assertTrue(M.call_bridge("get_state", {}, timeout=5, ack_timeout=3)["ok"])

    def test_every_byte_survives_the_reply(self):
        self.start()
        name = "".join(map(chr, range(1, 256))) + "\u65e5\U0001f3ac"
        self.legacy("add_marker", frame=7, name=name)
        self.assertEqual(self.legacy("list_markers")["7"]["name"], name)

    def test_slow_resolve_is_not_mistaken_for_failure(self):
        self.start("""local list_in, hide = Timeline.GetItemListInTrack, 0
local dc = Timeline.DeleteClips
function Timeline:DeleteClips(l) self.ghosts, self.seen = l, 0; return dc(self, l) end
function Timeline:GetItemListInTrack(kind, i)  -- deleted clips stay listed for one more look
  local r = list_in(self, kind, i)
  if self.ghosts and self.seen < 2 then self.seen = self.seen + 1
    for _, x in ipairs(self.ghosts) do if x.kind == kind and x.track == i then r[#r + 1] = x end end end
  return r end""")
        self.edit("move_item", item_id=self.place()["id"], record=START + 200, confirm=True)
        self.assertEqual(self.layout(), [("a1", 200, 60), ("v1", 200, 60)])

    def test_nothing_runs_when_the_caller_was_told_it_did_not(self):
        self.start()
        spec = {"clips": [{"clip": "a.mp4", "end_frame": 30, "record_frame": START, "track_index": 1}]}
        self.legacy("get_state")
        os.remove(M.PREFS)
        os.mkdir(M.PREFS)  # the bridge can't write its replies
        with self.assertRaises(ConnectionError):
            M.call_bridge("append_clips", spec, timeout=3, ack_timeout=1)
        os.rmdir(M.PREFS)
        self.assertEqual(self.layout(), [])

    def watch_replies(self):
        """Whether each reply sent from now on is a bare ack. Fusion.prefs transport only."""
        sent = []

        class Watch(dict):
            def __setitem__(self, k, v):
                if k == "claude_bridge_res":
                    sent.append(v.endswith(":"))
                super().__setitem__(k, v)
        self.host.data = Watch(self.host.data)
        return sent

    def test_only_edits_are_acknowledged_separately(self):
        self.start()
        sent = self.watch_replies()
        if self.version == "21.1":
            self.legacy("get_state")
            E._items()
            self.assertEqual(sent, [False, False], "two reads, two answers")
            M.call_bridge("batch", {"calls": [{"op": "get_state"}, {"op": "add_marker", "args": {"frame": 3}}]})
            self.assertEqual(sent[2:], [True, False], "a batch with an edit in it is acknowledged first")

    def test_ack_that_lands_at_the_last_moment_is_honoured(self):
        self.start()
        spec = {"clips": [{"clip": "a.mp4", "end_frame": 30, "record_frame": START, "track_index": 1}]}
        real = M.read_reply
        with mock.patch.object(M, "read_reply", lambda want=None: (None, None) if os.path.exists(os.path.join(M.DIR, "request.lua")) else real(want)):
            self.assertTrue(M.call_bridge("append_clips", spec, timeout=5, ack_timeout=0.6)["ok"])
        self.assertEqual(len(self.layout()), 2)

    def test_numbers_json_cannot_carry_are_named(self):
        self.start()
        with self.assertRaisesRegex(ValueError, "JSON"):
            M.call_bridge("set_speed", {"percentage": float("nan")})

    def test_text_plus_on_drop_frame_and_locked_tracks(self):
        self.start("""local lock = { true }
function Timeline:SetTrackLock(k, i, v) lock[i] = v; note("lock", i .. tostring(v)); return true end
function Timeline:GetIsTrackLocked(k, i) return lock[i] or false end
function Timeline:SetCurrentTimecode(tc) note("tc", tc); self.tc, self.playhead = tc, 0; return true end""")
        E._b("set_timeline_settings", settings={"timelineFrameRate": "29.97", "timelineDropFrameTimecode": "1"})
        frames = (107892, 107892 + 1800, 107892 + 17982, 107892 + 300)
        self.legacy("add_text_plus", items=[{"text": "x", "record_frame": f} for f in frames], lock_video_tracks=[1, 2])
        self.assertEqual(self.host.noted("tc"), [E._tc(f) for f in frames])
        self.assertEqual(self.host.noted("lock"), ["2true", "2false"], "V1 was locked by the user and stays locked")


@unittest.skipUnless(T.lua_mod, "needs lupa")
class On212(Safety):
    version = "21.2"
    test_nothing_runs_when_the_caller_was_told_it_did_not = None  # about Fusion.prefs

    def test_users_clip_in_our_bin_keeps_its_comments(self):
        self.start("""root.subs[1] = new_folder("Claude Bridge"); local h = new_clip("holiday.mp4", 9, "30", "x"); h.Comments = "my notes"
root.subs[1].clips = { h }; function resolve.GetVersionString() return h.Comments end""")
        self.assertEqual(self.legacy("get_state")["resolve"], "my notes")


if __name__ == "__main__":
    unittest.main()
