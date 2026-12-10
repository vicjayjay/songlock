"""`songlock assemble` — lay verified clips on the master timeline.

The picture timeline is rebuilt to cover the whole master: each block's
clip is trimmed (or end-frame padded, flagged in the report) to exactly
its block length and placed at its timecode; gaps and instrumental spans
without a clip become a plain placeholder picture. The clips are joined
with ffmpeg's concat *filter* (never the concat demuxer), and the result
is muxed with the master as the ONLY audio track — clip audio is dropped,
and the soundtrack stays on the master clock. The report credits only
verdicts for the exact selected clip and master span.
"""

from __future__ import annotations

import json
from pathlib import Path

from . import media
from .blockmap import fmt_tc
from .verify import file_sha256, verification_inputs

CLIP_EXTS = (".mp4", ".mov", ".webm", ".mkv")
PLACEHOLDER_COLOR = "0x1a1d24"


def _find_clip(clips_dir: Path, name: str) -> Path | None:
    for ext in CLIP_EXTS:
        p = clips_dir / f"{name}{ext}"
        if p.exists():
            return p
    return None


def _clip_verdict(seg: dict, workdir: Path, master_sha256: str) -> dict:
    if seg["clip"] is None:
        return {"verify": "MISSING_CLIP"}
    vfile = workdir / "verify" / f"{seg['name']}.json"
    try:
        result = json.loads(vfile.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"verify": "NOT_RUN"}
    except (ValueError, OSError):
        return {"verify": "INVALID_REPORT"}
    if not isinstance(result, dict) or result.get("verdict") not in ("PASS", "FAIL"):
        return {"verify": "INVALID_REPORT"}
    if (result.get("block") != seg["name"] or result.get("inputs") !=
            verification_inputs(seg, seg["clip"], master_sha256)):
        return {"verify": "STALE"}
    return {
        "verify": result["verdict"],
        "max_abs_drift_s": result.get("max_abs_drift_s"),
        "coverage": result.get("coverage"),
        "onset_offset_s": result.get("onset_offset_s"),
    }


