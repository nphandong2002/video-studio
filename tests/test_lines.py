"""Line-by-line reveal: cut detection and the segments a box is split into."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

from studio.compose import build_segments
from studio.lines import clean_steps, detect_cuts


def chat_picture(path: Path, background: str = "black") -> None:
    image = Image.new("RGB", (1080, 1400), background)
    draw = ImageDraw.Draw(image)
    y = 60
    for index, height in enumerate((70, 70, 120, 70)):  # four bubbles, 10 px apart
        x = 120 if index % 2 == 0 else 600
        draw.rounded_rectangle([x, y, x + 360, y + height], 30, fill=(70, 70, 80))
        draw.text((x + 30, y + 20), f"tin nhan {index}", fill="white")
        y += height + 10
    image.save(path)


def test_detect_cuts_one_per_bubble(tmp_path: Path) -> None:
    path = tmp_path / "chat.png"
    chat_picture(path)
    cuts = detect_cuts(path)
    assert len(cuts) == 4
    assert cuts == sorted(cuts)
    # The last cut sits just under the last bubble, not at the bottom of the picture.
    assert cuts[-1] < 0.5


def test_flat_photo_is_one_block(tmp_path: Path) -> None:
    path = tmp_path / "photo.png"
    Image.effect_noise((600, 400), 60).convert("RGB").save(path)
    assert len(detect_cuts(path)) == 1


def test_clean_steps_sorts_and_clamps() -> None:
    steps = clean_steps([{"y": 0.9, "text": "b"}, {"y": "0.2", "text": "a", "meme": "x.gif"},
                         {"y": 7}, "junk"])
    assert [s["y"] for s in steps] == [0.2, 0.9, 1.0]
    assert steps[0]["meme"] == "x.gif" and steps[1]["meme"] is None


def test_segments_caption_then_lines_with_memes() -> None:
    boxes = [
        {"kind": "post", "text": "Chú thích", "images": ["a.jpg"], "reveal": True, "meme": "box.gif",
         "steps": [{"y": 0.3, "text": "dòng 1", "meme": None},
                   {"y": 0.6, "text": "", "meme": "random"},
                   {"y": 0.9, "text": "dòng 3", "meme": None}]},
        {"kind": "comment", "text": "bình luận", "meme": None},
    ]
    segs = build_segments(boxes, ["v1", "v2"], {})
    assert [s.text for s in segs] == ["Chú thích.", "dòng 1.", "", "dòng 3.", "bình luận."]
    assert [s.card.get("reveal_frac") for s in segs] == [0.0, 0.3, 0.6, 0.9, None]
    assert [s.meme for s in segs] == ["box.gif", None, "random", None, None]
    assert [s.card.get("show_footer") for s in segs[:4]] == [False, False, False, True]
    assert [s.last_in_box for s in segs] == [False, False, False, True, True]
    assert segs[-1].voice == "v2"
