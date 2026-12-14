"""Narration → SSML conversion with XML-aware escaping and validation.

Narration is plain text that may contain a whitelisted set of inline SSML
elements. Text between elements is XML-escaped; supported elements are kept
verbatim; anything else is rejected. The resulting document is parsed with an
XML parser before it is ever sent to a speech service.
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Mapping
from xml.sax.saxutils import escape, quoteattr

from tutorial_generator.exceptions import SSMLError
from tutorial_generator.models import PronunciationEntry

__all__ = [
    "SUPPORTED_ELEMENTS",
    "SSML_NAMESPACE",
    "ProsodyOptions",
    "build_ssml",
    "normalize_fragment",
    "extract_bookmarks",
    "display_text",
    "validate_ssml_document",
]

SSML_NAMESPACE = "http://www.w3.org/2001/10/synthesis"
SUPPORTED_ELEMENTS = frozenset({"bookmark", "break", "prosody", "phoneme", "sub", "say-as", "emphasis", "lang", "p", "s"})
_EMPTY_ELEMENTS = frozenset({"bookmark", "break"})
_REQUIRED_ATTRIBUTES = {
    "bookmark": ("mark",),
    "phoneme": ("ph",),
    "sub": ("alias",),
    "say-as": ("interpret-as",),
    "lang": ("xml:lang",),
}
_BREAK_TIME = re.compile(r"^\d+(\.\d+)?(ms|s)$")
_BREAK_STRENGTH = {"none", "x-weak", "weak", "medium", "strong", "x-strong"}

_TAG = re.compile(r"<(/?)([A-Za-z][\w.:-]*)((?:\s+[^<>]*?)?)\s*(/?)>")
_ENTITY = re.compile(r"&(#\d+|#x[0-9A-Fa-f]+|amp|lt|gt|quot|apos);")
_WS = re.compile(r"\s+")


@dataclass(frozen=True)
class ProsodyOptions:
    rate: str | None = None
    pitch: str | None = None
    volume: str | None = None

    def attributes(self) -> list[tuple[str, str]]:
        attrs = []
        if self.rate and self.rate not in ("0%", "+0%", "default"):
            attrs.append(("rate", self.rate))
        if self.pitch and self.pitch not in ("0%", "+0%", "default"):
            attrs.append(("pitch", self.pitch))
        if self.volume and self.volume not in ("default",):
            attrs.append(("volume", self.volume))
        return attrs


def _escape_text(text: str) -> str:
    """Escape text but keep already-valid XML entities (``&amp;``, ``&#230;``)."""
    parts = []
    pos = 0
    for match in _ENTITY.finditer(text):
        parts.append(escape(text[pos : match.start()]))
        parts.append(match.group(0))
        pos = match.end()
    parts.append(escape(text[pos:]))
    return "".join(parts)


class _Pronouncer:
    def __init__(self, entries: Mapping[str, PronunciationEntry | str] | None) -> None:
        self.entries: dict[str, PronunciationEntry] = {}
        for word, entry in (entries or {}).items():
            self.entries[word] = entry if isinstance(entry, PronunciationEntry) else PronunciationEntry(alias=entry)
        sensitive = [w for w, e in self.entries.items() if e.case_sensitive]
        insensitive = [w for w, e in self.entries.items() if not e.case_sensitive]
        self._lookup_ci = {w.lower(): w for w in insensitive}
        self.pattern_cs = self._compile(sensitive, 0)
        self.pattern_ci = self._compile(insensitive, re.IGNORECASE)

    @staticmethod
    def _compile(words: list[str], flags: int) -> re.Pattern[str] | None:
        if not words:
            return None
        alternatives = "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
        return re.compile(rf"(?<![\w-])(?:{alternatives})(?![\w-])", flags)

    def _element(self, matched: str, entry: PronunciationEntry) -> str:
        if entry.alias:
            return f"<sub alias={quoteattr(entry.alias)}>{_escape_text(matched)}</sub>"
        return (
            f"<phoneme alphabet={quoteattr(entry.alphabet)} ph={quoteattr(entry.phoneme or '')}>"
            f"{_escape_text(matched)}</phoneme>"
        )

    def apply(self, text: str) -> str:
        """Escape ``text`` and wrap dictionary words in sub/phoneme elements."""
        if not self.entries:
            return _escape_text(text)
        spans: list[tuple[int, int, PronunciationEntry]] = []
        if self.pattern_cs:
            spans += [(m.start(), m.end(), self.entries[m.group(0)]) for m in self.pattern_cs.finditer(text)]
        if self.pattern_ci:
            for m in self.pattern_ci.finditer(text):
                if not any(s <= m.start() < e for s, e, _ in spans):
                    spans.append((m.start(), m.end(), self.entries[self._lookup_ci[m.group(0).lower()]]))
        spans.sort(key=lambda s: s[0])
        out, pos = [], 0
        for start, end, entry in spans:
            if start < pos:
                continue
            out.append(_escape_text(text[pos:start]))
            out.append(self._element(text[start:end], entry))
            pos = end
        out.append(_escape_text(text[pos:]))
        return "".join(out)


def normalize_fragment(
    narration: str, pronunciations: Mapping[str, PronunciationEntry | str] | None = None
) -> str:
    """Convert narration into a well-formed SSML fragment (without the <speak> wrapper)."""
    text = _WS.sub(" ", narration).strip()
    pronouncer = _Pronouncer(pronunciations)
    out: list[str] = []
    protected = 0  # inside <sub>/<phoneme>/<say-as>: no dictionary replacements
    pos = 0
    for match in _TAG.finditer(text):
        closing, name, _attrs, self_closing = match.groups()
        if name not in SUPPORTED_ELEMENTS:
            raise SSMLError(
                f"unsupported SSML element <{name}> in narration",
                hint=f"Supported inline elements: {', '.join(sorted(SUPPORTED_ELEMENTS))}. "
                "Write a literal '<' as '&lt;'.",
            )
        segment = text[pos : match.start()]
        out.append(pronouncer.apply(segment) if protected == 0 else _escape_text(segment))
        out.append(match.group(0))
        if name in ("sub", "phoneme", "say-as") and not self_closing:
            protected += -1 if closing else 1
        pos = match.end()
    tail = text[pos:]
    out.append(pronouncer.apply(tail) if protected == 0 else _escape_text(tail))
    fragment = "".join(out)
    _validate_fragment(fragment)
    return fragment


def _parse_fragment(fragment: str) -> ET.Element:
    wrapped = f'<speak xmlns="{SSML_NAMESPACE}">{fragment}</speak>'
    try:
        return ET.fromstring(wrapped)
    except ET.ParseError as exc:
        raise SSMLError(f"malformed SSML in narration: {exc}") from exc


def _local(tag: str) -> str:
    return tag.split("}", 1)[1] if "}" in tag else tag


def _validate_fragment(fragment: str) -> None:
    root = _parse_fragment(fragment)
    for element in root.iter():
        if element is root:
            continue
        name = _local(element.tag)
        if name not in SUPPORTED_ELEMENTS:
            raise SSMLError(f"unsupported SSML element <{name}>")
        attrib = {(_local(k) if not k.startswith("{http://www.w3.org/XML") else "xml:" + _local(k)): v
                  for k, v in element.attrib.items()}
        for required in _REQUIRED_ATTRIBUTES.get(name, ()):
            if not attrib.get(required):
                raise SSMLError(f"<{name}> requires the attribute '{required}'")
        if name in _EMPTY_ELEMENTS and (len(element) or (element.text or "").strip()):
            raise SSMLError(f"<{name}> must be empty (use <{name} .../>)")
        if name == "break":
            if "time" in attrib and not _BREAK_TIME.match(attrib["time"]):
                raise SSMLError(f"invalid break time '{attrib['time']}' (use e.g. '500ms' or '1.5s')")
            if "strength" in attrib and attrib["strength"] not in _BREAK_STRENGTH:
                raise SSMLError(f"invalid break strength '{attrib['strength']}'")
        if name == "bookmark" and not re.match(r"^[A-Za-z_][A-Za-z0-9_.-]*$", attrib["mark"]):
            raise SSMLError(f"invalid bookmark name '{attrib['mark']}'")


def extract_bookmarks(narration: str) -> list[str]:
    """Bookmark names in document order (duplicates preserved so callers can detect them)."""
    fragment = normalize_fragment(narration)
    root = _parse_fragment(fragment)
    return [el.attrib["mark"] for el in root.iter(f"{{{SSML_NAMESPACE}}}bookmark")]


def display_text(narration: str) -> str:
    """Text as it should appear in subtitles: tags removed, written forms kept."""
    without_tags = _TAG.sub(lambda m: " " if m.group(2) in ("break", "p", "s") else "", narration)
    return _WS.sub(" ", html.unescape(without_tags)).strip()


def build_ssml(
    narration: str,
    *,
    voice: str,
    language: str,
    prosody: ProsodyOptions | None = None,
    pronunciations: Mapping[str, PronunciationEntry | str] | None = None,
) -> str:
    """Build a complete, validated SSML document for one narration segment."""
    if not narration or not narration.strip():
        raise SSMLError("narration is empty")
    fragment = normalize_fragment(narration, pronunciations)
    attrs = (prosody or ProsodyOptions()).attributes()
    if attrs:
        attr_text = " ".join(f"{k}={quoteattr(v)}" for k, v in attrs)
        body = f"    <prosody {attr_text}>\n      {fragment}\n    </prosody>"
    else:
        body = f"    {fragment}"
    document = (
        f'<speak version="1.0" xmlns="{SSML_NAMESPACE}" xml:lang={quoteattr(language)}>\n'
        f"  <voice name={quoteattr(voice)}>\n"
        f"{body}\n"
        f"  </voice>\n"
        f"</speak>"
    )
    validate_ssml_document(document)
    return document


def validate_ssml_document(document: str) -> ET.Element:
    try:
        root = ET.fromstring(document)
    except ET.ParseError as exc:
        raise SSMLError(f"generated SSML is malformed: {exc}") from exc
    if _local(root.tag) != "speak":
        raise SSMLError("SSML root element must be <speak>")
    return root
