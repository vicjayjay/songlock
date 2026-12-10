"""SongLock command line.

    songlock split    --map song.json [--workdir songlock-work] [--master master.wav]
    songlock brief    --map song.json [--workdir songlock-work]
    songlock verify   --map song.json --block verse-1 --clip clips/verse-1.mp4
    songlock assemble --map song.json [--clips clips] [--out film.mp4]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__, media
from .blockmap import load_blockmap
from .verify import DEFAULT_MAX_OFFSET


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="songlock",
        description="Lock generated singer video to a finished song master, "
                    "block by block, so lip-sync drift can never accumulate.",
    )
    parser.add_argument("--version", action="version", version=f"songlock {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p):
        p.add_argument("--map", required=True, help="block map (JSON or YAML)")
        p.add_argument("--workdir", default="songlock-work",
                       help="working directory (default: songlock-work)")
        p.add_argument("--master", default=None,
                       help="master audio path (overrides the map's 'master')")

    p_split = sub.add_parser("split", help="cut reference spans from the master")
    common(p_split)

    p_brief = sub.add_parser("brief", help="emit per-block generation briefs")
    common(p_brief)

    p_verify = sub.add_parser("verify", help="ASR word-timing diff of a clip vs its span")
    common(p_verify)
    p_verify.add_argument("--block", required=True, help="block name from the map")
    p_verify.add_argument("--clip", required=True, help="the returned clip to verify")
    p_verify.add_argument("--model", default="large-v3",
                          help="faster-whisper model (default: large-v3; "
                               "must exist in the local cache)")
    p_verify.add_argument("--max-drift", type=float, default=0.35,
                          help="max allowed word-timing drift, seconds (default: 0.35)")
    p_verify.add_argument("--max-offset", type=float, default=DEFAULT_MAX_OFFSET,
                          help="max absolute onset offset in seconds (default: %(default).2f)")
    p_verify.add_argument("--min-coverage", type=float, default=0.8,
                          help="min matched-word fraction (default: 0.8)")

    p_asm = sub.add_parser("assemble", help="lay verified clips on the master timeline")
    common(p_asm)
    p_asm.add_argument("--clips", default=None,
                       help="clips directory (default: <workdir>/clips)")
    p_asm.add_argument("--out", default=None,
                       help="output film (default: <workdir>/film.mp4)")
    p_asm.add_argument("--require-verified", action="store_true",
                       help="refuse to render unless every sung block has a current PASS")
    p_asm.add_argument("--width", type=int, default=1080)
    p_asm.add_argument("--height", type=int, default=1920)
    p_asm.add_argument("--fps", type=int, default=30)

    args = parser.parse_args(argv)
    media.require_ffmpeg()
    blockmap = load_blockmap(args.map)
    workdir = Path(args.workdir)
    workdir.mkdir(parents=True, exist_ok=True)

    if args.command == "split":
        from .split import cmd_split
        return cmd_split(blockmap, workdir, args.master)
    if args.command == "brief":
        from .brief import cmd_brief
        return cmd_brief(blockmap, workdir)
    if args.command == "verify":
        from .verify import cmd_verify
        return cmd_verify(blockmap, workdir, args.block, args.clip, args.master,
                          args.model, args.max_drift, args.min_coverage, args.max_offset)
    if args.command == "assemble":
        from .assemble import cmd_assemble
        clips = Path(args.clips) if args.clips else workdir / "clips"
        out = Path(args.out) if args.out else workdir / "film.mp4"
        return cmd_assemble(blockmap, workdir, args.master, clips, out,
                            args.width, args.height, args.fps, args.require_verified)
    return 2


if __name__ == "__main__":
    sys.exit(main())
