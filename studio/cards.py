"""Card images for the video: drawn from web/card.js in headless Chromium (same markup as
the live preview), or the original screenshot taken while scanning."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from PIL import Image

from studio.browser import browsers

BASE_URL = "http://127.0.0.1:8765"  # set by the server at start-up
CARD_CSS_WIDTH = 480
ROOT_PADDING = 24  # #root padding in card-render.html (room for the shadow)
DRAWN_RATIO = (CARD_CSS_WIDTH + 2 * ROOT_PADDING) / CARD_CSS_WIDTH


async def draw_cards(
    boxes: list[dict[str, Any]], folder: Path, *, theme: str, style: str
) -> list[tuple[Path, float]]:
    """One PNG per box, in order, with (image width / card width): drawn cards carry a
    transparent margin for their shadow, screenshots do not."""
    folder.mkdir(parents=True, exist_ok=True)
    targets: list[tuple[Path, float]] = []
    page = None
    try:
        for index, box in enumerate(boxes):
            target = folder / f"card_{index:02d}.png"
            shot = box.get("shot_path")
            line_by_line = box.get("reveal_frac") is not None
            if style == "screenshot" and shot and Path(shot).is_file() and not line_by_line:
                shutil.copyfile(shot, target)
                targets.append((target, 1.0))
                continue
            if page is None:
                page = await browsers.render_page()
                await page.goto(f"{BASE_URL}/static/card-render.html", wait_until="load")
            await page.evaluate(
                "([box, opts]) => window.drawCard(box, opts)",
                [box, {"theme": theme, "width": CARD_CSS_WIDTH}],
            )
            await page.locator("#root").screenshot(
                path=str(target), omit_background=True, animations="disabled"
            )
            targets.append((target, DRAWN_RATIO))
    finally:
        if page is not None:
            await page.close()
    return targets


def fit_card(source: Path, target: Path, *, max_width: int, max_height: int) -> tuple[int, int]:
    """Scale a card to ``max_width`` (or ``max_height`` if it is tall); even sizes, RGBA."""
    with Image.open(source) as picture:
        image = picture.convert("RGBA")
    scale = min(max_width / image.width, max_height / image.height)
    size = (
        max(2, round(image.width * scale) // 2 * 2),
        max(2, round(image.height * scale) // 2 * 2),
    )
    image.resize(size, Image.Resampling.LANCZOS).save(target)
    return size


def image_size(path: Path) -> tuple[int, int]:
    with Image.open(path) as picture:
        return picture.size


def scale_card(source: Path, target: Path, scale: float) -> tuple[int, int]:
    """Resize a card by ``scale`` (even sizes, RGBA)."""
    with Image.open(source) as picture:
        image = picture.convert("RGBA")
    size = (
        max(2, round(image.width * scale) // 2 * 2),
        max(2, round(image.height * scale) // 2 * 2),
    )
    image.resize(size, Image.Resampling.LANCZOS).save(target)
    return size


def rounded_mask(width: int, height: int, radius: int, target: Path) -> Path:
    """White rounded rectangle on black: alpha mask for the meme window."""
    from PIL import ImageDraw

    mask = Image.new("L", (width, height), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, width - 1, height - 1), radius, fill=255)
    mask.save(target)
    return target
