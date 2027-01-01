"""The studio: which kind of piece, who does what, and that nothing reaches the timeline except through the one executor."""
import contextlib
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
os.environ.setdefault("RESOLVE_BRIDGE_DIR", tempfile.mkdtemp())
import editor_tools as E
import mcp_server as M
from creative import capabilities, critic, executor, projects, store, studio, tools

import test_bridge_ops as Ops

START = Ops.START
REPORT = "The first clip has the strongest look, at 00:00:01, because she turns."
LESSON = {"topic": "pacing", "technique": "Hold the turn of a head until it stops", "why": "The eye waits for the movement to end", "use_when": "looks and reactions", "avoid": "Cutting in the turn", "tags": ["look"]}


def clip(at, first=0):
    return {"tool": "edit__place_clips", "args": {"clips": [{"clip": "a.mp4", "start_frame": first, "end_frame": first + 60, "record": START + at}]}, "purpose": "the look opens the film"}


class Board(unittest.TestCase):
    """No Resolve needed."""

    def setUp(self):
        d = tempfile.mkdtemp()
        for p in (mock.patch.object(M, "DIR", d), mock.patch.object(capabilities, "scan", return_value=NOTHING), mock.patch.object(capabilities, "computer", return_value={"profile": "light"})):
            p.start()
            self.addCleanup(p.stop)

    def call(self, **a):
        return tools.run("studio", a)

    def open(self, brief="a sad goodbye film about my grandmother", **a):
        return self.call(action="open", name="Test", brief=brief, **a)["board"]["id"]

    def do(self, i, task, worker=None, changes=(), review=True):
        worker = worker or "w-" + task
        got = self.call(action="claim", id=i, task=task, worker=worker)
        self.assertEqual(got.get("task"), task, got)
        r = self.call(action="submit", id=i, task=task, worker=worker, report=REPORT, changes=list(changes))
        self.assertIn(task, r.get("to_review", []), r)
        return self.call(action="review", id=i, task=task, verdict="good", reason="fits the brief", worker="chief") if review else r

    def test_shipped_data_is_sound_and_tools_exist(self):
        d = studio.data()
        self.assertEqual(studio.faults(d), [])
        have = tools._tool_names()
        for name, r in d["roles"].items():
            self.assertEqual([t for t in r["tools"] if t not in have], [], name)
            self.assertEqual([t for t in r["topics"] if t not in tools.library.TOPICS], [], name)
            self.assertEqual([t for t in r["tools"] if t.startswith("legacy__") and t[8:] not in studio.HANDS], [], name)
        self.assertEqual(len(d["roles"]), 11)

    def test_every_kind_is_recognised_and_gets_its_own_crew(self):
        for brief, kind in (("Valorant stream highlights, funny fails and a boss fight", "gaming"), ("an instagram reel with a strong hook", "reel"),
                            ("a sad goodbye film about my grandmother", "story"), ("interviews about the history of a museum", "documentary"), ("please trim this", "general")):
            self.assertEqual(studio.detect(brief)["type"], kind, brief)
        both = studio.detect("gameplay highlights of my Minecraft stream as an instagram reel")
        self.assertEqual((both["type"], both["also"]), ("gaming", "reel"))
        self.assertIsNone(studio.detect("a short film about my trip")["also"])  # a short film is not a Short
        self.assertFalse(studio.detect("game, reel")["sure"])
        crews = {k: [t["id"] for t in p["tasks"]] for k, p in studio.data()["profiles"].items()}
        self.assertEqual(len({json.dumps(c) for c in crews.values()}), len(crews))

    def test_users_own_kind_and_broken_data(self):
        own = {"profiles": {"cooking": {**studio.data()["profiles"]["general"], "signs": ["recipe", "cooking"]}}}
        with open(os.path.join(M.DIR, "studio.json"), "w", encoding="utf-8") as f:
            json.dump(own, f)
        self.assertEqual(studio.detect("cooking a soup recipe")["type"], "cooking")
        own["profiles"]["cooking"]["tasks"] = [{"id": "a", "role": "chef", "do": "x", "after": ["b"]}]
        with open(os.path.join(M.DIR, "studio.json"), "w", encoding="utf-8") as f:
            json.dump(own, f)
        self.assertIn("can never start", self.call(action="kinds")["reason"])

    def test_parallel_work_waits_for_what_it_needs_and_spares_a_small_computer(self):
        i = self.open("Valorant stream highlights")
        b = self.call(action="board", id=i)
        self.assertEqual([t["id"] for t in b["claim_now_in_parallel"]], ["moments", "songs"])
        self.assertIn("waiting", self.call(action="claim", id=i, task="cut", worker="x")["reason"])
        self.do(i, "moments"), self.do(i, "songs"), self.do(i, "order")
        self.do(i, "cut", review=False)
        self.assertIn("cut", self.call(action="review", id=i, task="cut", verdict="again", reason="too long in the middle", worker="chief")["claim_now_in_parallel"][0]["id"])
        self.assertIn("too long in the middle", self.call(action="claim", id=i, task="cut", worker="w-cut")["sent_back_because"])

    def test_heavy_work_runs_one_at_a_time_on_a_small_computer(self):
        i = self.open("a careful edit")
        for t in ("look", "idea", "cut"):
            self.do(i, t)
        b = self.call(action="board", id=i)
        self.assertEqual(([t["id"] for t in b["claim_now_in_parallel"]], b["ready_when_there_is_room"]), (["sound"], ["colour"]))
        self.call(action="claim", id=i, task="sound", worker="a")
        self.assertIn("heavy", self.call(action="claim", id=i, task="colour", worker="b")["reason"])

    def test_a_silent_worker_loses_the_task_and_two_cannot_hold_it(self):
        i = self.open()
        self.call(action="claim", id=i, task="look", worker="a")
        self.assertIn("claimed by a", self.call(action="claim", id=i, task="look", worker="b")["reason"])
        real = time.time
        with mock.patch.object(studio.time, "time", side_effect=lambda: real() + studio.LEASE + 5):
            self.assertEqual(self.call(action="claim", id=i, task="look", worker="b")["task"], "look")
            self.assertIn("not claimed by a", self.call(action="submit", id=i, task="look", worker="a", report=REPORT)["reason"])

    def test_roles_keep_to_their_tools_and_nobody_reviews_themselves(self):
        i = self.open()
        self.call(action="claim", id=i, task="look", worker="a")
        self.assertIn("no editing tools", self.call(action="submit", id=i, task="look", worker="a", report=REPORT, changes=[clip(0)])["reason"])
        self.call(action="submit", id=i, task="look", worker="a", report=REPORT)
        self.assertIn("somebody else", self.call(action="review", id=i, task="look", verdict="good", reason="all is well", worker="a")["reason"])

    def test_three_failures_go_to_the_user(self):
        i = self.open()
        for _ in range(studio.TRIES):
            self.do(i, "look", review=False)
            b = self.call(action="review", id=i, task="look", verdict="again", reason="no timecodes given", worker="chief")
        self.assertIn("look", b["stuck"])
        self.assertIn("Ask the user", b["next"])
        self.assertEqual(self.call(action="reopen", id=i, task="look", reason="the user will help")["claim_now_in_parallel"][0]["id"], "look")

    def to_the_cut(self, i):
        for t in [t["id"] for t in projects.load(i)["studio"]["tasks"]]:
            if t == "cut":
                return
            self.do(i, t)

    def test_missing_ability_gets_an_engineer_and_an_answer(self):
        i = self.open("a careful edit")
        self.to_the_cut(i)
        self.call(action="claim", id=i, task="cut", worker="ed")
        b = self.call(action="submit", id=i, task="cut", worker="ed", report=REPORT, changes=[{**clip(0), "needs": ["holographic smell projection"]}])
        job = next(t["id"] for t in b["claim_now_in_parallel"] if t["role"] == "capability_engineer")
        self.call(action="review", id=i, task="cut", verdict="good", reason="fits the brief", worker="chief")
        self.assertNotIn("to_run", self.call(action="board", id=i))  # not before the ability is there
        self.do(i, job)
        again = self.call(action="claim", id=i, task="cut", worker="ed")
        self.assertIn("not possible here", again["sent_back_because"][-1])
        gap = store.every("gap")[0]
        self.call(action="submit", id=i, task="cut", worker="ed", report=REPORT, changes=[{**clip(0), "needs": ["holographic smell projection"]}])
        capabilities.solved(gap["id"], "a new recipe", "tests/test_x.py proves that it shows")
        self.do(i, job)
        self.assertEqual(self.call(action="review", id=i, task="cut", verdict="good", reason="fits the brief", worker="chief")["to_run"], ["cut"])

    def test_the_last_look_needs_evidence_and_sends_work_back(self):
        i = self.open("a careful edit")
        for t in ("look", "idea", "cut", "sound", "colour"):
            self.do(i, t)
        self.assertIn("must not have made", self.call(action="claim", id=i, task="quality", worker="w-cut")["reason"])
        ask = self.call(action="claim", id=i, task="quality", worker="fresh")["answer_all"]
        good = [{"question": q, "ok": True, "evidence": "seen at 00:04"} for q in ask]
        self.assertIn("answer with evidence", self.call(action="submit", id=i, task="quality", worker="fresh", report=REPORT, checks=good[1:])["reason"])
        bad = [{**good[0], "ok": False, "evidence": "voice lost at 00:12", "fix_task": "sound"}, *good[1:]]
        b = self.call(action="submit", id=i, task="quality", worker="fresh", report=REPORT, checks=bad)
        self.assertEqual([t["id"] for t in b["claim_now_in_parallel"]], ["sound"])
        self.assertIn("not finished", self.call(action="finish", id=i, lessons=[LESSON])["reason"])
        self.do(i, "sound")
        self.call(action="claim", id=i, task="quality", worker="fresh")
        self.assertIn("finish", self.call(action="submit", id=i, task="quality", worker="fresh", report=REPORT, checks=good)["next"])
        self.assertEqual(len(self.call(action="finish", id=i, lessons=[LESSON])["learned"]), 1)

    def test_own_kinds_that_could_never_finish_are_refused(self):
        d = studio.data()
        d["profiles"]["general"]["tasks"].append(studio._new("deliver", "story_writer", "write the description", ["quality"]))
        d["roles"]["video_editor"]["tools"].append("legacy__add_marker")
        said = " ".join(studio.faults(d))
        self.assertIn("quality must come after deliver", said)
        self.assertIn("can't run legacy__add_marker", said)

    def test_one_need_said_twice_waits_once(self):
        i = self.open("a careful edit")
        self.to_the_cut(i)
        self.call(action="claim", id=i, task="cut", worker="ed")
        needs = ["holographic smell projection", "holographic smell projection over the crowd"]
        b = self.call(action="submit", id=i, task="cut", worker="ed", report=REPORT, changes=[{**clip(0), "needs": needs}])
        self.call(action="review", id=i, task="cut", verdict="good", reason="fits the brief", worker="chief")
        capabilities.solved(store.every("gap")[0]["id"], "a new recipe", "tests/test_x.py proves that it shows")
        self.do(i, next(t["id"] for t in b["claim_now_in_parallel"] if t["role"] == "capability_engineer"))
        self.assertEqual(self.call(action="board", id=i)["to_run"], ["cut"])

    def test_nobody_who_ever_made_a_part_gives_the_last_word(self):
        i = self.open("a careful edit")
        for t in ("look", "idea", "cut", "sound", "colour"):
            self.do(i, t)
        self.call(action="reopen", id=i, task="cut", reason="one shot too long")
        self.do(i, "cut", worker="bob")
        self.assertIn("must not have made", self.call(action="claim", id=i, task="quality", worker="w-cut")["reason"])

    def test_reopening_a_part_makes_a_running_review_void(self):
        i = self.open("a careful edit")
        for t in ("look", "idea", "cut", "sound", "colour"):
            self.do(i, t)
        ask = self.call(action="claim", id=i, task="quality", worker="fresh")["answer_all"]
        self.call(action="reopen", id=i, task="colour", reason="the user wants it colder")
        r = self.call(action="submit", id=i, task="quality", worker="fresh", report=REPORT, checks=[{"question": q, "ok": True, "evidence": "seen at 00:04"} for q in ask])
        self.assertIn("not claimed by fresh", r["reason"])
        self.do(i, "colour")
        self.assertEqual(self.call(action="board", id=i)["claim_now_in_parallel"][0]["id"], "quality")

    def test_clashes_between_specialists_are_found(self):
        def task(tid, tool, ids):
            return {"id": tid, "changes": [{"tool": tool, "args": {"item_ids": ids}}]}
        self.assertEqual(len(studio.clashes([task("a", "edit__grade", ["1", "2"]), task("b", "edit__grade", ["2"])])), 1)
        self.assertEqual(len(studio.clashes([task("a", "edit__trim_item", ["1"]), task("b", "edit__grade", ["1"])])), 1)
        self.assertEqual(studio.clashes([task("a", "edit__set_audio", ["1"]), task("b", "edit__grade", ["1"])]), [])

    def test_the_critic_judges_by_the_kind_of_piece(self):
        shots = [[0, 3.8], [3.8, 5.8], [5.8, 7.8], [7.8, 9.2]]
        first = lambda kind: any("first shot" in f["what"] for f in critic.structure(shots, expect=studio.limits({"studio": {"type": kind, "also": None}})))
        self.assertTrue(first("reel"))
        self.assertFalse(first("documentary"))
        self.assertEqual(studio.limits({"studio": {"type": "gaming", "also": "reel"}})["first_shot"], 2.0)


