from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import simple_tutorial
from tutorial_generator.config import load_tutorial
from tutorial_generator.exceptions import SpeechAuthenticationError, SpeechError, TransientSpeechError
from tutorial_generator.speech.azure import AzureSpeechProvider, ticks_to_seconds
from tutorial_generator.speech.base import SynthesisResult, WordTiming, make_silent_wav, wav_duration
from tutorial_generator.speech.cache import SpeechCache, speech_cache_key
from tutorial_generator.speech.mock import MockSpeechProvider
from tutorial_generator.speech.service import NarrationService
from tutorial_generator.speech.ssml import build_ssml

KEY_ARGS = dict(provider="azure", voice="da-DK-ChristelNeural", language="da-DK", ssml="<speak/>", rate="-10%",
                pitch="0%", volume=None, audio_format="wav-pcm16-mono-48000", provider_config={"f": 1})


def test_cache_key_is_deterministic_and_input_sensitive() -> None:
    base = speech_cache_key(**KEY_ARGS)
    assert base == speech_cache_key(**KEY_ARGS)
    assert len(base) == 64
    for field, value in [("voice", "da-DK-JeppeNeural"), ("language", "en-US"), ("ssml", "<speak> </speak>"),
                         ("rate", "0%"), ("pitch", "+1%"), ("audio_format", "x"), ("provider", "mock"),
                         ("provider_config", {"f": 2})]:
        assert speech_cache_key(**{**KEY_ARGS, field: value}) != base, field


def test_cache_metadata_excludes_credentials(monkeypatch) -> None:
    provider = AzureSpeechProvider("super-secret-key", "westeurope")
    fingerprint = json.dumps(provider.cache_fingerprint())
    assert "super-secret-key" not in fingerprint and "westeurope" not in fingerprint


def test_cache_roundtrip_and_clear(tmp_path: Path) -> None:
    cache = SpeechCache(tmp_path / "cache")
    result = SynthesisResult(make_silent_wav(1.0), 1.0, {"a": 0.5}, [WordTiming("Hej", 0.1, 0.3)])
    cache.put("k", result, {"voice": "v"})
    loaded = cache.get("k")
    assert loaded is not None
    assert loaded.result.bookmarks == {"a": 0.5}
    assert loaded.result.words[0].text == "Hej"
    assert cache.stats()[0] == 1
    assert cache.clear() == 2
    assert cache.get("k") is None


def test_ticks_conversion() -> None:
    assert ticks_to_seconds(28_100_000) == pytest.approx(2.81)
    assert ticks_to_seconds(timedelta(milliseconds=310)) == pytest.approx(0.31)


def test_mock_provider_places_bookmarks_and_words() -> None:
    ssml = build_ssml('En to tre <bookmark mark="b"/> fire.', voice="v", language="da-DK")
    result = MockSpeechProvider().synthesize(ssml)
    assert wav_duration(result.audio) == pytest.approx(result.duration, abs=1e-3)
    words = [w.text for w in result.words if w.kind == "word"]
    assert words == ["En", "to", "tre", "fire"]
    assert result.bookmarks["b"] == pytest.approx(result.words[3].start, abs=1e-3)


def test_narration_service_cache_hits_and_metadata(tmp_path, write_tutorial, project_root) -> None:
    resolved = load_tutorial(write_tutorial(simple_tutorial()), project_root)
    provider = MockSpeechProvider()
    cache = SpeechCache(tmp_path / "cache")
    service = NarrationService(provider, resolved.settings, cache)
    segments = service.generate(resolved.tutorial, tmp_path / "run1")
    assert service.stats.cache_misses == 2 and service.stats.cache_hits == 0
    meta = json.loads((tmp_path / "run1" / "one.json").read_text(encoding="utf-8"))
    assert meta["step_id"] == "one" and "click" in meta["bookmarks"] and meta["words"]
    service2 = NarrationService(provider, resolved.settings, cache)
    segments2 = service2.generate(resolved.tutorial, tmp_path / "run2")
    assert service2.stats.cache_hits == 2 and len(provider.calls) == 2
    assert segments2["one"].bookmarks == segments["one"].bookmarks
    assert (tmp_path / "run2" / "one.wav").is_file()


