"""Thin ffmpeg/ffprobe helpers. Everything shells out to the ffmpeg CLI —
no media libraries — so the only hard runtime dependency is ffmpeg itself.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path


def require_ffmpeg() -> None:
    for tool in ("ffmpeg", "ffprobe"):
        if shutil.which(tool) is None:
            raise SystemExit(f"SongLock needs {tool} on PATH (install ffmpeg).")


def run(cmd: list[str], what: str = "") -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.splitlines()[-8:])
        raise RuntimeError(f"ffmpeg failed ({what or cmd[1]}):\n{tail}")
    return proc


def probe_duration(path: str | Path) -> float:
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "json", str(path)],
        capture_output=True, text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed on {path}: {proc.stderr.strip()}")
    return float(json.loads(proc.stdout)["format"]["duration"])


def probe_has_audio(path: str | Path) -> bool:
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type",
         "-of", "json", str(path)],
        capture_output=True, text=True,
    )
    if proc.returncode != 0:
        return False
    streams = json.loads(proc.stdout).get("streams", [])
    return any(s.get("codec_type") == "audio" for s in streams)


def cut_span(master: str | Path, start: float, end: float, out: str | Path) -> None:
    """Cut [start, end] from the master into a WAV reference span.

    Input-side seeking plus a PCM re-encode keeps the cut sample-accurate;
    the span keeps the master's sample rate and channel layout.
    """
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    run(["ffmpeg", "-y", "-v", "error",
         "-ss", f"{start:.3f}", "-to", f"{end:.3f}",
         "-i", str(master), "-vn", "-c:a", "pcm_s16le", str(out)],
        what="cut span")


def extract_audio_16k(media: str | Path, out: str | Path) -> None:
    """Extract any media file's audio as 16 kHz mono WAV for ASR."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    run(["ffmpeg", "-y", "-v", "error", "-i", str(media),
         "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(out)],
        what="extract audio")


def measure_loudness(path: str | Path) -> dict | None:
    """Best-effort integrated loudness / true peak via ffmpeg's ebur128."""
    proc = subprocess.run(
        ["ffmpeg", "-i", str(path), "-vn", "-af", "ebur128=peak=true",
         "-f", "null", "-"],
        capture_output=True, text=True,
    )
    lufs = tp = None
    for line in proc.stderr.splitlines():
        line = line.strip()
        if line.startswith("I:") and "LUFS" in line:
            try:
                lufs = float(line.split()[1])
            except (IndexError, ValueError):
                pass
        if line.startswith("Peak:") and "dBFS" in line:
            try:
                tp = float(line.split()[1])
            except (IndexError, ValueError):
                pass
    if lufs is None:
        return None
    return {"lufs_integrated": lufs, "true_peak_dbfs": tp}
