"""Post a video through each platform's own web page, in a browser profile the user logged
into themselves (TikTok, Facebook Reels, Instagram Reels, Threads, YouTube Studio).

The browser is the installed Edge (or Chrome), visible by default so the user can watch and
step in. Pages change often: every step looks for Vietnamese and English labels and fails
with a clear message naming the step, never silently.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from playwright.async_api import BrowserContext, Error as PlaywrightError, Locator, Page

from studio.browser import browsers
from studio.paths import DATA, SOCIAL_PROFILE

log = logging.getLogger(__name__)
DEBUG_DIR = DATA / "social-debug"  # a screenshot of the page when a post fails
Progress = Callable[[str], None]


class PostError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class Site:
    id: str
    name: str
    login_url: str
    cookie_domain: str
    cookies: tuple[str, ...]  # any of these present = logged in


SITES: dict[str, Site] = {s.id: s for s in (
    Site("tiktok", "TikTok", "https://www.tiktok.com/login", "tiktok.com", ("sessionid",)),
    Site("youtube", "YouTube Shorts",
         "https://accounts.google.com/ServiceLogin?service=youtube&continue="
         "https%3A%2F%2Fstudio.youtube.com%2F", "youtube.com",
         ("SID", "__Secure-3PSID", "LOGIN_INFO")),
    Site("facebook", "Facebook Reels", "https://www.facebook.com/login", "facebook.com",
         ("c_user",)),
    Site("instagram", "Instagram Reels", "https://www.instagram.com/accounts/login/",
         "instagram.com", ("sessionid",)),
    Site("threads", "Threads", "https://www.threads.com/login", "threads.com",
         ("sessionid", "ds_user_id")),
)}


def _channel() -> str | None:
    """Installed Edge / Chrome: sites trust them more than the bundled Chromium."""
    edge = [os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
            os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe")]
    chrome = [os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
              os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe")]
    if any(Path(p).is_file() for p in edge):
        return "msedge"
    if any(Path(p).is_file() for p in chrome):
        return "chrome"
    return None


def rx(*labels: str) -> re.Pattern[str]:
    """Exact label match (any of ``labels``), case-insensitive, spaces trimmed."""
    return re.compile(r"^\s*(?:" + "|".join(re.escape(x) for x in labels) + r")\s*$", re.I)


def logged_in(cookies: list[dict[str, object]]) -> dict[str, bool]:
    now = time.time()
    status = {}
    for site in SITES.values():
        status[site.id] = any(
            str(c.get("domain", "")).lstrip(".").endswith(site.cookie_domain)
            and c.get("name") in site.cookies and c.get("value")
            and (float(c.get("expires", -1) or -1) < 0 or float(c.get("expires", 0)) > now)  # type: ignore[arg-type]
            for c in cookies
        )
    return status


@dataclass
class PostJob:
    platform: str
    video: Path
    title: str
    caption: str
    privacy: str = "public"  # YouTube Studio
    dry_run: bool = False  # fill everything, do not press the last button


class Poster:
    """One browser profile for every site; login windows and posts take turns."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self.login_open: str | None = None

    async def _open(self, *, headless: bool) -> BrowserContext:
        playwright = await browsers.playwright()
        SOCIAL_PROFILE.mkdir(parents=True, exist_ok=True)
        try:
            context = await playwright.chromium.launch_persistent_context(
                str(SOCIAL_PROFILE), channel=_channel(), headless=headless,
                viewport=None if not headless else {"width": 1280, "height": 900},
                locale="vi-VN", timezone_id="Asia/Ho_Chi_Minh",
                args=["--window-size=1280,900", "--disable-blink-features=AutomationControlled"],
                ignore_default_args=["--enable-automation"],
            )  # fmt: skip
        except PlaywrightError as exc:
            if "user data directory is already in use" in str(exc).lower() or \
                    "existing browser session" in str(exc).lower():
                raise PostError("Trình duyệt đăng bài đang mở ở nơi khác: đóng nó rồi thử lại.") from exc
            raise
        context.set_default_timeout(30_000)
        return context

    async def check(self) -> dict[str, bool]:
        """Which sites the profile is logged into (reads cookies, opens no page)."""
        if not SOCIAL_PROFILE.is_dir():
            return dict.fromkeys(SITES, False)
        async with self._lock:
            context = await self._open(headless=True)
            try:
                return logged_in(await context.cookies())
            finally:
                await context.close()

    async def login(self, platform: str, on_status: Callable[[dict[str, bool]], None]) -> dict[str, bool]:
        """A visible window on the site's login page; returns when the user closes it."""
        site = SITES[platform]
        if self.login_open:
            raise PostError("Đang mở một cửa sổ đăng nhập: đóng nó trước.")
        async with self._lock:
            self.login_open = platform
            status: dict[str, bool] = {}
            try:
                context = await self._open(headless=False)
                closed = asyncio.Event()
                context.on("close", lambda _: closed.set())
                page = context.pages[0] if context.pages else await context.new_page()
                with contextlib.suppress(PlaywrightError):
                    await page.goto(site.login_url, wait_until="domcontentloaded")
                while not closed.is_set():
                    with contextlib.suppress(PlaywrightError):
                        fresh = logged_in(await context.cookies())
                        if fresh != status:
                            status = fresh
                            on_status(status)
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(closed.wait(), 2)
                return status
            finally:
                self.login_open = None

    async def logout(self, platform: str) -> None:
        site = SITES[platform]
        async with self._lock:
            context = await self._open(headless=True)
            try:
                await context.clear_cookies(domain=re.compile(re.escape(site.cookie_domain) + "$"))
            finally:
                await context.close()

    async def post(self, job: PostJob, progress: Progress, *, show: bool = True) -> str:
        """Post ``job``; returns a link to the post (or the platform's content page)."""
        flow = FLOWS[job.platform]
        async with self._lock:
            context = await self._open(headless=not show)
            finished = False
            page = context.pages[0] if context.pages else await context.new_page()
            try:
                url = await flow(page, job, progress)
                finished = True
                if job.dry_run:  # what it would have posted, for checking
                    with contextlib.suppress(PlaywrightError, OSError):
                        DEBUG_DIR.mkdir(parents=True, exist_ok=True)
                        await page.screenshot(path=str(DEBUG_DIR / f"{job.platform}-dry.png"))
                return url
            except (PlaywrightError, PostError) as exc:
                shot = DEBUG_DIR / f"{job.platform}.png"
                with contextlib.suppress(PlaywrightError, OSError):
                    DEBUG_DIR.mkdir(parents=True, exist_ok=True)
                    await page.screenshot(path=str(shot))
                    log.warning("%s post failed (%s); page: %s, screenshot %s",
                                job.platform, exc, page.url, shot)
                if isinstance(exc, PostError):
                    raise
                text = str(exc).splitlines()[0]
                raise PostError(f"{SITES[job.platform].name}: trang không như dự kiến ({text}). "
                                "Có thể giao diện vừa đổi; thử lại hoặc đăng tay.") from exc
            finally:
                if finished and job.dry_run and show:
                    progress("Chạy thử xong: cửa sổ giữ 20 giây để bạn kiểm tra (không đăng).")
                    with contextlib.suppress(PlaywrightError):
                        await asyncio.sleep(20)
                with contextlib.suppress(PlaywrightError):
                    await context.close()


