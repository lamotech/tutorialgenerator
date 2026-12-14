"""Final video composition: narration track, subtitles, branding and validation."""

from __future__ import annotations

import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

import numpy as np

from tutorial_generator.exceptions import VideoError
from tutorial_generator.models import Settings
from tutorial_generator.utils.logging import get_logger
from tutorial_generator.video.ffmpeg import (
    EncodeOptions,
    FFmpeg,
    MusicOptions,
    WatermarkOptions,
    build_compose_args,
    build_concat_args,
    build_normalize_args,
    concat_list_content,
    language_code,
)
from tutorial_generator.video.subtitles import Cue, shift_cues, write_subtitles

__all__ = ["NarrationClip", "build_narration_track", "VideoComposer", "CompositionResult"]

log = get_logger("video")


@dataclass
class NarrationClip:
    start: float  # seconds from recording start
    wav_path: Path


def _read_wav(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as wav:
        if wav.getsampwidth() != 2:
            raise VideoError(f"{path.name}: only 16-bit PCM narration is supported")
        rate = wav.getframerate()
        channels = wav.getnchannels()
        data = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2").astype(np.int32)
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1).astype(np.int32)
    return data, rate


def build_narration_track(
    clips: Sequence[NarrationClip], total_duration: float, output: Path, sample_rate: int = 48000
) -> list[str]:
    """Place each narration WAV at its recorded start time on a silent mono track.

    Returns warnings (e.g. overlapping clips, which are mixed, or clips cut at the end).
    """
    warnings: list[str] = []
    length = max(1, int(round(total_duration * sample_rate)))
    track = np.zeros(length, dtype=np.int32)
    previous_end = -1.0
    for clip in sorted(clips, key=lambda c: c.start):
        samples, rate = _read_wav(clip.wav_path)
        if rate != sample_rate:
            raise VideoError(f"{clip.wav_path.name}: sample rate {rate} differs from {sample_rate}")
        offset = max(0, int(round(clip.start * sample_rate)))
        if clip.start < previous_end - 1e-3:
            warnings.append(f"narration '{clip.wav_path.stem}' overlaps the previous segment by "
                            f"{previous_end - clip.start:.2f}s")
        end = offset + len(samples)
        if end > length:
            warnings.append(f"narration '{clip.wav_path.stem}' extends {(end - length) / sample_rate:.2f}s "
                            "beyond the recording and was cut")
            samples = samples[: max(0, length - offset)]
            end = length
        track[offset:end] += samples
        previous_end = clip.start + len(samples) / sample_rate
    np.clip(track, -32768, 32767, out=track)
    output.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(track.astype("<i2").tobytes())
    return warnings


@dataclass
class CompositionResult:
    video: Path
    srt: Path | None
    vtt: Path | None
    duration: float
    warnings: list[str] = field(default_factory=list)


