from decimal import Decimal
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import json

from shorts_check import (
    cue_texts, cue_times, evaluate, find_silent_cues,
    parse_silence_intervals, render_html_report,
)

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

    def test_parse_silence_intervals_and_trailing_silence(self):
        log = (
            "[silencedetect @ 0x1] silence_start: 1.25\n"
            "[silencedetect @ 0x1] silence_end: 2.50 | silence_duration: 1.25\n"
            "[silencedetect @ 0x1] silence_start: 4.00\n"
        )
        intervals = parse_silence_intervals(log, duration=Decimal("5.0"))
        self.assertEqual(intervals, [
            (Decimal("1.25"), Decimal("2.50")),
            (Decimal("4.00"), Decimal("5.0")),
        ])

    def test_find_silent_cues_ignores_brief_gap_and_flags_overlap(self):
        srt = (
            "1\n00:00:00,500 --> 00:00:02,000\nClean line\n\n"
            "2\n00:00:02,500 --> 00:00:05,000\nMuted punchline\n"
        )
        cues = cue_times(srt)
        intervals = [
            (Decimal("0.50"), Decimal("0.70")),  # 0.2s brief pause -> ignored
            (Decimal("3.00"), Decimal("4.80")),  # 1.8s overlap -> flagged
        ]
        warnings = find_silent_cues(cues, intervals, min_overlap=Decimal("0.5"))
        self.assertEqual(len(warnings), 1)
        self.assertEqual(warnings[0]["code"], "caption_overlaps_silence")
        self.assertEqual(warnings[0]["cue"], "2")
        self.assertEqual(warnings[0]["overlap_seconds"], 1.8)

    def test_render_html_report_redacts_captions_by_default_and_escapes_html(self):
        srt = "1\n00:00:00,500 --> 00:00:02,000\n<script>alert(1)</script> punchline\n"
        cues = cue_times(srt)
        report = {
            "status": "review",
            "duration_seconds": 3.0,
            "display_aspect": 0.5625,
            "cues": 1,
            "issues": [],
            "silence_intervals": [{"start": 0.5, "end": 2.0, "duration": 1.5}],
            "warnings": find_silent_cues(cues, [(Decimal("0.5"), Decimal("2.0"))]),
        }
        redacted = render_html_report(report, cues)
        self.assertNotIn("punchline", redacted)
        self.assertIn('data-seek="0.500"', redacted)

        with_caps = render_html_report(report, cues, caption_map=cue_texts(srt))
        self.assertNotIn("<script>alert(1)</script>", with_caps)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", with_caps)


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

    def test_check_silence_flags_muted_cue_and_preserves_exit_zero(self):
        muted_clip = self.path / "muted_cue.mp4"
        subprocess.run([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=s=90x160:r=25:d=4",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
            "-af", "volume=enable='between(t,1.5,3.5)':volume=0",
            "-c:v", "mpeg4", "-c:a", "aac", "-shortest", str(muted_clip),
        ], check=True, capture_output=True, timeout=30)
        srt = self.path / "two_cues.srt"
        srt.write_text(
            "1\n00:00:00,200 --> 00:00:01,200\nAudible hook\n\n"
            "2\n00:00:01,500 --> 00:00:03,500\nMuted punchline\n",
            encoding="utf-8",
        )
        # Default mode remains backward compatible (no silence_intervals / warnings keys)
        default_out = subprocess.run(
            [sys.executable, str(HERE / "shorts_check.py"), str(muted_clip), str(srt), "--json"],
            capture_output=True, text=True, timeout=35,
        )
        self.assertEqual(default_out.returncode, 0, default_out.stderr)
        default_json = json.loads(default_out.stdout)
        self.assertEqual(default_json["status"], "pass")
        self.assertNotIn("warnings", default_json)

        # Opt-in --check-silence flags Cue 2 as a review warning while keeping exit code 0
        out = subprocess.run(
            [sys.executable, str(HERE / "shorts_check.py"), str(muted_clip), str(srt),
             "--check-silence", "--json"],
            capture_output=True, text=True, timeout=35,
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        result = json.loads(out.stdout)
        self.assertEqual(result["status"], "review")
        self.assertEqual([w["cue"] for w in result["warnings"]], ["2"])
        self.assertGreaterEqual(result["warnings"][0]["overlap_seconds"], 1.5)

    def test_check_silence_completely_silent_track(self):
        silent_track = self.path / "completely_silent.mp4"
        subprocess.run([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=s=90x160:r=25:d=2",
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
            "-t", "2", "-c:v", "mpeg4", "-c:a", "aac", str(silent_track),
        ], check=True, capture_output=True, timeout=30)
        out = subprocess.run(
            [sys.executable, str(HERE / "shorts_check.py"), str(silent_track),
             str(self.path / "good.srt"), "--check-silence", "--json"],
            capture_output=True, text=True, timeout=35,
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        result = json.loads(out.stdout)
        self.assertEqual(result["status"], "review")
        self.assertEqual([w["cue"] for w in result["warnings"]], ["1"])

    def test_check_silence_missing_ffmpeg_exits_two(self):
        out = subprocess.run(
            [sys.executable, str(HERE / "shorts_check.py"),
             str(self.path / "portrait with audio.mp4"), str(self.path / "good.srt"),
             "--check-silence", "--ffmpeg", "nonexistent-ffmpeg-binary-xyz", "--json"],
            capture_output=True, text=True, timeout=35,
        )
        self.assertEqual(out.returncode, 2, out.stderr)
        result = json.loads(out.stdout)
        self.assertEqual(result["status"], "error")
        self.assertIn("ffmpeg was not found", result["message"])

    def test_check_silence_invalid_threshold_exits_two(self):
        out = subprocess.run(
            [sys.executable, str(HERE / "shorts_check.py"),
             str(self.path / "portrait with audio.mp4"), str(self.path / "good.srt"),
             "--check-silence", "--silence-db", "not-a-number", "--json"],
            capture_output=True, text=True, timeout=35,
        )
        self.assertEqual(out.returncode, 2, out.stderr)
        result = json.loads(out.stdout)
        self.assertEqual(result["status"], "error")

    def test_report_writes_offline_html_without_leaking_paths(self):
        report_file = self.path / "sub" / "review.html"
        out = subprocess.run(
            [sys.executable, str(HERE / "shorts_check.py"),
             str(self.path / "portrait with audio.mp4"), str(self.path / "good.srt"),
             "--check-silence", "--report", str(report_file)],
            capture_output=True, text=True, timeout=35,
        )
        self.assertEqual(out.returncode, 0, out.stderr + out.stdout)
        self.assertTrue(report_file.is_file())
        content = report_file.read_text(encoding="utf-8")
        self.assertIn("Shorts Upload Checker", content)
        self.assertNotIn(str(self.path), content)
        self.assertNotIn("portrait with audio.mp4", content)
        self.assertNotIn("http://", content)
        self.assertNotIn("https://", content)

    def test_check_silence_ignores_brief_intentional_pause(self):
        clip = self.path / "brief_pause.mp4"
        subprocess.run([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=s=90x160:r=25:d=3",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
            "-af", "volume=enable='between(t,1.2,1.4)':volume=0",
            "-c:v", "mpeg4", "-c:a", "aac", "-shortest", str(clip),
        ], check=True, capture_output=True, timeout=30)
        srt = self.path / "pause.srt"
        srt.write_text("1\n00:00:00,500 --> 00:00:02,500\nDeliberate beat\n", encoding="utf-8")
        out = subprocess.run(
            [sys.executable, str(HERE / "shorts_check.py"), str(clip), str(srt),
             "--check-silence", "--json"],
            capture_output=True, text=True, timeout=35,
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        result = json.loads(out.stdout)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["warnings"], [])

    def test_check_silence_partial_overlap_and_cue_near_end(self):
        clip = self.path / "trailing_mute.mp4"
        subprocess.run([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=s=90x160:r=25:d=3",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
            "-af", "volume=enable='gte(t,2.0)':volume=0",
            "-c:v", "mpeg4", "-c:a", "aac", "-shortest", str(clip),
        ], check=True, capture_output=True, timeout=30)
        srt = self.path / "near_end.srt"
        srt.write_text("1\n00:00:01,500 --> 00:00:02,950\nTrailing line\n", encoding="utf-8")
        out = subprocess.run(
            [sys.executable, str(HERE / "shorts_check.py"), str(clip), str(srt),
             "--check-silence", "--json"],
            capture_output=True, text=True, timeout=35,
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        result = json.loads(out.stdout)
        self.assertEqual(result["status"], "review")
        self.assertEqual([w["cue"] for w in result["warnings"]], ["1"])
        self.assertGreaterEqual(result["warnings"][0]["overlap_seconds"], 0.8)

    def test_check_silence_background_music_masks_missing_speech(self):
        clip = self.path / "music_bed.mp4"
        subprocess.run([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=s=90x160:r=25:d=3",
            "-f", "lavfi", "-i", "sine=frequency=220:duration=3",
            "-af", "volume=-6dB",
            "-c:v", "mpeg4", "-c:a", "aac", "-shortest", str(clip),
        ], check=True, capture_output=True, timeout=30)
        srt = self.path / "music.srt"
        srt.write_text("1\n00:00:00,500 --> 00:00:02,500\nSpeech missing over music\n", encoding="utf-8")
        out = subprocess.run(
            [sys.executable, str(HERE / "shorts_check.py"), str(clip), str(srt),
             "--check-silence", "--json"],
            capture_output=True, text=True, timeout=35,
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        result = json.loads(out.stdout)
        # Known limitation: continuous music above -35 dB is not silence.
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["warnings"], [])

    def test_check_silence_dual_audio_streams_supported(self):
        clip = self.path / "dual_audio.mp4"
        subprocess.run([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=s=90x160:r=25:d=2",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
            "-map", "0:v", "-map", "1:a", "-map", "2:a",
            "-t", "2", "-c:v", "mpeg4", "-c:a", "aac", str(clip),
        ], check=True, capture_output=True, timeout=30)
        out = subprocess.run(
            [sys.executable, str(HERE / "shorts_check.py"), str(clip),
             str(self.path / "good.srt"), "--check-silence", "--json"],
            capture_output=True, text=True, timeout=35,
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        result = json.loads(out.stdout)
        self.assertEqual(result["status"], "pass")


if __name__ == "__main__":
    unittest.main()
