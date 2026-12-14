"""Speech provider interface and shared data types."""

from __future__ import annotations

import io
import wave
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

from tutorial_generator.exceptions import SpeechError

__all__ = [
    "WordTiming",
    "SynthesisResult",
    "SpeechProvider",
    "NarrationSegment",
    "wav_duration",
    "make_silent_wav",
]


@dataclass
class WordTiming:
    """A word (or punctuation) boundary in seconds from the start of the segment audio."""

    text: str
    start: float
    duration: float
    kind: str = "word"  # word | punctuation | sentence

    def to_dict(self) -> dict[str, Any]:
        data = {"text": self.text, "start": round(self.start, 4), "duration": round(self.duration, 4)}
        if self.kind != "word":
            data["kind"] = self.kind
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "WordTiming":
        return cls(text=data["text"], start=float(data["start"]), duration=float(data["duration"]),
                   kind=data.get("kind", "word"))


@dataclass
class SynthesisResult:
    audio: bytes  # complete RIFF/WAV file
    duration: float
    bookmarks: dict[str, float] = field(default_factory=dict)
    words: list[WordTiming] = field(default_factory=list)


class SpeechProvider(Protocol):
    """A text-to-speech backend. Implementations must be safe to call sequentially."""

    name: str

    def synthesize(self, ssml: str) -> SynthesisResult: ...

    def cache_fingerprint(self) -> dict[str, Any]:
        """Provider settings that influence the audio (no credentials!)."""
        ...

    def check(self, language: str, voice: str) -> str:
        """Verify configuration/connectivity; return a short status or raise SpeechError."""
        ...


@dataclass
class NarrationSegment:
    """Narration for one step, ready for scheduling and composition."""

    step_id: str
    text: str
    ssml: str
    wav_path: Path
    duration: float
    bookmarks: dict[str, float]
    words: list[WordTiming]
    cache_key: str | None = None
    cache_hit: bool = False

    def metadata(self) -> dict[str, Any]:
        return {
            "step_id": self.step_id,
            "duration_seconds": round(self.duration, 4),
            "bookmarks": {k: round(v, 4) for k, v in self.bookmarks.items()},
            "words": [w.to_dict() for w in self.words],
            "text": self.text,
            "cache_key": self.cache_key,
            "cache_hit": self.cache_hit,
        }

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["wav_path"] = str(self.wav_path)
        return data


def wav_duration(data: bytes) -> float:
    """Duration in seconds of an in-memory WAV file."""
    try:
        with wave.open(io.BytesIO(data), "rb") as wav:
            frames = wav.getnframes()
            rate = wav.getframerate()
    except (wave.Error, EOFError) as exc:
        raise SpeechError(f"speech audio is not a valid WAV file: {exc}") from exc
    if rate <= 0:
        raise SpeechError("speech audio reports an invalid sample rate")
    return frames / float(rate)


def make_silent_wav(duration: float, sample_rate: int = 48000) -> bytes:
    frames = max(1, int(round(duration * sample_rate)))
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(b"\x00\x00" * frames)
    return buffer.getvalue()
