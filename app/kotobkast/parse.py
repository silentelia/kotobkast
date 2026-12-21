"""Parse a "Name: text" script into speaker turns.

Rules
-----
* A line is a new turn when it starts with a name followed by a colon
  (either ":" or the fullwidth "：").
* A line without a colon continues the previous turn (this is what wrapped
  lines pasted from a PDF look like).
* A blank line is a paragraph break: it becomes a pause inside the current turn.
* Names are matched against the selected voices through the alias table, so
  "ساره", "Sara" and "Sarah" all reach the same backend voice. Quote marks and
  brackets stuck to a name by PDF extraction ("«رامي«", "(رامي)", "\"Ramy\"")
  are stripped before matching.
* A line with a colon whose text before the colon runs long and ends in a
  short tail is reported as a reordered PDF line, not as a typo.
* A document whose names only resolve when read back to front is reported as
  reversed text once, instead of one "unknown name" per line.
* An unknown name, a voice that was not picked, or text before the first
  speaker line blocks generation. Nothing is synthesized until those are
  resolved. A script with more than four different speakers is reported once,
  plainly, instead of once per line.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Dict, List, Optional

ALIAS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "aliases.json")

_BIDI = dict.fromkeys(
    map(ord, "\u200b\u200c\u200d\u200e\u200f\u202a\u202b\u202c\u202d\u202e\ufeff\u2066\u2067\u2068\u2069"),
    None,
)
_DIAC = re.compile(r"[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed\u0640]")
LINE_RE = re.compile(r"^\s*(?P<name>[^:：]{1,40}?)\s*[:：]\s*(?P<text>.*)$")
COLON_RE = re.compile(r"[:：]")

# Punctuation and quote marks PDF extraction likes to glue to a name.
EDGE_CHARS = "\"'«»\u201c\u201d\u2018\u2019()[]{}<>.,;:!?\u060c\u061b-\u2013\u2014_*\u2026/\\|=+~^"
REORDER_MIN = 30

MAX_SPEAKERS = 4

BLOCKING = ("unknown_name", "third_voice", "no_speaker", "reordered", "reversed", "too_many")


_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def clean_name(value: str) -> str:
    value = unicodedata.normalize("NFC", value or "").translate(_BIDI).translate(_DIGITS)
    value = _DIAC.sub("", value)
    previous = None
    while previous != value:
        previous = value
        value = value.strip().strip(EDGE_CHARS).strip()
    return value


_PAIRS = (("«", "»"), ("\u201c", "\u201d"), ("\u2039", "\u203a"), ("(", ")"), ("[", "]"))


def clean_text(value: str) -> str:
    """Trim quote marks and brackets an extractor left hanging on one side.

    A balanced pair inside the line is left alone; an odd one at the edge is
    extraction noise, not something the speaker says.
    """
    value = value.strip()
    for left, right in _PAIRS:
        if value.count(left) != value.count(right):
            value = value.strip(left + right).strip()
    return value


def looks_reordered(prefix: str, tail: str, resolver: "Resolver") -> bool:
    """True when a line reads like a PDF put the name after the text.

    A real name is short, so a long stretch of text before the colon followed
    by a couple of words after it is a reordered line, not a typo.
    """
    cleaned = clean_name(prefix)
    if len(cleaned) < REORDER_MIN:
        return False
    if resolver.resolve(prefix) is not None:
        return False
    tail_clean = clean_name(tail)
    words = tail_clean.split()
    return 0 < len(words) <= 4 and len(tail_clean) <= 24


def ar_key(value: str) -> str:
    value = clean_name(value).casefold()
    value = re.sub(r"[أإآٱ]", "ا", value)
    value = value.replace("ى", "ي").replace("ة", "ه")
    return re.sub(r"\s+", " ", value).strip()


def lat_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", clean_name(value).casefold())


def load_families(path: str = ALIAS_PATH) -> List[dict]:
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)["voices"]


@dataclass
class Turn:
    speaker: str
    text: str
    line: int


@dataclass
class Issue:
    line: int
    kind: str
    detail: str
    suggestion: Optional[str] = None


@dataclass
class ParseResult:
    turns: List[Turn] = field(default_factory=list)
    issues: List[Issue] = field(default_factory=list)
    counts: Dict[str, int] = field(default_factory=dict)
    continuations: int = 0

    @property
    def blocked(self) -> bool:
        return any(issue.kind in BLOCKING for issue in self.issues)

    @property
    def chars(self) -> int:
        return sum(len(turn.text) for turn in self.turns)

    def summary_ar(self, display=None) -> str:
        if not self.turns:
            return "مفيش سطور بالشكل الصح (اسم: الكلام)"
        parts = [f"{len(self.turns)} سطر"]
        for name, count in self.counts.items():
            parts.append(f"{display(name) if display else name} {count}")
        if self.continuations:
            parts.append(f"{self.continuations} سطر مكمّل")
        if self.issues:
            parts.append(f"{len(self.issues)} مشكلة")
        return " · ".join(parts)


class Resolver:
    """Maps any spelling a writer may use to the exact backend speaker name."""

    def __init__(self, speaker_names: List[str], families: Optional[List[dict]] = None):
        self.families = families if families is not None else load_families()
        self.names = list(speaker_names)
        self.family_by_name: Dict[str, Optional[dict]] = {}
        self.lookup: Dict[str, str] = {}
        for name in self.names:
            family = self._family_for(name)
            self.family_by_name[name] = family
            keys = {lat_key(name), ar_key(name)}
            if family:
                keys |= {lat_key(item) for item in family.get("names", [])}
                keys |= {lat_key(item) for item in family.get("aliases", [])}
                keys |= {ar_key(item) for item in family.get("aliases", [])}
                keys.add(ar_key(family.get("arabic", "")))
            for key in keys:
                if key:
                    self.lookup.setdefault(key, name)

    def _family_for(self, name: str) -> Optional[dict]:
        name_lat, name_ar = lat_key(name), ar_key(name)
        for family in self.families:
            candidates = [lat_key(item) for item in family.get("names", [])]
            candidates += [lat_key(item) for item in family.get("aliases", [])]
            if name_lat and name_lat in candidates:
                return family
            arabic = [ar_key(family.get("arabic", ""))] + [ar_key(a) for a in family.get("aliases", [])]
            if name_ar and name_ar in arabic:
                return family
        return None

    def display_ar(self, name: str) -> str:
        family = self.family_by_name.get(name)
        return family.get("arabic", name) if family else name

    def gender(self, name: str) -> str:
        family = self.family_by_name.get(name)
        return family.get("gender", "") if family else ""

    def resolve(self, raw: str) -> Optional[str]:
        for key in (lat_key(raw), ar_key(raw)):
            if key and key in self.lookup:
                return self.lookup[key]
        return None

    def suggest(self, raw: str) -> Optional[str]:
        query = lat_key(raw) or ar_key(raw)
        if not query:
            return None
        matches = difflib.get_close_matches(query, list(self.lookup.keys()), n=1, cutoff=0.6)
        return self.lookup[matches[0]] if matches else None


def shaped_lines(text: str) -> int:
    """How many lines of extracted text look like a speaker line.

    Used to choose between two PDF extractors: the one that gives more
    one-word names before a colon is the one whose word order survived.
    """
    count = 0
    for line in (text or "").splitlines():
        match = LINE_RE.match(line.translate(_BIDI))
        if match and len(clean_name(match.group("name")).split()) == 1 and match.group("text").strip():
            count += 1
    return count


def reversed_name(value: str, resolver: "Resolver") -> Optional[str]:
    """The voice this text reaches once its letters are read back to front.

    A PDF whose Arabic extracts in the wrong direction turns "سارة" into
    "ةراس"; if that reversed form is a real voice, the line is reversed text,
    not a misspelled name.
    """
    cleaned = clean_name(value)
    if len(cleaned) < 2:
        return None
    return resolver.resolve(cleaned[::-1])


def parse_script(text: str, resolver: Resolver, selected: List[str]) -> ParseResult:
    result = ParseResult()
    current: Optional[Turn] = None
    blank_pending = False
    reversed_lines: List[int] = []
    unknown_lines: List[int] = []
    seen_names: List[str] = []
    for number, raw_line in enumerate((text or "").splitlines(), start=1):
        line = raw_line.translate(_BIDI)
        if not line.strip():
            blank_pending = current is not None
            continue
        match = LINE_RE.match(line)
        if match:
            raw_name = match.group("name")
            spoken = clean_text(match.group("text"))
            name = resolver.resolve(raw_name)
            if name is None and looks_reordered(raw_name, spoken, resolver):
                result.issues.append(Issue(number, "reordered", line.strip()[:70]))
                current = None
                continue
            if name is None:
                result.issues.append(
                    Issue(number, "unknown_name", clean_name(raw_name), resolver.suggest(raw_name))
                )
                unknown_lines.append(number)
                if reversed_name(raw_name, resolver) or reversed_name(spoken[:40], resolver):
                    reversed_lines.append(number)
                current = None
            elif name not in selected:
                result.issues.append(
                    Issue(
                        number,
                        "third_voice",
                        f"{clean_name(raw_name)} مش من الأصوات المختارة",
                        resolver.display_ar(selected[0]) if selected else None,
                    )
                )
                if name not in seen_names:
                    seen_names.append(name)
                current = None
            elif not spoken:
                result.issues.append(Issue(number, "empty_text", clean_name(raw_name)))
                current = None
            else:
                if name not in seen_names:
                    seen_names.append(name)
                current = Turn(name, spoken, number)
                result.turns.append(current)
                result.counts[name] = result.counts.get(name, 0) + 1
                blank_pending = False
            continue
        colon = COLON_RE.search(line)
        if colon and looks_reordered(line[: colon.start()], line[colon.end():], resolver):
            result.issues.append(Issue(number, "reordered", line.strip()[:70]))
            current = None
            continue
        if current is None:
            result.issues.append(Issue(number, "no_speaker", line.strip()[:60]))
            continue
        prefix = "\n\n" if blank_pending else "\n"
        current.text = current.text + prefix + clean_text(line)
        result.continuations += 1
        blank_pending = False
    if len(seen_names) > MAX_SPEAKERS:
        # One clear sentence beats a "not selected" line for every turn.
        result.issues = [issue for issue in result.issues if issue.kind != "third_voice"]
        result.issues.insert(0, Issue(1, "too_many", str(len(seen_names))))
    if reversed_lines and len(reversed_lines) >= max(2, int(0.6 * max(len(unknown_lines), 1))):
        bad = set(reversed_lines)
        result.issues = [
            issue for issue in result.issues if not (issue.kind == "unknown_name" and issue.line in bad)
        ]
        result.issues.insert(0, Issue(reversed_lines[0], "reversed", str(len(reversed_lines))))
    return result