poster = Poster()


# ---- shared steps --------------------------------------------------------------------------


async def first_visible(*locators: Locator, timeout: float = 30) -> Locator:
    """The first of ``locators`` that becomes visible within ``timeout`` seconds."""
    end = time.monotonic() + timeout
    while True:
        for locator in locators:
            with contextlib.suppress(PlaywrightError):
                count = await locator.count()
                for i in range(min(count, 6)):
                    item = locator.nth(i)
                    if await item.is_visible():
                        return item
        if time.monotonic() > end:
            raise TimeoutError
        await asyncio.sleep(0.4)


async def step(what: str, coro: Awaitable[object]) -> object:
    try:
        return await coro
    except TimeoutError as exc:
        raise PostError(f"Không tìm thấy bước “{what}” trên trang. Giao diện có thể đã đổi, "
                        "hoặc phiên đăng nhập đã hết.") from exc


def button(scope: Page | Locator, *labels: str) -> Locator:
    return scope.get_by_role("button", name=rx(*labels))


async def click(what: str, *locators: Locator, timeout: float = 30) -> None:
    target = await step(what, first_visible(*locators, timeout=timeout))
    await target.click()  # type: ignore[attr-defined]


async def wait_enabled(what: str, target: Locator, timeout: float) -> None:
    """Wait until a button can be pressed (platforms enable it when the upload is done)."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        with contextlib.suppress(PlaywrightError):
            disabled = await target.evaluate(
                "e => e.disabled || e.getAttribute('aria-disabled') === 'true'"
                " || e.getAttribute('data-disabled') === 'true'"
            )
            if not disabled:
                return
        await asyncio.sleep(1)
    raise PostError(f"Chờ quá lâu ở bước “{what}” (video tải lên chưa xong?).")


async def type_text(page: Page, editor: Locator, text: str) -> None:
    """Replace a rich-text editor's content; new lines with Shift+Enter."""
    await editor.click()
    await page.keyboard.press("Control+A")
    await page.keyboard.press("Delete")
    for number, line in enumerate(text.split("\n")):
        if number:
            await page.keyboard.press("Shift+Enter")
        if line:
            await page.keyboard.insert_text(line)
    await page.keyboard.insert_text(" ")
    await asyncio.sleep(0.8)  # hashtag suggestions settle


