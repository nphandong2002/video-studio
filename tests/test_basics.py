"""Offline tests: text clean-up, voice alignment, link parsing, ffmpeg graph, a tiny render."""

from __future__ import annotations

import asyncio
import random
from pathlib import Path

import pytest

from studio import compose, media, voice
from studio.capture import Box, Project, body_text, parse_links
from studio.settings import Settings
from studio.text.speech import apply_dictionary, display_text, spoken


def test_display_text_drops_links_and_trailing_tags() -> None:
    raw = "Hài thật sự =))\nxem ở https://example.com/a\n#funny #threads"
    assert display_text(raw) == "Hài thật sự =))\nxem ở"


def test_spoken_expands_slang_and_dictionary() -> None:
    assert spoken("ko đc đâu mn ơi =)))") == "không được đâu mọi người ơi."
    assert apply_dictionary("AI làm hết", {"AI": "ây ai"}) == "ây ai làm hết"
    assert spoken("Dùng AI nhé", {"ai": "ây ai"}) == "Dùng ây ai nhé."


def test_body_text_removes_header_and_counters() -> None:
    raw = "leehwang1912\n13/11/2026\nThế giới thật nhàm chán\n28,4K\n158\n2,1K\n2K"
    assert body_text(raw, "leehwang1912") == "Thế giới thật nhàm chán"


def test_parse_links_keeps_threads_only() -> None:
    text = "https://www.threads.com/share/A1\nhttps://example.com/x\nhttps://www.threads.com/share/A1"
    assert parse_links(text) == ["https://www.threads.com/share/A1"]


def test_align_starts_follows_words() -> None:
    words = [(0.0, "Xin"), (0.3, "chào"), (0.9, "Bình"), (1.2, "luận"), (1.8, "Hết")]
    assert voice.align_starts(["Xin chào", "Bình luận", "Hết"], words) == [0.0, 0.9, 1.8]


def test_fixed_voices_follow_box_kind() -> None:
    cfg = Settings(voice_mode="fixed", voice_post="edge:hoaimy", voice_comment="edge:robot")
    boxes = [{"kind": "post"}, {"kind": "comment"}]
    assert compose.assign_voices(boxes, cfg, random.Random(1)) == ["edge:hoaimy", "edge:robot"]


def test_audio_graph_with_music_ducks_and_fades() -> None:
    graph = compose.audio_mix([], 5, total=20.0, volume=0.14)
    assert "sidechaincompress" in graph and "afade=t=out:st=18.500" in graph
    assert compose.audio_mix([], None, total=5, volume=0.2).endswith("[aout]")
    with_meme = compose.audio_mix([(7, 2.5, 1.5, 0.8)], None, total=9, volume=0.2)
    assert "[7:a]atrim=0:1.500" in with_meme and "adelay=2500|2500" in with_meme


def test_trim_silence_keeps_the_sound() -> None:
    loud = (b"\x00\x40" * 2400)  # 0.1 s of signal
    frames = media.silence(0.5) + loud + media.silence(0.5)
    trimmed = media.trim_silence(frames)
    assert loud in trimmed and len(trimmed) < len(frames)


def test_render_small_video(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Whole pipeline with a fake voice and a fake card painter (needs ffmpeg only)."""
    from PIL import Image

    async def fake_synthesize(items, *, speed, work, on_item=None, warnings=None):  # type: ignore[no-untyped-def]
        paths = []
        for index, _ in enumerate(items):
            path = work / f"v{index}.wav"
            media.write_wav(b"\x00\x20" * 24000, path)  # 1 s
            paths.append(path)
        return paths

    async def fake_cards(boxes, folder, *, theme, style):  # type: ignore[no-untyped-def]
        folder.mkdir(parents=True, exist_ok=True)
        out = []
        for index, _ in enumerate(boxes):
            path = folder / f"c{index}.png"
            Image.new("RGBA", (960, 400), (255, 255, 255, 255)).save(path)
            out.append((path, 1.0))
        return out

    monkeypatch.setattr(voice, "synthesize", fake_synthesize)
    monkeypatch.setattr(compose.cards, "draw_cards", fake_cards)
    monkeypatch.setattr(Project, "folder", property(lambda self: tmp_path / "job"))
    project = Project(id="t", url="u", platform="threads", created=0,
                      boxes=[Box(id="a", kind="post", text="Một"), Box(id="b", kind="comment", text="Hai")])
    cfg = Settings(bg_source="preset", bg_preset="aurora", bgm_mode="off", quality="fast")
    boxes = project.as_dict()["boxes"]
    result = asyncio.run(compose.render_video(project, boxes, cfg, lambda *a: None,
                                              output_dir=tmp_path / "out"))
    seconds, has_audio = asyncio.run(media.probe(result.video))
    assert has_audio and 2.5 < seconds < 4.5
