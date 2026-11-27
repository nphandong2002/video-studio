"""Comment screenshots: one step per comment, user name apart, footers not read.

Uses hand-made OCR results (no model needed): the line boxes come from ``analyze``.
"""

from __future__ import annotations

from studio.compose import build_segments
from studio.lines import Block, TextLine, finish_blocks, is_footer, split_user, steps_from_blocks


def block(top: int, bottom: int, texts: list[str], *, avatar: bool = False,
          side: str = "left") -> Block:
    b = Block(top, bottom, side=side, avatar=avatar, plain=True)
    b.lines = [TextLine((0, top, 10, bottom), t) for t in texts]
    return b


def test_footer_lines() -> None:
    assert is_footer("4 giờ  Thích  Phản hồi  13")
    assert is_footer("15 giời Trả lời 1.653")
    assert is_footer("Xem 23 phản hồi...")
    assert not is_footer("bạn ơi, trả lời tin nhắn đi")


def test_split_user_handles_and_names() -> None:
    assert split_user(["phwngg._vyy 1d", "bạn ơi"], avatar=True) == ("phwngg._vyy", ["bạn ơi"])
    assert split_user(["Nguyễn Văn An", "Mất em rồi"], avatar=True) == ("Nguyễn Văn An", ["Mất em rồi"])
    assert split_user(["Em chưa ck à", "dạ"], avatar=False) == ("", ["Em chưa ck à", "dạ"])


def test_comment_screenshot_groups_by_comment() -> None:
    blocks = [
        block(0, 10, ["ICONS"]),  # cropped edge of the screen
        block(20, 90, ["Khánh Vũ", "? joke như cl tao vậy"], avatar=True),
        block(95, 120, ["4 giờ Thích Phản hồi 13"]),
        block(130, 200, ["Lê Quốc Việt", "Khánh Vũ joke thâm quá chứ gì"], avatar=True),
        block(205, 230, ["3 giờ Thích Phản hồi 124"]),
        block(240, 260, ["Xem 23 phản hồi..."]),
    ]
    out = finish_blocks(blocks)
    assert [(b.user, b.text) for b in out] == [
        ("Khánh Vũ", "? joke như cl tao vậy"),
        ("Lê Quốc Việt", "Khánh Vũ joke thâm quá chứ gì"),
    ]
    assert out[0].top == 0 and out[-1].bottom == 260  # footers revealed with their comment
    steps = steps_from_blocks(out, 300)
    assert [s["user"] for s in steps] == ["Khánh Vũ", "Lê Quốc Việt"]


def test_chat_without_footer_keeps_bubbles() -> None:
    blocks = [block(0, 20, ["Em chưa ck à"]), block(25, 45, ["dạ chưa"], side="right")]
    out = finish_blocks(blocks)
    assert [(b.user, b.text, b.side) for b in out] == [("", "Em chưa ck à", "left"),
                                                        ("", "dạ chưa", "right")]


def test_each_speaker_gets_a_voice() -> None:
    box = {"kind": "post", "text": "", "images": ["a.jpg"], "reveal": True, "steps": [
        {"y": 0.2, "text": "a", "side": "left"}, {"y": 0.4, "text": "b", "side": "right"},
        {"y": 0.5, "text": "c", "side": "center"}, {"y": 0.7, "text": "d", "side": "left"},
        {"y": 0.9, "text": "e", "user": "Lan", "side": "left"},
    ]}
    segs = build_segments([box], ["edge:hoaimy"], {}, ["edge:hoaimy", "edge:robot", "edge:be"])
    assert [s.voice for s in segs] == ["edge:hoaimy", "edge:robot", "edge:hoaimy", "edge:hoaimy",
                                       "edge:be"]
    same = build_segments([box], ["edge:hoaimy"], {}, None)
    assert {s.voice for s in same} == {"edge:hoaimy"}
