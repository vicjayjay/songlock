"""`songlock split` — cut every block's reference span out of the master."""

from __future__ import annotations

import json
from pathlib import Path

from . import media
from .blockmap import fmt_tc


def cmd_split(blockmap: dict, workdir: Path, master_override: str | None) -> int:
    master = master_override or blockmap.get("master")
    if not master:
        raise SystemExit("no master audio: set 'master' in the block map or pass --master")
    master = Path(master)
    if not master.exists():
        raise SystemExit(f"master not found: {master}")

    spans_dir = workdir / "spans"
    spans_dir.mkdir(parents=True, exist_ok=True)

    manifest = {"title": blockmap["title"], "master": str(master), "spans": []}
    for b in blockmap["blocks"]:
        out = spans_dir / f"{b['name']}.wav"
        media.cut_span(master, b["in"], b["out"], out)
        got = media.probe_duration(out)
        manifest["spans"].append(
            {
                "block": b["name"],
                "kind": b["kind"],
                "in": b["in"],
                "out": b["out"],
                "timecode": f"{fmt_tc(b['in'])}-{fmt_tc(b['out'])}",
                "file": str(out),
                "duration": round(got, 3),
            }
        )
        print(f"  {b['name']:<16} {fmt_tc(b['in'])}-{fmt_tc(b['out'])}  "
              f"({got:.2f}s, {b['kind']}) -> {out.name}")

    (spans_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(f"split: {len(manifest['spans'])} spans in {spans_dir}")
    return 0