class VideoComposer:
    def __init__(self, settings: Settings, ffmpeg: FFmpeg, resolve_path) -> None:  # type: ignore[no-untyped-def]
        self.settings = settings
        self.ffmpeg = ffmpeg
        self.resolve_path = resolve_path

    def encode_options(self) -> EncodeOptions:
        s = self.settings
        return EncodeOptions(
            width=s.output_width, height=s.output_height, fps=s.output_fps, codec=s.video.codec,
            quality=s.video.quality, preset=s.video.preset, audio_codec=s.video.audio_codec,
            audio_bitrate=s.video.audio_bitrate, sample_rate=s.video.audio_sample_rate,
        )

    def compose(
        self,
        *,
        raw_recording: Path,
        clips: Sequence[NarrationClip],
        cues: Sequence[Cue],
        run_dir: Path,
        name: str,
    ) -> CompositionResult:
        s = self.settings
        self.ffmpeg.require()
        work = run_dir / "work"
        work.mkdir(exist_ok=True)
        options = self.encode_options()
        lang = language_code(s.language)
        warnings: list[str] = []

        raw_probe = self.ffmpeg.probe(raw_recording)
        if not raw_probe.has_video or raw_probe.duration <= 0:
            raise VideoError(f"raw recording {raw_recording.name} has no usable video stream")
        log.info("Raw recording: %.2fs, %s", raw_probe.duration, raw_probe.format_name)

        narration_wav = work / "narration.wav"
        warnings += build_narration_track(clips, raw_probe.duration, narration_wav, s.speech.sample_rate)

        intro = self.resolve_path(s.branding.intro) if s.branding.intro else None
        outro = self.resolve_path(s.branding.outro) if s.branding.outro else None
        intro_duration = 0.0
        intro_probe = outro_probe = None
        if intro:
            intro_probe = self.ffmpeg.probe(intro)
            intro_duration = intro_probe.duration
        if outro:
            outro_probe = self.ffmpeg.probe(outro)

        # Subtitles for the final timeline (shifted by the intro) and for burning into the main part.
        srt_path = vtt_path = None
        main_srt_name = None
        if s.video.subtitles and cues:
            srt_path, vtt_path = run_dir / f"{name}.srt", run_dir / f"{name}.vtt"
            write_subtitles(shift_cues(cues, intro_duration), srt_path, vtt_path)
            if s.video.burn_subtitles:
                main_srt_name = "main.srt"
                write_subtitles(cues, work / main_srt_name, None)

        watermark = None
        if s.branding.watermark.enabled and s.branding.watermark.image:
            wm = s.branding.watermark
            watermark = WatermarkOptions(self.resolve_path(wm.image), wm.position, wm.opacity, wm.margin, wm.width)
        music = None
        if s.branding.music.enabled and s.branding.music.path:
            music = MusicOptions(self.resolve_path(s.branding.music.path), s.branding.music.volume)
        if s.video.keep_recording_audio and not raw_probe.has_audio:
            warnings.append("video.keep_recording_audio is set but the recording has no audio stream")

        final = run_dir / f"{name}.mp4"
        needs_concat = bool(intro or outro)
        embed = srt_path if (srt_path and s.video.embed_subtitles) else None
        main_output = work / "main.mp4" if needs_concat else final
        self.ffmpeg.run(
            build_compose_args(
                raw_video=raw_recording.resolve(),
                narration=narration_wav.resolve(),
                output=main_output.resolve(),
                options=options,
                normalize_audio=s.video.normalize_audio,
                loudness_target=s.video.loudness_target,
                watermark=watermark,
                music=music,
                burn_subtitles=main_srt_name,
                subtitle_font_size=s.subtitles.font_size,
                embed_subtitles=None if needs_concat else (embed.resolve() if embed else None),
                subtitle_language=lang,
                keep_recording_audio=s.video.keep_recording_audio and raw_probe.has_audio,
                noise_floor_db=s.video.noise_floor,
            ),
            cwd=work,
            description="compose recording and narration",
        )

        if needs_concat:
            parts: list[Path] = []
            for label, path, probe in (("intro", intro, intro_probe), ("outro", outro, outro_probe)):
                if path is None or probe is None:
                    continue
                normalized = work / f"{label}.mp4"
                if not probe.has_audio:
                    log.info("%s has no audio stream - adding silence", label)
                self.ffmpeg.run(
                    build_normalize_args(source=path, output=normalized, options=options,
                                         has_audio=probe.has_audio, duration=probe.duration),
                    description=f"normalize {label}",
                )
                parts.append(normalized)
            ordered = ([work / "intro.mp4"] if intro else []) + [main_output] + ([work / "outro.mp4"] if outro else [])
            list_file = work / "concat.txt"
            list_file.write_text(concat_list_content(ordered), encoding="utf-8")
            self.ffmpeg.run(
                build_concat_args(list_file=list_file, output=final.resolve(),
                                  embed_subtitles=embed.resolve() if embed else None, subtitle_language=lang),
                description="concatenate intro/recording/outro",
            )

        result_probe = self.validate(final, expect_subtitles=embed is not None)
        return CompositionResult(final, srt_path, vtt_path, result_probe.duration, warnings)

    def validate(self, path: Path, *, expect_subtitles: bool):  # type: ignore[no-untyped-def]
        if not path.is_file() or path.stat().st_size == 0:
            raise VideoError(f"output video {path} was not created")
        probe = self.ffmpeg.probe(path)
        videos, audios = probe.of_type("video"), probe.of_type("audio")
        problems = []
        if not videos or videos[0].get("codec_name") != "h264":
            problems.append("no H.264 video stream")
        if not audios or audios[0].get("codec_name") != "aac":
            problems.append("no AAC audio stream")
        if probe.duration <= 0:
            problems.append("zero duration")
        if videos:
            w, h = int(videos[0].get("width", 0)), int(videos[0].get("height", 0))
            if (w, h) != (self.settings.output_width, self.settings.output_height):
                problems.append(f"resolution {w}x{h} != {self.settings.output_width}x{self.settings.output_height}")
        if expect_subtitles and not probe.of_type("subtitle"):
            problems.append("subtitle track missing")
        if problems:
            raise VideoError(f"output validation failed for {path.name}: {', '.join(problems)}")
        log.info("Validated %s: %.2fs, %dx%d", path.name, probe.duration,
                 videos[0].get("width"), videos[0].get("height"))
        return probe
