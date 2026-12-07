# SongLock

**Lock generated singer video to a finished song master — block by block, so lip-sync drift can never accumulate.**

SongLock is a small CLI toolkit (Python + ffmpeg) for making music videos with
reference-audio video generators — models like MiniMax's H3 that take a singer
photo and an audio reference and produce a short performance clip, alongside
song generators like MiniMax's Music3 that produce the track itself.

## The pain

A reference-audio video model **predicts** a performance; it does not **track**
your waveform. Give it a full song and two things go wrong:

1. **It can't take the whole song anyway** — clips are seconds long, songs are minutes.
2. **Even inside one clip, the mouth drifts.** The model conditions on the
   reference's voice and style, not on sample-accurate phoneme timing, so the
   longer a take runs, the further the lips slide away from the words. One
   long take will always slip; there is no prompt that fixes it, and
   time-stretching the clip to fit just moves the error around.

## The fix: the master is the clock

SongLock never lets the video model hold more than a few seconds of song at
a time:

1. **Finish the song first.** The generated master (e.g. from Music3) is
   frozen. Nothing about it changes after this point.
2. **Split the long wave into blocks.** A *block map* divides the master at
   section/phrase boundaries — verse, chorus, interlude — with exact
   timecodes. `songlock split` cuts each block's audio span out of the master.
3. **One clip per sung block.** `songlock brief` emits a generation brief per
   block: the span as the voice reference, the block's exact line quoted in
   the prompt, and an instruction to stay inside the span's timing.
   Instrumental blocks get no singer clip (the singer's mouth moves only
   while that singer is actually sounding).
4. **Verify every clip, per block.** `songlock verify` transcribes the
   returned clip's audio and the master span with ASR word timestamps and
   diffs them. The first matched word anchors the clip's offset; any later
   word that has slid beyond the drift limit fails the block. A failed block
   is **regenerated — never stretched**.
5. **Assemble on the master timeline.** `songlock assemble` lays the verified
   clips at their timecodes (gaps and instrumental spans become picture-only
   placeholders or your own B-roll) and muxes the result with **the master as
   the only audio track**. Clip audio is discarded. Drift cannot accumulate,
   because every block re-locks to the master clock at its own start point —
   and the soundtrack *is* the master.

## Quickstart

```bash
# Requirements: Python 3.10+, ffmpeg/ffprobe on PATH.
pip install -e ".[verify]"     # faster-whisper is only needed for `verify`

# 1. Write a block map for your finished master (see examples/).
# 2. Cut the reference spans:
songlock split    --map song.json

# 3. Emit generation briefs, generate one clip per sung block with your
#    video model, and save the clips as songlock-work/clips/<block>.mp4:
songlock brief    --map song.json

# 4. Verify each returned clip against its master span:
songlock verify   --map song.json --block verse-1 --clip songlock-work/clips/verse-1.mp4

# 5. Assemble the synced film and its sync report:
songlock assemble --map song.json
# -> songlock-work/film.mp4, songlock-work/sync-report.md / .json
```

Run the end-to-end self-test (synthetic speech "song", no real audio needed):

```bash
python tests/selftest.py     # split -> brief -> verify -> assemble
```

## The block map

JSON (or YAML, with `pip install pyyaml`). Times are seconds or `M:SS.s`
strings; gaps between blocks are allowed and become picture-only spans.

```json
{
  "title": "My Song",
  "master": "master.wav",
  "language": "en",
  "blocks": [
    {"name": "intro",   "in": 0.0,   "out": 10.0,  "kind": "instrumental"},
    {"name": "verse-1", "in": 10.0,  "out": 34.0,  "singer": "lead",
     "lyrics": "the exact words sung in this block"},
    {"name": "chorus-1","in": 34.0,  "out": 58.0,  "singer": "lead",
     "lyrics": "the chorus hook, word for word"}
  ]
}
```

A complete generic 3-minute example is in
[`examples/blockmap.example.json`](examples/blockmap.example.json).

## Commands

| Command | What it does |
|---|---|
| `split` | Cuts every block's reference span from the master (`spans/<block>.wav` + manifest). |
| `brief` | Writes one generation brief per sung block: span file, timecode, quoted line, prompt template (`briefs/<block>.md` + index). |
| `verify` | ASR word-timing diff of a returned clip vs its master span. Reports word coverage, max/RMS/end drift; PASS/FAIL (defaults: max drift ≤ 0.35 s, coverage ≥ 80%). Exit 0 = PASS, 1 = FAIL. Verdict JSON in `verify/<block>.json`. |
| `assemble` | Builds the film on the master timeline with the concat filter, master as the only audio track, and writes a sync report merging the verify verdicts. Short clips are end-frame padded and flagged as watch items. |

`verify` runs **offline**: faster-whisper reads models from the local cache
only (`HF_HUB_OFFLINE=1`). Download your chosen model once, beforehand
(default `large-v3`; `--model` to change).

## Honest limits

- **SongLock does not generate anything.** It prepares spans and briefs for
  your video model, verifies what comes back, and assembles. Generation
  quality — faces, hands, acting — is your model's business.
- **Verify checks timing and words, not lip shapes.** It proves the clip's
  *audio* tracks the master span word-for-word within tolerance; a final
  human lip-sync watch of the assembled film is still the last gate.
- **ASR is the referee, and ASR has ears of its own.** Sung, dense or
  heavily effected vocals transcribe imperfectly; a low word-coverage score
  can mean a bad clip *or* a hard-to-transcribe one. The per-word table in
  the verdict JSON shows exactly what was heard — read it before
  regenerating an expensive block.
- **Blocks must be singable units.** Cut at phrase/section boundaries, not
  mid-word; a block much longer than your model's clip limit reintroduces
  the drift this tool exists to remove.
- **One soundtrack rule is absolute:** the film's audio is the master. If you
  want the clip's native audio instead, this is not your tool.

## License

MIT — see [LICENSE](LICENSE).
