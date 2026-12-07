"""`songlock brief` — one generation brief per sung block.

Each brief pairs the block's reference audio span with a prompt template
that quotes the exact line to sing. The generator (for example a
reference-audio video model such as MiniMax H3) gets: the span as the
voice reference, the quoted words, and an instruction to stay inside the
span's timing. Run `songlock split` first so the span files exist.
"""

from __future__ import annotations

from pathlib import Path

from .blockmap import fmt_tc

PROMPT_TEMPLATE = """\
Use the attached reference audio as the voice and timing reference for
this block. Perform exactly the words below — nothing added, nothing
dropped, no ad-libs:

"{lyrics}"

Stay inside the reference span's timing: do not stretch the line to fill
extra time and do not compress it. Sing only while this block's line is
sounding; hold still (mouth closed) before the first word and after the
last one.
"""


def cmd_brief(blockmap: dict, workdir: Path) -> int:
    briefs_dir = workdir / "briefs"
    briefs_dir.mkdir(parents=True, exist_ok=True)
    spans_dir = workdir / "spans"

    index_lines = [f"# Generation briefs — {blockmap['title']}", ""]
    count = 0
    for b in blockmap["blocks"]:
        if b["kind"] != "sung":
            index_lines.append(
                f"- [ ] **{b['name']}** (instrumental, "
                f"{fmt_tc(b['in'])}-{fmt_tc(b['out'])}) — no singer clip; "
                "picture-only span."
            )
            continue
        count += 1
        span = spans_dir / f"{b['name']}.wav"
        span_note = (
            f"Reference span: `{span}`"
            if span.exists()
            else f"Reference span: `{span}` (run `songlock split` to create it)"
        )
        body = f"""# Block: {b['name']}

- Master timecode: {fmt_tc(b['in'])} - {fmt_tc(b['out'])} ({b['duration']:.2f}s)
- Singer: {b['singer'] or '(unspecified)'}
- {span_note}

## Prompt

{PROMPT_TEMPLATE.format(lyrics=b['lyrics'])}

## After generation

Save the returned clip as `clips/{b['name']}.mp4`, then verify it:

    songlock verify --map <blockmap> --block {b['name']} --clip clips/{b['name']}.mp4
"""
        (briefs_dir / f"{b['name']}.md").write_text(body, encoding="utf-8")
        index_lines.append(
            f"- [ ] **{b['name']}** ({fmt_tc(b['in'])}-{fmt_tc(b['out'])}) — "
            f"brief: `briefs/{b['name']}.md`, clip target: `clips/{b['name']}.mp4`"
        )
        print(f"  brief: briefs/{b['name']}.md")

    (briefs_dir / "INDEX.md").write_text("\n".join(index_lines) + "\n", encoding="utf-8")
    print(f"brief: {count} sung-block briefs in {briefs_dir}")
    return 0
