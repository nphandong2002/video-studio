"""Threads post + its most liked replies -> a project with editable boxes.

Verified 2026-11-27 on a public post (logged out): each post / reply is a
``div[data-pressable-container=true]`` block holding the avatar
(``img[alt^="Ảnh đại diện"]``), a ``<time datetime>``, the text, photos, and
counters next to icons titled "Thích" / "Bình luận" / "Đăng lại" / "Chia sẻ".
Logged out the page shows roughly the first dozen replies.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Locator, Page

from studio.browser import browsers
from studio.paths import JOBS
from studio.text.links import Platform, find_url, https, parse_count, platform_of
from studio.lines import auto_steps
from studio.text.speech import display_text
from studio.text.textclean import caption_lines

BLOCK = "div[data-pressable-container='true']"
LABELS = {
    "likes": ["Thích", "Like", "Bỏ thích", "Unlike"],
    "replies": ["Bình luận", "Trả lời", "Reply", "Comment"],
    "reposts": ["Đăng lại", "Repost"],
    "shares": ["Chia sẻ", "Share"],
}
LOCAL_TZ = timezone(timedelta(hours=7))  # Vietnam, no DST

READ_BLOCK_JS = r"""
(el, labels) => {
  const counter = (names) => {
    for (const svg of el.querySelectorAll('svg')) {
      const t = svg.querySelector('title');
      const label = (svg.getAttribute('aria-label') || (t ? t.textContent : '') || '').trim();
      if (!names.includes(label)) continue;
      let n = svg;
      for (let i = 0; i < 4 && n; i++) {
        n = n.parentElement;
        if (!n || n === el || n.querySelector('time')) break;
        if (n.querySelectorAll('svg').length > 1) break;
        if (n.innerText && n.innerText.trim()) return n.innerText.trim();
      }
      return '';
    }
    return null;
  };
  let author = null;
  for (const a of el.querySelectorAll("a[href^='/@']")) {
    const t = (a.innerText || '').trim();
    if (t && !/\s/.test(t)) { author = t; break; }
  }
  let avatar = null;
  const images = [];
  for (const img of el.querySelectorAll('img')) {
    const r = img.getBoundingClientRect();
    const alt = img.alt || '';
    if (!avatar && (alt.startsWith('Ảnh đại diện') || alt.toLowerCase().includes('profile picture')
        || (r.width > 0 && r.width <= 48 && r.height <= 48))) { avatar = img.currentSrc || img.src; continue; }
    if (r.width >= 100 && r.height >= 60) images.push(img.currentSrc || img.src);
  }
  const time = el.querySelector('time');
  return {
    author, avatar, images: images.slice(0, 4),
    datetime: time ? time.getAttribute('datetime') : null,
    timeText: time ? time.innerText : null,
    text: el.innerText,
    hasVideo: el.querySelectorAll('video').length > 0,
    likes: counter(labels.likes), replies: counter(labels.replies),
    reposts: counter(labels.reposts), shares: counter(labels.shares),
  };
}
"""

CLEAN_PAGE_JS = """
(sel) => {
  document.querySelectorAll("[role='dialog']").forEach(d => d.remove());
  for (const el of document.querySelectorAll('body *')) {
    if (el.closest(sel) || el.querySelector(sel)) continue;
    const s = getComputedStyle(el);
    if (s.position === 'fixed' || s.position === 'sticky') el.style.setProperty('display','none','important');
  }
  document.documentElement.style.overflow = 'auto';
  document.body.style.overflow = 'auto';
}
"""

HIDE_IDENTITY_JS = """
(el) => {
  for (const img of el.querySelectorAll('img')) {
    const r = img.getBoundingClientRect();
    if (r.width > 0 && r.width <= 64) img.style.filter = 'blur(8px)';
  }
  const name = el.querySelector("a[href^='/@']");
  if (name) name.style.filter = 'blur(6px)';
}
"""


class CaptureError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass
class Box:
    id: str
    kind: str  # "post" | "comment"
    author: str = ""
    avatar: str | None = None  # file name inside the job folder
    date: str = ""
    text: str = ""
    raw_text: str = ""
    likes: int = 0
    replies: int = 0
    reposts: int = 0
    shares: int = 0
    images: list[str] = field(default_factory=list)
    shot: str | None = None  # screenshot of the original block
    selected: bool = True
    has_video: bool = False
    # Line by line: the picture is uncovered down to steps[i]["y"] while steps[i]["text"]
    # is read; each step may carry its own meme.
    reveal: bool = False
    steps: list[dict[str, Any]] = field(default_factory=list)
    meme: str | None = None  # "random", a meme file name, or None


@dataclass
class Project:
    id: str
    url: str
    platform: str
    created: float
    boxes: list[Box] = field(default_factory=list)

    @property
    def folder(self) -> Path:
        return JOBS / self.id

    def save(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        data = json.dumps(asdict(self), ensure_ascii=False, indent=1)
        tmp = self.folder / "project.json.tmp"
        tmp.write_bytes(data.encode("utf-8", "replace"))
        tmp.replace(self.folder / "project.json")

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        base = f"/files/jobs/{self.id}/"
        for box in data["boxes"]:
            box["avatar_url"] = base + box["avatar"] if box["avatar"] else None
            box["image_urls"] = [base + name for name in box["images"]]
            box["shot_url"] = base + box["shot"] if box["shot"] else None
        return data

    @classmethod
    def load(cls, project_id: str) -> Project:
        path = JOBS / Path(project_id).name / "project.json"
        data = json.loads(path.read_text("utf-8"))
        boxes = [Box(**b) for b in data.pop("boxes")]
        return cls(**data, boxes=boxes)


def _date_label(iso: str | None, fallback: str | None) -> str:
    if iso:
        try:
            moment = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(LOCAL_TZ)
            return moment.strftime("%d/%m/%y")
        except ValueError:
            pass
    return (fallback or "").strip()


def _count(value: str | None) -> int:
    return (parse_count(value) or 0) if value else 0


def body_text(raw: str, author: str | None) -> str:
    lines = caption_lines(raw, author)
    while lines and parse_count(lines[-1]) is not None:
        lines.pop()
    # "Xem bản dịch", "Tác giả", the topic tag line right after the author...
    return "\n".join(line for line in lines if line not in {"Xem bản dịch", "Tác giả"})


KEYS_JS = """
(els) => els.map(e => {
  const t = e.querySelector('time');
  const a = t && t.closest('a');
  return a ? a.getAttribute('href') : null;
})
"""


async def _download(page: Page, url: str, target: Path) -> bool:
    try:
        response = await page.context.request.get(url, timeout=20_000)
        if not response.ok:
            return False
        target.write_bytes(await response.body())
        return True
    except PlaywrightError:
        return False


async def _read_block(
    block: Locator, kind: str, folder: Path, index: int, hide_identity: bool
) -> tuple[Box, dict[str, Any]]:
    """Read one block while it is on the page (Threads removes blocks scrolled away)."""
    info: dict[str, Any] = await block.evaluate(READ_BLOCK_JS, LABELS)
    if hide_identity:
        await block.evaluate(HIDE_IDENTITY_JS)
    shot = f"shot_{index:02d}.png"
    try:
        await block.screenshot(path=str(folder / shot), animations="disabled")
    except PlaywrightError:
        shot = None  # type: ignore[assignment]
    author = info.get("author") or ""
    raw = body_text(str(info.get("text") or ""), author)
    box = Box(
        id=uuid.uuid4().hex[:8],
        kind=kind,
        author=author,
        date=_date_label(info.get("datetime"), info.get("timeText")),
        raw_text=raw,
        text=display_text(raw),
        likes=_count(info.get("likes")),
        replies=_count(info.get("replies")),
        reposts=_count(info.get("reposts")),
        shares=_count(info.get("shares")),
        shot=shot,
        has_video=bool(info.get("hasVideo")),
    )
    return box, info


async def _pictures(page: Page, box: Box, info: dict[str, Any], folder: Path, index: int,
                    hide_identity: bool) -> None:
    if info.get("avatar") and not hide_identity:
        name = f"avatar_{index:02d}.jpg"
        if await _download(page, info["avatar"], folder / name):
            box.avatar = name
    for number, src in enumerate(info.get("images") or []):
        name = f"img_{index:02d}_{number}.jpg"
        if await _download(page, src, folder / name):
            box.images.append(name)


_capture_slots = asyncio.Semaphore(2)


async def capture(
    url: str,
    *,
    comments: int,
    dark: bool = False,
    use_profile: bool = False,
    hide_identity: bool = False,
    on_progress: Any = None,
) -> Project:
    """Open the post, read it and its replies; keep the ``comments`` most liked replies."""
    link = find_url(url) or url.strip()
    if platform_of(link) is not Platform.THREADS:
        raise CaptureError("Link không phải bài viết Threads (threads.com / threads.net).")
    project = Project(
        id=time.strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:4],
        url=link, platform="threads", created=time.time(),
    )  # fmt: skip
    folder = project.folder
    folder.mkdir(parents=True, exist_ok=True)

    def progress(message: str, percent: float) -> None:
        if on_progress:
            on_progress(message, percent)

    async with _capture_slots:
        progress("Đang khởi động trình duyệt Chrome...", 3)
        context, page, owns = await browsers.capture_page(dark=dark, use_profile=use_profile)
        try:
            progress("Đang truy cập bài viết Threads...", 8)
            try:
                response = await page.goto(https(link), wait_until="domcontentloaded")
            except PlaywrightError as exc:
                raise CaptureError(f"Không mở được trang Threads ({type(exc).__name__}).") from exc
            if response is not None and response.status == 404:
                raise CaptureError("Không tìm thấy bài (đã xoá hoặc link sai).")
            try:
                await page.wait_for_selector(BLOCK, timeout=25_000)
            except PlaywrightError as exc:
                raise CaptureError(
                    "Trang Threads không hiện bài viết (bài riêng tư, đã xoá, hoặc Threads "
                    "yêu cầu đăng nhập — thử 'Đăng nhập Chrome')."
                ) from exc
            project.url = page.url.split("?")[0]
            await page.wait_for_timeout(1500)
            progress("Đang cuộn trang & quét bình luận tương tác cao (Top Viral Likes)...", 15)
            wanted = min(40, max(comments * 2, comments + 4))
            found: dict[str, tuple[Box, dict[str, Any], int]] = {}
            post: tuple[Box, dict[str, Any], int] | None = None
            stalled = rounds = 0
            while rounds < 25 and stalled < 3 and len(found) < wanted:
                rounds += 1
                await page.evaluate(CLEAN_PAGE_JS, BLOCK)
                keys: list[str | None] = await page.locator(BLOCK).evaluate_all(KEYS_JS)
                new = 0
                for position, key in enumerate(keys):
                    is_post = post is None and position == 0
                    if not is_post and (key is None or key in found
                                        or (post is not None and key == post[1].get("key"))):
                        continue
                    if key is not None:
                        block = page.locator(BLOCK).filter(
                            has=page.locator(f'a[href="{key}"]')).first
                    else:
                        block = page.locator(BLOCK).nth(position)
                    if await block.count() == 0:
                        continue
                    index = len(found) + 1 if not is_post else 0
                    try:
                        box, info = await _read_block(block, "post" if is_post else "comment",
                                                      folder, index, hide_identity)
                    except PlaywrightError:
                        continue
                    info["key"] = key
                    if is_post:
                        post = (box, info, 0)
                        progress("Đang render khung ảnh bài gốc...", 22)
                    elif key is not None:
                        found[key] = (box, info, index)
                        new += 1
                        progress(f"Đang render khung ảnh bình luận #{len(found)} "
                                 f"(@{box.author})...", 22 + 60 * len(found) / wanted)
                    if len(found) >= wanted:
                        break
                stalled = 0 if new else stalled + 1
                await page.mouse.wheel(0, 1600)
                await page.wait_for_timeout(1100)
            if post is None:
                raise CaptureError("Không đọc được nội dung bài viết trên trang.")
            # Top viral: most liked replies first.
            replies = [r for r in found.values() if r[0].text.strip() or r[1].get("images")]
            replies.sort(key=lambda r: r[0].likes, reverse=True)
            chosen = replies[:comments]
            progress("Đang tải ảnh đại diện & hình trong bài...", 88)
            for box, info, index in [post, *chosen]:
                await _pictures(page, box, info, folder, index, hide_identity)
        finally:
            if owns:
                await context.close()
            else:
                await page.close()

    keep = [r[0] for r in chosen]
    post_box = post[0]
    used = {post_box.shot, post_box.avatar, *post_box.images}
    for box in keep:
        used |= {box.shot, box.avatar, *box.images}
    for file in folder.iterdir():  # drop pictures of replies we did not keep
        if file.name != "project.json" and file.name not in used:
            file.unlink(missing_ok=True)
    project.boxes = [post_box, *keep]
    for box in project.boxes:  # chat screenshots & co: shown line by line
        steps = auto_steps(folder, {"images": box.images})
        if steps:
            box.steps, box.reveal = steps, True
    project.save()
    progress(f"Quét hoàn tất: 1 bài gốc + {len(keep)} bình luận!", 100)
    return project


def parse_links(text: str) -> list[str]:
    """Threads links in a pasted list (one per line, duplicates removed)."""
    found: list[str] = []
    for match in re.finditer(r"https?://[^\s<>\"']+", text or ""):
        link = match.group(0).rstrip(".,;:!?)]}")
        if platform_of(link) is Platform.THREADS and link not in found:
            found.append(link)
    return found
