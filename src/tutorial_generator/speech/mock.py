"""Offline speech provider producing silent audio with deterministic timing.

Used by the test-suite and available as ``speech.provider: mock`` / ``--mock-speech``
for authoring tutorials without Azure credentials. Timing is estimated from the
number of words, ``<break>`` elements and prosody rate; bookmarks are placed at
their position in the text.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any

from tutorial_generator.speech.base import SynthesisResult, WordTiming, make_silent_wav
from tutorial_generator.speech.ssml import SSML_NAMESPACE, validate_ssml_document

__all__ = ["MockSpeechProvider"]

_NS = f"{{{SSML_NAMESPACE}}}"
_WORD = re.compile(r"[\wÆØÅæøå'’-]+[.,!?;:]*|[.,!?;:]")


class MockSpeechProvider:
    name = "mock"

    def __init__(self, sample_rate: int = 48000, seconds_per_word: float = 0.38, lead_in: float = 0.1) -> None:
        self.sample_rate = sample_rate
        self.seconds_per_word = seconds_per_word
        self.lead_in = lead_in
        self.calls: list[str] = []

    def cache_fingerprint(self) -> dict[str, Any]:
        return {"sample_rate": self.sample_rate, "seconds_per_word": self.seconds_per_word, "format": "wav-pcm16-mono"}

    def check(self, language: str, voice: str) -> str:
        return "mock provider (silent audio, estimated timing)"

    @staticmethod
    def _rate_factor(rate: str | None) -> float:
        if not rate:
            return 1.0
        match = re.match(r"^([+-]?\d+(?:\.\d+)?)%$", rate)
        if match:
            return max(0.2, 1.0 + float(match.group(1)) / 100.0)
        return {"x-slow": 0.5, "slow": 0.75, "fast": 1.25, "x-fast": 1.5}.get(rate, 1.0)

    def synthesize(self, ssml: str) -> SynthesisResult:
        self.calls.append(ssml)
        root = validate_ssml_document(ssml)
        cursor = self.lead_in
        words: list[WordTiming] = []
        bookmarks: dict[str, float] = {}

        def speak_text(text: str | None, factor: float) -> None:
            nonlocal cursor
            if not text:
                return
            for token in _WORD.findall(text):
                if re.fullmatch(r"[.,!?;:]", token):
                    words.append(WordTiming(token, cursor, 0.0, "punctuation"))
                    cursor += 0.15 / factor
                    continue
                duration = self.seconds_per_word / factor
                core = token.rstrip(".,!?;:")
                words.append(WordTiming(core, cursor, duration * 0.9))
                cursor += duration
                for punct in token[len(core):]:
                    words.append(WordTiming(punct, cursor, 0.0, "punctuation"))
                    cursor += 0.15 / factor

        def walk(element: ET.Element, factor: float) -> None:
            nonlocal cursor
            tag = element.tag.replace(_NS, "")
            if tag == "prosody":
                factor = factor * self._rate_factor(element.attrib.get("rate"))
            if tag == "bookmark":
                bookmarks[element.attrib["mark"]] = round(cursor, 4)
            elif tag == "break":
                time_attr = element.attrib.get("time", "")
                if time_attr.endswith("ms"):
                    cursor += float(time_attr[:-2]) / 1000.0
                elif time_attr.endswith("s"):
                    cursor += float(time_attr[:-1])
                else:
                    cursor += 0.5
            elif tag == "sub":
                speak_text(element.attrib.get("alias"), factor)
            else:
                speak_text(element.text, factor)
                for child in element:
                    walk(child, factor)
                    speak_text(child.tail, factor)
                return
            # leaf elements handled above; their tail is spoken by the parent loop

        walk(root, 1.0)
        duration = round(cursor + 0.2, 4)
        return SynthesisResult(
            audio=make_silent_wav(duration, self.sample_rate),
            duration=duration,
            bookmarks=bookmarks,
            words=words,
        )
