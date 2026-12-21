"""Load a script from .txt or .pdf, with honest warnings about bad extraction."""

from __future__ import annotations

import itertools
import os
import re
import shutil
import subprocess
import unicodedata

from .parse import shaped_lines

ENCODINGS = ("utf-8-sig", "utf-8", "cp1256", "cp1252", "latin-1")
PRESENTATION = re.compile(r"[\ufb50-\ufdff\ufe70-\ufeff]")
BIDI = dict.fromkeys(
    map(ord, "\u200b\u200c\u200d\u200e\u200f\u202a\u202b\u202c\u202d\u202e\ufeff\u2066\u2067\u2068\u2069"),
    None,
)
MARKS = re.compile(r"[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed\u0640]")
LETTERS = re.compile(r"[^0-9A-Za-z\u0621-\u064a\u0660-\u0669\u06a0-\u06ff]")
ALEF = "اأإآٱ"
# A word cannot start with these, so a text full of them is still in visual order.
NO_START = "ةى"


class LoadError(Exception):
    pass


def load_text_file(path: str):
    data = open(path, "rb").read()
    for encoding in ENCODINGS:
        try:
            return data.decode(encoding), encoding, []
        except UnicodeDecodeError:
            continue
    raise LoadError("مش قادر أقرا الملف، جرّب تحفظه UTF-8.")


def _pdftotext(path: str):
    """poppler's extractor, when the machine has it. Keeps the words apart."""
    exe = shutil.which("pdftotext")
    if not exe:
        return None
    try:
        done = subprocess.run([exe, path, "-"], capture_output=True, timeout=120)
    except Exception:  # noqa: BLE001
        return None
    if done.returncode != 0:
        return None
    try:
        return done.stdout.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _flat(text: str) -> str:
    """Letters and digits only: the extractors split the same word differently."""
    return LETTERS.sub("", MARKS.sub("", (text or "").translate(BIDI)))


def _visual_words(text: str) -> int:
    """How many words are still written the way the page draws them, not the way they read."""
    bad = 0
    for word in (text or "").split():
        word = MARKS.sub("", word.translate(BIDI)).strip("…")
        if len(word) < 2:
            continue
        if word[0] in NO_START:
            bad += 1
        elif word.endswith("لا") and len(word) > 3:
            bad += 1
    return bad


GHOST_LETTERS = str.maketrans({"\u06be": "\u0647", "\u06c0": "\u0647", "\u06d5": "\u0647",
                                "\u06cc": "\u064a", "\u06d2": "\u064a", "\u06a9": "\u0643"})


def _key_word(word: str) -> str:
    """One spelling for a word: presentation forms and letter variants folded."""
    word = unicodedata.normalize("NFKC", word or "").translate(GHOST_LETTERS)
    return LETTERS.sub("", MARKS.sub("", word.translate(BIDI)))


def _unvisual(token: str) -> str:
    """Read a word drawn in page order as the word it spells.

    Ghostscript hands back the glyphs in the order the page draws them and keeps a
    lam-alef ligature as one glyph, so reversing the glyphs (not the characters
    inside a glyph) gives the word back without the swapped pair.
    """
    glyphs = []
    for char in token:
        if glyphs and unicodedata.combining(char):
            glyphs[-1] += char
        else:
            glyphs.append(unicodedata.normalize("NFKC", char))
    return "".join(reversed(glyphs))


def _ghostscript_words(path: str):
    """The words of the page with their lam-alef ligatures intact, when gs is around."""
    exe = shutil.which("gs")
    if not exe:
        return set()
    try:
        done = subprocess.run(
            [exe, "-q", "-dNOPAUSE", "-dBATCH", "-sDEVICE=txtwrite", "-sOutputFile=-", path],
            capture_output=True, timeout=120,
        )
    except Exception:  # noqa: BLE001
        return set()
    if done.returncode != 0:
        return set()
    try:
        raw = done.stdout.decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return set()
    words = set()
    for token in raw.split():
        key = _key_word(_unvisual(token))
        if len(key) > 1:
            words.add(key)
    return words


