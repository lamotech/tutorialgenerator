"""Generates (or loads from cache) narration for every step before recording."""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from tutorial_generator.exceptions import SpeechError
from tutorial_generator.models import Settings, Step, Tutorial
from tutorial_generator.speech.base import NarrationSegment, SpeechProvider
from tutorial_generator.speech.cache import SpeechCache, speech_cache_key
from tutorial_generator.speech.ssml import ProsodyOptions, build_ssml, display_text, extract_bookmarks
from tutorial_generator.utils.logging import get_logger

__all__ = ["NarrationService", "NarrationStats", "create_speech_provider", "step_ssml"]

log = get_logger("speech")


@dataclass
class NarrationStats:
    cache_hits: int = 0
    cache_misses: int = 0
    synthesized_seconds: float = 0.0
    segments: int = 0
    warnings: list[str] = field(default_factory=list)


def create_speech_provider(settings: Settings) -> SpeechProvider:
    if settings.speech.provider == "mock":
        from tutorial_generator.speech.mock import MockSpeechProvider

        return MockSpeechProvider(sample_rate=settings.speech.sample_rate)
    from tutorial_generator.speech.azure import AzureSpeechProvider

    return AzureSpeechProvider(
        key=os.environ.get("AZURE_SPEECH_KEY", ""),
        region=os.environ.get("AZURE_SPEECH_REGION", ""),
        sample_rate=settings.speech.sample_rate,
        max_retries=settings.speech.max_retries,
        retry_base_delay=settings.speech.retry_base_delay,
        timeout=settings.speech.timeout,
    )


def _effective_voice(step: Step, settings: Settings) -> tuple[str, ProsodyOptions]:
    override = step.speech
    voice = (override.voice if override and override.voice else None) or settings.speech.voice
    prosody = ProsodyOptions(
        rate=(override.rate if override and override.rate else None) or settings.speech.rate,
        pitch=(override.pitch if override and override.pitch else None) or settings.speech.pitch,
        volume=(override.volume if override and override.volume else None) or settings.speech.volume,
    )
    return voice, prosody


def step_ssml(step: Step, settings: Settings) -> str:
    if not step.narration:
        raise SpeechError(f"step '{step.id}' has no narration")
    voice, prosody = _effective_voice(step, settings)
    return build_ssml(
        step.narration,
        voice=voice,
        language=settings.language,
        prosody=prosody,
        pronunciations=settings.speech.pronunciations,
    )


class NarrationService:
    def __init__(
        self,
        provider: SpeechProvider,
        settings: Settings,
        cache: SpeechCache | None,
    ) -> None:
        self.provider = provider
        self.settings = settings
        self.cache = cache
        self.stats = NarrationStats()

    def generate(self, tutorial: Tutorial, output_dir: Path) -> dict[str, NarrationSegment]:
        """Synthesize narration for all steps; writes WAV + JSON metadata to ``output_dir``."""
        output_dir.mkdir(parents=True, exist_ok=True)
        segments: dict[str, NarrationSegment] = {}
        for step in tutorial.steps:
            if not step.narration:
                continue
            segment = self._segment(step, output_dir)
            segments[step.id] = segment
        manifest = {sid: seg.metadata() for sid, seg in segments.items()}
        (output_dir / "narration.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        return segments

    def _segment(self, step: Step, output_dir: Path) -> NarrationSegment:
        settings = self.settings
        voice, prosody = _effective_voice(step, settings)
        ssml = step_ssml(step, settings)
        expected_bookmarks = extract_bookmarks(step.narration or "")
        key = speech_cache_key(
            provider=self.provider.name,
            voice=voice,
            language=settings.language,
            ssml=ssml,
            rate=prosody.rate,
            pitch=prosody.pitch,
            volume=prosody.volume,
            audio_format=f"wav-pcm16-mono-{settings.speech.sample_rate}",
            provider_config=self.provider.cache_fingerprint(),
        )
        wav_target = output_dir / f"{step.id}.wav"
        cached = self.cache.get(key) if self.cache else None
        if cached:
            self.stats.cache_hits += 1
            log.info("Narration '%s': cache hit (%.2fs)", step.id, cached.result.duration)
            shutil.copyfile(cached.wav_path, wav_target)
            result = cached.result
            hit = True
        else:
            self.stats.cache_misses += 1
            log.info("Narration '%s': synthesizing with %s/%s", step.id, self.provider.name, voice)
            result = self.provider.synthesize(ssml)
            wav_target.write_bytes(result.audio)
            self.stats.synthesized_seconds += result.duration
            if self.cache:
                self.cache.put(
                    key,
                    result,
                    {
                        "provider": self.provider.name,
                        "voice": voice,
                        "language": settings.language,
                        "ssml": ssml,
                    },
                )
            hit = False
        missing = [b for b in expected_bookmarks if b not in result.bookmarks]
        if missing:
            raise SpeechError(
                f"step '{step.id}': the speech service did not report bookmark(s) {', '.join(missing)}"
            )
        segment = NarrationSegment(
            step_id=step.id,
            text=display_text(step.narration or ""),
            ssml=ssml,
            wav_path=wav_target,
            duration=result.duration,
            bookmarks=dict(result.bookmarks),
            words=list(result.words),
            cache_key=key,
            cache_hit=hit,
        )
        (output_dir / f"{step.id}.json").write_text(
            json.dumps(segment.metadata(), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        self.stats.segments += 1
        return segment
