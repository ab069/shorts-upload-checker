from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import json

from shorts_check import cue_times, evaluate

HERE = Path(__file__).resolve().parent
GOOD = "1\n00:00:00,100 --> 00:00:00,900\nExample\n"
LATE = GOOD.replace("00:00:00,900", "00:00:01,200")


class UnitTests(unittest.TestCase):
    def test_rotated_landscape_is_vertical(self):
        video = {"codec_type": "video", "width": 160, "height": 90, "duration": "1",
                 "side_data_list": [{"rotation": -90}]}
        streams = [video, {"codec_type": "audio"}]
        self.assertEqual(evaluate({"streams": streams}, cue_times(GOOD))["status"], "pass")

    def test_slight_rounding(self):
        video = {"codec_type": "video", "width": 90, "height": 159, "duration": "1"}
        self.assertFalse(evaluate({"streams": [video, {"codec_type": "audio"}]},
                                  cue_times(GOOD))["issues"])

    def test_caption_exactly_at_end(self):
        video = {"codec_type": "video", "width": 90, "height": 160, "duration": "1"}
        self.assertFalse(evaluate({"streams": [video, {"codec_type": "audio"}]},
                                  cue_times(GOOD.replace("00,900", "01,000")))["issues"])

    def test_inverted_timestamp(self):
        with self.assertRaisesRegex(ValueError, "end after"):
            cue_times(GOOD.replace("00,900", "00,010"))

    def test_missing_number_or_text_rejected(self):
        with self.assertRaisesRegex(ValueError, "needs a cue number"):
            cue_times("00:00:00,100 --> 00:00:00,900\nExample\n")


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),
                     "ffmpeg and ffprobe required for CLI integration tests")
class CLITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="shorts-check-test-")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.path = Path(cls.temp.name)
        cls.make_video("portrait with audio.mp4", "90x160", True)
        cls.make_video("portrait silent.mp4", "90x160", False)
        cls.make_video("landscape with audio.mp4", "160x90", True)
        for name, content in (("good.srt", GOOD), ("late.srt", LATE), ("bad.srt", "invalid")):
            (cls.path / name).write_text(content, encoding="utf-8-sig")

    @classmethod
    def make_video(cls, name, shape, audio):
        cmd = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=s={shape}:r=25:d=1"]
        if audio:
            cmd += ["-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-c:a", "aac"]
        subprocess.run(cmd + ["-c:v", "mpeg4", "-t", "1", str(cls.path / name)],
                       check=True, capture_output=True, timeout=30)

    def check_cli(self, movie, srt, code, issue=None):
        out = subprocess.run([sys.executable, str(HERE / "shorts_check.py"),
                              str(self.path / movie), str(self.path / srt), "--json"],
                             capture_output=True, text=True, timeout=35)
        self.assertEqual(out.returncode, code, out.stderr + out.stdout)
        result = json.loads(out.stdout)
        if issue:
            self.assertEqual([i["code"] for i in result["issues"]], [issue])
        return result

    def test_genuine_file_passes(self):
        result = self.check_cli("portrait with audio.mp4", "good.srt", 0)
        self.assertEqual(result["duration_seconds"], 1.0)

    def test_no_audio(self):
        self.check_cli("portrait silent.mp4", "good.srt", 1, "missing_audio")

    def test_wrong_aspect(self):
        self.check_cli("landscape with audio.mp4", "good.srt", 1, "wrong_aspect")

    def test_caption_after_end(self):
        self.check_cli("portrait with audio.mp4", "late.srt", 1, "caption_past_end")

    def test_bad_captions_exit_two(self):
        result = self.check_cli("portrait with audio.mp4", "bad.srt", 2)
        self.assertEqual(result["status"], "error")


if __name__ == "__main__":
    unittest.main()