def cmd_assemble(blockmap: dict, workdir: Path, master_override: str | None,
                 clips_dir: Path, out_path: Path,
                 width: int, height: int, fps: int,
                 require_verified: bool = False) -> int:
    master = master_override or blockmap.get("master")
    if not master:
        raise SystemExit("no master audio: set 'master' in the block map or pass --master")
    master = Path(master)
    if not master.exists():
        raise SystemExit(f"master not found: {master}")
    master_dur = media.probe_duration(master)

    # Build the full segment timeline: gaps become placeholders.
    segments = []  # {name, kind, in, out, clip or None}
    cursor = 0.0
    for b in blockmap["blocks"]:
        if b["in"] > cursor + 0.01:
            segments.append({"name": f"gap@{fmt_tc(cursor)}", "kind": "gap",
                             "in": cursor, "out": b["in"], "clip": None})
        clip = _find_clip(clips_dir, b["name"])
        segments.append({"name": b["name"], "kind": b["kind"],
                         "in": b["in"], "out": b["out"], "clip": clip})
        cursor = b["out"]
    if master_dur > cursor + 0.01:
        segments.append({"name": "tail", "kind": "gap",
                         "in": cursor, "out": master_dur, "clip": None})

    # Check the selected inputs before asking FFmpeg to render.
    sung = [seg for seg in segments if seg["kind"] == "sung"]
    master_sha256 = file_sha256(master) if sung else ""
    verdicts = {
        seg["name"]: _clip_verdict(seg, workdir, master_sha256) for seg in sung
    }
    unverified = [
        f"{name}: {entry['verify']}" for name, entry in verdicts.items()
        if entry["verify"] != "PASS"
    ]
    if unverified and require_verified:
        raise SystemExit("assemble: sung blocks require a current PASS: "
                         + ", ".join(unverified))

    inputs: list[str] = []
    filters: list[str] = []
    labels: list[str] = []
    notes = [f"{issue} — verify the selected clip before final export"
             for issue in unverified]
    for idx, seg in enumerate(segments):
        # Every segment contributes exactly one input, so input idx == segment idx.
        dur = seg["out"] - seg["in"]
        if seg["clip"] is not None:
            inputs += ["-i", str(seg["clip"])]
            clip_dur = media.probe_duration(seg["clip"])
            chain = (f"[{idx}:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
                     f"crop={width}:{height},fps={fps},"
                     f"trim=duration={dur:.3f},setpts=PTS-STARTPTS")
            if clip_dur < dur - 0.05:
                chain += f",tpad=stop_mode=clone:stop_duration={dur - clip_dur:.3f}"
                notes.append(
                    f"{seg['name']}: clip {clip_dur:.2f}s shorter than block "
                    f"{dur:.2f}s — last frame held (watch item)"
                )
            filters.append(chain + f"[v{idx}]")
        else:
            inputs += ["-f", "lavfi", "-i",
                       f"color=c={PLACEHOLDER_COLOR}:s={width}x{height}:r={fps}:d={dur:.3f}"]
            filters.append(f"[{idx}:v]setpts=PTS-STARTPTS[v{idx}]")
        labels.append(f"[v{idx}]")

    concat = "".join(labels) + f"concat=n={len(segments)}:v=1:a=0,fps={fps}[vout]"
    filters.append(concat)
    filtergraph = ";".join(filters)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-y", "-v", "error", *inputs,
           "-i", str(master),
           "-filter_complex", filtergraph,
           "-map", "[vout]", "-map", f"{len(segments)}:a",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(fps),
           "-c:a", "aac", "-ar", "48000", "-movflags", "+faststart",
           str(out_path)]
    media.run(cmd, what="assemble")

    film_dur = media.probe_duration(out_path)
    loud = media.measure_loudness(out_path)

    # Sync report: use verdicts checked against the selected source files.
    report_segments = []
    for seg in segments:
        entry = {
            "name": seg["name"],
            "kind": seg["kind"],
            "timecode": f"{fmt_tc(seg['in'])}-{fmt_tc(seg['out'])}",
            "source": str(seg["clip"]) if seg["clip"] else "placeholder",
        }
        if seg["kind"] == "sung":
            entry.update(verdicts[seg["name"]])
        report_segments.append(entry)

    report = {
        "title": blockmap["title"],
        "film": str(out_path),
        "film_duration": round(film_dur, 3),
        "master_duration": round(master_dur, 3),
        "audio": "master (only audio track; clip audio discarded)",
        "loudness": loud,
        "watch_items": notes,
        "segments": report_segments,
    }
    (workdir / "sync-report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    md = [f"# Sync report — {blockmap['title']}", "",
          f"- Film: `{out_path}` ({film_dur:.2f}s; master {master_dur:.2f}s)",
          "- Audio: master only — clip audio discarded",
          (f"- Loudness: {loud['lufs_integrated']:.1f} LUFS, "
           f"true peak {loud['true_peak_dbfs']:.1f} dBFS" if loud else
           "- Loudness: not measured"),
          "", "| Segment | Timecode | Source | Verify | Max drift |",
          "|---|---|---|---|---|"]
    for e in report_segments:
        md.append(f"| {e['name']} | {e['timecode']} | "
                  f"{Path(e['source']).name if e['source'] != 'placeholder' else 'placeholder'} | "
                  f"{e.get('verify', '—')} | "
                  f"{e.get('max_abs_drift_s', '—')} |")
    if notes:
        md += ["", "## Watch items", *[f"- {n}" for n in notes]]
    (workdir / "sync-report.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    n_verified = sum(1 for e in report_segments if e.get("verify") == "PASS")
    n_sung = sum(1 for e in report_segments if e["kind"] == "sung")
    print(f"assemble: {out_path} ({film_dur:.2f}s) — "
          f"{n_verified}/{n_sung} sung blocks verify-PASS on the timeline")
    for n in notes:
        print(f"  watch: {n}")
    print(f"  sync report: {workdir / 'sync-report.md'}")
    return 0
