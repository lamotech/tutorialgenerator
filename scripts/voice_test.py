"""Listen to Azure AI Speech voices with the same SSML, pronunciations and audio format
as TutorialGenerator uses for narration.

Examples (from the project root, with AZURE_SPEECH_KEY / AZURE_SPEECH_REGION in .env):

    .venv\\Scripts\\python scripts\\voice_test.py --list
    .venv\\Scripts\\python scripts\\voice_test.py
    .venv\\Scripts\\python scripts\\voice_test.py --voice da-DK-JeppeNeural --rate -10% --rate 0%
    .venv\\Scripts\\python scripts\\voice_test.py --text "Klik på knappen <break time='300ms'/> Opret."
    .venv\\Scripts\\python scripts\\voice_test.py --tutorial tutorials\\opencase\\01-overview.yaml --step introduction

Every combination of --voice x --rate x --pitch is synthesized, checked for bookmark and
word-timing support (needed for click timing and subtitles), saved as a WAV file under
output/voice-test/<timestamp>/ and played in turn. Nothing is cached; each run calls Azure
(one request per combination, billed as normal Azure Speech usage).
"""

from __future__ import annotations

import argparse
import itertools
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from tutorial_generator import find_project_root
from tutorial_generator.config import load_tutorial, load_yaml
from tutorial_generator.exceptions import TutorialGeneratorError
from tutorial_generator.models import Settings
from tutorial_generator.speech.azure import AzureSpeechProvider
from tutorial_generator.speech.ssml import ProsodyOptions, build_ssml
from tutorial_generator.utils.environment import load_environment

