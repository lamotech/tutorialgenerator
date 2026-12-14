"""Microsoft Azure AI Speech provider (``azure-cognitiveservices-speech``).

* Audio: RIFF PCM 16-bit mono at 16/24/48 kHz.
* Bookmark and word-boundary events are collected during synthesis; their
  ``audio_offset`` (100-ns ticks) is converted to seconds of *audio time* - the
  wall-clock arrival time of events is never used.
* Authentication failures and bad requests fail immediately; rate limits and
  network/service errors are retried with bounded exponential backoff.
"""

from __future__ import annotations

import random
import threading
import time
from datetime import timedelta
from typing import Any, Callable

from tutorial_generator.exceptions import (
    SpeechAuthenticationError,
    SpeechError,
    TransientSpeechError,
)
from tutorial_generator.speech.base import SynthesisResult, WordTiming, wav_duration
from tutorial_generator.utils.logging import get_logger

__all__ = ["AzureSpeechProvider", "ticks_to_seconds"]

log = get_logger("speech.azure")

TICKS_PER_SECOND = 10_000_000

_FORMATS = {
    16000: "Riff16Khz16BitMonoPcm",
    24000: "Riff24Khz16BitMonoPcm",
    48000: "Riff48Khz16BitMonoPcm",
}


def ticks_to_seconds(value: int | float | timedelta) -> float:
    """Convert an Azure offset/duration (100-ns ticks or timedelta) to seconds."""
    if isinstance(value, timedelta):
        return value.total_seconds()
    return float(value) / TICKS_PER_SECOND


