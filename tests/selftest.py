#!/usr/bin/env python3
"""SongLock self-test: split -> brief -> verify -> assemble on synthetic media.

Builds a fake "song master" from ffmpeg's flite speech synthesizer and
sine tones (no real music, no real singer), then runs the whole pipeline:

  1. split    — spans are cut at the block map's timecodes
  2. brief    — per-block briefs quote the exact line
  3. verify   — a faithful clip PASSes; a 1.3x time-compressed clip FAILs
                with measured drift (the failure this tool exists to catch)
  4. assemble — clips land on the master timeline; the film's duration
                matches the master and a sync report is written

Run with a Python that has the `verify` extra installed (faster-whisper):

    python tests/selftest.py [--model base]

Exits 0 when every check passes.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
WORK = REPO / "songlock-work-test"

LINE_A = "the river sings a quiet song tonight"
LINE_B = "we sail beyond the harbour lights at dawn and sing the chorus together"

FAILURES: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))
    if not ok:
        FAILURES.append(label)


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def ff(args: list[str], what: str) -> None:
    proc = run(["ffmpeg", "-y", "-v", "error", *args])
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed ({what}):\n{proc.stderr[-800:]}")


def duration(path: Path) -> float:
    proc = run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "csv=p=0", str(path)])
    return float(proc.stdout.strip())


def songlock(*args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONPATH=str(REPO))
    return run([sys.executable, "-m", "songlock", *args], cwd=REPO, env=env)


def make_piece(kind: str, arg: str, out: Path) -> float:
    if kind == "tone":
        src = f"sine=frequency={arg}:duration=2.0"
    else:  # speech via libflite
        src = f"flite=text='{arg}':voice=slt"
    ff(["-f", "lavfi", "-i", src, "-ar", "44100", "-ac", "2",
        "-c:a", "pcm_s16le", str(out)], f"piece {out.name}")
    return duration(out)


def make_clip(span_wav: Path, out: Path, dur: float, atempo: float | None) -> None:
    args = ["-f", "lavfi", "-i", f"testsrc2=size=360x640:rate=30:duration={dur:.2f}",
            "-i", str(span_wav)]
    if atempo:
        args += ["-filter:a", f"atempo={atempo}"]
    args += ["-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-shortest", str(out)]
    ff(args, f"clip {out.name}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="base",
                    help="ASR model for the test (default: base — fast; "
                         "the production default is large-v3)")
    args = ap.parse_args()

    if importlib.util.find_spec("faster_whisper") is None:
        print("selftest needs faster-whisper: run with a Python that has the "
              "'verify' extra installed (pip install 'songlock[verify]')")
        return 2
    if shutil.which("ffmpeg") is None:
        print("selftest needs ffmpeg on PATH")
        return 2

    if WORK.exists():
        shutil.rmtree(WORK)
    pieces = WORK / "pieces"
    pieces.mkdir(parents=True)
    workdir = WORK / "work"

    print("== build synthetic master ==")
    plan = [("tone", "330", "intro", "instrumental", ""),
            ("speech", LINE_A, "verse", "sung", LINE_A),
            ("tone", "262", "interlude", "instrumental", ""),
            ("speech", LINE_B, "chorus", "sung", LINE_B)]
    blocks, cursor, piece_files = [], 0.0, []
    for kind, arg, name, bkind, lyrics in plan:
        f = pieces / f"{name}.wav"
        d = make_piece(kind, arg, f)
        piece_files.append(f)
        blocks.append({"name": name, "in": round(cursor, 3),
                       "out": round(cursor + d, 3), "kind": bkind,
                       **({"singer": "synthetic", "lyrics": lyrics} if lyrics else {})})
        cursor += d
    with open(WORK / "concat.txt", "w") as fh:
        for f in piece_files:
            fh.write(f"file '{f}'\n")
    master = WORK / "master.wav"
    ff(["-f", "concat", "-safe", "0", "-i", str(WORK / "concat.txt"),
        "-c", "copy", str(master)], "concat master")
    master_dur = duration(master)
    print(f"  master.wav: {master_dur:.2f}s, {len(blocks)} blocks")

    blockmap = WORK / "blockmap.json"
    blockmap.write_text(json.dumps(
        {"title": "SongLock self-test song", "master": "master.wav",
         "language": "en", "blocks": blocks}, indent=2))

    print("== split ==")
    proc = songlock("split", "--map", str(blockmap), "--workdir", str(workdir))
    print(proc.stdout.strip())
    check("split exits 0", proc.returncode == 0, proc.stderr[-200:])
    for b in blocks:
        span = workdir / "spans" / f"{b['name']}.wav"
        ok = span.exists() and abs(duration(span) - (b["out"] - b["in"])) < 0.15
        check(f"span {b['name']} cut to block length", ok)

    print("== brief ==")
    proc = songlock("brief", "--map", str(blockmap), "--workdir", str(workdir))
    check("brief exits 0", proc.returncode == 0, proc.stderr[-200:])
    verse_brief = (workdir / "briefs" / "verse.md").read_text()
    check("brief quotes the exact line", f'"{LINE_A}"' in verse_brief)
    check("brief index written", (workdir / "briefs" / "INDEX.md").exists())

    print("== verify ==")
    clips = workdir / "clips"
    clips.mkdir(parents=True, exist_ok=True)
    bd = {b["name"]: b["out"] - b["in"] for b in blocks}
    make_clip(workdir / "spans" / "verse.wav", clips / "verse.mp4", bd["verse"] + 0.4, None)
    make_clip(workdir / "spans" / "chorus.wav", clips / "chorus.mp4", bd["chorus"] + 0.4, None)
    make_clip(workdir / "spans" / "chorus.wav", WORK / "chorus-bad.mp4",
              bd["chorus"] / 1.3 + 0.2, 1.3)

    proc = songlock("verify", "--map", str(blockmap), "--workdir", str(workdir),
                    "--block", "verse", "--clip", str(clips / "verse.mp4"),
                    "--model", args.model)
    print(proc.stdout.strip())
    v = json.loads((workdir / "verify" / "verse.json").read_text())
    check("faithful clip PASSes", proc.returncode == 0 and v["verdict"] == "PASS",
          f"max drift {v['max_abs_drift_s']}s")

    proc = songlock("verify", "--map", str(blockmap), "--workdir", str(workdir),
                    "--block", "chorus", "--clip", str(WORK / "chorus-bad.mp4"),
                    "--model", args.model)
    print(proc.stdout.strip())
    vbad = json.loads((workdir / "verify" / "chorus.json").read_text())
    check("1.3x compressed clip FAILs", proc.returncode == 1 and vbad["verdict"] == "FAIL",
          f"max drift {vbad['max_abs_drift_s']}s (limit 0.35s)")

    proc = songlock("verify", "--map", str(blockmap), "--workdir", str(workdir),
                    "--block", "chorus", "--clip", str(clips / "chorus.mp4"),
                    "--model", args.model)
    vgood = json.loads((workdir / "verify" / "chorus.json").read_text())
    check("faithful chorus PASSes", proc.returncode == 0 and vgood["verdict"] == "PASS",
          f"max drift {vgood['max_abs_drift_s']}s")

    print("== assemble ==")
    proc = songlock("assemble", "--map", str(blockmap), "--workdir", str(workdir),
                    "--width", "360", "--height", "640")
    print(proc.stdout.strip())
    check("assemble exits 0", proc.returncode == 0, proc.stderr[-200:])
    film = workdir / "film.mp4"
    check("film written", film.exists())
    if film.exists():
        fd = duration(film)
        check("film duration matches master", abs(fd - master_dur) < 0.4,
              f"film {fd:.2f}s vs master {master_dur:.2f}s")
    report = (workdir / "sync-report.md").read_text()
    check("sync report covers both sung blocks",
          "verse" in report and "chorus" in report and "PASS" in report)

    print()
    if FAILURES:
        print(f"SELFTEST FAIL — {len(FAILURES)} check(s): {', '.join(FAILURES)}")
        return 1
    print("SELFTEST PASS — split -> brief -> verify -> assemble all working.")
    print(f"Artifacts in {WORK} (film: {workdir / 'film.mp4'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