async def wait_done(page: Page, texts: re.Pattern[str], timeout: float,
                    url: re.Pattern[str] | None = None) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if url is not None and url.search(page.url):
            return
        with contextlib.suppress(PlaywrightError):
            if await page.get_by_text(texts).first.is_visible():
                return
        await asyncio.sleep(1)
    raise PostError("Đã bấm đăng nhưng không thấy báo thành công. Kiểm tra trên trang xem "
                    "video đã lên chưa.")


def need_login(page: Page, platform: str) -> None:
    if re.search(r"/login|/accounts/login|accounts\.google\.com|/signin", page.url):
        raise PostError(f"Chưa đăng nhập {SITES[platform].name} trong trình duyệt đăng bài: "
                        "bấm Kết nối ở mục Đăng mạng xã hội.")


async def attach(what: str, scope: Page | Locator, video: Path, timeout: float = 45) -> None:
    file_input = scope.locator('input[type="file"]').first
    await step(what, file_input.wait_for(state="attached", timeout=timeout * 1000))
    await file_input.set_input_files(str(video))


# ---- TikTok --------------------------------------------------------------------------------


_TIKTOK_POPUPS = re.compile(r"kiểm tra nội dung tự động|automatic content check|"
                            r"tính năng (chỉnh sửa )?mới|new editing feature|"
                            r"chia sẻ bài đăng|share posts? (as|to)", re.I)


async def press(target: Locator) -> None:
    """Click; when something is in the way (or it sits off-screen), click it from script."""
    try:
        await target.click(timeout=3000)
    except PlaywrightError:
        await target.evaluate("e => e.click()")


async def dismiss_tiktok_popups(page: Page) -> None:
    """Close TikTok's one-off pop-ups (content checks, new features) without changing any
    account setting: Cancel / Got it / the close button, only inside those pop-ups."""
    for _ in range(4):
        closed = False
        # Feature tours (react-joyride): "Got it" / Skip / close on the tooltip.
        tour = page.locator(".react-joyride__tooltip")
        with contextlib.suppress(PlaywrightError):
            if await tour.count():
                for selector in ('button[data-action="close"]', 'button[data-action="skip"]',
                                 'button[data-action="primary"]', "button"):
                    done = tour.first.locator(selector)
                    if await done.count():
                        await press(done.first)
                        closed = True
                        break
        for modal in await page.locator('.TUXModal, [role="dialog"]').all():
            with contextlib.suppress(PlaywrightError):
                if not await modal.is_visible() or not _TIKTOK_POPUPS.search(await modal.inner_text()):
                    continue
                for target in (button(modal, "Hủy", "Cancel", "Đã hiểu", "Got it", "OK"),
                               modal.locator('[aria-label="Close"], [aria-label="Đóng"]')):
                    if await target.count() and await target.first.is_visible():
                        await press(target.first)
                        closed = True
                        break
        if not closed:
            return
        await page.wait_for_timeout(700)