NOTHING = {"resolve": {"edition": "free"}, "fusion_tools": {}, "fonts": [], "luts": 0, "ffmpeg_filters": {}, "transcription": False, "computer": {"profile": "light"}}


class OneDoor(unittest.TestCase):
    """The executor, on the fake Resolve."""
    edit, place, start, legacy = Ops.On211.edit, Ops.On211.place, Ops.On211.start, Ops.On211.legacy
    version = "21.1"
    call, open, do, to_the_cut = Board.call, Board.open, Board.do, Board.to_the_cut

    def setUp(self):
        capabilities._memo.clear()
        self.start()
        store.change("floor", lambda d: ([], list(d), None))
        store.change("write", lambda d: ([], list(d), None))

    def cut(self, *changes):
        i = self.open("a careful edit")
        self.to_the_cut(i)
        self.do(i, "cut", changes=changes)
        return i

    def video(self):
        E.invalidate()
        return sorted(x["start"] - START for x in E._items() if x["track_type"] == "video")

    def test_work_reaches_the_timeline_only_through_run(self):
        i = self.cut(clip(0), clip(60))
        self.assertEqual(self.video(), [])
        self.assertIn("preview it again", self.call(action="run", id=i, confirm=True)["reason"])
        self.assertEqual(self.call(action="run", id=i)["_operation"]["status"], "preview")
        self.assertEqual(self.video(), [])
        r = self.call(action="run", id=i, confirm=True)
        self.assertEqual(r["_operation"]["status"], "success", r)
        self.assertEqual(self.video(), [0, 60])
        self.assertIn("cut", r["board"]["done"])
        # others are kept out, from the same and from another program, until the production lets go
        other = E.run("place_clips", {**clip(120)["args"], "confirm": True})
        self.assertIn("is working on this timeline", other["reason"])
        self.assertIn("create__studio", tools.run("project", {"action": "run", "id": i})["reason"])
        self.assertIn("no accepted changes", self.call(action="run", id=i)["reason"])
        self.call(action="pause", id=i)
        self.assertEqual(E.run("place_clips", {**clip(120)["args"], "confirm": True})["_operation"]["status"], "success")
        self.assertEqual(self.video(), [0, 60, 120])

    def test_one_backup_for_all_rounds_and_titles_run_too(self):
        i = self.cut({"tool": "legacy__add_track", "args": {"track_type": "video"}, "purpose": "room for the titles"}, clip(0))
        self.call(action="run", id=i)
        r = self.call(action="run", id=i, confirm=True)
        self.assertEqual(r["_operation"]["status"], "success", r)
        self.do(i, "sound", changes=[{"tool": "legacy__add_track", "args": {"track_type": "audio"}, "purpose": "room for the music"}])
        self.call(action="run", id=i)
        r = self.call(action="run", id=i, confirm=True)
        self.assertEqual(r["_operation"]["status"], "success", r)
        self.assertEqual(len([t for t in E._b("list_timelines") if t != "Main"]), 1)

    def test_a_half_done_step_is_never_repeated(self):
        i = self.cut(clip(0), clip(60))
        self.call(action="run", id=i)
        call, seen = M.call_bridge, []

        def breaks(op, args, **kw):
            r = call(op, args, **kw)
            if op == "append_clips":
                seen.append(op)
                raise RuntimeError("Resolve said something odd")  # after it had really placed the clip
            return r
        with mock.patch.object(M, "call_bridge", breaks):
            r = self.call(action="run", id=i, confirm=True)
        self.assertEqual((r["stopped_at"], len(seen)), (1, 1), r)
        self.assertIn("settle", self.call(action="run", id=i, confirm=True)["reason"])
        self.assertIn("say happened", self.call(action="settle", id=i, number=1, reason="the clip is there")["reason"])
        self.call(action="settle", id=i, number=1, happened=True, reason="the clip is there")
        self.call(action="run", id=i)
        r = self.call(action="run", id=i, confirm=True)
        self.assertEqual(r["_operation"]["status"], "success", r)
        self.assertEqual(self.video(), [0, 60])

    def test_a_step_that_never_reached_resolve_is_tried_once_more(self):
        i = self.cut(clip(0))
        self.call(action="run", id=i)
        call, lost = M.call_bridge, []

        def deaf_once(op, args, **kw):
            if op == "append_clips" and not lost:
                lost.append(op)
                raise ConnectionError("not picked up")
            return call(op, args, **kw)
        with mock.patch.object(M, "call_bridge", deaf_once), mock.patch.object(tools.time, "sleep"):
            r = self.call(action="run", id=i, confirm=True)
        self.assertEqual((r["_operation"]["status"], lost), ("success", ["append_clips"]), r)
        self.assertEqual(self.video(), [0])

    def test_a_refused_step_can_be_sent_back_and_done_differently(self):
        i = self.cut(clip(0), clip(30))  # the second lands on the first
        self.call(action="run", id=i)
        r = self.call(action="run", id=i, confirm=True)
        self.assertEqual(r["stopped_at"], 2, r)
        self.call(action="review", id=i, task="cut", verdict="again", reason="step 2 lands on step 1", worker="chief")
        self.do(i, "cut", changes=[clip(60)])
        self.call(action="run", id=i)
        r = self.call(action="run", id=i, confirm=True)
        self.assertEqual(r["_operation"]["status"], "success", r)
        self.assertEqual(self.video(), [0, 60])

    def test_a_planned_dry_run_does_not_count_as_done(self):
        self.assertEqual(projects.check_steps([{"tool": "x", "args": {"dry_run": True, "confirm": False, "a": 1}, "purpose": "long enough"}], {"x"}, lambda n: None)[0]["args"], {"a": 1})

    def test_a_change_cut_off_by_a_crash_is_found(self):
        with executor.door("edit__x", E.here()) as entry:
            entry["sent"] = 1
            # as if the program died here: the entry stays "started" while the lock goes away
            left = store.every("write")[0]
        store.put("write", {**left, "status": "started"})
        self.place(START, 60)
        self.assertEqual([w["tool"] for w in executor.unknown(E.here())], ["edit__x"])
        i = self.cut(clip(60))
        self.assertIn("half done", self.call(action="run", id=i)["reason"])
        self.assertEqual(self.call(action="settle", id=i, reason="nothing is missing")["journal_entries_closed"], 1)
        self.assertEqual(self.call(action="run", id=i)["_operation"]["status"], "preview")

    def test_two_programs_cannot_change_at_once(self):
        code = ("import sys,mcp_server as M\nfrom creative import executor\nM.DIR=sys.argv[1]\n"
                "with executor.door('edit__y','p / t'):\n print('in',flush=True); sys.stdin.readline()\n")
        p = subprocess.Popen([sys.executable, "-B", "-c", code, M.DIR], cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(p.stdout.readline().strip(), "in")
            with mock.patch.object(executor, "WAIT", 0.2), self.assertRaisesRegex(ConnectionError, "Another session"):
                E.run("place_clips", {**clip(0)["args"], "confirm": True})
            self.assertEqual(self.video(), [])
        finally:
            p.communicate("\n", timeout=10)
        self.assertEqual(E.run("place_clips", {**clip(0)["args"], "confirm": True})["_operation"]["status"], "success")

    def two_steps(self):
        i = self.cut(clip(0))
        self.call(action="run", id=i)
        self.assertEqual(self.call(action="run", id=i, confirm=True)["_operation"]["status"], "success")
        self.do(i, "sound", changes=[{"tool": "legacy__add_track", "args": {"track_type": "audio"}, "purpose": "room for the music"}])
        self.do(i, "colour", changes=[{"tool": "edit__grade", "args": {"fixes": [{"item_id": "1"}]}, "purpose": "match the neighbours"}])
        return i

    def test_a_change_sent_back_while_running_is_not_done(self):
        i = self.two_steps()
        self.call(action="run", id=i)
        real, did = tools._do_step, []

        def meanwhile(s):
            did.append(s["tool"])
            if s["task"] == "sound":
                self.call(action="review", id=i, task="colour", verdict="again", reason="too warm for the scene", worker="chief")
                return real(s)
            return "done", "", {}
        with mock.patch.object(tools, "_do_step", meanwhile):
            r = self.call(action="run", id=i, confirm=True)
        self.assertEqual(did, ["legacy__add_track"], r)
        self.assertIn("sent back", r["_operation"]["warnings"][0])
        self.assertEqual([s["status"] for s in projects.load(i)["plan"]], ["done", "done", "skipped"])

    def elsewhere(self, work):
        """Runs work() as if in another program: it waits for the lock, and is not inside our door."""
        out = []

        def go():
            with mock.patch.object(executor, "WAIT", 0.2):
                try:
                    out.append(work())
                except Exception as exc:
                    out.append(exc)
        th = threading.Thread(target=go)
        th.start(), th.join(20)
        return out[0]

    def test_a_running_step_cannot_be_settled(self):
        i = self.cut(clip(0))
        self.call(action="run", id=i)
        real, said = tools._do_step, []

        def meanwhile(s):
            said.append(self.elsewhere(lambda: studio.settle(i, 1, False, "not there", None)))
            said.append(projects.load(i)["plan"][0]["status"])
            return real(s)
        with mock.patch.object(tools, "_do_step", meanwhile):
            self.assertEqual(self.call(action="run", id=i, confirm=True)["_operation"]["status"], "success")
        self.assertIsInstance(said[0], ConnectionError)
        self.assertEqual(said[1], "unknown")  # refused before it touched the step, not after
        self.assertEqual(projects.load(i)["plan"][0]["status"], "done")

    def test_pictures_of_a_half_done_step_reach_the_assistant(self):
        import unified_server
        i = self.cut(clip(0))
        self.call(action="run", id=i)
        half = E._op("partial", False, {}, _images=[{"label": "now", "data": b"jpeg"}])
        with mock.patch.dict(E.HANDLERS, {"place_clips": lambda a: dict(half)}):
            r = unified_server._run_edit_tool("studio", {"action": "run", "id": i, "confirm": True}, True)
        self.assertIn("steps_in_doubt", r["content"][0]["text"])
        self.assertEqual(r["content"][2]["type"], "image")

    def test_broken_own_data_is_refused_before_anything_changes(self):
        i = self.cut(clip(0))
        self.call(action="run", id=i)
        with mock.patch.object(studio, "data", side_effect=ValueError("studio.json: broken")):
            self.assertIn("broken", self.call(action="run", id=i, confirm=True)["reason"])
        self.assertEqual((self.video(), executor.floors()), ([], []))

    def test_a_run_that_never_got_the_lock_keeps_nobody_out(self):
        i = self.cut(clip(0))
        self.call(action="run", id=i)
        with executor.still(), mock.patch.object(executor, "WAIT", 0.2), self.assertRaises(ConnectionError):
            self.call(action="run", id=i, confirm=True)
        self.assertEqual(executor.floors(), [])

    def test_the_next_worker_hears_what_is_already_there(self):
        i = self.cut(clip(0), clip(30))
        self.call(action="run", id=i)
        self.call(action="run", id=i, confirm=True)
        self.call(action="review", id=i, task="cut", verdict="again", reason="step 2 lands on step 1", worker="chief")
        got = self.call(action="claim", id=i, task="cut", worker="new")
        self.assertEqual([s["n"] for s in got["already_on_the_timeline"]], [1])

    def test_a_timeout_inside_a_batch_leaves_a_question(self):
        real = M.call_bridge

        def slow(op, args, **kw):
            r = real(op, args, **kw)
            if op == "append_clips":
                raise TimeoutError("no answer")
            return r
        with mock.patch.object(M, "call_bridge", slow):
            r = E.run("batch", {"operations": [{"tool": "place_clips", "args": clip(0)["args"]}], "confirm": True})
        self.assertEqual(r["_operation"]["status"], "partial")
        self.assertEqual([w["tool"] for w in executor.unknown()], ["edit__batch"])

    def test_loudness_stopped_by_a_peak_is_done_and_a_wrong_id_is_no_question(self):
        with mock.patch.object(E, "run", return_value=E._op("partial", True, {}, ["stopped by a peak"])):
            self.assertEqual(tools._do_step({"tool": "edit__normalize_audio", "args": {}})[:2], ("done", "stopped by a peak"))
        with self.assertRaisesRegex(RuntimeError, "not found"):
            E.run("set_enabled", {"item_ids": ["gone"], "enabled": False})
        self.assertEqual(executor.unknown(), [])

    def test_a_clip_placed_while_we_waited_is_seen(self):
        lock, args = M._file_lock, {**clip(0)["args"], "confirm": True}

        @contextlib.contextmanager
        def late(name, wait, busy):
            with lock(name, wait, busy):
                if name == "edit.lock":  # another session finished just before we got in
                    time.sleep(0.05)
                    M.call_bridge("append_clips", {"clips": [{"clip": "a.mp4", "start_frame": 0, "end_frame": 60, "record_frame": START}]})
                yield
        with mock.patch.object(M, "_file_lock", late):
            self.assertIn("overwrite", E.run("place_clips", args)["reason"])
        self.assertEqual(self.video(), [0])

    def test_legacy_change_that_waited_meets_the_new_floor(self):
        import unified_server
        lock = M._file_lock

        @contextlib.contextmanager
        def late(name, wait, busy):
            with lock(name, wait, busy):
                if name == "edit.lock":
                    executor.take_floor(E.here(), "C1", "Test")
                yield
        with mock.patch.object(M, "_file_lock", late), self.assertRaises(executor.Refused):
            with unified_server.Gateway._door("legacy__delete_items", True):
                self.fail("went through")
        with mock.patch.object(E, "here", side_effect=ConnectionError("not running")), self.assertRaisesRegex(executor.Refused, "action=pause"):
            with unified_server.Gateway._door("resolve__timeline", True):
                self.fail("went through")

    def test_a_property_resolve_refuses_is_not_done(self):
        self.place(START, 60)
        item = next(x["id"] for x in E._items() if x["track_type"] == "video")
        real = M.call_bridge
        for answer, want in (({"ZoomX": False}, "failed"), ({"ZoomX": True, "ZoomY": False}, "partial"), ({"ZoomX": True}, "success")):
            with mock.patch.object(M, "call_bridge", lambda op, args, **kw: {"ok": True, "result": answer} if op == "set_item_properties" else real(op, args, **kw)):
                self.assertEqual(E.run_bridge("set_item_properties", {"item_id": item, "properties": {"ZoomX": 2}})["_operation"]["status"], want)

    def test_a_finished_edit_stays_finished_when_the_journal_fails(self):
        real, calls = store.change, []

        def full(kind, edit):
            if kind == "write":
                calls.append(kind)
                if len(calls) == 2:
                    raise sqlite3.OperationalError("disk is full")
            return real(kind, edit)
        with mock.patch.object(store, "change", full), mock.patch.object(sys, "stderr"):
            self.assertEqual(E.run("place_clips", {**clip(0)["args"], "confirm": True})["_operation"]["status"], "success")
        self.place(START + 60, 60)
        self.assertEqual(len(executor.unknown()), 1)  # and somebody is asked to look

    def test_a_damaged_file_is_named(self):
        with mock.patch.object(store, "path", return_value=os.path.join(tempfile.mkdtemp(), "creative.db")):
            with open(store.path(), "w") as f:
                f.write("this is no database " * 60)
            r = E.run("place_clips", {**clip(0)["args"], "confirm": True})
        self.assertIn("creative.db", r["reason"])
        self.assertIn("rename that file", r["reason"])
        self.assertEqual(self.video(), [])

    def test_after_a_pause_the_work_goes_on_under_another_name_with_a_new_backup(self):
        i = self.two_steps()
        self.legacy("duplicate_timeline", name="Main 2")
        self.legacy("set_current_timeline", name="Main 2")
        self.assertIn("pause first", self.call(action="run", id=i)["reason"])
        self.call(action="pause", id=i)
        self.assertIn("preview it again", self.call(action="run", id=i, confirm=True)["reason"])
        self.assertEqual(executor.floors(), [])  # refused before it began
        self.assertEqual(self.call(action="run", id=i)["_operation"]["status"], "preview")
        self.call(action="run", id=i, confirm=True)
        self.assertEqual(executor.floors()[0]["id"].split(" / ")[1], "Main 2")
        self.assertTrue([t for t in E._b("list_timelines") if t.startswith("Main 2 before")])

    def test_a_preview_is_only_good_for_the_timeline_it_saw(self):
        i = self.cut(clip(0))
        self.call(action="run", id=i)
        self.place(START + 300, 60)
        self.assertIn("preview it again", self.call(action="run", id=i, confirm=True)["reason"])
        self.assertEqual(self.video(), [300])

    def test_settling_once_is_enough_after_a_crash(self):
        with executor.door("create__project", E.here()):
            left = store.every("write")[0]
        store.put("write", {**left, "status": "started"})
        with executor.still():
            self.assertEqual(executor.settle(E.here()), 1)
        self.place(START, 60)
        self.assertEqual(executor.unknown(), [])

    def test_backups_and_exports_are_allowed_while_a_production_works(self):
        executor.take_floor(E.here(), "C1", "Test")
        self.assertEqual(E.run("snapshot_timeline", {})["_operation"]["status"], "success")
        self.assertIn("is working on", E.run("place_clips", {**clip(0)["args"], "confirm": True})["reason"])

    def test_a_child_that_dies_leaves_a_question(self):
        import unified_server
        g = unified_server.Gateway()
        g.started, g.legacy, g.tool_routes = True, mock.Mock(), {"legacy__add_track": ("legacy", "add_track")}
        ask = {"method": "tools/call", "params": {"name": "legacy__add_track", "arguments": {}}}
        g.legacy.request.side_effect = RuntimeError("exited; the change may or may not have been made")
        with self.assertRaises(RuntimeError):
            g.handle(ask)
        self.assertEqual(len(executor.unknown()), 1)
        executor.settle()
        g.legacy.request.side_effect, g.legacy.request.return_value = None, {"result": {"isError": True, "content": [{"text": "no such track"}]}}
        g.handle(ask)
        self.assertEqual(executor.unknown(), [])

    def test_legacy_tools_are_kept_out_too(self):
        import unified_server
        g = unified_server.Gateway()
        g.started, g.legacy = True, mock.Mock()
        g.legacy.request.return_value = {"result": {"content": []}}
        g.tool_routes = {"legacy__" + n: ("legacy", n) for n in ("add_track", "list_media", "save_project")}
        def use(name):
            return g.handle({"method": "tools/call", "params": {"name": name, "arguments": {}}})
        executor.take_floor(E.here(), "C1", "Test")
        self.assertIn("Blocked", use("legacy__add_track")["content"][0]["text"])
        self.assertFalse(g.legacy.request.called)
        use("legacy__list_media"), use("legacy__save_project")
        self.assertEqual(g.legacy.request.call_count, 2)
        executor.leave_floor("C1")
        self.assertNotIn("isError", use("legacy__add_track"))


if __name__ == "__main__":
    unittest.main()