# A word never holds these: the article's alef cannot come before its lam.
HAMZA_SAFE = (("األ", "الأ"), ("اإل", "الإ"), ("اآل", "الآ"))


def _repair_lam_alef(text: str, streams, words=None) -> str:
    """Put a lam-alef ligature back in reading order.

    A PDF can map the single ligature glyph to the pair in the order the page
    draws it, so «علاقتنا» arrives as «عالقتنا» and «الكلام» as «الكالم». The
    other extractor gives the same characters without that swap, so a word is
    only changed when the swapped form really appears there.
    """
    if not text:
        return text
    words = words or set()
    streams = streams or []

    def swap(word, spot):
        """Put the lam first, and a mark that sat on the alef after the lam."""
        letters = list(word)
        mark = ""
        if spot > 0 and unicodedata.combining(letters[spot - 1]):
            mark = letters.pop(spot - 1)
            spot -= 1
        letters[spot], letters[spot + 1] = letters[spot + 1], letters[spot]
        if mark:
            letters.insert(spot + 2, mark)
        return "".join(letters)

    def known(candidate):
        key = _key_word(candidate)
        if not key:
            return False
        if key in words:
            return True
        return any(key in stream for stream in streams)

    def fix(match):
        word = match.group(0)
        for wrong, right in HAMZA_SAFE:
            if wrong in word:
                word = word.replace(wrong, right)
        spots = [index for index in range(len(word) - 1) if word[index] in ALEF and word[index + 1] == "ل"]
        if not spots:
            return word
        for count in (1, 2):
            for combo in itertools.combinations(spots, count):
                if count == 1:
                    fixed = swap(word, combo[0])
                else:
                    fixed = word
                    for spot in sorted(combo, reverse=True):
                        fixed = swap(fixed, spot)
                if known(fixed):
                    return fixed
        return word

    return re.sub(r"\S+", fix, text)


COLONS = re.compile(r"[:：]")
DIGITS = "0-9\u0660-\u0669"
ARABIC = "\u0621-\u064a"
# A number and an Arabic word never belong to the same word, so a missing gap is a
# reordering artifact, not a spelling.
DIGIT_GAP = re.compile(rf"(?<=[{DIGITS}])(?=[{ARABIC}])|(?<=[{ARABIC}])(?=[{DIGITS}])")
SPACES = re.compile(r"[ \t]{2,}")
ARABIC_PUNCT = re.compile(r"[ \t]*([،؛؟])[ \t]*")
ARABIC_COLON = re.compile(r"([\u0621-\u064a])[ \t]*:[ \t]*")
LONG_ENOUGH = 30


def _rotate_reordered_lines(text: str):
    """Put a line back the way it reads when the PDF draws its name last.

    A writer such as LibreOffice can write the name and the speech as separate
    pieces of text, and the extractor then hands back the speech first and the
    name at the end: «تمام يا رامي، هنبدأ بإيه النهاردة؟ ):سارة(». When the piece
    before the last colon is a whole sentence and the piece after it is a word or
    two, the line is rotated back.
    """
    if not text:
        return text, 0
    lines = text.split("\n")
    out = []
    fixed = 0
    for line in lines:
        stripped = line.strip()
        spots = [match.start() for match in COLONS.finditer(stripped)]
        if not stripped or not spots or len(stripped[: spots[0]].strip()) <= LONG_ENOUGH:
            out.append(line)
            continue
        rotated = None
        for spot in reversed(spots):
            tail = stripped[spot + 1:].strip()
            head = stripped[:spot].strip()
            if not tail or len(tail) > 24 or len(tail.split()) > 3 or len(head) < LONG_ENOUGH:
                continue
            rotated = f"{tail}{stripped[spot]} {head}"
            break
        if rotated:
            out.append(rotated)
            fixed += 1
        else:
            out.append(line)
    return "\n".join(out), fixed


