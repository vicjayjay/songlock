"""Block map loading and validation.

A block map is a small JSON (or YAML) file that divides a finished song
master into blocks. Sung blocks get one generated video clip each;
instrumental blocks are picture-only spans (interludes, intros, outros).

Example (JSON)::

    {
      "title": "Example Song",
      "master": "master.wav",
      "language": "en",
      "blocks": [
        {"name": "intro",    "in": 0.0,   "out": 8.0,   "kind": "instrumental"},
        {"name": "verse-1",  "in": 8.0,   "out": 24.5,  "singer": "lead",
         "lyrics": "the words sung in this block"},
        {"name": "interlude","in": 24.5,  "out": 40.0,  "kind": "instrumental"}
      ]
    }

Times are seconds (numbers) or "M:SS.s" / "H:MM:SS.s" strings.
Paths in the map are resolved relative to the map file's directory.
"""

from __future__ import annotations

import json
from pathlib import Path


def parse_time(value) -> float:
    """Accept seconds (number) or a colon timecode string; return float seconds."""
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        parts = value.strip().split(":")
        try:
            nums = [float(p) for p in parts]
        except ValueError:
            raise ValueError(f"unparsable time value: {value!r}")
        total = 0.0
        for n in nums:
            total = total * 60.0 + n
        return total
    raise ValueError(f"unparsable time value: {value!r}")


def fmt_tc(seconds: float) -> str:
    """Format seconds as M:SS.s for humans."""
    seconds = max(0.0, float(seconds))
    m = int(seconds // 60)
    s = seconds - 60 * m
    return f"{m}:{s:04.1f}"


def load_blockmap(path: str | Path) -> dict:
    """Load, normalize and validate a block map file."""
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() in (".yaml", ".yml"):
        try:
            import yaml  # type: ignore
        except ImportError:
            raise SystemExit(
                "YAML block maps need PyYAML (pip install pyyaml); "
                "or save the map as JSON."
            )
        raw = yaml.safe_load(text)
    else:
        raw = json.loads(text)

    if not isinstance(raw, dict) or "blocks" not in raw:
        raise ValueError("block map must be an object with a 'blocks' list")

    base = path.parent
    master = raw.get("master")
    if master:
        master = str((base / master).resolve()) if not Path(master).is_absolute() else master

    blocks = []
    seen = set()
    for i, b in enumerate(raw["blocks"]):
        if "name" not in b or "in" not in b or "out" not in b:
            raise ValueError(f"block #{i} needs 'name', 'in' and 'out'")
        name = str(b["name"])
        if name in seen:
            raise ValueError(f"duplicate block name: {name!r}")
        seen.add(name)
        start, end = parse_time(b["in"]), parse_time(b["out"])
        if end <= start:
            raise ValueError(f"block {name!r}: out ({end}) must be after in ({start})")
        kind = str(b.get("kind", "sung")).lower()
        if kind not in ("sung", "instrumental"):
            raise ValueError(f"block {name!r}: kind must be 'sung' or 'instrumental'")
        blocks.append(
            {
                "name": name,
                "in": start,
                "out": end,
                "duration": end - start,
                "kind": kind,
                "singer": b.get("singer", ""),
                "lyrics": b.get("lyrics", ""),
            }
        )
    blocks.sort(key=lambda b: b["in"])
    for prev, cur in zip(blocks, blocks[1:]):
        if cur["in"] < prev["out"] - 1e-6:
            raise ValueError(
                f"blocks {prev['name']!r} and {cur['name']!r} overlap; "
                "blocks must not overlap (gaps are fine — they become picture-only spans)"
            )

    return {
        "title": raw.get("title", path.stem),
        "master": master,
        "language": raw.get("language"),
        "blocks": blocks,
        "path": str(path),
    }
