"""Synthetic-only tests for voice_ab.py. Requires ffmpeg, ffprobe and NumPy."""
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from voice_ab import FLAGS, clap

SCRIPT = Path(__file__).with_name("voice_ab.py")


class VoiceAB(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.a = cls.root / "private-A.webm"
        cls.b = cls.root / "private-B.webm"
        for path, end in [(cls.a, 0.0316228), (cls.b, 0.1)]:
            # One simulated ten-dB drop and a control. No capture device.
            expr = f"if(lt(t,30),0.1,{end})*sin(2*PI*440*t)"
            subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i",
                            "color=black:s=16x16:r=1:d=60", "-f", "lavfi", "-i",
                            f"aevalsrc='{expr}':s=48000:d=60", "-c:v", "libvpx", "-c:a", "libopus",
                            "-b:a", "12k", str(path)], check=True, timeout=60)

    def setUp(self):
        for path in (self.a, self.b):
            settings = {k: path == self.a for k in FLAGS}
            settings["deviceId"] = "private-device"
            size = path.stat().st_size
            report = {"completeOk": True, "audioMissing": False, "errors": [],
                      "integrity": {"localBytes": size, "remoteContentLength": size,
                                    "localSha256": hashlib.sha256(path.read_bytes()).hexdigest()},
                      "audio": {"issues": [], "samplesSeen": 100,
                                "tracksAtStart": [{"kind": "audio", "settings": settings}]}}
            path.with_suffix(".json").write_text(json.dumps(report), encoding="utf-8")

    def run_cli(self, expect, b=None, video="1000"):
        b = b or self.b
        result = subprocess.run([sys.executable, str(SCRIPT),
                                 "--a", self.a, self.a.with_suffix(".json"), "1100", "1000",
                                 "--b", b, b.with_suffix(".json"), "1100", video],
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, expect, result.stderr)
        self.assertNotIn("private-", result.stdout + result.stderr)
        if expect == 2:
            self.assertFalse(result.stdout)
            return result.stderr
        return json.loads(result.stdout)

    def test_numeric_only_reproducible_drift(self):
        result = self.run_cli(0)
        self.assertAlmostEqual(result["A"]["drift_db"], -10, delta=0.25)
        self.assertAlmostEqual(result["B"]["drift_db"], 0, delta=0.25)
        self.assertAlmostEqual(result["drift_b_minus_a_db"], 10, delta=0.4)
        self.assertEqual(len(result["A"]["rms_per_full_second"]), 60)
        self.assertTrue(result["B"]["manual_clap"]["within_100ms"])

    def test_clap_without_rounding(self):
        self.assertTrue(clap("1100", "1000")["within_100ms"])
        self.assertFalse(clap("999.999", "1100")["within_100ms"])
        result = self.run_cli(1, video="999.999")
        self.assertFalse(result["B"]["manual_clap"]["within_100ms"])

    def test_missing_samples(self):
        path = self.a.with_suffix(".json")
        report = json.loads(path.read_text(encoding="utf-8"))
        report["audio"]["samplesSeen"] = 0
        path.write_text(json.dumps(report), encoding="utf-8")
        self.assertIn("audio errors", self.run_cli(2))

    def test_same_take(self):
        self.assertIn("two different takes", self.run_cli(2, b=self.a))

    def test_mismatch_and_unverifiable_settings(self):
        path = self.b.with_suffix(".json")
        content = path.read_text(encoding="utf-8")
        for field, value, reason in [
            ("noiseSuppression", True, "did not disable"),
            ("echoCancellation", None, "flags unavailable"),
            ("deviceId", "other", "different microphone"),
            ("deviceId", "default", "lacks a hardware group"),
            ("localSha256", "0" * 64, "do not match"),
        ]:
            with self.subTest(field=field, value=value):
                report = json.loads(content)
                obj = report["integrity"] if field == "localSha256" else report["audio"]["tracksAtStart"][0]["settings"]
                obj[field] = value
                path.write_text(json.dumps(report), encoding="utf-8")
                self.assertIn(reason, self.run_cli(2))


if __name__ == "__main__":
    unittest.main()
