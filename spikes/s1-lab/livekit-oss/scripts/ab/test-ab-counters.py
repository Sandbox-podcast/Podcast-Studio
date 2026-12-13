"""Offline A/B summary regression. Run: python3 test-ab-counters.py (also needs Node)."""
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
KEYS = ("none", "cpu", "bandwidth", "other")


def sample(t, ssrc, none, cpu, frames):
    return dict(tr=t, ssrc=ssrc, qlrDurations=dict(none=none, cpu=cpu, bandwidth=0, other=0),
                framesEncoded=frames, qlrResChanges=frames // 60, keyFramesEncoded=frames // 60)


def write_csv(root, name, rows):
    with (root / name).open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def analyze(rows):
    identified = any("pc" in r or "reportId" in r or "tick" in r for r in rows)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write_csv(root, "conditions-timestamps.csv", [
            dict(cond="test", status="DONE", window_start_paris="", window_end_paris="", rec_result="")])
        (root / "inbound-series.csv").write_text("cond,sub,kind\n")
        write_csv(root, "outbound-rid-series.csv", [
            dict(cond="test", rid="f", w=1280, h=720, fps=30, qlr="none", encoderImplementation="",
                 ssrc=r["ssrc"], t_rel_s=r["tr"], framesSent=r["framesEncoded"], framesEncoded=r["framesEncoded"],
                 qlrResChanges=r["qlrResChanges"], keyFramesEncoded=r["keyFramesEncoded"],
                 **(dict(pc=r.get("pc"), report_id=r.get("reportId"), tick=r.get("tick"), source_id=r.get("srcId")) if identified else {}),
                 **{"qlrDur_" + k: r["qlrDurations"].get(k) for k in KEYS})
            for r in rows])
        write_csv(root, "media-source-series.csv", [
            dict(cond="test", source_id=r.get("srcId", "src"), t_rel_s=r["tr"], src_fps=30, src_fps_frames=30, src_w=1280, src_h=720)
            for r in rows])
        subprocess.run([sys.executable, HERE / "analyze-ab.py", root], check=True, stdout=subprocess.DEVNULL)
        return json.loads((root / "AB-ANALYSIS.json").read_text())["test"]


class Counters(unittest.TestCase):
    def compare(self, rows):
        result = analyze(rows)
        script = """
          import { summarizeCounters } from "./ab-counters.mjs";
          import { readFileSync } from "node:fs";
          console.log(JSON.stringify(summarizeCounters(JSON.parse(readFileSync(0, "utf8")))));
        """
        node = json.loads(subprocess.check_output(
            ["node", "--input-type=module", "-e", script], cwd=HERE, input=json.dumps(rows), text=True))
        for key in ("qlrDurations_delta_s", "qlrDurations_observed_s", "qlrDurations_unknown_s", "qlrResChanges_delta",
                    "qlrDurations_observed_stream_s", "qlrDurations_unknown_stream_s", "keyFrames_delta"):
            self.assertEqual(result[key], node[key])
        return result

    @staticmethod
    def concurrent():
        # One RID and SSRC reused on different peer connections. Change order each poll.
        rows = []
        for tick in range(3):
            t = tick * 2
            a = dict(sample(t, 11, t, 0, t * 30), pc=1, reportId="same", tick=tick, srcId="pc1:s")
            b = dict(sample(t, 11, 0, t, t * 30), pc=2, reportId="same", tick=tick, srcId="pc2:s")
            rows.extend([b, a] if tick == 1 else [a, b])
        return rows

    def test_parallel_reports_are_not_wall_time(self):
        for same_pc in (True, False):
            rows = self.concurrent()
            if same_pc:
                for r in rows:
                    if r["pc"] == 2: r.update(pc=1, reportId="other")
            result = self.compare(rows)
            self.assertEqual(result["qlrDurations_delta_s"], dict(none=4, cpu=4, bandwidth=0, other=0))
            self.assertEqual(result["qlrDurations_observed_s"], 4)
            self.assertEqual(result["qlrDurations_observed_stream_s"], 8)
            self.assertEqual(result["qlrDurations_unknown_stream_s"], 0)
            self.assertEqual(result["qlrResChanges_delta"], 4)
            self.assertEqual(result["keyFrames_delta"], 4)
            self.assertEqual(result["capture_src"]["encoder_vs_src"]["f"]["enc_fps_min"], 30)

    def test_fixed_order_with_different_ssrcs(self):
        rows = sorted(self.concurrent(), key=lambda r: (r["tr"], r["pc"]))
        for r in rows:
            if r["pc"] == 2: r["ssrc"] = 22
        result = self.compare(rows)
        self.assertEqual(result["qlrDurations_observed_s"], 4)
        self.assertEqual(result["qlrDurations_unknown_s"], 0)
        self.assertEqual(result["qlrDurations_observed_stream_s"], 8)
        self.assertEqual(result["qlrDurations_delta_s"], dict(none=4, cpu=4, bandwidth=0, other=0))
        self.assertEqual(result["keyFrames_delta"], 4)
        self.assertEqual(result["qlrResChanges_delta"], 4)

    def test_bad_interval_on_a_preserves_b(self):
        for case in ("missing", "no-id", "duplicate", "changed-ssrc", "missing-counter", "reset"):
            with self.subTest(case=case):
                rows = self.concurrent()
                a = rows[3]
                if case == "missing": rows.remove(a)
                if case == "no-id": a["reportId"] = None
                if case == "duplicate": rows.insert(3, a.copy())
                if case == "changed-ssrc": a["ssrc"] = 44
                if case == "missing-counter": a["qlrDurations"]["none"] = None
                if case == "reset": rows[-2]["qlrDurations"]["none"] = 0
                result = self.compare(rows)
                self.assertEqual(result["qlrDurations_delta_s"]["cpu"], 4)
                self.assertEqual(result["qlrDurations_delta_s"]["none"], 2 if case == "reset" else 0)
                self.assertEqual(result["qlrDurations_unknown_stream_s"], 8 if case == "duplicate" else 2 if case == "reset" else 4)
                self.assertEqual(result["qlrDurations_observed_s"], 4)
                self.assertEqual(result["qlrDurations_unknown_s"], 0)
                if case in ("missing", "no-id", "changed-ssrc"):
                    self.assertEqual(result["keyFrames_delta"], 2)

    def test_legacy_parallel_rows_are_ambiguous(self):
        rows = [{k: v for k, v in r.items() if k not in ("pc", "reportId", "tick")} for r in self.concurrent()]
        result = self.compare(rows)
        self.assertEqual(result["qlrDurations_unknown_s"], 4)
        self.assertEqual(result["qlrDurations_observed_stream_s"], 0)
        self.assertIsNone(result["keyFrames_delta"])

    def test_skipped_poll_does_not_bridge(self):
        rows = self.concurrent()
        result = self.compare(rows[:2] + rows[-2:])
        self.assertEqual(result["qlrDurations_unknown_s"], 4)
        self.assertEqual(result["qlrDurations_unknown_stream_s"], 8)
        self.assertIsNone(result["qlrResChanges_delta"])

    def test_ssrc_replacement(self):
        rows = [sample(0, 1, 17, 12, 600), sample(2, 1, 19, 12, 660),
                sample(4, 2, 0, 0, 0), sample(6, 2, 0, 2, 60)]
        result = self.compare(rows)
        self.assertEqual(result["qlrDurations_delta_s"], dict(none=2, cpu=2, bandwidth=0, other=0))
        self.assertEqual(result["qlrDurations_share"]["none"], 0.5)
        self.assertEqual(result["qlrDurations_observed_s"], 4)
        self.assertEqual(result["qlrDurations_unknown_s"], 2)
        self.assertEqual(result["qlrResChanges_delta"], 2)
        self.assertEqual(result["capture_src"]["encoder_vs_src"]["f"]["enc_fps_min"], 30)
        self.assertEqual(result["capture_src"]["samples_lt24_src_or_top_sent"], [])

    def test_full_continuity(self):
        result = self.compare([sample(0, 0, 5, 0, 0), sample(2, 0, 7, 0, 60), sample(4, 0, 7, 2, 120)])
        self.assertEqual(result["qlrDurations_observed_s"], 4)
        self.assertEqual(result["qlrDurations_unknown_s"], 0)
        self.assertEqual(result["qlrDurations_delta_s"]["cpu"], 2)

    def test_no_trustworthy_interval(self):
        for other in (sample(2, 2, 99, 99, 120), sample(2, None, 6, 0, 60),
                      sample(2, 1, 0, 0, 0), sample(2, 1, None, 0, 60)):
            with self.subTest(other=other):
                result = self.compare([sample(0, 1, 4, 0, 60), other])
                self.assertEqual(result["qlrDurations_unknown_s"], 2)
                self.assertIsNone(result["qlrDurations_delta_s"]["none"])
                self.assertIsNone(result["qlrDurations_share"]["none"])

    def test_single_sample(self):
        result = self.compare([sample(0, 1, 12, 0, 60)])
        self.assertIsNone(result["qlrDurations_delta_s"]["none"])
        self.assertEqual(result["qlrDurations_observed_s"], 0)
        self.assertEqual(result["qlrDurations_unknown_s"], 0)


if __name__ == "__main__":
    unittest.main()
