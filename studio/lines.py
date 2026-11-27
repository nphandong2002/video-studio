"""Line-by-line reveal of a post's picture (chat screenshots, comment screenshots...).

A box with ``reveal`` on is shown in steps: first the header + caption, then its picture
is uncovered from the top down to ``steps[i].y`` (0-1 of the picture height) while the
voice reads ``steps[i].text``.

The picture is analysed without any model:
- *blocks*: runs of rows separated by rows of one flat colour (the chat background, even
  a gradient) -> one block per bubble / comment;
- inside a block: the avatar (small, square, at a side), the bubble (its fill colour) and
  the *text lines* (rows whose pixels differ from the fill) -> cropped for VietOCR;
- the *side* of the bubble (left / right / centre) tells who is speaking in a chat;
- in a comment screenshot the first line of a block with an avatar is the user name
  (+ time), kept apart from what is read.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

MAX_STEPS = 14


@dataclass
class TextLine:
    box: tuple[int, int, int, int]  # x0, y0, x1, y1 in the picture
    text: str = ""


@dataclass
class Block:
    top: int
    bottom: int
    side: str = "center"  # left / right / center
    avatar: bool = False
    picture: bool = False  # a photo inside the chat: nothing to read
    plain: bool = False  # text straight on the background (comments), not in a bubble
    left: int = 0  # x where its text starts
    lines: list[TextLine] = field(default_factory=list)
    user: str = ""
    text: str = ""


# ---- blocks ------------------------------------------------------------------------------


def _gray(path: Path) -> np.ndarray:
    with Image.open(path) as picture:
        return np.asarray(picture.convert("L"), dtype=np.int16)


def _bands(gray: np.ndarray, max_steps: int) -> list[list[int]]:
    height, width = gray.shape
    margin = max(1, width // 20)
    # Rows narrowed to 160 columns (every row kept: gaps between bubbles are 2-3 px).
    step = max(1, (width - 2 * margin) // 160)
    rows = gray[:, margin : width - margin : step].astype(np.float32)
    spread = np.abs(rows - rows.mean(axis=1, keepdims=True)).mean(axis=1)
    empty = spread < 3.0
    bands: list[list[int]] = []
    start = None
    for y, is_empty in enumerate([*empty.tolist(), True]):
        if not is_empty and start is None:
            start = y
        elif is_empty and start is not None:
            bands.append([start, y])
            start = None
    if not bands:
        return []
    # A block thinner than ~1.5% of the picture (JPEG noise, a lone dot) joins the one above.
    min_size = max(2, round(height * 0.015))
    merged: list[list[int]] = []
    for begin, end in bands:
        if merged and end - begin < min_size:
            merged[-1][1] = end
        else:
            merged.append([begin, end])
    if len(merged) > 1 and merged[0][1] - merged[0][0] < min_size:
        merged[1][0] = merged[0][0]
        del merged[0]
    while len(merged) > max_steps:  # join the two closest blocks
        gaps = [merged[i + 1][0] - merged[i][1] for i in range(len(merged) - 1)]
        i = gaps.index(min(gaps))
        merged[i][1] = merged[i + 1][1]
        del merged[i + 1]
    return merged


def _cuts(bands: list[list[int]], height: int) -> list[float]:
    cuts = []
    for index, (_, end) in enumerate(bands):
        if index + 1 < len(bands):
            cut = (end + bands[index + 1][0]) / 2  # middle of the gap below
        else:
            # Just below the last content: empty space under the chat is never shown.
            cut = min(height, end + max(6, round(height * 0.02)))
        cuts.append(round(min(1.0, cut / height), 4))
    return cuts


def detect_cuts(path: Path, *, max_steps: int = MAX_STEPS) -> list[float]:
    """Cut positions (0-1) below each block of content of the picture; the last one is
    just under the last content."""
    gray = _gray(path)
    bands = _bands(gray, max_steps)
    return _cuts(bands, gray.shape[0]) if bands else [1.0]


def _runs(flags: np.ndarray, max_gap: int) -> list[tuple[int, int]]:
    """[start, end) runs of True, joining runs separated by at most ``max_gap`` False."""
    runs: list[tuple[int, int]] = []
    start = None
    last = -10**9
    for i, on in enumerate(flags.tolist()):
        if on:
            if start is None:
                start = i
            elif i - last - 1 > max_gap:
                runs.append((start, last + 1))
                start = i
            last = i
    if start is not None:
        runs.append((start, last + 1))
    return runs


def _block(gray: np.ndarray, top: int, bottom: int) -> Block:
    height, width = gray.shape
    block = Block(top, bottom)
    sub = gray[top:bottom]
    edge = max(2, width // 50)
    background = int(np.median(np.concatenate([sub[:, :edge].ravel(), sub[:, -edge:].ravel()])))
    differs = np.abs(sub - background) > 25
    columns = differs.any(axis=0)
    segments = _runs(columns, max(8, width // 80))
    if not segments:
        return block
    band_h = bottom - top
    parts = []
    for index, (x0, x1) in enumerate(segments):
        seg_w = x1 - x0
        outer = index == 0 or index == len(segments) - 1
        is_avatar = (len(segments) > 1 and outer and width * 0.03 <= seg_w < width * 0.12
                     and seg_w <= max(band_h, 24) * 1.4)
        if is_avatar:  # an avatar is round / square: as tall as it is wide
            rows_on = np.flatnonzero(differs[:, x0:x1].any(axis=1))
            tall = rows_on[-1] - rows_on[0] + 1 if rows_on.size else 0
            is_avatar = 0.6 <= tall / seg_w <= 1.6
        if is_avatar:
            block.avatar = True
        else:
            parts.append((x0, x1))
    if not parts:
        return block
    x0 = min(p[0] for p in parts)
    x1 = max(p[1] for p in parts)
    center = (x0 + x1) / 2 / width
    wide = (x1 - x0) / width
    if wide > 0.8:
        block.side = "center"
    elif center < 0.42:
        block.side = "left"
    elif center > 0.58:
        block.side = "right"
    region = sub[:, x0:x1]
    values, counts = np.unique((region // 6).ravel(), return_counts=True)
    fill = int(values[counts.argmax()]) * 6 + 3
    fill_share = counts.max() / region.size
    block.plain = abs(fill - background) < 20
    if fill_share < 0.35 and band_h > width * 0.15:
        block.picture = True  # a photo / sticker: nothing to read
        return block
    ink = (np.abs(region - fill) > 55) & (np.abs(region - background) > 25)
    rows = ink.sum(axis=1) >= 2
    for y0, y1 in _runs(rows, 2):
        if y1 - y0 < 7:
            continue
        cols = ink[y0:y1].any(axis=0)
        xs = np.flatnonzero(cols)
        if xs.size == 0:
            continue
        pad_y = max(3, (y1 - y0) // 5)
        pad_x = max(6, (y1 - y0) // 3)
        lx0 = max(0, x0 + int(xs[0]) - pad_x)
        lx1 = min(width, x0 + int(xs[-1]) + 1 + pad_x)
        ly0 = max(0, top + y0 - pad_y)
        ly1 = min(height, top + y1 + pad_y)
        block.lines.append(TextLine((lx0, ly0, lx1, ly1)))
    if block.lines:
        block.left = min(line.box[0] for line in block.lines)
    return block


def _merge_wrapped(blocks: list[Block]) -> list[Block]:
    """A comment wrapped on several lines comes out as several blocks (text right on the
    background, small gaps): join a block to the one above when both are plain text, start
    at the same x, the gap is under a line height and the lower one has no avatar."""
    merged: list[Block] = []
    for block in blocks:
        prev = merged[-1] if merged else None
        if (prev is not None and prev.plain and block.plain and prev.lines and block.lines
                and not block.avatar and abs(prev.left - block.left) <= 14):
            line_h = max(ln.box[3] - ln.box[1] for ln in prev.lines)
            if block.top - prev.bottom < line_h:
                prev.lines += block.lines
                prev.bottom = block.bottom
                continue
        merged.append(block)
    return merged


def analyze(path: Path, *, max_steps: int = MAX_STEPS) -> tuple[list[Block], int]:
    """Blocks of the picture with their text lines (not read yet), and its height."""
    gray = _gray(path)
    blocks = [_block(gray, top, bottom) for top, bottom in _bands(gray, max_steps * 2)]
    blocks = _merge_wrapped(blocks)
    while len(blocks) > max_steps:  # join the two closest blocks
        gaps = [blocks[i + 1].top - blocks[i].bottom for i in range(len(blocks) - 1)]
        i = gaps.index(min(gaps))
        blocks[i].lines += blocks[i + 1].lines
        blocks[i].bottom = blocks[i + 1].bottom
        blocks[i].avatar = blocks[i].avatar or blocks[i + 1].avatar
        del blocks[i + 1]
    return blocks, gray.shape[0]


def crops(path: Path, blocks: list[Block]) -> list[Image.Image]:
    """One image per text line, in reading order, for OCR."""
    with Image.open(path) as picture:
        image = picture.convert("RGB")
    return [image.crop(line.box) for block in blocks for line in block.lines]


# ---- user names --------------------------------------------------------------------------

_TIME = r"(\d+\s?(s|m|h|d|w|y|giây|phút|giờ|ngày|tuần|tháng|năm)|\d{1,2}/\d{1,2}(/\d{2,4})?|vừa xong|hôm qua)"
_HEADER = re.compile(
    rf"^(?P<user>@?[\w.]{{2,32}}(?:\s+[\w.]{{1,20}}){{0,3}}?)"
    rf"(?P<tail>(\s*[·•|]?\s*({_TIME}|tác giả|author|đã chỉnh sửa|edited))+)?\s*[·•]?\s*$",
    re.IGNORECASE | re.UNICODE,
)
_HANDLE = re.compile(r"^@?[\w.]*[._\d][\w.]*$", re.UNICODE)  # has . _ or digits: a handle


def split_user(lines: list[str], *, avatar: bool) -> tuple[str, list[str]]:
    """(user, the other lines) when the first line is a user name (+ time) header."""
    if len(lines) < 2:
        return "", lines
    first = lines[0].strip()
    match = _HEADER.match(first)
    if not match:
        return "", lines
    user = re.sub(r"\s*([._])\s*", lambda m: m.group(1), match.group("user").strip())  # abc. xyz -> abc.xyz
    words = user.split()
    has_time = bool(match.group("tail"))
    looks_like_handle = len(words) == 1 and bool(_HANDLE.match(words[0]))
    # A short name line next to an avatar (FB style "Nguyễn Văn A"), or a handle / time.
    if has_time or looks_like_handle or (avatar and len(words) <= 4 and not first.endswith(("?", "!", "."))):
        return user.lstrip("@"), lines[1:]
    return "", lines


_ACTIONS = ("trả lời", "tra loi", "phản hồi", "phan hoi", "reply", "thích", "like")
_SEE_MORE = re.compile(r"^(xem|view)\b.*(phản hồi|bình luận|repl|comment)", re.IGNORECASE)
_REPLY_TO = re.compile(r"\s*(▸|►|▶|>|›)\s*.*$")


def is_footer(text: str) -> bool:
    """ "4 giờ  Thích  Phản hồi  13", "15 giờ Trả lời", "Xem 23 phản hồi..." """
    low = text.casefold().strip()
    if not low:
        return False
    if _SEE_MORE.match(low):
        return True
    has_action = any(word in low for word in _ACTIONS)
    has_time = bool(re.search(r"\d", low)) or "giờ" in low or "giời" in low
    return has_action and (has_time or len(low.split()) <= 3)


def finish_blocks(blocks: list[Block]) -> list[Block]:
    """Join the read lines into user + text. In a screenshot of comments (lines like
    "4 giờ · Thích · Phản hồi"), one step per comment: it starts at an avatar, its first
    line is the user name, the time / buttons / "Xem 23 phản hồi" lines are not read."""
    comment_mode = any(is_footer(line.text) for b in blocks for line in b.lines)
    if not comment_mode:
        for block in blocks:
            texts = [line.text for line in block.lines if line.text]
            block.user, rest = split_user(texts, avatar=block.avatar)
            block.text = " ".join(rest).strip()
        return blocks
    groups: list[list[Block]] = []
    after_footer = False
    for block in blocks:
        starts = block.avatar or after_footer
        if not groups or (starts and any(not is_footer(ln.text) for b in groups[-1]
                                         for ln in b.lines)):
            groups.append([block])
        else:
            groups[-1].append(block)
        texts = [ln.text for ln in block.lines if ln.text]
        after_footer = bool(texts) and is_footer(texts[-1])
    # Bits above the first comment (a cropped edge of the screen) go with it, unread.
    skip: set[int] = set()
    if len(groups) > 1 and not any(b.avatar for b in groups[0]):
        skip = {id(ln) for b in groups[0] for ln in b.lines}
        groups[1] = groups[0] + groups[1]
        del groups[0]
    # A group with nothing to read ("Xem 23 phản hồi...") belongs to the comment above.
    kept: list[list[Block]] = []
    for group in groups:
        readable = [ln for b in group for ln in b.lines
                    if ln.text and not is_footer(ln.text) and id(ln) not in skip]
        if kept and not readable:
            kept[-1] += group
        else:
            kept.append(group)
    out: list[Block] = []
    for group in kept:
        merged = Block(group[0].top, group[-1].bottom, side=group[0].side,
                       avatar=any(b.avatar for b in group))
        merged.lines = [ln for b in group for ln in b.lines]
        merged.left = group[0].left
        said = [ln.text for ln in merged.lines
                if ln.text and not is_footer(ln.text) and id(ln) not in skip]
        if len(said) >= 2:
            merged.user = _REPLY_TO.sub("", said[0]).strip()
            merged.user = re.sub(r"\s*([._])\s*", lambda m: m.group(1), merged.user)
            said = said[1:]
        merged.text = " ".join(said).strip()
        out.append(merged)
    return out


# ---- steps -------------------------------------------------------------------------------


def steps_from_blocks(blocks: list[Block], height: int,
                      cuts: list[float] | None = None) -> list[dict[str, Any]]:
    """Steps (y, text, user, side) from read blocks: one per block, or for given ``cuts``
    the blocks whose middle falls between the previous cut and this one."""
    if cuts is None:
        cuts = _cuts([[b.top, b.bottom] for b in blocks], height) if blocks else [1.0]
        groups = [[b] for b in blocks] or [[]]
    else:
        groups = []
        previous = 0.0
        for cut in cuts:
            groups.append([b for b in blocks
                           if previous < (b.top + b.bottom) / 2 / height <= cut + 1e-6])
            previous = cut
    steps = []
    for cut, group in zip(cuts, groups, strict=False):
        sides = [b.side for b in group if b.lines]
        users = [b.user for b in group if b.user]
        steps.append({
            "y": cut,
            "text": "\n".join(b.text for b in group if b.text),
            "user": users[0] if users else "",
            "side": max(set(sides), key=sides.count) if sides else "center",
            "meme": None,
        })
    return steps


async def read_picture(path: Path, model: str, progress: Any = None,
                       cuts: list[float] | None = None) -> list[dict[str, Any]]:
    """Steps of a picture with their text read by VietOCR (user names apart)."""
    from studio import ocr

    blocks, height = analyze(path)
    if not blocks:
        return []
    texts = await ocr.read_lines(model, crops(path, blocks), progress)
    lines_iter = iter(texts)
    for block in blocks:
        for line in block.lines:
            line.text = next(lines_iter, "")
    return steps_from_blocks(finish_blocks(blocks), height, cuts)


def auto_steps(folder: Path, box: dict[str, Any]) -> list[dict[str, Any]]:
    """Steps (no text yet) for a box whose single picture has several blocks; [] otherwise."""
    images = box.get("images") or []
    if len(images) != 1:
        return []
    path = folder / images[0]
    if not path.is_file():
        return []
    try:
        blocks, height = analyze(path)
    except OSError:
        return []
    if len(blocks) < 2:
        return []
    return steps_from_blocks(blocks, height)


def clean_steps(raw: Any) -> list[dict[str, Any]]:
    """Validate steps coming from the UI: sorted by y, 0 < y <= 1, at most MAX_STEPS*2."""
    steps = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        try:
            y = float(item.get("y", 1.0))
        except (TypeError, ValueError):
            continue
        meme = item.get("meme")
        side = item.get("side")
        steps.append({
            "y": round(min(1.0, max(0.01, y)), 4),
            "text": str(item.get("text") or "")[:1000],
            "user": str(item.get("user") or "")[:60],
            "side": side if side in ("left", "right", "center") else "center",
            "meme": str(meme) if meme else None,
        })
    steps.sort(key=lambda s: s["y"])
    return steps[: MAX_STEPS * 2]