def test_missing_bookmark_from_provider_is_an_error(tmp_path, write_tutorial, project_root) -> None:
    class NoBookmarks(MockSpeechProvider):
        def synthesize(self, ssml):  # type: ignore[no-untyped-def]
            result = super().synthesize(ssml)
            result.bookmarks.clear()
            return result

    resolved = load_tutorial(write_tutorial(simple_tutorial()), project_root)
    with pytest.raises(SpeechError, match="did not report bookmark"):
        NarrationService(NoBookmarks(), resolved.settings, None).generate(resolved.tutorial, tmp_path)


# ----------------------------------------------------------------------------- Azure provider logic (mocked SDK)


def _fake_sdk():
    codes = SimpleNamespace(AuthenticationFailure="auth", Forbidden="forbidden", BadRequest="bad",
                            TooManyRequests="429", ConnectionFailure="conn", ServiceTimeout="timeout",
                            ServiceError="svc", ServiceUnavailable="unavail", RuntimeError="rt")
    reasons = SimpleNamespace(Canceled="canceled", SynthesizingAudioCompleted="done")
    return SimpleNamespace(CancellationErrorCode=codes, ResultReason=reasons)


def _cancelled(code: str):
    return SimpleNamespace(reason="canceled",
                           cancellation_details=SimpleNamespace(reason="Error", error_code=code, error_details="x"))


def test_azure_result_classification() -> None:
    provider = AzureSpeechProvider("k", "r")
    sdk = _fake_sdk()
    with pytest.raises(SpeechAuthenticationError):
        provider._validate(sdk, _cancelled("auth"), {}, [])
    with pytest.raises(TransientSpeechError):
        provider._validate(sdk, _cancelled("429"), {}, [])
    with pytest.raises(SpeechError) as info:
        provider._validate(sdk, _cancelled("bad"), {}, [])
    assert not isinstance(info.value, TransientSpeechError)
    ok = SimpleNamespace(reason="done", audio_data=make_silent_wav(1.5))
    result = provider._validate(sdk, ok, {"b": 0.5}, [WordTiming("b", 0.6, 0.1), WordTiming("a", 0.1, 0.2)])
    assert result.duration == pytest.approx(1.5)
    assert [w.text for w in result.words] == ["a", "b"]


def test_azure_retries_transient_errors_with_backoff(monkeypatch) -> None:
    sleeps: list[float] = []
    provider = AzureSpeechProvider("k", "r", max_retries=3, retry_base_delay=1.0, sleep=sleeps.append)
    attempts = {"n": 0}

    def flaky(ssml):  # type: ignore[no-untyped-def]
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise TransientSpeechError("rate limited")
        return SynthesisResult(make_silent_wav(1), 1.0)

    monkeypatch.setattr(provider, "_synthesize_once", flaky)
    assert provider.synthesize("<speak/>").duration == 1.0
    assert len(sleeps) == 2 and sleeps[1] > sleeps[0] >= 1.0


def test_azure_gives_up_after_bounded_retries(monkeypatch) -> None:
    provider = AzureSpeechProvider("k", "r", max_retries=2, sleep=lambda s: None)
    monkeypatch.setattr(provider, "_synthesize_once", lambda s: (_ for _ in ()).throw(TransientSpeechError("x")))
    with pytest.raises(SpeechError, match="after 3 attempts"):
        provider.synthesize("<speak/>")


def test_azure_does_not_retry_authentication(monkeypatch) -> None:
    calls = []

    def fail(ssml):  # type: ignore[no-untyped-def]
        calls.append(1)
        raise SpeechAuthenticationError("bad key")

    provider = AzureSpeechProvider("k", "r", sleep=lambda s: None)
    monkeypatch.setattr(provider, "_synthesize_once", fail)
    with pytest.raises(SpeechAuthenticationError):
        provider.synthesize("<speak/>")
    assert len(calls) == 1


def test_azure_requires_credentials() -> None:
    with pytest.raises(SpeechAuthenticationError, match="AZURE_SPEECH_KEY"):
        AzureSpeechProvider("", "westeurope")