def _tidy(text: str) -> str:
    """Small spacing repairs: a glued number, a comma on the wrong side, runs of spaces."""
    text = DIGIT_GAP.sub(" ", text or "")
    text = ARABIC_PUNCT.sub(r"\1 ", text)
    text = ARABIC_COLON.sub(r"\1: ", text)
    text = SPACES.sub(" ", text)
    return "\n".join(line.rstrip() for line in text.split("\n"))


def load_pdf(path: str):
    notes = []
    candidates = []
    pypdf_error = None
    plain_text = ""
    PdfReader = None
    try:
        from pypdf import PdfReader
    except Exception as exc:  # noqa: BLE001
        pypdf_error = exc
    if PdfReader is not None:
        try:
            reader = PdfReader(path)
            plain_text = "\n".join((page.extract_text() or "") for page in reader.pages)
            candidates.append((shaped_lines(plain_text), _visual_words(plain_text), 1, "pypdf", plain_text))
            try:
                layout = "\n".join(
                    (page.extract_text(extraction_mode="layout") or "") for page in reader.pages
                )
            except Exception:  # noqa: BLE001
                layout = ""
            if layout.strip():
                candidates.append((shaped_lines(layout), _visual_words(layout), 2, "pypdf-layout", layout))
        except Exception as exc:  # noqa: BLE001
            pypdf_error = exc
    poppler_text = _pdftotext(path)
    if poppler_text:
        candidates.append((shaped_lines(poppler_text), _visual_words(poppler_text), 3, "pdftotext", poppler_text))
    if not candidates:
        raise LoadError(f"مش قادر أفتح الـ PDF: {pypdf_error}")
    # Most speaker lines first, then the fewest words still in drawing order,
    # then poppler, whose spacing is the most faithful.
    candidates.sort(key=lambda item: (item[0], -item[1], item[2]), reverse=True)
    score, visual, rank, extractor, text = candidates[0]
    text = unicodedata.normalize("NFKC", text).translate(BIDI)
    streams = []
    if plain_text:
        flat = _flat(plain_text)
        if flat:
            streams = [flat, flat[::-1]]
    suspect = any(wrong in text for wrong, _right in HAMZA_SAFE)
    ghost_words = _ghostscript_words(path)
    text = _repair_lam_alef(text, streams, ghost_words)
    if suspect and not ghost_words:
        notes.append(
            "الـ PDF ده بيطلع حروف اللام-ألف مقلوبة، ومحتاج ghostscript عشان تتصلح كلها. "
            "نزّله بالأمر: sudo apt install ghostscript"
        )
    text, rotated = _rotate_reordered_lines(text)
    text = _tidy(text)
    if extractor != "pdftotext":
        if poppler_text is None:
            notes.append(
                "مفيش pdftotext على الجهاز، فقريت الـ PDF بطريقة أضعف. "
                "لو النص طالع مش مظبوط نزّله بالأمر: sudo apt install poppler-utils"
            )
        else:
            notes.append("قريت الـ PDF بطريقة تانية لأن pdftotext طلّع الكلام مقلوب أو مبعزق في الملف ده.")
    if rotated:
        notes.append(
            f"عدّلت ترتيب {rotated} سطر لأن الـ PDF طلّع الاسم في آخر السطر بدل أوله. راجع النص قبل التسجيل."
        )
    letters = [char for char in text if not char.isspace()]
    if len(letters) < 40:
        notes.append("الـ PDF فيه نص قليل جدًا، غالبًا صورة ممسوحة. انسخ النص والصقه بدل كده.")
    elif PRESENTATION.search(text):
        notes.append("الـ PDF طالع بحروف عربية مش موصولة، الترتيب ممكن يبوظ. راجع النص قبل التسجيل.")
    return text, "pdf", notes


def load_any(path: str):
    extension = os.path.splitext(path)[1].lower()
    if extension == ".pdf":
        return load_pdf(path)
    if extension in (".txt", ".text", ".md", ".srt", ""):
        return load_text_file(path)
    raise LoadError(f"صيغة الملف مش مدعومة: {extension or 'بدون امتداد'}. txt أو pdf بس.")
