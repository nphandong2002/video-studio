"""Separate what a post *says* from the interface around it (name, time, tags, buttons).

Shared by the Threads / Facebook capturers and the OCR of screenshots, so the voice
reads only the caption / comment itself.
"""

from __future__ import annotations

import re

# "15/03/2026", "16/3", "2 giờ", "3 ngày trước", "hôm qua", "21:51", "2h", "3 tuần",
# "Thứ Tư, 18 Tháng 11, 2026 lúc 21:51", "5 hours ago", "Just now"
_TIME = re.compile(
    r"(\b\d{1,2}/\d{1,2}(/\d{2,4})?\b"
    r"|\b\d+\s*(giây|phút|giờ|ngày|tuần|tháng|năm)\b"
    r"|\b\d+\s*[smhdwy]\b"
    r"|\bhôm (qua|nay)\b|\bvừa xong\b|\bjust now\b|\byesterday\b"
    r"|\b\d+\s*(seconds?|minutes?|hours?|days?|weeks?|months?|years?)\s+ago\b"
    r"|\bTháng\s+\d{1,2}\b|\blúc\s+\d{1,2}:\d{2}\b|\b\d{1,2}:\d{2}\b)",
    re.IGNORECASE,
)
# Interface words that stand alone on a line.
UI_WORDS = frozenset(
    {
        "·", "•", "tác giả", "author", "dịch", "translate", "xem bản dịch", "see translation",
        "trả lời", "reply", "thích", "like", "phản hồi", "đã chỉnh sửa", "edited",
        "theo dõi", "follow", "đang theo dõi", "following", "xem thêm", "see more",
        "fan cứng", "top fan", "tác giả gốc đã thích",
    }
)  # fmt: skip
_HEADER_SCAN = 5  # name, verified mark, topic tag, "·", time
_MAX_HEADER_LINE = 60


_WORDS = re.compile(r"\w+", re.UNICODE)
_MAX_OTHER_WORDS = 3  # a name or "Thứ Tư" may sit next to the time; a sentence may not


def is_time_line(line: str) -> bool:
    """A short line that is (mostly) a timestamp, possibly with a name and "·".

    "nguyen.van.a · 3h", "16 giờ trước", "Thứ Tư, 18 Tháng 11, 2026 lúc 21:51" are;
    "Hôm nay sếp bắt tăng ca." is not (too many other words).
    """
    if len(line) > _MAX_HEADER_LINE or not _TIME.search(line):
        return False
    others = [w for w in _WORDS.findall(_TIME.sub(" ", line)) if not w.isdigit()]
    return len(others) <= _MAX_OTHER_WORDS


def is_ui_line(line: str) -> bool:
    return line.strip().casefold() in UI_WORDS


def strip_header(lines: list[str], author: str | None = None) -> list[str]:
    """Drop everything up to and including the timestamp at the top of a card.

    Threads shows ``author / [topic tag] / date`` before the text, Facebook
    ``name / time · privacy``; a screenshot read by OCR shows the same. When no
    timestamp is found, only a leading author line is removed.
    """
    for index, line in enumerate(lines[:_HEADER_SCAN]):
        if is_time_line(line):
            rest = lines[index + 1 :]
            # Facebook repeats the time ("16 giờ trước", the full date, "16 giờ", "·").
            while rest and (is_time_line(rest[0]) or is_ui_line(rest[0]) or len(rest[0]) <= 2):
                rest = rest[1:]
            return rest
    if author and lines and lines[0].strip() == author:
        return lines[1:]
    return lines


def caption_lines(raw: str, author: str | None = None) -> list[str]:
    """Lines of the caption / comment only: no header, interface words or footer times."""
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    lines = strip_header(lines, author)
    return [line for line in lines if not is_ui_line(line)]
