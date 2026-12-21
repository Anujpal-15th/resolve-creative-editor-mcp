"""Isolated tests for the bridge client (mcp_server.py) and gateway child processes.

A thread stands in for resolve_bridge.lua, in a temporary folder. No Resolve, FFmpeg or network needed.
"""
import json, os, pathlib, re, subprocess, sys, tempfile, threading, time, unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["RESOLVE_BRIDGE_DIR"] = tempfile.mkdtemp()  # before the import, which creates the folder
import mcp_server as M
import unified_server as U


class FakeBridge(threading.Thread):
    """Single slot, like the real one. Notes any request overwritten or removed before it was answered."""

    def __init__(self, folder, work=0.3, answer=True):
        super().__init__(daemon=True)
        self.req, self.prefs = os.path.join(folder, "request.lua"), os.path.join(folder, "Fusion.prefs")
        self.work, self.answer, self.trampled, self.stop = work, answer, 0, threading.Event()

    def read(self):
        try:
            with open(self.req, encoding="utf-8") as f:
                return json.loads(re.search(r"\[(=*)\[(.*)\]\1\]", f.read(), re.S).group(2))
        except (OSError, AttributeError, ValueError):
            return None

    def reply(self, rid, payload=""):
        with open(self.prefs, "w", encoding="utf-8") as f:
            f.write(f'claude_bridge_res = "{rid}:{payload.encode().hex()}"')

    def run(self):
        last = None
        while not self.stop.is_set():
            req = self.read()
            if not req or req["id"] == last:
                time.sleep(0.01)
                continue
            last = req["id"]
            self.reply(last)
            time.sleep(self.work)
            now = self.read()
            self.trampled += not now or now["id"] != last
            if self.answer:
                self.reply(last, json.dumps({"id": last, "ok": True, "result": req["args"]}))


class BridgeClient(unittest.TestCase):
    def bridge(self, **kw):
        folder = tempfile.mkdtemp()
        b = FakeBridge(folder, **kw)
        for name, value in (("DIR", folder), ("PREFS", b.prefs), ("REPLY_CSV", os.path.join(folder, "reply.csv")),
                            ("TOKEN_PNG", os.path.join(folder, "bridge_token.png"))):
            patch = mock.patch.object(M, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(b.join, 2)
        self.addCleanup(b.stop.set)
        b.start()
        return b

    def test_concurrent_clients_do_not_trample_each_other(self):
        b, got = self.bridge(), {}

        def client(n):
            try:
                got[n] = M.call_bridge("echo", {"n": n}, timeout=5, ack_timeout=4)["result"]["n"]
            except Exception as exc:
                got[n] = exc
        threads = [threading.Thread(target=client, args=(n,)) for n in range(3)]
        for t in threads:
            t.start()
            time.sleep(0.05)
        for t in threads:
            t.join(15)
        self.assertEqual(got, {0: 0, 1: 1, 2: 2})
        self.assertEqual(b.trampled, 0)

    def test_waits_for_a_slow_request_longer_than_the_ack_timeout(self):
        b, got = self.bridge(work=1.2), {}
        first = threading.Thread(target=lambda: got.update(M.call_bridge("echo", {"n": 1}, timeout=5)))
        first.start()
        time.sleep(0.2)
        r = M.call_bridge("echo", {"n": 2}, timeout=5, ack_timeout=0.4)
        first.join(6)
        self.assertEqual((got.get("result"), r["result"]), ({"n": 1}, {"n": 2}))
        self.assertEqual(b.trampled, 0)

    def test_busy_bridge_is_named_and_left_alone(self):
        b, got = self.bridge(work=1.5), {}
        first = threading.Thread(target=lambda: got.update(M.call_bridge("echo", {"n": 1}, timeout=5)))
        first.start()
        time.sleep(0.3)
        with self.assertRaisesRegex(ConnectionError, "[Aa]nother session"):
            M.call_bridge("echo", {"n": 2}, timeout=0.5, ack_timeout=0.3)
        first.join(6)
        self.assertEqual(got.get("result"), {"n": 1})
        self.assertEqual(b.trampled, 0)

    def test_timeout_after_ack_warns_that_the_edit_may_still_land(self):
        self.bridge(work=0, answer=False)
        with self.assertRaisesRegex(TimeoutError, "may still"):
            M.call_bridge("delete_items", {}, timeout=0.5, ack_timeout=0.4)


class Silence(unittest.TestCase):
    def test_negative_start_keeps_intervals_paired(self):
        log = ("silence_start: -0.0113\nsilence_end: 1.5 | silence_duration: 1.51\n"
               "silence_start: 4\nsilence_end: 5 | silence_duration: 1\n")
        done = subprocess.CompletedProcess([], 0, stdout="", stderr=log)
        with mock.patch.object(M, "_binary", return_value="ffmpeg"), mock.patch.object(M.subprocess, "run", return_value=done):
            r = M.run_media_tool("detect_silence", {"path": __file__})
        self.assertEqual(r["silence_intervals"], [{"start": 0.0, "end": 1.5}, {"start": 4.0, "end": 5.0}])


class Encoding(unittest.TestCase):
    def test_servers_read_utf8_without_python_utf8_mode(self):
        msg = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "caf\u00e9 \u65e5"}},
                         ensure_ascii=False) + "\n"
        env = {k: v for k, v in os.environ.items() if k != "PYTHONIOENCODING"}
        env.update(PYTHONUTF8="0", RESOLVE_MCP_REPO=tempfile.mkdtemp(), RESOLVE_MCP_SERVER="missing.py",
                   RESOLVE_MCP_PYTHON="missing.exe")
        env.pop("RESOLVE_MCP_COMMAND", None)
        for server in ("mcp_server.py", "unified_server.py"):
            with self.subTest(server):
                p = subprocess.run([sys.executable, str(ROOT / server)], input=msg.encode("utf-8"),
                                   capture_output=True, env=env, timeout=30)
                self.assertIn("caf\u00e9 \u65e5", json.loads(p.stdout.decode("utf-8"))["result"]["content"][0]["text"])


CHILD = """
import json, sys
for line in sys.stdin:
    m = json.loads(line)
    if "id" not in m: continue
    if m["method"] == "tools/call" and m["params"]["name"] == "die": sys.exit(3)
    r = {"tools": [{"name": "die"}, {"name": "hello"}]} if m["method"] == "tools/list" else {"content": []}
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": r}), flush=True)
"""


class ChildCrash(unittest.TestCase):
    def gateway(self):
        g = U.Gateway()
        g.legacy = U.Child("legacy bridge", [sys.executable, "-c", CHILD], ROOT)
        g.legacy.start("2025-03-26")
        g.started = True

        def close():
            g.close()
            g.legacy.proc.stdin.close()
            g.legacy.proc.stdout.close()
        self.addCleanup(close)
        return g

    def test_crash_fails_the_call_at_once_instead_of_waiting_for_the_timeout(self):
        child = self.gateway().legacy
        with self.assertRaisesRegex(RuntimeError, "exited"):
            child.request("tools/call", {"name": "die", "arguments": {}}, timeout=5)

    def test_next_call_restarts_a_crashed_child(self):
        g = self.gateway()
        with self.assertRaises(Exception):
            g.legacy.request("tools/call", {"name": "die", "arguments": {}}, timeout=2)
        g.legacy.proc.wait(5)
        r = g.handle({"id": 1, "method": "tools/call", "params": {"name": "legacy__hello"}})
        self.assertEqual(r, {"content": []})


if __name__ == "__main__":
    unittest.main()
