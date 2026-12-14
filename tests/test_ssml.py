from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest

from tutorial_generator.exceptions import SSMLError
from tutorial_generator.models import PronunciationEntry
from tutorial_generator.speech.ssml import (
    ProsodyOptions,
    build_ssml,
    display_text,
    extract_bookmarks,
    normalize_fragment,
)

NS = "{http://www.w3.org/2001/10/synthesis}"


def test_wraps_narration_in_speak_voice_prosody() -> None:
    ssml = build_ssml('Klik på knappen Ny sag. <bookmark mark="click"/>', voice="da-DK-ChristelNeural",
                      language="da-DK", prosody=ProsodyOptions(rate="-10%"))
    root = ET.fromstring(ssml)
    assert root.tag == f"{NS}speak"
    assert root.attrib["{http://www.w3.org/XML/1998/namespace}lang"] == "da-DK"
    voice = root.find(f"{NS}voice")
    assert voice is not None and voice.attrib["name"] == "da-DK-ChristelNeural"
    prosody = voice.find(f"{NS}prosody")
    assert prosody is not None and prosody.attrib == {"rate": "-10%"}
    assert prosody.find(f"{NS}bookmark").attrib["mark"] == "click"
    assert "Klik på knappen Ny sag." in prosody.text


def test_default_prosody_is_omitted() -> None:
    ssml = build_ssml("Hej", voice="v", language="da-DK", prosody=ProsodyOptions(rate="0%", pitch="0%"))
    assert "<prosody" not in ssml


def test_text_is_escaped_but_supported_elements_kept() -> None:
    fragment = normalize_fragment('A & B < C > D <break time="500ms"/> &amp; E')
    assert fragment == 'A &amp; B &lt; C &gt; D <break time="500ms"/> &amp; E'


def test_all_supported_inline_elements() -> None:
    text = ('<prosody rate="slow">Langsomt</prosody> <say-as interpret-as="date">2026-12-14</say-as> '
            '<phoneme alphabet="ipa" ph="ˈɛsdeː">ESDH</phoneme> <sub alias="Open Case">OpenCase</sub> '
            '<emphasis>vigtigt</emphasis> <break strength="strong"/>')
    build_ssml(text, voice="v", language="da-DK")


@pytest.mark.parametrize(
    ("narration", "message"),
    [
        ("Hej <script>x</script>", "unsupported SSML element <script>"),
        ("Hej <prosody rate='slow'>uden slut", "malformed"),
        ('Hej <bookmark name="x"/>', "requires the attribute 'mark'"),
        ('Hej <break time="lang"/>', "invalid break time"),
        ('Hej <bookmark mark="1bad"/>', "invalid bookmark name"),
        ("   ", "narration is empty"),
    ],
)
def test_invalid_ssml_is_rejected(narration: str, message: str) -> None:
    with pytest.raises(SSMLError, match=message):
        build_ssml(narration, voice="v", language="da-DK")


def test_pronunciation_dictionary() -> None:
    entries = {
        "OpenCase": "Open Case",
        "KLE": PronunciationEntry(phoneme="kʰɑːleːeː"),
        "esdh": PronunciationEntry(alias="E S D H", case_sensitive=False),
    }
    fragment = normalize_fragment("OpenCase bruger KLE og ESDH. OpenCases", entries)
    assert '<sub alias="Open Case">OpenCase</sub>' in fragment
    assert '<phoneme alphabet="ipa" ph="kʰɑːleːeː">KLE</phoneme>' in fragment
    assert '<sub alias="E S D H">ESDH</sub>' in fragment
    assert fragment.endswith("OpenCases")  # whole words only


def test_no_dictionary_replacement_inside_existing_sub() -> None:
    fragment = normalize_fragment('<sub alias="Åben Sag">OpenCase</sub> og OpenCase', {"OpenCase": "Open Case"})
    assert fragment == '<sub alias="Åben Sag">OpenCase</sub> og <sub alias="Open Case">OpenCase</sub>'


def test_extract_bookmarks_in_order_with_duplicates() -> None:
    assert extract_bookmarks('a <bookmark mark="x"/> b <bookmark mark="y"/> <bookmark mark="x"/>') == ["x", "y", "x"]


def test_display_text_keeps_written_form() -> None:
    narration = 'Klik på <sub alias="Open Case">OpenCase</sub>.<break time="1s"/>Næste  &amp; sidste'
    assert display_text(narration) == "Klik på OpenCase. Næste & sidste"


def test_whitespace_from_folded_yaml_is_collapsed() -> None:
    assert normalize_fragment("Velkommen til\n   OpenCase.\n") == "Velkommen til OpenCase."
