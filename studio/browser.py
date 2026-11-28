"""One headless Chromium for captures and card rendering, plus an optional persistent
profile the user logs into themselves ("Đăng nhập Chrome") to see more comments."""

from __future__ import annotations

import asyncio
import logging

from playwright.async_api import Browser, BrowserContext, Page, Playwright, async_playwright

from studio.paths import PROFILE

log = logging.getLogger(__name__)
CAPTURE_WIDTH = 480


class BrowserManager:
    def __init__(self) -> None:
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._render_context: BrowserContext | None = None
        self._profile: BrowserContext | None = None
        self._lock = asyncio.Lock()
        self.login_open = False

    async def _pw(self) -> Playwright:
        if self._playwright is None:
            self._playwright = await async_playwright().start()
        return self._playwright

    async def playwright(self) -> Playwright:
        """The shared Playwright driver (also used by the social poster)."""
        async with self._lock:
            return await self._pw()

    async def browser(self) -> Browser:
        async with self._lock:
            if self._browser is None or not self._browser.is_connected():
                playwright = await self._pw()
                self._browser = await playwright.chromium.launch()
                self._render_context = None
            return self._browser

    async def capture_page(self, *, dark: bool, use_profile: bool) -> tuple[BrowserContext, Page, bool]:
        """(context, page, owns_context): close the context only when it is ours."""
        if use_profile and profile_exists():
            context = await self._profile_context()
            page = await context.new_page()
            await page.emulate_media(color_scheme="dark" if dark else "light")
            return context, page, False
        browser = await self.browser()
        context = await browser.new_context(
            viewport={"width": CAPTURE_WIDTH, "height": 1400},
            device_scale_factor=2,
            color_scheme="dark" if dark else "light",
            locale="vi-VN",
            timezone_id="Asia/Ho_Chi_Minh",
        )
        context.set_default_timeout(45_000)
        return context, await context.new_page(), True

    async def _profile_context(self) -> BrowserContext:
        async with self._lock:
            while self.login_open:
                await asyncio.sleep(0.5)
            if self._profile is None:
                playwright = await self._pw()
                self._profile = await playwright.chromium.launch_persistent_context(
                    str(PROFILE),
                    headless=True,
                    viewport={"width": CAPTURE_WIDTH, "height": 1400},
                    device_scale_factor=2,
                    locale="vi-VN",
                    timezone_id="Asia/Ho_Chi_Minh",
                )
                self._profile.set_default_timeout(45_000)
            return self._profile

    async def render_page(self) -> Page:
        """A page for drawing cards (transparent background, 2x pixels)."""
        browser = await self.browser()
        async with self._lock:
            if self._render_context is None:
                self._render_context = await browser.new_context(
                    viewport={"width": 600, "height": 1200}, device_scale_factor=2
                )
            context = self._render_context
        return await context.new_page()

    async def open_login(self) -> None:
        """A visible Chromium on the profile; returns when the user closes it."""
        async with self._lock:
            if self.login_open:
                return
            if self._profile is not None:
                await self._profile.close()
                self._profile = None
            self.login_open = True
        try:
            playwright = await self._pw()
            context = await playwright.chromium.launch_persistent_context(
                str(PROFILE), headless=False, viewport=None, locale="vi-VN",
                args=["--window-size=520,900"],
            )  # fmt: skip
            page = context.pages[0] if context.pages else await context.new_page()
            await page.goto("https://www.threads.com/login", wait_until="domcontentloaded")
            closed = asyncio.Event()
            context.on("close", lambda _: closed.set())
            await closed.wait()
        finally:
            self.login_open = False

    async def stop(self) -> None:
        for closer in (self._profile, self._browser):
            if closer is not None:
                try:
                    await closer.close()
                except Exception:  # noqa: BLE001,S110 - shutting down
                    pass
        if self._playwright is not None:
            await self._playwright.stop()
        self._profile = self._browser = self._playwright = None


def profile_exists() -> bool:
    return PROFILE.is_dir() and any(PROFILE.iterdir())


browsers = BrowserManager()
