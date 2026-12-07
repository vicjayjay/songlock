"""`songlock verify` — ASR word-timing diff of a returned clip vs its master span.

Both the clip's audio and the master span are transcribed with word
timestamps. Matched words give per-word timing deltas; the first matched
word anchors the clip's offset (a clip may legitimately start a little
early or late), and *drift* is how much the later deltas move away from
that anchor. A clip whose singer stretches or compresses the line shows
growing drift and FAILS — the fix is to regenerate the block, never to
time-stretch the clip.

Exit status: 0 = PASS, 1 = FAIL (a measured verdict either way is written
to verify/<block>.json).
"""

from __future__ import annotations

import difflib
import json
import math
import tempfile
from pathlib import Path

from . import asr, media
from .blockmap import fmt_tc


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
               max_drift: float, min_coverage: float) -> int:
    block = next((b for b in blockmap["blocks"] if b["name"] == block_name), None)
    if block is None:
        raise SystemExit(f"no block named {block_name!r} in the block map")
    if block["kind"] != "sung":
        raise SystemExit(f"block {block_name!r} is instrumental — nothing to verify")

    master = master_override or blockmap.get("master")
    if not master:
        raise SystemExit("no master audio: set 'master' in the block map or pass --master")
    clip_path = Path(clip)
    if not clip_path.exists():
        raise SystemExit(f"clip not found: {clip_path}")
    if not media.probe_has_audio(clip_path):
        raise SystemExit(f"clip has no audio track to verify against: {clip_path}")

    language = blockmap.get("language")
    verify_dir = workdir / "verify"
    verify_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(dir=workdir) as td:
        span = Path(td) / f"{block_name}.span.wav"
        media.cut_span(master, block["in"], block["out"], span)
        master_words = asr.transcribe_words(span, workdir, model, language)
        clip_words = asr.transcribe_words(clip_path, workdir, model, language)

    if not master_words:
        raise SystemExit("ASR found no words in the master span — check the block times")
    if not clip_words:
        result = _result(block, clip, model, 0, 0, None, None, None, 0.0,
                         "FAIL", "ASR found no words in the clip")
        _write(verify_dir, block_name, result)
        print(f"verify {block_name}: FAIL — ASR found no words in the clip")
        return 1

    pairs = align_words(master_words, clip_words)
    coverage = len(pairs) / len(master_words) if master_words else 0.0

    drifts = []
    if pairs:
        deltas = [
            clip_words[j]["start"] - master_words[i]["start"] for i, j in pairs
        ]
        anchor = deltas[0]
        drifts = [d - anchor for d in deltas]
    max_abs = max((abs(d) for d in drifts), default=None)
    rms = math.sqrt(sum(d * d for d in drifts) / len(drifts)) if drifts else None
    end_drift = drifts[-1] if drifts else None

    reasons = []
    if coverage < min_coverage:
        reasons.append(
            f"word coverage {coverage:.0%} < {min_coverage:.0%} "
            "(words missing, added or mis-sung)"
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
                     verdict, "; ".join(reasons))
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
    if max_abs is not None:
        print(f"  drift: max {max_abs:.2f}s, rms {rms:.2f}s, end {end_drift:+.2f}s "
              f"(limit {max_drift:.2f}s)")
    if reasons:
        print(f"  reason: {'; '.join(reasons)}")
        print("  action: regenerate this block — never time-stretch a clip to fit.")
    return 0 if verdict == "PASS" else 1


def _result(block, clip, model, n_master, n_clip, coverage, max_abs, rms,
            end_drift, verdict, reason):
    return {
        "block": block["name"],
        "timecode": f"{fmt_tc(block['in'])}-{fmt_tc(block['out'])}",
        "clip": str(clip),
        "asr_model": model,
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