class AzureSpeechProvider:
    name = "azure"

    def __init__(
        self,
        key: str,
        region: str,
        *,
        sample_rate: int = 48000,
        max_retries: int = 4,
        retry_base_delay: float = 1.0,
        timeout: float = 60.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not key:
            raise SpeechAuthenticationError(
                "AZURE_SPEECH_KEY is not set", hint="Set AZURE_SPEECH_KEY in the environment or the .env file."
            )
        if not region:
            raise SpeechAuthenticationError("AZURE_SPEECH_REGION is not set")
        if sample_rate not in _FORMATS:
            raise SpeechError(f"unsupported sample rate {sample_rate}")
        self._key = key
        self.region = region
        self.sample_rate = sample_rate
        self.max_retries = max_retries
        self.retry_base_delay = retry_base_delay
        self.timeout = timeout
        self._sleep = sleep

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _sdk() -> Any:
        try:
            import azure.cognitiveservices.speech as speechsdk
        except ImportError as exc:  # pragma: no cover - dependency is mandatory
            raise SpeechError("azure-cognitiveservices-speech is not installed") from exc
        return speechsdk

    def _speech_config(self) -> Any:
        sdk = self._sdk()
        config = sdk.SpeechConfig(subscription=self._key, region=self.region)
        config.set_speech_synthesis_output_format(getattr(sdk.SpeechSynthesisOutputFormat, _FORMATS[self.sample_rate]))
        config.set_property(sdk.PropertyId.SpeechServiceResponse_RequestSentenceBoundary, "false")
        config.set_property(sdk.PropertyId.SpeechServiceResponse_RequestPunctuationBoundary, "true")
        return config

    def cache_fingerprint(self) -> dict[str, Any]:
        # Region and key do not influence the audio and must not leak into cache metadata.
        return {"output_format": _FORMATS[self.sample_rate], "sdk": "azure-cognitiveservices-speech"}

    # ------------------------------------------------------------------ checks
    def check(self, language: str, voice: str) -> str:
        """Authenticate by listing voices for ``language``; verifies the voice exists."""
        sdk = self._sdk()
        synthesizer = sdk.SpeechSynthesizer(speech_config=self._speech_config(), audio_config=None)
        result = synthesizer.get_voices_async(language).get()
        if result.reason != sdk.ResultReason.VoicesListRetrieved:
            details = getattr(result, "error_details", "") or "unknown error"
            if "401" in details or "403" in details or "auth" in details.lower():
                raise SpeechAuthenticationError(f"Azure Speech rejected the credentials: {details}")
            raise SpeechError(f"Azure Speech voice list request failed: {details}")
        names = {v.short_name for v in result.voices}
        if voice not in names:
            available = ", ".join(sorted(names)) or "none"
            raise SpeechError(f"voice '{voice}' is not available for {language} (available: {available})")
        return f"connected (region {self.region}, {len(names)} {language} voices, '{voice}' available)"

    # ------------------------------------------------------------------ synthesis
    def synthesize(self, ssml: str) -> SynthesisResult:
        attempt = 0
        while True:
            try:
                return self._synthesize_once(ssml)
            except TransientSpeechError as exc:
                if attempt >= self.max_retries:
                    raise SpeechError(f"Azure Speech failed after {attempt + 1} attempts: {exc}") from exc
                delay = min(30.0, self.retry_base_delay * (2**attempt)) * (1 + random.uniform(0, 0.25))
                log.warning("Transient Azure Speech failure (%s); retrying in %.1fs", exc, delay)
                self._sleep(delay)
                attempt += 1

    def _synthesize_once(self, ssml: str) -> SynthesisResult:
        sdk = self._sdk()
        synthesizer = sdk.SpeechSynthesizer(speech_config=self._speech_config(), audio_config=None)
        lock = threading.Lock()
        bookmarks: dict[str, float] = {}
        words: list[WordTiming] = []

        def on_bookmark(evt: Any) -> None:
            with lock:
                bookmarks[evt.text] = ticks_to_seconds(evt.audio_offset)

        def on_word(evt: Any) -> None:
            kind = str(evt.boundary_type).rsplit(".", 1)[-1].lower()
            with lock:
                words.append(
                    WordTiming(
                        text=evt.text,
                        start=ticks_to_seconds(evt.audio_offset),
                        duration=ticks_to_seconds(evt.duration),
                        kind=kind if kind in ("word", "punctuation", "sentence") else "word",
                    )
                )

        synthesizer.bookmark_reached.connect(on_bookmark)
        synthesizer.synthesis_word_boundary.connect(on_word)
        future = synthesizer.speak_ssml_async(ssml)
        result = self._await(future)
        return self._validate(sdk, result, bookmarks, words)

    def _await(self, future: Any) -> Any:
        outcome: dict[str, Any] = {}

        def _wait() -> None:
            try:
                outcome["result"] = future.get()
            except Exception as exc:  # noqa: BLE001 - re-raised below in caller thread
                outcome["error"] = exc

        worker = threading.Thread(target=_wait, daemon=True)
        worker.start()
        worker.join(self.timeout)
        if worker.is_alive():
            raise TransientSpeechError(f"synthesis timed out after {self.timeout:.0f}s")
        if "error" in outcome:
            raise TransientSpeechError(f"speech SDK error: {outcome['error']}")
        return outcome["result"]

    def _validate(
        self, sdk: Any, result: Any, bookmarks: dict[str, float], words: list[WordTiming]
    ) -> SynthesisResult:
        if result.reason == sdk.ResultReason.Canceled:
            details = result.cancellation_details
            code = details.error_code
            message = f"{details.reason}: {code}: {details.error_details}"
            codes = sdk.CancellationErrorCode
            if code in (codes.AuthenticationFailure, codes.Forbidden):
                raise SpeechAuthenticationError(
                    f"Azure Speech authentication failed ({message})",
                    hint="Check AZURE_SPEECH_KEY and AZURE_SPEECH_REGION.",
                )
            if code == codes.BadRequest:
                raise SpeechError(f"Azure Speech rejected the request ({message})")
            if code in (
                codes.TooManyRequests, codes.ConnectionFailure, codes.ServiceTimeout,
                codes.ServiceError, codes.ServiceUnavailable, codes.RuntimeError,
            ):
                raise TransientSpeechError(message)
            raise SpeechError(f"Azure Speech synthesis cancelled ({message})")
        if result.reason != sdk.ResultReason.SynthesizingAudioCompleted:
            raise SpeechError(f"unexpected Azure Speech result: {result.reason}")
        audio = bytes(result.audio_data or b"")
        if len(audio) < 64:
            raise SpeechError("Azure Speech returned no audio")
        duration = wav_duration(audio)
        if duration <= 0:
            raise SpeechError("Azure Speech returned empty audio")
        ordered = sorted(words, key=lambda w: w.start)
        return SynthesisResult(audio=audio, duration=duration, bookmarks=dict(bookmarks), words=ordered)