async def post_tiktok(page: Page, job: PostJob, progress: Progress) -> str:
    progress("Mở TikTok Studio...")
    await page.goto("https://www.tiktok.com/tiktokstudio/upload", wait_until="domcontentloaded")
    await page.wait_for_timeout(2500)
    need_login(page, "tiktok")
    await attach("chọn video", page, job.video, 60)
    progress("Đang tải video lên TikTok...")
    editor = await step("ô mô tả", first_visible(
        page.locator(".public-DraftEditor-content"),
        page.locator('div[contenteditable="true"]'), timeout=120))
    for attempt in range(4):  # pop-ups and feature tours show up a moment after the upload
        await page.wait_for_timeout(1500)
        await dismiss_tiktok_popups(page)
        try:
            await editor.click(timeout=5000)  # type: ignore[attr-defined]
            break
        except PlaywrightError:
            if attempt == 3:
                raise
    await type_text(page, editor, job.caption[:2200])  # type: ignore[arg-type]
    post = await step("nút Đăng", first_visible(
        page.locator('button[data-e2e="post_video_button"]'), button(page, "Đăng", "Post"),
        timeout=30))
    await wait_enabled("chờ tải video lên", post, 900)  # type: ignore[arg-type]
    await dismiss_tiktok_popups(page)
    if job.dry_run:
        return ""
    progress("Bấm Đăng...")
    await post.click()  # type: ignore[attr-defined]
    with contextlib.suppress(TimeoutError):  # "Post now?" after a content check
        await (await first_visible(button(page, "Đăng ngay", "Post now"), timeout=6)).click()
    await wait_done(page, re.compile(r"đã được đăng|đã đăng video|video của bạn đã|"
                                     r"has been (uploaded|posted)|your video", re.I),
                    240, url=re.compile(r"tiktokstudio/content|/manage"))
    return "https://www.tiktok.com/tiktokstudio/content"


# ---- Facebook Reels ------------------------------------------------------------------------


async def post_facebook(page: Page, job: PostJob, progress: Progress) -> str:
    progress("Mở Facebook Reels...")
    await page.goto("https://www.facebook.com/reels/create", wait_until="domcontentloaded")
    await page.wait_for_timeout(3000)
    need_login(page, "facebook")
    await attach("thêm video", page, job.video, 60)
    progress("Đang tải video lên Facebook...")
    textbox = page.locator('div[role="textbox"][contenteditable="true"]')
    for _ in range(3):  # upload -> edit -> description
        with contextlib.suppress(TimeoutError):
            await first_visible(textbox, timeout=4)
            break
        nxt = await step("nút Tiếp", first_visible(button(page, "Tiếp", "Next"), timeout=180))
        await wait_enabled("chờ tải video lên", nxt, 600)  # type: ignore[arg-type]
        await nxt.click()  # type: ignore[attr-defined]
        await page.wait_for_timeout(1500)
    editor = await step("ô mô tả thước phim", first_visible(textbox, timeout=30))
    await type_text(page, editor, job.caption[:2200])  # type: ignore[arg-type]
    publish = await step("nút Đăng", first_visible(
        button(page, "Đăng", "Đăng thước phim", "Publish", "Post", "Share reel"), timeout=60))
    await wait_enabled("chờ xử lý video", publish, 900)  # type: ignore[arg-type]
    if job.dry_run:
        return ""
    progress("Bấm Đăng...")
    await publish.click()  # type: ignore[attr-defined]
    await wait_done(page, re.compile(r"thước phim của bạn|đã được đăng|đã đăng|"
                                     r"your reel|is (now )?(live|published)|reel (was )?posted",
                                     re.I),
                    300, url=re.compile(r"facebook\.com/(reel/\d|.*videos?/)"))
    return page.url if "/reel/" in page.url else "https://www.facebook.com/reels"


# ---- Instagram Reels -----------------------------------------------------------------------


