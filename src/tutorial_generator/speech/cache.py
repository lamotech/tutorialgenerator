"""Persistent content-addressed cache of synthesized narration."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tutorial_generator.speech.base import SynthesisResult, WordTiming
from tutorial_generator.utils.logging import get_logger

__all__ = ["SpeechCache", "CachedSpeech", "speech_cache_key"]

log = get_logger("speech.cache")


def speech_cache_key(
    *,
    provider: str,
    voice: str,
    language: str,
    ssml: str,
    rate: str | None,
    pitch: str | None,
    volume: str | None,
    audio_format: str,
    provider_config: dict[str, Any],
) -> str:
    """SHA-256 over every input that influences the generated audio.

    Credentials are never part of ``provider_config`` (see ``cache_fingerprint``).
    """
    payload = {
        "schema": 1,
        "provider": provider,
        "voice": voice,
        "language": language,
        "ssml": ssml,
        "rate": rate,
        "pitch": pitch,
        "volume": volume,
        "audio_format": audio_format,
        "provider_config": provider_config,
    }
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass
class CachedSpeech:
    key: str
    wav_path: Path
    result: SynthesisResult


class SpeechCache:
    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def _paths(self, key: str) -> tuple[Path, Path]:
        return self.directory / f"{key}.wav", self.directory / f"{key}.json"

    def get(self, key: str) -> CachedSpeech | None:
        wav, meta = self._paths(key)
        if not (wav.is_file() and meta.is_file()):
            return None
        try:
            data = json.loads(meta.read_text(encoding="utf-8"))
            result = SynthesisResult(
                audio=b"",
                duration=float(data["duration_seconds"]),
                bookmarks={k: float(v) for k, v in data.get("bookmarks", {}).items()},
                words=[WordTiming.from_dict(w) for w in data.get("words", [])],
            )
        except (OSError, ValueError, KeyError) as exc:
            log.warning("Ignoring corrupt speech cache entry %s: %s", key, exc)
            return None
        return CachedSpeech(key=key, wav_path=wav, result=result)

    def put(self, key: str, result: SynthesisResult, metadata: dict[str, Any]) -> CachedSpeech:
        self.directory.mkdir(parents=True, exist_ok=True)
        wav, meta = self._paths(key)
        tmp_wav = wav.with_suffix(".wav.tmp")
        tmp_wav.write_bytes(result.audio)
        os.replace(tmp_wav, wav)
        data = {
            **metadata,
            "duration_seconds": round(result.duration, 4),
            "bookmarks": {k: round(v, 4) for k, v in result.bookmarks.items()},
            "words": [w.to_dict() for w in result.words],
        }
        tmp_meta = meta.with_suffix(".json.tmp")
        tmp_meta.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_meta, meta)
        return CachedSpeech(key=key, wav_path=wav, result=result)

    def clear(self) -> int:
        """Delete all cache entries; returns the number of files removed."""
        if not self.directory.is_dir():
            return 0
        removed = 0
        for path in self.directory.iterdir():
            if path.is_file() and path.suffix in (".wav", ".json", ".tmp"):
                path.unlink()
                removed += 1
        return removed

    def stats(self) -> tuple[int, int]:
        """(entries, total bytes)."""
        if not self.directory.is_dir():
            return 0, 0
        wavs = list(self.directory.glob("*.wav"))
        total = sum(p.stat().st_size for p in self.directory.iterdir() if p.is_file())
        return len(wavs), total
