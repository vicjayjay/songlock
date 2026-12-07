"""Offline ASR with word timestamps, via faster-whisper.

Models are loaded from the local Hugging Face cache only — SongLock never
downloads a model mid-run. Decoding goes file -> 16 kHz WAV -> numpy array
(feeding faster-whisper an array avoids a known PyAV file-path bug).
"""

from __future__ import annotations

import os
import re
import wave
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

_MODEL_CACHE: dict[str, object] = {}
_PUNCT = re.compile(r"[^\w\s'’\-]", re.UNICODE)


def normalize_word(word: str) -> str:
    return _PUNCT.sub("", word).strip().lower()


def _load_wav_numpy(path: Path):
    import numpy as np

    with wave.open(str(path), "rb") as w:
        n = w.getnframes()
        raw = w.readframes(n)
        channels = w.getnchannels()
    audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1)
    return audio


def _get_model(model_name: str):
    if model_name not in _MODEL_CACHE:
        from faster_whisper import WhisperModel

        _MODEL_CACHE[model_name] = WhisperModel(
            model_name, device="cpu", compute_type="int8"
        )
    return _MODEL_CACHE[model_name]


def transcribe_words(media_path: str | Path, workdir: Path,
                     model_name: str = "large-v3",
                     language: str | None = None) -> list[dict]:
    """Return [{word, norm, start, end}] for a media file's audio track."""
    from . import media as media_mod

    media_path = Path(media_path)
    tmp = Path(workdir) / "_asr" / (media_path.stem + ".16k.wav")
    media_mod.extract_audio_16k(media_path, tmp)
    audio = _load_wav_numpy(tmp)

    model = _get_model(model_name)
    segments, _info = model.transcribe(
        audio, language=language, word_timestamps=True, vad_filter=False
    )
    words = []
    for seg in segments:
        for wd in seg.words or []:
            words.append(
                {
                    "word": wd.word.strip(),
                    "norm": normalize_word(wd.word),
                    "start": float(wd.start),
                    "end": float(wd.end),
                }
            )
    return [w for w in words if w["norm"]]
