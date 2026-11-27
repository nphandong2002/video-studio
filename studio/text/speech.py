"""Turn post / comment text into something a Vietnamese voice reads well."""

from __future__ import annotations

import re
import unicodedata
from itertools import groupby

# Common chat shorthand -> words. Matched as whole words, case-insensitive.
SLANG: dict[str, str] = {
    "ko": "không",
    "k": "không",
    "kh": "không",
    "hok": "không",
    "khum": "không",
    "đc": "được",
    "dc": "được",
    "đk": "được",
    "mn": "mọi người",
    "mng": "mọi người",
    "cx": "cũng",
    "cg": "cũng",
    "vs": "với",
    "j": "gì",
    "z": "vậy",
    "v": "vậy",
    "ntn": "như thế nào",
    "bt": "bình thường",
    "bn": "bao nhiêu",
    "nma": "nhưng mà",
    "nhma": "nhưng mà",
    "trc": "trước",
    "ng": "người",
    "ngta": "người ta",
    "lm": "làm",
    "r": "rồi",
    "e": "em",
    "a": "anh",
    "t": "tao",
    "m": "mày",
    "ck": "chồng",
    "vk": "vợ",
    "ny": "người yêu",
    "bh": "bây giờ",
    "h": "giờ",
    "tl": "trả lời",
    "cmt": "bình luận",
    "ib": "nhắn tin",
    "sg": "Sài Gòn",
    "hn": "Hà Nội",
    "tp": "thành phố",
    "ok": "ô kê",
    "oke": "ô kê",
}
# Shorthand that is also a normal word in some contexts: only expanded when lower-case.
_CASE_SENSITIVE = {"a", "e", "m", "t", "v", "z", "h", "r", "j"}

_URL = re.compile(r"(https?://\S+|www\.\S+|\b[\w-]+(\.[\w-]+)+/\S*)", re.IGNORECASE)
_HANDLE = re.compile(r"(?<!\w)@[\w.]+")
_HASHTAG = re.compile(r"(?<!\w)#(\w+)")
_LAUGH = re.compile(r"(?<!\w)(=+\)+|:+\)+|:v|=\)+|haha+|hihi+|kkk+|hehe+)(?!\w)", re.IGNORECASE)
# Words not glued to an apostrophe: "t" in "Don't" is not shorthand for "tao".
_WORD = re.compile(r"(?<![\w'’])\w+(?![\w'’])", re.UNICODE)
# A line that is only a domain ("s.shopee.vn", "linktr.ee"): the start of a link
# preview card, whose title follows. Nothing from there on is part of the caption.
_DOMAIN_LINE = re.compile(r"^[\w-]+(\.[\w-]+)+/?$", re.IGNORECASE)


def without_link_cards(text: str) -> str:
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if _DOMAIN_LINE.match(line.strip()):
            return "\n".join(lines[:index])
    return text


def _base(char: str) -> str:
    return unicodedata.normalize("NFD", char)[0].lower()


def collapse_stretched(text: str) -> str:
    """ "quáaaa" -> "quá", "điiii" -> "đi": a run of three or more of the same letter
    (accents ignored) keeps only its first character. Doubled letters ("xoong") stay."""
    groups = groupby(text, key=lambda c: _base(c) if c.isalpha() else c)
    out = []
    for _, chars in groups:
        run = list(chars)
        out.append(run[0] if len(run) >= 3 and run[0].isalpha() else "".join(run))
    return "".join(out)


def _is_emoji_or_symbol(char: str) -> bool:
    category = unicodedata.category(char)
    return category in ("So", "Sk", "Cs", "Co") or char in "‍️"


def speech_text(text: str) -> str:
    """Readable sentence(s) for TTS; "" when nothing is left to read."""
    text = unicodedata.normalize("NFC", text or "")
    text = without_link_cards(text)
    text = _URL.sub(" ", text)
    text = _HANDLE.sub(" ", text)
    text = _HASHTAG.sub(r"\1", text)
    text = _LAUGH.sub(" ", text)
    text = "".join(" " if _is_emoji_or_symbol(ch) else ch for ch in text)
    text = collapse_stretched(text)

    def expand(match: re.Match[str]) -> str:
        word = match.group(0)
        key = word.lower()
        if key not in SLANG or (key in _CASE_SENSITIVE and word != key):
            return word
        return SLANG[key]

    text = _WORD.sub(expand, text)
    lines = [" ".join(line.split()) for line in text.splitlines()]
    sentences = []
    for line in lines:
        if not line:
            continue
        # A line break is a pause: end it with punctuation so the voice stops briefly.
        last = line.rstrip("\"'”’»)")[-1:] or line[-1]
        sentences.append(line if last in ".!?…,;:" else line + ".")
    return " ".join(sentences).strip()


def apply_dictionary(text: str, dictionary: dict[str, str] | None) -> str:
    """User pronunciation dictionary ("Từ điển"): whole words / phrases, any case."""
    if not dictionary:
        return text
    for source, target in sorted(dictionary.items(), key=lambda kv: -len(kv[0])):
        source = source.strip()
        if not source:
            continue
        pattern = re.compile(rf"(?<![\w]){re.escape(source)}(?![\w])", re.IGNORECASE)
        text = pattern.sub(target, text)
    return text


def spoken(text: str, dictionary: dict[str, str] | None = None) -> str:
    """What the voice reads for a box: dictionary first, then the normal clean-up."""
    return speech_text(apply_dictionary(text, dictionary))


_TRAILING_TAGS = re.compile(r"(\s*(?<!\w)#\w+)+\s*$", re.UNICODE)


def display_text(text: str) -> str:
    """Text shown on a box/card: no links, no trailing hashtag block, tidy blank lines."""
    text = unicodedata.normalize("NFC", text or "")
    text = without_link_cards(text)
    text = _URL.sub("", text)
    lines = [_TRAILING_TAGS.sub("", line).rstrip() for line in text.splitlines()]
    out: list[str] = []
    for line in lines:
        if not line.strip() and (not out or not out[-1].strip()):
            continue
        out.append(line)
    return "\n".join(out).strip()
