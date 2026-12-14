"""FFmpeg/FFprobe invocation and argument construction.

Commands are always built as argument lists and executed without a shell. The
``build_*`` functions are pure so they can be unit-tested without FFmpeg.
"""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from tutorial_generator.exceptions import VideoError
from tutorial_generator.utils.logging import get_logger

__all__ = [
    "FFmpeg",
    "EncodeOptions",
    "WatermarkOptions",
    "MusicOptions",
    "ProbeResult",
    "build_compose_args",
    "build_normalize_args",
    "build_concat_args",
    "language_code",
]

log = get_logger("video.ffmpeg")

_ISO639_2 = {"da": "dan", "en": "eng", "de": "ger", "sv": "swe", "nb": "nor", "nn": "nor", "no": "nor",
             "fi": "fin", "fr": "fre", "es": "spa", "nl": "dut", "it": "ita", "pl": "pol", "is": "ice"}


def language_code(bcp47: str) -> str:
    """BCP-47 (da-DK) -> ISO 639-2 (dan) for MP4 track metadata."""
    return _ISO639_2.get(bcp47.split("-")[0].lower(), "und")


@dataclass
class EncodeOptions:
    width: int = 1920
    height: int = 1080
    fps: int = 30
    codec: str = "libx264"
    quality: int = 20
    preset: str = "medium"
    audio_codec: str = "aac"
    audio_bitrate: str = "192k"
    sample_rate: int = 48000

    def video_args(self) -> list[str]:
        args = ["-c:v", self.codec, "-preset", self.preset]
        if self.codec == "libx264":
            args += ["-crf", str(self.quality), "-profile:v", "high"]
        elif "nvenc" in self.codec:
            args += ["-rc", "vbr", "-cq", str(self.quality)]
        elif "qsv" in self.codec:
            args += ["-global_quality", str(self.quality)]
        else:
            args += ["-crf", str(self.quality)]
        return args + ["-pix_fmt", "yuv420p", "-r", str(self.fps), "-video_track_timescale", "90000"]

    def audio_args(self) -> list[str]:
        return ["-c:a", self.audio_codec, "-b:a", self.audio_bitrate, "-ar", str(self.sample_rate), "-ac", "2"]

    def scale_filter(self) -> str:
        w, h = self.width, self.height
        return (
            f"scale={w}:{h}:force_original_aspect_ratio=decrease:flags=lanczos,"
            f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,fps={self.fps},format=yuv420p"
        )


@dataclass
class WatermarkOptions:
    image: Path
    position: str = "bottom-right"
    opacity: float = 0.7
    margin: int = 20
    width: int | None = None

    def overlay_xy(self) -> str:
        m = self.margin
        x = f"{m}" if "left" in self.position else f"main_w-overlay_w-{m}"
        y = f"{m}" if "top" in self.position else f"main_h-overlay_h-{m}"
        return f"{x}:{y}"


@dataclass
class MusicOptions:
    path: Path
    volume: float = 0.12


@dataclass
class ProbeResult:
    duration: float
    streams: list[dict[str, Any]] = field(default_factory=list)
    format_name: str = ""

    def of_type(self, codec_type: str) -> list[dict[str, Any]]:
        return [s for s in self.streams if s.get("codec_type") == codec_type]

    @property
    def has_audio(self) -> bool:
        return bool(self.of_type("audio"))

    @property
    def has_video(self) -> bool:
        return bool(self.of_type("video"))


