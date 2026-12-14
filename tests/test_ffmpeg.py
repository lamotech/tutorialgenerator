from __future__ import annotations

import wave
from pathlib import Path

import numpy as np
import pytest

from tutorial_generator.speech.base import make_silent_wav
from tutorial_generator.video.composer import NarrationClip, build_narration_track
from tutorial_generator.video.ffmpeg import (
    EncodeOptions,
    MusicOptions,
    WatermarkOptions,
    build_compose_args,
    build_concat_args,
    build_normalize_args,
    concat_list_content,
    language_code,
)

OPTS = EncodeOptions(width=1920, height=1080, fps=30)


def _filter(args: list[str]) -> str:
    return args[args.index("-filter_complex") + 1]


def test_basic_compose_args() -> None:
    args = build_compose_args(raw_video=Path("raw.mkv"), narration=Path("n.wav"), output=Path("o.mp4"), options=OPTS)
    assert all(isinstance(a, str) for a in args)
    assert args[:2] == ["-y", "-hide_banner"]
    assert args[args.index("-i") + 1] == "raw.mkv"
    graph = _filter(args)
    assert "scale=1920:1080:force_original_aspect_ratio=decrease" in graph and "fps=30" in graph
    assert "loudnorm=I=-16" in graph
    assert ["-c:v", "libx264"] == args[args.index("-c:v"): args.index("-c:v") + 2]
    assert "-crf" in args and args[args.index("-crf") + 1] == "20"
    assert args[args.index("-c:a") + 1] == "aac"
    assert args[args.index("-movflags") + 1] == "+faststart"
    assert "-map" in args and "[nar]" in args
    assert args[-1] == "o.mp4"


def test_compose_with_watermark_music_and_subtitles() -> None:
    args = build_compose_args(
        raw_video=Path("raw.mkv"), narration=Path("n.wav"), output=Path("o.mp4"), options=OPTS,
        watermark=WatermarkOptions(Path("logo.png"), "top-left", 0.5, 10, width=200),
        music=MusicOptions(Path("music.mp3"), 0.1),
        burn_subtitles="main.srt", embed_subtitles=Path("final.srt"), subtitle_language="dan",
        normalize_audio=False,
    )
    graph = _filter(args)
    assert "[2:v]format=rgba,scale=200:-1,colorchannelmixer=aa=0.500[wm]" in graph
    assert "overlay=10:10" in graph
    assert "subtitles=filename='main.srt'" in graph
    assert "amix=inputs=2:duration=first:dropout_transition=0:normalize=0" in graph
    assert "loudnorm" not in graph
    assert args[args.index("-stream_loop") + 1] == "-1"
    assert "mov_text" in args and "language=dan" in args
    assert "4:s:0" in args  # subtitle input index after raw, narration, watermark, music


def test_watermark_position_expressions() -> None:
    assert WatermarkOptions(Path("l.png"), "bottom-right", margin=20).overlay_xy() == "main_w-overlay_w-20:main_h-overlay_h-20"


def test_normalize_adds_silence_for_clips_without_audio() -> None:
    args = build_normalize_args(source=Path("intro.mp4"), output=Path("i.mp4"), options=OPTS, has_audio=False, duration=3.5)
    assert "anullsrc=channel_layout=stereo:sample_rate=48000" in args
    assert "[1:a:0]aresample=48000[a]" in _filter(args)
    with_audio = build_normalize_args(source=Path("intro.mp4"), output=Path("i.mp4"), options=OPTS, has_audio=True, duration=3.5)
    assert "anullsrc" not in " ".join(with_audio)


def test_concat_args_and_list(tmp_path: Path) -> None:
    args = build_concat_args(list_file=Path("list.txt"), output=Path("o.mp4"), embed_subtitles=Path("s.srt"))
    assert args[args.index("-f") + 1] == "concat"
    assert "copy" in args and "mov_text" in args
    content = concat_list_content([tmp_path / "it's.mp4"])
    assert content.startswith("file '") and "it'\\''s.mp4" in content


def test_language_code() -> None:
    assert language_code("da-DK") == "dan"
    assert language_code("xx-YY") == "und"


def test_narration_track_places_clips_at_recorded_times(tmp_path: Path) -> None:
    sr = 48000
    tone = (np.ones(sr // 2, dtype="<i2") * 1000).tobytes()
    clip_path = tmp_path / "clip.wav"
    with wave.open(str(clip_path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sr)
        wav.writeframes(tone)
    out = tmp_path / "track.wav"
    warnings = build_narration_track([NarrationClip(1.0, clip_path), NarrationClip(3.0, clip_path)], 4.0, out, sr)
    assert warnings == []
    with wave.open(str(out), "rb") as wav:
        assert wav.getnframes() == 4 * sr
        data = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")
    assert data[: sr - 1].max() == 0  # silence before the first clip
    assert data[sr] == 1000 and data[int(1.4 * sr)] == 1000
    assert data[int(1.6 * sr)] == 0
    assert data[3 * sr] == 1000


def test_narration_track_reports_overlap_and_truncation(tmp_path: Path) -> None:
    clip = tmp_path / "c.wav"
    clip.write_bytes(make_silent_wav(1.0))
    warnings = build_narration_track([NarrationClip(0.0, clip), NarrationClip(0.5, clip)], 1.2, tmp_path / "t.wav")
    assert any("overlaps" in w for w in warnings)
    assert any("beyond the recording" in w for w in warnings)


@pytest.mark.integration
@pytest.mark.ffmpeg
def test_real_ffmpeg_composition(tmp_path: Path) -> None:
    """Runs FFmpeg for real: synthetic recording + narration -> validated MP4."""
    import subprocess

    from tutorial_generator.models import Settings
    from tutorial_generator.video.composer import VideoComposer
    from tutorial_generator.video.ffmpeg import FFmpeg
    from tutorial_generator.video.subtitles import Cue

    ffmpeg = FFmpeg()
    ffmpeg.require()
    raw = tmp_path / "raw.mkv"
    subprocess.run([ffmpeg.ffmpeg, "-y", "-f", "lavfi", "-i", "testsrc=size=1280x720:rate=30", "-t", "3", raw],
                   check=True, capture_output=True)
    clip = tmp_path / "n.wav"
    clip.write_bytes(make_silent_wav(1.0))
    settings = Settings.model_validate({"video": {"preset": "ultrafast"}})
    result = VideoComposer(settings, ffmpeg, lambda p: Path(p)).compose(
        raw_recording=raw, clips=[NarrationClip(0.5, clip)], cues=[Cue(0.5, 1.5, "Hej æøå")],
        run_dir=tmp_path, name="demo")
    assert result.video.is_file() and result.duration == pytest.approx(3.0, abs=0.2)


def test_noise_floor_is_mixed_after_loudnorm() -> None:
    plain = _filter(build_compose_args(raw_video=Path("r.mkv"), narration=Path("n.wav"), output=Path("o.mp4"),
                                       options=OPTS))
    assert "anoisesrc" not in plain
    args = build_compose_args(raw_video=Path("r.mkv"), narration=Path("n.wav"), output=Path("o.mp4"),
                              options=OPTS, noise_floor_db=-70)
    graph = _filter(args)
    # RMS -70 dBFS white noise -> peak amplitude 10^(-70/20) * sqrt(3)
    assert "anoisesrc=color=white:amplitude=0.00054772:sample_rate=48000[nf]" in graph
    assert graph.index("loudnorm") < graph.index("anoisesrc")
    assert "[nar][nf]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[aout]" in graph
    assert "[aout]" in args