async def post_instagram(page: Page, job: PostJob, progress: Progress) -> str:
    progress("Mở Instagram...")
    await page.goto("https://www.instagram.com/", wait_until="domcontentloaded")
    await page.wait_for_timeout(3000)
    need_login(page, "instagram")
    for label in ("Không phải bây giờ", "Lúc khác", "Not now", "Not Now"):  # pop-ups
        with contextlib.suppress(TimeoutError, PlaywrightError):
            await (await first_visible(button(page, label), timeout=1)).click()
    await click("nút Tạo", page.locator('svg[aria-label="Bài viết mới"], svg[aria-label="New post"]'),
                page.get_by_role("link", name=rx("Tạo", "Create", "Bài viết mới", "New post")))
    with contextlib.suppress(TimeoutError):  # newer menu: Post / Live / Ad
        await (await first_visible(page.get_by_role("link", name=rx("Bài viết", "Post")),
                                   page.get_by_text(rx("Bài viết", "Post")), timeout=3)).click()
    dialog = page.get_by_role("dialog").last
    await attach("chọn video", dialog, job.video, 30)
    progress("Đang chuẩn bị video trên Instagram...")
    with contextlib.suppress(TimeoutError):  # "Video posts are now shared as reels"
        await (await first_visible(button(page, "OK"), timeout=5)).click()
    with contextlib.suppress(TimeoutError, PlaywrightError):  # keep the 9:16 frame
        await (await first_visible(page.locator('svg[aria-label="Chọn cắt"], '
                                                'svg[aria-label="Select crop"]'), timeout=8)).click()
        await (await first_visible(page.get_by_text(rx("Gốc", "Original")), timeout=3)).click()
    caption = page.locator('div[contenteditable="true"][aria-label*="chú thích"], '
                           'div[contenteditable="true"][aria-label*="caption"]')
    for _ in range(3):  # crop -> edit -> caption
        with contextlib.suppress(TimeoutError):
            await first_visible(caption, timeout=3)
            break
        await click("nút Tiếp", button(page, "Tiếp", "Next"), timeout=60)
        await page.wait_for_timeout(1500)
    editor = await step("ô chú thích", first_visible(caption, timeout=30))
    await type_text(page, editor, job.caption[:2200])  # type: ignore[arg-type]
    share = await step("nút Chia sẻ", first_visible(button(page, "Chia sẻ", "Share"), timeout=30))
    if job.dry_run:
        return ""
    progress("Bấm Chia sẻ...")
    await share.click()  # type: ignore[attr-defined]
    await wait_done(page, re.compile(r"đã được chia sẻ|đã chia sẻ|has been shared|"
                                     r"reel (has been )?shared", re.I), 600)
    return "https://www.instagram.com/"


# ---- Threads -------------------------------------------------------------------------------


async def post_threads(page: Page, job: PostJob, progress: Progress) -> str:
    progress("Mở Threads...")
    await page.goto("https://www.threads.com/", wait_until="domcontentloaded")
    await page.wait_for_timeout(3000)
    need_login(page, "threads")
    await click("ô Có gì mới?", page.get_by_text(rx("Có gì mới?", "What's new?")),
                page.locator('svg[aria-label="Tạo"], svg[aria-label="Create"]'),
                page.get_by_role("button", name=rx("Tạo", "Create")))
    dialog = page.get_by_role("dialog").last
    editor = await step("ô viết bài", first_visible(
        dialog.locator('div[contenteditable="true"]'), timeout=20))
    await type_text(page, editor, job.caption[:500])  # type: ignore[arg-type]
    await attach("đính kèm video", dialog, job.video, 20)
    progress("Đang tải video lên Threads...")
    post = await step("nút Đăng", first_visible(button(dialog, "Đăng", "Post"), timeout=60))
    await page.wait_for_timeout(2000)
    await wait_enabled("chờ xử lý video", post, 600)  # type: ignore[arg-type]
    if job.dry_run:
        return ""
    progress("Bấm Đăng...")
    await post.click()  # type: ignore[attr-defined]
    await wait_done(page, re.compile(r"^\s*(đã đăng|posted)\s*$", re.I), 600)
    with contextlib.suppress(TimeoutError, PlaywrightError):
        view = await first_visible(page.get_by_role("link", name=rx("Xem", "View")), timeout=5)
        href = await view.get_attribute("href")
        if href:
            return href if href.startswith("http") else "https://www.threads.com" + href
    return "https://www.threads.com/"