def _escape_filter_value(value: str) -> str:
    """Escape a value used inside a filtergraph option (``subtitles=filename=...``)."""
    return value.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def build_compose_args(
    *,
    raw_video: Path,
    narration: Path,
    output: Path,
    options: EncodeOptions,
    normalize_audio: bool = True,
    loudness_target: float = -16.0,
    watermark: WatermarkOptions | None = None,
    music: MusicOptions | None = None,
    burn_subtitles: str | None = None,
    subtitle_font_size: int = 22,
    embed_subtitles: Path | None = None,
    subtitle_language: str = "und",
    keep_recording_audio: bool = False,
    noise_floor_db: float | None = None,
    faststart: bool = True,
) -> list[str]:
    """Combine the raw recording with the narration track (and optional extras) into an MP4.

    ``burn_subtitles`` must be a file name relative to FFmpeg's working directory
    (avoids Windows drive-letter escaping problems in the subtitles filter).
    """
    args = ["-y", "-hide_banner", "-nostdin", "-i", str(raw_video), "-i", str(narration)]
    next_input = 2
    wm_index = music_index = sub_index = None
    if watermark:
        args += ["-i", str(watermark.image)]
        wm_index, next_input = next_input, next_input + 1
    if music:
        args += ["-stream_loop", "-1", "-i", str(music.path)]
        music_index, next_input = next_input, next_input + 1
    if embed_subtitles:
        args += ["-i", str(embed_subtitles)]
        sub_index, next_input = next_input, next_input + 1

    filters: list[str] = [f"[0:v]{options.scale_filter()}[v0]"]
    video_label = "v0"
    if watermark:
        wm_chain = "format=rgba"
        if watermark.width:
            wm_chain += f",scale={watermark.width}:-1"
        wm_chain += f",colorchannelmixer=aa={watermark.opacity:.3f}"
        filters.append(f"[{wm_index}:v]{wm_chain}[wm]")
        filters.append(f"[{video_label}][wm]overlay={watermark.overlay_xy()}:format=auto[v1]")
        video_label = "v1"
    if burn_subtitles:
        style = f"FontSize={subtitle_font_size},Outline=1,Shadow=0,MarginV=28"
        filters.append(
            f"[{video_label}]subtitles=filename='{_escape_filter_value(burn_subtitles)}'"
            f":force_style='{style}',format=yuv420p[v2]"
        )
        video_label = "v2"

    audio_chain = f"aresample={options.sample_rate}"
    if normalize_audio:
        audio_chain += f",loudnorm=I={loudness_target:g}:TP=-1.5:LRA=11,aresample={options.sample_rate}"
    filters.append(f"[1:a]{audio_chain}[nar]")
    audio_label = "nar"
    mix_inputs = [audio_label]
    if keep_recording_audio:
        filters.append(f"[0:a]aresample={options.sample_rate}[rec]")
        mix_inputs.append("rec")
    if music:
        filters.append(f"[{music_index}:a]aresample={options.sample_rate},volume={music.volume:.3f}[mus]")
        mix_inputs.append("mus")
    if noise_floor_db is not None:
        # Uniform white noise with peak amplitude A has RMS A/sqrt(3); added after loudnorm so the
        # normalizer never amplifies it. amix duration=first ends it with the narration track.
        amplitude = 10 ** (noise_floor_db / 20) * math.sqrt(3)
        filters.append(f"anoisesrc=color=white:amplitude={amplitude:.8f}:sample_rate={options.sample_rate}[nf]")
        mix_inputs.append("nf")
    if len(mix_inputs) > 1:
        joined = "".join(f"[{label}]" for label in mix_inputs)
        filters.append(f"{joined}amix=inputs={len(mix_inputs)}:duration=first:dropout_transition=0:normalize=0[aout]")
        audio_label = "aout"

    args += ["-filter_complex", ";".join(filters), "-map", f"[{video_label}]", "-map", f"[{audio_label}]"]
    if sub_index is not None:
        args += ["-map", f"{sub_index}:s:0", "-c:s", "mov_text", "-metadata:s:s:0", f"language={subtitle_language}"]
    args += options.video_args() + options.audio_args()
    args += ["-metadata:s:a:0", f"language={subtitle_language}"]
    if faststart:
        args += ["-movflags", "+faststart"]
    args.append(str(output))
    return args


def build_normalize_args(
    *, source: Path, output: Path, options: EncodeOptions, has_audio: bool, duration: float
) -> list[str]:
    """Re-encode an intro/outro clip to the exact format of the main video."""
    args = ["-y", "-hide_banner", "-nostdin", "-i", str(source)]
    if not has_audio:
        args += ["-f", "lavfi", "-t", f"{duration:.3f}",
                 "-i", f"anullsrc=channel_layout=stereo:sample_rate={options.sample_rate}"]
    audio_input = "0:a:0" if has_audio else "1:a:0"
    args += [
        "-filter_complex", f"[0:v]{options.scale_filter()}[v];[{audio_input}]aresample={options.sample_rate}[a]",
        "-map", "[v]", "-map", "[a]",
    ]
    args += options.video_args() + options.audio_args()
    args += ["-t", f"{duration:.3f}", str(output)]
    return args


