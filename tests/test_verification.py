"""CLI regressions using real FFmpeg and deterministic ASR word timestamps."""

import contextlib
import io
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from songlock.cli import main


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),
                     "requires ffmpeg and ffprobe")
class VerificationTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.work = self.root / "work"
        self.clips = self.work / "clips"
        self.clips.mkdir(parents=True)
        self.clip = self.clips / "verse.mp4"
        self.master = self.root / "master.wav"
        self.map = self.root / "map.json"
        self.map.write_text(json.dumps({
            "title": "fixture", "master": self.master.name, "language": "en",
            "blocks": [{"name": "verse", "in": 0, "out": 2,
                        "kind": "sung", "lyrics": "one two three"}],
        }))
        self.ffmpeg("-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                    str(self.master))
        self.make_clip("red")
        self.verdict_path = self.work / "verify" / "verse.json"
        self.out = self.work / "film.mp4"

    @staticmethod
    def ffmpeg(*args):
        subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)

    def make_clip(self, color):
        self.ffmpeg("-f", "lavfi", "-i", f"color={color}:s=64x64:r=10:d=2",
                    "-i", str(self.master), "-c:v", "libx264", "-c:a", "aac",
                    str(self.clip))

    def command(self, subcommand, *args):
        with contextlib.redirect_stdout(io.StringIO()):
            return main([subcommand, "--map", str(self.map),
                         "--workdir", str(self.work), *args])

    def verify(self, offsets=(0, 0, 0), *args):
        master_words = [
            {"word": word, "norm": word, "start": start}
            for word, start in zip(("one", "two", "three"), (0.6, 1.0, 1.4))
        ]
        clip_words = [
            dict(word, start=word["start"] + offset)
            for word, offset in zip(master_words, offsets)
        ]
        with patch("songlock.asr.transcribe_words", side_effect=[master_words, clip_words]):
            rc = self.command("verify", "--block", "verse", "--clip", str(self.clip), *args)
        return rc, json.loads(self.verdict_path.read_text())

    def assemble(self, *args):
        return self.command("assemble", "--width", "64", "--height", "64",
                            "--fps", "10", *args)

    def current_status(self):
        return json.loads((self.work / "sync-report.json").read_text())["segments"][0]["verify"]

    def test_uniform_late_and_early_clips_fail_with_zero_drift(self):
        for offset in (0.5, -0.5):
            with self.subTest(offset=offset):
                rc, report = self.verify((offset,) * 3)
                self.assertEqual((rc, report["verdict"]), (1, "FAIL"))
                self.assertEqual(report["onset_offset_s"], offset)
                self.assertEqual(report["max_abs_drift_s"], 0)
                self.assertIn("onset offset", report["reason"])

    def test_first_asr_match_pinned_to_zero_does_not_hide_offset(self):
        rc, report = self.verify((0, 0.5, 0.5))
        self.assertEqual((rc, report["verdict"]), (1, "FAIL"))
        self.assertEqual(report["onset_offset_s"], 0.5)
        self.assertIn("onset offset", report["reason"])

    def test_cli_offset_tolerance_and_drift_are_independent(self):
        rc, report = self.verify((0.2,) * 3)
        self.assertEqual((rc, report["verdict"]), (0, "PASS"))
        rc, report = self.verify((0.25,) * 3, "--max-offset", "0.30")
        self.assertEqual((rc, report["verdict"]), (0, "PASS"))
        rc, report = self.verify((0, 0.2, 0.4))
        self.assertEqual((rc, report["verdict"]), (1, "FAIL"))
        self.assertIn("max drift", report["reason"])

    def test_replacement_at_same_path_cannot_inherit_pass(self):
        self.assertEqual(self.verify()[0], 0)
        self.assertEqual(self.assemble(), 0)
        self.assertEqual(self.current_status(), "PASS")
        self.make_clip("blue")
        self.assertEqual(self.assemble(), 0)
        self.assertEqual(self.current_status(), "STALE")
        self.out.unlink()
        with self.assertRaisesRegex(SystemExit, "verse: STALE"):
            self.assemble("--require-verified")
        self.assertFalse(self.out.exists())

    def test_alternate_extension_with_identical_bytes_can_use_pass(self):
        self.assertEqual(self.verify()[0], 0)
        self.clip.rename(self.clip.with_suffix(".mov"))
        self.assertEqual(self.assemble("--require-verified"), 0)
        self.assertEqual(self.current_status(), "PASS")

    def test_changed_master_and_block_bounds_cannot_inherit_pass(self):
        self.assertEqual(self.verify()[0], 0)
        old_master = self.master.read_bytes()
        self.ffmpeg("-f", "lavfi", "-i", "sine=frequency=220:duration=2",
                    str(self.master))
        with self.assertRaisesRegex(SystemExit, "verse: STALE"):
            self.assemble("--require-verified")
        self.master.write_bytes(old_master)
        blockmap = json.loads(self.map.read_text())
        blockmap["blocks"][0]["out"] = 1.8
        self.map.write_text(json.dumps(blockmap))
        with self.assertRaisesRegex(SystemExit, "verse: STALE"):
            self.assemble("--require-verified")

    def test_missing_legacy_and_invalid_reports_and_placeholder(self):
        with self.assertRaisesRegex(SystemExit, "verse: NOT_RUN"):
            self.assemble("--require-verified")
        self.verdict_path.parent.mkdir()
        self.verdict_path.write_text('{"block": "verse", "verdict": "PASS"}')
        with self.assertRaisesRegex(SystemExit, "verse: STALE"):
            self.assemble("--require-verified")
        self.verdict_path.write_text("not json")
        with self.assertRaisesRegex(SystemExit, "verse: INVALID_REPORT"):
            self.assemble("--require-verified")
        self.assertEqual(self.verify()[0], 0)
        self.clip.unlink()
        with self.assertRaisesRegex(SystemExit, "verse: MISSING_CLIP"):
            self.assemble("--require-verified")
        self.assertEqual(self.assemble(), 0)
        self.assertEqual(self.current_status(), "MISSING_CLIP")


if __name__ == "__main__":
    unittest.main()
