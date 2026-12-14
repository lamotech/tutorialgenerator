"""Subtitle generation (SRT/WebVTT) from word-boundary metadata and the actual timeline.

Display text comes from the authored narration (so ``<sub alias>`` pronunciations
do not leak into subtitles); timing comes from the speech service's word
boundaries, aligned to the display words with a sequence matcher. Words without
a counterpart are interpolated.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

from tutorial_generator.speech.base import WordTiming

__all__ = [
    "Cue",
    "TimedToken",
    "align_words",
    "build_cues",
    "cues_for_segments",
    "wrap_lines",
    "to_srt",
    "to_vtt",
    "shift_cues",
    "write_subtitles",
]

_NORMALIZE = re.compile(r"[^\w]+", re.UNICODE)
_SENTENCE_END = re.compile(r"[.!?…][\"'»”)]*$")
_PHRASE_END = re.compile(r"[,;:–—][\"'»”)]*$")


@dataclass
class TimedToken:
    text: str
    start: float
    end: float


@dataclass
class Cue:
    start: float
    end: float
    text: str


def _norm(token: str) -> str:
    return _NORMALIZE.sub("", token).lower()


def align_words(display_text: str, words: Sequence[WordTiming], duration: float) -> list[TimedToken]:
    """Assign start/end times (segment-relative) to each whitespace token of ``display_text``."""
    tokens = display_text.split()
    if not tokens:
        return []
    boundaries = [w for w in words if w.kind == "word" and _norm(w.text)]
    starts: list[float | None] = [None] * len(tokens)
    ends: list[float | None] = [None] * len(tokens)
    if boundaries:
        matcher = difflib.SequenceMatcher(
            None, [_norm(t) for t in tokens], [_norm(w.text) for w in boundaries], autojunk=False
        )
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == "equal":
                for k in range(i2 - i1):
                    w = boundaries[j1 + k]
                    starts[i1 + k], ends[i1 + k] = w.start, w.start + w.duration
            elif tag == "replace":
                span_start = boundaries[j1].start
                span_end = boundaries[j2 - 1].start + boundaries[j2 - 1].duration
                count = i2 - i1
                step = (span_end - span_start) / count
                for k in range(count):
                    starts[i1 + k] = span_start + k * step
                    ends[i1 + k] = span_start + (k + 1) * step
    _interpolate(tokens, starts, ends, duration)
    return [TimedToken(t, s or 0.0, e or 0.0) for t, s, e in zip(tokens, starts, ends)]


def _interpolate(tokens: list[str], starts: list[float | None], ends: list[float | None], duration: float) -> None:
    n = len(tokens)
    i = 0
    while i < n:
        if starts[i] is not None:
            i += 1
            continue
        j = i
        while j < n and starts[j] is None:
            j += 1
        left = ends[i - 1] if i > 0 and ends[i - 1] is not None else 0.0
        right = starts[j] if j < n and starts[j] is not None else max(duration, left)
        weights = [max(1, len(tokens[k])) for k in range(i, j)]
        total = float(sum(weights))
        cursor = left
        for k, weight in zip(range(i, j), weights):
            share = (right - left) * weight / total
            starts[k], ends[k] = cursor, cursor + share
            cursor += share
        i = j


def wrap_lines(text: str, max_chars: int) -> list[str]:
    """Greedy word wrap (words longer than a line are kept whole)."""
    lines: list[str] = []
    current = ""
    for word in text.split():
        candidate = f"{current} {word}" if current else word
        if len(candidate) <= max_chars or not current:
            current = candidate
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def build_cues(
    tokens: Sequence[TimedToken],
    *,
    max_chars: int = 42,
    max_lines: int = 2,
    max_duration: float = 7.0,
) -> list[Cue]:
    """Group timed tokens into cues at sentence/phrase boundaries within layout limits."""
    cues: list[Cue] = []
    current: list[TimedToken] = []
    capacity = max_chars * max_lines

    def flush() -> None:
        if current:
            text = " ".join(t.text for t in current)
            cues.append(Cue(current[0].start, current[-1].end, "\n".join(wrap_lines(text, max_chars))))
            current.clear()

    for token in tokens:
        if current:
            text = " ".join(t.text for t in current)
            candidate = f"{text} {token.text}"
            last = current[-1].text
            too_long = len(wrap_lines(candidate, max_chars)) > max_lines
            too_slow = token.end - current[0].start > max_duration
            sentence_break = bool(_SENTENCE_END.search(last))
            phrase_break = bool(_PHRASE_END.search(last)) and len(text) >= 0.6 * capacity
            if too_long or too_slow or sentence_break or phrase_break:
                if too_long and not (sentence_break or phrase_break):
                    _rebalance(current, cues, flush, max_chars, max_lines)
                flush()
        current.append(token)
    flush()
    return cues


def _rebalance(current: list[TimedToken], cues: list[Cue], flush, max_chars: int, max_lines: int) -> None:  # type: ignore[no-untyped-def]
    """When a cue overflows mid-sentence, split it after the last phrase boundary if one exists."""
    for k in range(len(current) - 1, 0, -1):
        if _PHRASE_END.search(current[k - 1].text) and k >= len(current) // 2:
            tail = current[k:]
            del current[k:]
            flush()
            current.extend(tail)
            return


def finalize_cues(cues: list[Cue], *, min_duration: float = 1.0, join_gap: float = 0.6) -> list[Cue]:
    """Sort, enforce minimum duration, close small gaps and remove overlaps."""
    cues = sorted((Cue(c.start, c.end, c.text) for c in cues if c.text.strip()), key=lambda c: c.start)
    for i, cue in enumerate(cues):
        next_start = cues[i + 1].start if i + 1 < len(cues) else None
        if cue.end - cue.start < min_duration:
            cue.end = cue.start + min_duration
        if next_start is not None:
            if next_start - cue.end < join_gap:
                cue.end = next_start
            cue.end = min(cue.end, next_start)
        if cue.end <= cue.start:
            cue.end = cue.start + 0.05
    return cues


def cues_for_segments(
    placements: Iterable[tuple[float, str, Sequence[WordTiming], float]],
    *,
    max_chars: int = 42,
    max_lines: int = 2,
    min_duration: float = 1.0,
    max_duration: float = 7.0,
) -> list[Cue]:
    """Build cues for narration placed at absolute times.

    ``placements`` yields ``(start_seconds, display_text, words, duration)``.
    """
    cues: list[Cue] = []
    for start, text, words, duration in placements:
        tokens = align_words(text, words, duration)
        for cue in build_cues(tokens, max_chars=max_chars, max_lines=max_lines, max_duration=max_duration):
            cues.append(Cue(cue.start + start, cue.end + start, cue.text))
    return finalize_cues(cues, min_duration=min_duration)


def shift_cues(cues: Sequence[Cue], offset: float) -> list[Cue]:
    return [Cue(c.start + offset, c.end + offset, c.text) for c in cues]


def _timestamp(seconds: float, separator: str) -> str:
    millis = max(0, int(round(seconds * 1000)))
    hours, rest = divmod(millis, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    secs, ms = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{separator}{ms:03d}"


def to_srt(cues: Sequence[Cue]) -> str:
    blocks = [
        f"{i}\n{_timestamp(c.start, ',')} --> {_timestamp(c.end, ',')}\n{c.text}\n"
        for i, c in enumerate(cues, start=1)
    ]
    return "\n".join(blocks)


def to_vtt(cues: Sequence[Cue]) -> str:
    blocks = [f"{_timestamp(c.start, '.')} --> {_timestamp(c.end, '.')}\n{c.text}\n" for c in cues]
    return "WEBVTT\n\n" + "\n".join(blocks)


def write_subtitles(cues: Sequence[Cue], srt_path: Path, vtt_path: Path | None) -> None:
    srt_path.write_text(to_srt(cues), encoding="utf-8")
    if vtt_path is not None:
        vtt_path.write_text(to_vtt(cues), encoding="utf-8")
