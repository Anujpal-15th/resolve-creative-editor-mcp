"""media__ tools and file QC against small files made by the real FFmpeg, plus transcription with a fake model."""
import os, pathlib, shutil, subprocess, sys, tempfile, types, unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["RESOLVE_BRIDGE_DIR"] = tempfile.mkdtemp()
import editor_tools as E
import mcp_server as M

FOLDER = tempfile.mkdtemp()


def make(name, *args):
    path = os.path.join(FOLDER, name)
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", *args, path], check=True, timeout=30)
    return path


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs FFmpeg")
class RealFFmpeg(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        picture = ["-f", "lavfi", "-i", "testsrc2=s=160x90:r=10:d=4"]
        # silent for 1 s, tone for 2 s, silent for 1 s
        sound = ["-f", "lavfi", "-i", "sine=f=440:r=48000:d=4,volume='between(t,1,3)':eval=frame"]
        cls.both = make("caf\u00e9 both.mp4", *picture, *sound, "-c:v", "mpeg4", "-c:a", "aac")
        cls.video = make("video only.mp4", *picture, "-c:v", "mpeg4")
        cls.audio = make("audio only.wav", *sound)

    def run_tool(self, name, path, **args):
        return M.run_media_tool(name, dict(args, path=path))

    def test_probe(self):
        r = self.run_tool("probe_media", self.both)
        self.assertEqual([s["type"] for s in r["streams"]], ["video", "audio"])
        self.assertAlmostEqual(float(r["duration"]), 4, delta=0.2)

    def test_extract_audio(self):
        r = self.run_tool("extract_audio", self.both, sample_rate=16000)
        self.assertEqual(self.run_tool("probe_media", r["audio_path"])["streams"][0]["sample_rate"], "16000")
        with self.assertRaises(ValueError):
            self.run_tool("extract_audio", self.both, sample_rate=1)

    def test_silence(self):
        got = self.run_tool("detect_silence", self.audio)["silence_intervals"]
        self.assertEqual([(round(x["start"]), round(x["end"])) for x in got], [(0, 1), (3, 4)])

    def test_silence_without_an_audio_stream_is_an_error_not_an_empty_result(self):
        with self.assertRaises(Exception):
            self.run_tool("detect_silence", self.video)

    def test_contact_sheet(self):
        r = self.run_tool("make_contact_sheet", self.both, interval_seconds=1, columns=2)
        self.assertEqual(r["mimeType"], "image/jpeg")
        self.assertEqual(self.run_tool("probe_media", r["path"])["streams"][0]["width"], 640)

    def test_missing_file(self):
        with self.assertRaises(FileNotFoundError):
            self.run_tool("probe_media", os.path.join(FOLDER, "nope.mp4"))

    def test_qc_both_streams(self):
        qc = E.run("qc_file", {"path": self.both})["qc"]
        self.assertIsNotNone(qc["integrated_lufs"])
        self.assertEqual(round(qc["silence_at_seconds"][0]), 0)

    def test_qc_works_with_only_one_kind_of_stream(self):
        self.assertIsNone(E.run("qc_file", {"path": self.video})["qc"]["integrated_lufs"])
        self.assertIsNotNone(E.run("qc_file", {"path": self.audio})["qc"]["integrated_lufs"])

    def test_beats_decodes_real_audio(self):
        self.assertTrue(any(abs(t - 1) < 0.15 for t in E._beats(self.audio)))


@unittest.skipUnless(shutil.which("ffmpeg"), "needs FFmpeg")
class Transcription(unittest.TestCase):
    def test_cached_by_content_model_and_language(self):
        loads, heard = [], []

        class WhisperModel:
            def __init__(self, size, device, compute_type, local_files_only=False):
                if local_files_only and size == "tiny":  # not downloaded yet
                    raise FileNotFoundError(size)
                loads.append((size, device, compute_type, local_files_only))

            def transcribe(self, sound, **kw):
                heard.append((len(sound), float(abs(sound).max())))
                seg = types.SimpleNamespace(start=0.0, end=1.0, text=" hi", words=None)
                return iter([seg]), types.SimpleNamespace(language="en", language_probability=1.0)
        one, two = make("t1.wav", "-f", "lavfi", "-i", "sine=f=440:r=48000:d=1"), os.path.join(FOLDER, "t2.wav")
        shutil.copy(one, two)
        with mock.patch.dict(sys.modules, faster_whisper=types.SimpleNamespace(WhisperModel=WhisperModel)):
            first = M.run_media_tool("transcribe_audio", {"path": one})
            again = M.run_media_tool("transcribe_audio", {"path": two})
            M.run_media_tool("transcribe_audio", {"path": one, "model": "tiny"})
        self.assertEqual((first["cache_hit"], again["cache_hit"]), (False, True))
        self.assertEqual(loads, [("base", "cpu", "int8", True), ("tiny", "cpu", "int8", False)])
        # Samples from FFmpeg, not a path: faster-whisper's own reader fails with recent PyAV versions.
        self.assertEqual(heard[0][0], 16000)
        self.assertTrue(0 < heard[0][1] <= 1)


class ToolSchemas(unittest.TestCase):
    def test_every_tool_schema_is_consistent(self):
        import unified_server as U
        tools = M.TOOLS + U._edit_tools() + U._media_tools()
        self.assertEqual(len({t["name"] for t in tools}), len(tools))
        for t in tools:
            schema = t["inputSchema"]
            self.assertLessEqual(set(schema["required"]), set(schema["properties"]), t["name"])
            self.assertRegex("legacy__" + t["name"], r"^[A-Za-z0-9_-]{1,64}$")
        self.assertEqual(E.NAMES, set(E.HANDLERS))


if __name__ == "__main__":
    unittest.main()