# ---- YouTube Studio ------------------------------------------------------------------------


async def post_youtube(page: Page, job: PostJob, progress: Progress) -> str:
    from studio.youtube import shorts_title

    progress("Mở YouTube Studio...")
    await page.goto("https://www.youtube.com/upload", wait_until="domcontentloaded")
    await page.wait_for_timeout(3000)
    need_login(page, "youtube")
    await attach("chọn video", page, job.video, 60)
    progress("Đang tải video lên YouTube...")
    title = await step("ô tiêu đề", first_visible(page.locator("#title-textarea #textbox"), timeout=90))
    await type_text(page, title, shorts_title(job.title))  # type: ignore[arg-type]
    description = await step("ô mô tả", first_visible(
        page.locator("#description-textarea #textbox"), timeout=20))
    await type_text(page, description, job.caption[:5000])  # type: ignore[arg-type]
    await click("không dành cho trẻ em",
                page.locator('tp-yt-paper-radio-button[name="VIDEO_MADE_FOR_KIDS_NOT_MFK"]'))
    for _ in range(3):  # details -> elements -> checks -> visibility
        nxt = page.locator("#next-button")
        await wait_enabled("nút Tiếp", nxt, 120)
        await nxt.click()
        await page.wait_for_timeout(1200)
    name = {"public": "PUBLIC", "unlisted": "UNLISTED", "private": "PRIVATE"}[job.privacy]
    await click("chế độ hiển thị", page.locator(f'tp-yt-paper-radio-button[name="{name}"]'))
    link = ""
    end = time.monotonic() + 20  # the link appears in the dialog's side panel
    while not link and time.monotonic() < end:
        with contextlib.suppress(PlaywrightError):
            link = await page.evaluate(
                "() => { const a = [...document.querySelectorAll('a[href]')].find(x =>"
                " /youtu\\.be\\/|youtube\\.com\\/shorts\\//.test(x.href)); return a ? a.href : ''; }"
            )
        if not link:
            await asyncio.sleep(1)
    # Closing the browser while it still uploads would lose the video.
    progress("Chờ YouTube nhận hết video...")
    await _youtube_uploaded(page)
    if job.dry_run:
        return link
    progress("Bấm Xuất bản...")
    await page.locator("#done-button").click()
    await _youtube_uploaded(page)
    await wait_done(page, re.compile(r"đã xuất bản|video published|đã lưu|đã lên lịch|"
                                     r"still processing|vẫn đang xử lý", re.I), 120)
    return link.replace("youtu.be/", "youtube.com/shorts/") if link else "https://studio.youtube.com"


_UPLOADING = re.compile(r"(uploading|đang tải lên|tải lên được)\D*\d+\s*%|\d+\s*%\D*(uploaded|đã tải lên)",
                        re.I)


async def _youtube_uploaded(page: Page, timeout: float = 1800) -> None:
    """Wait while the Studio dialog still shows an upload percentage."""
    end = time.monotonic() + timeout
    last = ""
    while time.monotonic() < end:
        try:
            texts = await page.locator(
                "ytcp-video-upload-progress, .progress-label, ytcp-uploads-still-processing-dialog"
            ).all_inner_texts()
        except PlaywrightError:
            return
        text = " ".join(" ".join(texts).split())
        if text != last:
            log.info("YouTube Studio progress: %s", text[:160])
            last = text
        if not _UPLOADING.search(text):
            return
        await asyncio.sleep(2)
    raise PostError("YouTube nhận video quá lâu (quá 30 phút).")


FLOWS: dict[str, Callable[[Page, PostJob, Progress], Awaitable[str]]] = {
    "tiktok": post_tiktok,
    "facebook": post_facebook,
    "instagram": post_instagram,
    "threads": post_threads,
    "youtube": post_youtube,
}