DEFAULT_TEXT = (
    "Velkommen til OpenCase. I denne video viser vi, hvordan du opretter en ny sag i ESDH-systemet. "
    "Klik på knappen <bookmark mark=\"klik\"/> Ny sag, og vælg derefter sagstypen. Blåbærgrød og rødgrød med fløde."
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--list", action="store_true", help="List the available voices for the language and exit.")
    parser.add_argument("--language", help="Voice language, e.g. da-DK (default: from the profile).")
    parser.add_argument("--voice", action="append",
                        help="Voice to test (repeatable). Default: every voice available for the language.")
    parser.add_argument("--rate", action="append", help="Speaking rate, e.g. -10%% (repeatable). Default: profile.")
    parser.add_argument("--pitch", action="append", help="Pitch, e.g. +5%% or -2st (repeatable). Default: profile.")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--text", help="Narration text; SSML tags such as <break/> are allowed.")
    source.add_argument("--tutorial", type=Path, help="Take the narration from this tutorial (and its settings).")
    parser.add_argument("--step", help="Step id in --tutorial (default: the first step with narration).")
    parser.add_argument("--profile", default="default", help="Profile name for pronunciations and defaults.")
    parser.add_argument("--no-play", action="store_true", help="Only save the WAV files.")
    parser.add_argument("--output", type=Path, help="Output folder (default: output/voice-test/<timestamp>).")
    # Let "--rate -10%" work: argparse would otherwise read "-10%" as an option.
    argv, items = [], iter(sys.argv[1:])
    for item in items:
        if item in ("--rate", "--pitch"):
            argv.append(f"{item}={next(items, '')}")
        else:
            argv.append(item)
    return parser.parse_args(argv)


def load_settings(args: argparse.Namespace, root: Path) -> tuple[Settings, str]:
    """Return the effective settings and the narration text to synthesize."""
    if args.tutorial:
        resolved = load_tutorial(args.tutorial, root)
        steps = [s for s in resolved.tutorial.steps if s.narration]
        if args.step:
            steps = [s for s in steps if s.id == args.step]
            if not steps:
                raise SystemExit(f"step '{args.step}' not found (or has no narration) in {args.tutorial}")
        if not steps:
            raise SystemExit(f"{args.tutorial} has no step with narration")
        return resolved.settings, steps[0].narration or ""
    profile = Path(args.profile)
    if not profile.suffix:
        profile = root / "profiles" / f"{args.profile}.yaml"
    settings = Settings.model_validate(load_yaml(profile)) if profile.is_file() else Settings()
    return settings, args.text or DEFAULT_TEXT


def voices_for(provider: AzureSpeechProvider, language: str) -> list:
    import azure.cognitiveservices.speech as sdk

    synthesizer = sdk.SpeechSynthesizer(speech_config=provider._speech_config(), audio_config=None)
    result = synthesizer.get_voices_async(language).get()
    if result.reason != sdk.ResultReason.VoicesListRetrieved:
        raise SystemExit(f"Azure voice list request failed: {result.error_details}")
    return sorted(result.voices, key=lambda v: v.short_name)


def safe_name(*parts: str) -> str:
    return "_".join(re.sub(r"[^\w.+-]", "", p.replace("%", "pct")) for p in parts if p)


def play(path: Path) -> None:
    import winsound

    winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_NODEFAULT)  # blocks until done


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")  # æøå in Windows consoles
    args = parse_args()
    root = find_project_root()
    load_environment(root)
    settings, narration = load_settings(args, root)
    language = args.language or settings.language
    provider = AzureSpeechProvider(
        os.environ.get("AZURE_SPEECH_KEY", ""), os.environ.get("AZURE_SPEECH_REGION", ""),
        sample_rate=settings.speech.sample_rate, max_retries=settings.speech.max_retries,
        retry_base_delay=settings.speech.retry_base_delay, timeout=settings.speech.timeout,
    )

    available = voices_for(provider, language)
    if args.list:
        print(f"{len(available)} voices for {language} (region {provider.region}):")
        for v in available:
            gender = str(v.gender).split(".")[-1]
            styles = f"  styles: {', '.join(v.style_list)}" if [s for s in v.style_list if s] else ""
            print(f"  {v.short_name:32s} {gender:8s} {v.local_name}{styles}")
        return 0

    voices = args.voice or [v.short_name for v in available]
    if not voices:
        raise SystemExit(f"no voices available for {language}; try --list or --language")
    rates = args.rate or [settings.speech.rate]
    pitches = args.pitch or [settings.speech.pitch]
    out_dir = args.output or root / "output" / "voice-test" / datetime.now().strftime("%Y-%m-%d_%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"Text: {narration.strip()}")
    print(f"Pronunciations: {', '.join(settings.speech.pronunciations) or 'none'}")
    print(f"Saving to {out_dir}\n")
    combos = list(itertools.product(voices, rates, pitches))
    for number, (voice, rate, pitch) in enumerate(combos, 1):
        label = f"{voice}  rate {rate}  pitch {pitch}"
        try:
            ssml = build_ssml(narration, voice=voice, language=language,
                              prosody=ProsodyOptions(rate=rate, pitch=pitch, volume=settings.speech.volume),
                              pronunciations=settings.speech.pronunciations)
            started = time.monotonic()
            result = provider.synthesize(ssml)
        except TutorialGeneratorError as exc:
            print(f"[{number}/{len(combos)}] {label}: FAILED - {exc}")
            continue
        path = out_dir / f"{number:02d}_{safe_name(voice, 'rate' + rate, 'pitch' + pitch)}.wav"
        path.write_bytes(result.audio)
        print(f"[{number}/{len(combos)}] {label}: {result.duration:.1f}s audio "
              f"(synthesized in {time.monotonic() - started:.1f}s) -> {path.name}")
        expected = re.findall(r'<bookmark\s+mark=["\']([^"\']+)', narration)
        missing = [b for b in expected if b not in result.bookmarks]
        timing = ", ".join(f"{k} at {v:.2f}s" for k, v in result.bookmarks.items())
        print(f"      bookmarks: {timing or 'none'}; word timings: {len(result.words)}")
        if missing or not result.words:
            print("      WARNING: this voice does not report "
                  + ("bookmarks" if missing else "word timings")
                  + (" - tutorials with bookmark-timed actions fail with it" if missing
                     else " - subtitle timing is estimated (spread evenly over the sentence)"))
        if not args.no_play:
            play(path)
            time.sleep(0.4)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except TutorialGeneratorError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(getattr(exc, "exit_code", 1))
