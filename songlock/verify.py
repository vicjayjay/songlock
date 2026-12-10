"""`songlock verify` — ASR word-timing diff of a returned clip vs its master span.

Both the clip's audio and the master span are transcribed with word
timestamps. The median matched-word delta estimates the clip's onset
offset (ASR can pin the first word to time zero). Relative drift is still
measured from the first match. A uniformly late clip can fail even with
zero drift. Regenerate a failed block rather than time-stretching it.

Exit status: 0 = PASS, 1 = FAIL (a measured verdict either way is written
to verify/<block>.json).
"""

from __future__ import annotations

import difflib
import hashlib
import json
import math
import statistics
import tempfile
from pathlib import Path

from . import asr, media
from .blockmap import fmt_tc


DEFAULT_MAX_OFFSET = 0.20


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verification_inputs(block: dict, clip: Path, master_sha256: str) -> dict:
    """Bind a verdict to bytes and exact span, independent of filenames."""
    return {
        "clip_sha256": file_sha256(clip),
        "master_sha256": master_sha256,
        "block_in_s": block["in"],
        "block_out_s": block["out"],
    }


def align_words(master_words: list[dict], clip_words: list[dict]):
    """Align two word lists by normalized text; return matched index pairs."""
    a = [w["norm"] for w in master_words]
    b = [w["norm"] for w in clip_words]
    matcher = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    pairs = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                pairs.append((i1 + k, j1 + k))
    return pairs


def cmd_verify(blockmap: dict, workdir: Path, block_name: str, clip: str,
               master_override: str | None, model: str,
               max_drift: float, min_coverage: float,
               max_offset: float = DEFAULT_MAX_OFFSET) -> int:
    if not math.isfinite(max_offset) or max_offset < 0:
        raise SystemExit("--max-offset must be a finite, non-negative number")
    block = next((b for b in blockmap["blocks"] if b["name"] == block_name), None)
    if block is None:
        raise SystemExit(f"no block named {block_name!r} in the block map")
    if block["kind"] != "sung":
        raise SystemExit(f"block {block_name!r} is instrumental — nothing to verify")

    master = master_override or blockmap.get("master")
    if not master:
        raise SystemExit("no master audio: set 'master' in the block map or pass --master")
    master_path = Path(master)
    if not master_path.is_file():
        raise SystemExit(f"master not found: {master_path}")
    clip_path = Path(clip)
    if not clip_path.exists():
        raise SystemExit(f"clip not found: {clip_path}")
    if not media.probe_has_audio(clip_path):
        raise SystemExit(f"clip has no audio track to verify against: {clip_path}")

    inputs = verification_inputs(block, clip_path, file_sha256(master_path))
    language = blockmap.get("language")
    verify_dir = workdir / "verify"
    verify_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(dir=workdir) as td:
        span = Path(td) / f"{block_name}.span.wav"
        media.cut_span(master_path, block["in"], block["out"], span)
        master_words = asr.transcribe_words(span, workdir, model, language)
        clip_words = asr.transcribe_words(clip_path, workdir, model, language)

    if inputs != verification_inputs(block, clip_path, file_sha256(master_path)):
        raise SystemExit("clip or master changed during verification — run verify again")
    if not master_words:
        raise SystemExit("ASR found no words in the master span — check the block times")
    if not clip_words:
        result = _result(block, clip, model, len(master_words), 0, 0.0, None, None, None,
                         "FAIL", "ASR found no words in the clip", inputs, None, max_offset)
        _write(verify_dir, block_name, result)
        print(f"verify {block_name}: FAIL — ASR found no words in the clip")
        return 1

    pairs = align_words(master_words, clip_words)
    coverage = len(pairs) / len(master_words) if master_words else 0.0

    offset = None
    drifts = []
    if pairs:
        deltas = [
            clip_words[j]["start"] - master_words[i]["start"] for i, j in pairs
        ]
        offset = statistics.median(deltas)
        drifts = [d - deltas[0] for d in deltas]
    max_abs = max((abs(d) for d in drifts), default=None)
    rms = math.sqrt(sum(d * d for d in drifts) / len(drifts)) if drifts else None
    end_drift = drifts[-1] if drifts else None

    reasons = []
    if coverage < min_coverage:
        reasons.append(
            f"word coverage {coverage:.0%} < {min_coverage:.0%} "
            "(words missing, added or mis-sung)"
        )
    if (offset is not None and abs(offset) > max_offset
            and not math.isclose(abs(offset), max_offset, abs_tol=1e-9, rel_tol=0)):
        direction = "late" if offset > 0 else "early"
        reasons.append(
            f"onset offset {abs(offset):.2f}s {direction} > {max_offset:.2f}s"
        )
    if max_abs is not None and max_abs > max_drift:
        reasons.append(
            f"max drift {max_abs:.2f}s > {max_drift:.2f}s "
            "(the performance stretches or compresses against the master)"
        )
    if not pairs:
        reasons.append("no words matched between clip and master span")
    verdict = "PASS" if not reasons else "FAIL"

    result = _result(block, clip, model, len(master_words), len(clip_words),
                     round(coverage, 3),
                     None if max_abs is None else round(max_abs, 3),
                     None if rms is None else round(rms, 3),
                     None if end_drift is None else round(end_drift, 3),
                     verdict, "; ".join(reasons), inputs, offset, max_offset)
    result["words"] = [
        {
            "word": master_words[i]["word"],
            "master_start": round(master_words[i]["start"], 3),
            "clip_start": round(clip_words[j]["start"], 3),
            "drift": round(drifts[k], 3),
        }
        for k, (i, j) in enumerate(pairs)
    ]
    _write(verify_dir, block_name, result)

    print(f"verify {block_name} ({fmt_tc(block['in'])}-{fmt_tc(block['out'])}): {verdict}")
    print(f"  words: master {len(master_words)}, clip {len(clip_words)}, "
          f"matched {len(pairs)} (coverage {coverage:.0%})")
    if offset is not None:
        print(f"  onset offset: {offset:+.2f}s (limit ±{max_offset:.2f}s)")
    if max_abs is not None:
        print(f"  drift: max {max_abs:.2f}s, rms {rms:.2f}s, end {end_drift:+.2f}s "
              f"(limit {max_drift:.2f}s)")
    if reasons:
        print(f"  reason: {'; '.join(reasons)}")
        print("  action: regenerate this block — never time-stretch a clip to fit.")
    return 0 if verdict == "PASS" else 1


def _result(block, clip, model, n_master, n_clip, coverage, max_abs, rms,
            end_drift, verdict, reason, inputs, offset, max_offset):
    return {
        "block": block["name"],
        "timecode": f"{fmt_tc(block['in'])}-{fmt_tc(block['out'])}",
        "clip": str(clip),
        "asr_model": model,
        "inputs": inputs,
        "onset_offset_s": None if offset is None else round(offset, 3),
        "max_offset_s": max_offset,
        "master_words": n_master,
        "clip_words": n_clip,
        "coverage": coverage,
        "max_abs_drift_s": max_abs,
        "rms_drift_s": rms,
        "end_drift_s": end_drift,
        "verdict": verdict,
        "reason": reason,
    }


def _write(verify_dir: Path, block_name: str, result: dict) -> None:
    (verify_dir / f"{block_name}.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8"
    )
