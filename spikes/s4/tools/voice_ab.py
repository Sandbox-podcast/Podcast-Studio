#!/usr/bin/env python3
"""Compare two local S4 voice takes (#15). No capture, upload or master-setting change.

Usage: python voice_ab.py --a A.webm A.results.json 1024 1060 --b B.webm B.results.json 1030 1020
For each take give the audio onset and visible clap impact in milliseconds on
the same timeline. Use a single visible clap in the first five seconds, then
read the same passage at the same distance. A: default; B: all three DSP flags
off. Keep media and results outside Git. Only the numeric summary is shareable.
"""

import argparse
import hashlib
import json
import math
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import numpy as np


RATE = 48000
FLAGS = ("echoCancellation", "noiseSuppression", "autoGainControl")


class InvalidTake(ValueError):
    pass


def check(ok, reason):
    if not ok:
        raise InvalidTake(reason)


def clap(audio_ms, video_ms):
    a, v = Decimal(audio_ms), Decimal(video_ms)
    check(all(t.is_finite() and 0 <= t <= 5000 for t in (a, v)), "mark the clap in the first 5 s")
    return {"audio_ms": float(a), "video_ms": float(v), "audio_minus_video_ms": float(a - v),
            "within_100ms": abs(a - v) <= 100}


def levels(path):
    source = ["-protocol_whitelist", "file,pipe", "-f", "matroska", "-i", str(path.resolve())]
    probe = subprocess.run(["ffprobe", "-v", "error", *source, "-show_entries",
                            "stream=codec_type,channels", "-of", "json"],
                           check=True, capture_output=True, timeout=30)
    streams = json.loads(probe.stdout)["streams"]
    audio = [s for s in streams if s["codec_type"] == "audio"]
    check(len(audio) == 1 and any(s["codec_type"] == "video" for s in streams),
          "need a single audio stream and video for clap review")
    channels = audio[0]["channels"]
    check(channels in (1, 2), "expected mono or stereo")
    # Keep channels separate: a stereo downmix can hide opposite-phase signals.
    proc = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", *source, "-map", "0:a:0",
                           "-t", "64", "-af", f"asetpts=PTS-STARTPTS,aresample={RATE}:async=1:first_pts=0",
                           "-f", "f32le", "-"], check=True, capture_output=True, timeout=90)
    samples = np.frombuffer(proc.stdout, dtype="<f4")
    width = RATE * channels
    duration = samples.size / width
    check(57 <= duration <= 63 and np.isfinite(samples).all(), "expected about 60 s of decoded audio")
    n = samples.size // width
    windows = samples[:n * width].reshape(n, width)
    rms = np.sqrt(np.mean(np.square(windows, dtype=np.float64), axis=1))
    # Exclude clap, partial tail and final second. Pauses can still affect voice level.
    early = float(np.median(rms[5:10]))
    late = float(np.median(rms[-6:-1]))
    check(min(early, late) > 0, "silent reference window: repeat with speech")
    return {"channels": channels, "duration_s": round(duration, 4), "rms_per_full_second": rms.tolist(),
            "early_rms": early, "late_rms": late, "drift_db": 20 * math.log10(late / early)}


def analyze(media, sidecar, audio_ms, video_ms):
    path = Path(media)
    report = json.loads(Path(sidecar).read_text(encoding="utf-8-sig"))
    integrity = report["integrity"]
    audio = report["audio"]
    check(report["completeOk"] is True and report["audioMissing"] is False
          and report["errors"] == [] and audio["issues"] == [] and audio["samplesSeen"] > 0,
          "take has recording or audio errors")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    check(integrity["localBytes"] == integrity["remoteContentLength"] == path.stat().st_size
          and digest.hexdigest() == integrity["localSha256"], "recording and S4 results do not match")
    tracks = audio["tracksAtStart"]
    check(len(tracks) == 1 and tracks[0]["kind"] == "audio", "expected one microphone track")
    settings = tracks[0]["settings"]
    flags = {k: settings.get(k) for k in FLAGS}
    check(all(type(v) is bool for v in flags.values()), "effective processing flags unavailable")
    device = settings.get("deviceId")
    check(isinstance(device, str) and device.strip(), "microphone identity unavailable")
    if device in ("default", "communications"):
        device = settings.get("groupId")
        check(isinstance(device, str) and device.strip(), "default input lacks a hardware group")
    return device, digest.digest(), {"effective": flags, "manual_clap": clap(audio_ms, video_ms), **levels(path)}


def compare(a, b):
    mic_a, hash_a, first = analyze(*a)
    mic_b, hash_b, second = analyze(*b)
    check(hash_a != hash_b, "two different takes are required")
    check(mic_a == mic_b and first["channels"] == second["channels"], "different microphone or channel count")
    check(any(first["effective"].values()), "default take already has all processing off")
    check(not any(second["effective"].values()), "take B did not disable all three audio settings")
    return {"A": first, "B": second, "drift_b_minus_a_db": second["drift_db"] - first["drift_db"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for option in ("--a", "--b"):
        parser.add_argument(option, nargs=4, required=True, metavar=("MEDIA", "RESULTS", "AUDIO_MS", "VIDEO_MS"))
    args = parser.parse_args()
    try:
        summary = compare(args.a, args.b)
    except InvalidTake as exc:
        parser.error(str(exc))
    except (OSError, KeyError, TypeError, IndexError, ArithmeticError, subprocess.SubprocessError, ValueError):
        parser.error("could not verify local S4 inputs; check files, clap times, ffprobe and ffmpeg")
    print(json.dumps(summary, indent=2, allow_nan=False))
    return 0 if all(summary[k]["manual_clap"]["within_100ms"] for k in ("A", "B")) else 1


if __name__ == "__main__":
    sys.exit(main())
