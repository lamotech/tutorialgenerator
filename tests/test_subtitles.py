from __future__ import annotations

from pathlib import Path

from tutorial_generator.speech.base import WordTiming
from tutorial_generator.video.subtitles import (
    Cue,
    align_words,
    build_cues,
    cues_for_segments,
    finalize_cues,
    shift_cues,
    to_srt,
    to_vtt,
    wrap_lines,
    write_subtitles,
)


def _words(text: str, start: float = 0.0, step: float = 0.3) -> list[WordTiming]:
    return [WordTiming(w.strip(".,"), start + i * step, step * 0.9) for i, w in enumerate(text.split())]


def test_srt_and_vtt_format() -> None:
    cues = [Cue(1.0, 3.5, "Velkommen til OpenCase."),
            Cue(3.5, 7.2, "I denne video viser vi, hvordan du\nopretter en ny sag.")]
    assert to_srt(cues) == (
        "1\n00:00:01,000 --> 00:00:03,500\nVelkommen til OpenCase.\n\n"
        "2\n00:00:03,500 --> 00:00:07,200\nI denne video viser vi, hvordan du\nopretter en ny sag.\n"
    )
    vtt = to_vtt(cues)
    assert vtt.startswith("WEBVTT\n\n00:00:01.000 --> 00:00:03.500\n")


def test_wrap_matches_spec_example() -> None:
    assert wrap_lines("I denne video viser vi, hvordan du opretter en ny sag.", 42) == [
        "I denne video viser vi, hvordan du", "opretter en ny sag."]


def test_cues_break_at_sentences_and_respect_layout() -> None:
    text = ("Velkommen til OpenCase. I denne video viser vi, hvordan du opretter en ny sag, "
            "udfylder alle felter og gemmer den bagefter i systemet.")
    tokens = align_words(text, _words(text), 10.0)
    cues = build_cues(tokens, max_chars=42, max_lines=2)
    assert cues[0].text == "Velkommen til OpenCase."
    for cue in cues:
        lines = cue.text.split("\n")
        assert len(lines) <= 2
        assert all(len(line) <= 42 for line in lines)
    assert " ".join(c.text.replace("\n", " ") for c in cues) == text


def test_finalize_enforces_min_duration_and_no_overlap() -> None:
    cues = finalize_cues([Cue(0.0, 0.3, "a"), Cue(0.5, 0.7, "b"), Cue(5.0, 5.2, "c")], min_duration=1.0)
    assert cues[0].end == 0.5  # extended but not overlapping the next cue
    assert cues[1].end == 1.5  # min duration
    assert cues[2].end == 6.0
    for a, b in zip(cues, cues[1:]):
        assert a.end <= b.start


def test_alignment_handles_sub_aliases_and_missing_words() -> None:
    # Azure reports the spoken alias ("Open Case") – the subtitle must show "OpenCase".
    words = [WordTiming("Velkommen", 0.1, 0.4), WordTiming("til", 0.55, 0.2),
             WordTiming("Open", 0.8, 0.2), WordTiming("Case", 1.0, 0.3)]
    tokens = align_words("Velkommen til OpenCase.", words, 1.5)
    assert [t.text for t in tokens] == ["Velkommen", "til", "OpenCase."]
    assert tokens[0].start == 0.1
    assert tokens[2].start == 0.8 and tokens[2].end == 1.3


def test_alignment_without_word_boundaries_interpolates() -> None:
    tokens = align_words("en to tre", [], 3.0)
    assert tokens[0].start == 0.0 and tokens[-1].end == 3.0


def test_segments_are_placed_on_the_recording_timeline_and_shifted() -> None:
    cues = cues_for_segments([(10.0, "Hej verden.", _words("Hej verden."), 1.0),
                              (20.0, "Farvel.", _words("Farvel."), 0.5)])
    assert cues[0].start == 10.0 and cues[1].start == 20.0
    shifted = shift_cues(cues, 5.0)
    assert shifted[0].start == 15.0


def test_danish_characters_preserved_as_utf8(tmp_path: Path) -> None:
    cues = [Cue(0, 1.5, "Blåbærgrød – ÆØÅ")]
    write_subtitles(cues, tmp_path / "a.srt", tmp_path / "a.vtt")
    assert "Blåbærgrød – ÆØÅ" in (tmp_path / "a.srt").read_bytes().decode("utf-8")
    assert "ÆØÅ" in (tmp_path / "a.vtt").read_text(encoding="utf-8")