def build_concat_args(
    *,
    list_file: Path,
    output: Path,
    embed_subtitles: Path | None = None,
    subtitle_language: str = "und",
) -> list[str]:
    """Concatenate identically encoded clips (concat demuxer, stream copy) and add subtitles."""
    args = ["-y", "-hide_banner", "-nostdin", "-f", "concat", "-safe", "0", "-i", str(list_file)]
    if embed_subtitles:
        args += ["-i", str(embed_subtitles)]
    args += ["-map", "0:v:0", "-map", "0:a:0"]
    if embed_subtitles:
        args += ["-map", "1:s:0", "-c:s", "mov_text", "-metadata:s:s:0", f"language={subtitle_language}"]
    args += ["-c:v", "copy", "-c:a", "copy", "-movflags", "+faststart", str(output)]
    return args


def concat_list_content(paths: Sequence[Path]) -> str:
    lines = []
    for path in paths:
        escaped = str(path.resolve()).replace("\\", "/").replace("'", "'\\''")
        lines.append(f"file '{escaped}'")
    return "\n".join(lines) + "\n"


class FFmpeg:
    def __init__(self, ffmpeg_path: str | None = None, ffprobe_path: str | None = None) -> None:
        self.ffmpeg = ffmpeg_path or shutil.which("ffmpeg")
        self.ffprobe = ffprobe_path or shutil.which("ffprobe")

    def require(self) -> None:
        missing = [name for name, path in (("ffmpeg", self.ffmpeg), ("ffprobe", self.ffprobe)) if not path]
        if missing:
            raise VideoError(
                f"{' and '.join(missing)} not found",
                hint="Install FFmpeg (e.g. 'winget install Gyan.FFmpeg') and make sure it is on PATH, "
                "or set video.ffmpeg_path / video.ffprobe_path.",
            )

    def version(self) -> str:
        self.require()
        out = subprocess.run([self.ffmpeg, "-version"], capture_output=True, text=True, check=False)  # type: ignore[list-item]
        first = (out.stdout or "").splitlines()[0] if out.stdout else "unknown"
        return first

    def version_tuple(self) -> tuple[int, int]:
        match = re.search(r"version (?:n)?(\d+)\.(\d+)", self.version())
        return (int(match.group(1)), int(match.group(2))) if match else (0, 0)

    def run(self, args: list[str], *, cwd: Path | None = None, description: str = "ffmpeg") -> None:
        self.require()
        command = [self.ffmpeg, *args]
        log.info("FFmpeg: %s", description)
        log.debug("FFmpeg command: %s", subprocess.list2cmdline(command))  # type: ignore[arg-type]
        process = subprocess.run(
            command, cwd=str(cwd) if cwd else None, capture_output=True, text=True,
            encoding="utf-8", errors="replace", check=False,
        )
        if process.returncode != 0:
            tail = "\n".join((process.stderr or "").strip().splitlines()[-15:])
            log.error("FFmpeg failed (%s), exit code %d:\n%s", description, process.returncode, tail)
            raise VideoError(f"FFmpeg failed during {description} (exit code {process.returncode}):\n{tail}")
        log.debug("FFmpeg %s finished", description)

    def probe(self, path: Path) -> ProbeResult:
        self.require()
        command = [self.ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)]
        process = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)  # type: ignore[list-item]
        if process.returncode != 0:
            raise VideoError(f"ffprobe could not read {path.name}: {process.stderr.strip()}")
        try:
            data = json.loads(process.stdout)
        except json.JSONDecodeError as exc:
            raise VideoError(f"ffprobe returned invalid JSON for {path.name}") from exc
        fmt = data.get("format", {})
        duration = float(fmt.get("duration") or 0.0)
        return ProbeResult(duration=duration, streams=data.get("streams", []), format_name=fmt.get("format_name", ""))
