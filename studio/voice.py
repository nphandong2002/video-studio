"""Vietnamese voices: Microsoft Edge online voices (with pitch/speed variants) and,
when the ``vieneu`` package is installed, the 25 offline VieNeu-TTS voices.

Edge's free service throttles bursts (about ten requests in a row, then ~90 s of
``NoAudioReceived``), so texts sharing a voice are spoken in ONE request and cut at
the word-boundary events, and every spoken box is cached on disk.
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import logging
import re
import threading
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import edge_tts

from studio import media
from studio.paths import TTS_CACHE

log = logging.getLogger(__name__)
TICKS_PER_SECOND = 10_000_000
BACKOFF = (5.0, 15.0, 30.0, 60.0)  # Edge blocks bursts for ~90 s
_TOKEN = re.compile(r"\w+", re.UNICODE)


class VoiceError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Voice:
    id: str
    name: str
    tag: str
    engine: str  # "edge" | "vieneu"
    model: str  # Edge voice name or VieNeu preset
    pitch: int = 0  # Hz (Edge only)
    rate: int = 0  # % added to the global speed

    def as_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "tag": self.tag, "engine": self.engine}


_HOAIMY = "vi-VN-HoaiMyNeural"
_NAMMINH = "vi-VN-NamMinhNeural"
EDGE_VOICES = [
    Voice("edge:hoaimy", "Hoài My (Nữ chuẩn)", "Nữ · Edge", "edge", _HOAIMY),
    Voice("edge:namminh", "Nam Minh (Nam chuẩn)", "Nam · Edge", "edge", _NAMMINH),
    Voice("edge:ngot-ngao", "Nhỏ Ngọt Ngào", "Nữ · cao", "edge", _HOAIMY, pitch=18, rate=-4),
    Voice("edge:hoat-ngon", "Cô Gái Hoạt Ngôn", "Nữ · nhanh", "edge", _HOAIMY, pitch=8, rate=12),
    Voice("edge:be", "Giọng Bé", "Trẻ em", "edge", _HOAIMY, pitch=45, rate=4),
    Voice("edge:moi-lon", "Giọng Gái Mới Lớn", "Nữ · trẻ", "edge", _HOAIMY, pitch=28, rate=6),
    Voice("edge:thanh-nien", "Thanh Niên Tự Tin", "Nam · nhanh", "edge", _NAMMINH, pitch=6, rate=10),
    Voice("edge:ban-tin", "Nam Bản Tin", "Nam · chậm rãi", "edge", _NAMMINH, pitch=-4, rate=-4),
    Voice("edge:nam-tram", "Giọng Nam Trầm", "Nam · trầm", "edge", _NAMMINH, pitch=-16, rate=-6),
    Voice("edge:dai-de", "Đại Đế Uy Nghi", "Nam · rất trầm", "edge", _NAMMINH, pitch=-30, rate=-10),
    Voice("edge:robot", "Robot VN", "Máy móc", "edge", _NAMMINH, pitch=-45, rate=8),
]  # fmt: skip

# VieNeu 3.8.5 preset voices: name -> gender · accent.
VIENEU_PRESETS: dict[str, str] = {
    "Trúc Ly": "Nữ · Bắc", "Mai Anh": "Nữ · Bắc", "Ngọc Huyền": "Nữ · Bắc",
    "Ngọc Linh": "Nữ · Bắc", "Đoan Trang": "Nữ · Bắc", "Quỳnh Anh": "Nữ · Bắc",
    "Thùy Dung": "Nữ · Nam", "Thục Đoan": "Nữ · Nam", "Mỹ Duyên": "Nữ · Nam",
    "Kim Thanh": "Nữ · Nam", "Ngọc Trân": "Nữ · Trung",
    "Hải Đăng": "Nam · Bắc", "Adam bựa": "Nam · Bắc", "Thiện Minh": "Nam · Bắc",
    "Thiền Tâm Đức": "Nam · Bắc", "Minh Đức": "Nam · Bắc", "Phạm Tuyên": "Nam · Bắc",
    "Xuân Vĩnh": "Nam · Bắc", "Thanh Bình": "Nam · Bắc", "Quốc Tuấn": "Nam · Bắc",
    "Thái Sơn": "Nam · Nam", "Minh Triết": "Nam · Nam", "Đức Trí": "Nam · Nam",
    "Adam": "Nam · Nam", "Quang Sơn": "Nam · Trung",
}  # fmt: skip


def vieneu_available() -> bool:
    return importlib.util.find_spec("vieneu") is not None


def all_voices() -> list[Voice]:
    voices = list(EDGE_VOICES)
    if vieneu_available():
        voices += [
            Voice(f"vieneu:{name}", name, f"{tag} · Offline", "vieneu", name)
            for name, tag in VIENEU_PRESETS.items()
        ]
    return voices


def get_voice(voice_id: str) -> Voice:
    for voice in all_voices():
        if voice.id == voice_id:
            return voice
    return EDGE_VOICES[0]


def _effective_rate(voice: Voice, speed: float) -> int:
    """Total speed change in % (Edge accepts -50..+100)."""
    return max(-50, min(100, round((speed * (1 + voice.rate / 100) - 1) * 100)))


def _cache_path(voice: Voice, speed: float, text: str) -> Path:
    key = f"{voice.engine}|{voice.model}|{voice.pitch}|{_effective_rate(voice, speed)}|{text}"
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()  # noqa: S324 - cache key
    return TTS_CACHE / digest[:2] / f"{digest}.wav"


def _tokens(text: str) -> list[str]:
    return [t.casefold() for t in _TOKEN.findall(unicodedata.normalize("NFC", text))]


def align_starts(texts: Sequence[str], words: Sequence[tuple[float, str]]) -> list[float]:
    """Start time of each text, from the spoken words ``(seconds, word)`` in order."""
    spoken = [(at, (_tokens(word) or [""])[0]) for at, word in words]
    starts: list[float] = []
    cursor = 0
    for text in texts:
        tokens = _tokens(text)
        if not spoken:
            starts.append(0.0)
            continue
        found = None
        if tokens:
            for index in range(cursor, min(len(spoken), cursor + 12)):
                if spoken[index][1] == tokens[0]:
                    found = index
                    break
        index = found if found is not None else min(cursor, len(spoken) - 1)
        starts.append(spoken[index][0])
        cursor = index + max(1, len(tokens))
    for i in range(1, len(starts)):
        starts[i] = max(starts[i], starts[i - 1])
    return starts


# ---- Edge ------------------------------------------------------------------------------

_edge_slots = asyncio.Semaphore(1)


async def _edge_once(text: str, voice: Voice, speed: float, mp3: Path) -> list[tuple[float, str]]:
    rate = _effective_rate(voice, speed)
    words: list[tuple[float, str]] = []
    communicate = edge_tts.Communicate(
        text, voice.model, rate=f"{rate:+d}%", pitch=f"{voice.pitch:+d}Hz",
        boundary="WordBoundary",
    )  # fmt: skip
    got_audio = False
    with mp3.open("wb") as out:
        async for event in communicate.stream():
            if event["type"] == "audio":
                out.write(event["data"])
                got_audio = True
            elif event["type"] == "WordBoundary":
                words.append((event["offset"] / TICKS_PER_SECOND, str(event["text"])))
    if not got_audio:
        raise VoiceError("Edge không trả về âm thanh")
    return words


async def _edge_group(
    texts: Sequence[str], voice: Voice, speed: float, work: Path,
    backoff: Sequence[float] = BACKOFF,
) -> list[bytes]:
    """Speak ``texts`` in one request; return the 24 kHz frames of each text."""
    mp3 = work / f"edge_{abs(hash((voice.id, texts[0]))) % 10**8}.mp3"
    wav = mp3.with_suffix(".wav")
    last: Exception | None = None
    async with _edge_slots:
        for delay in (0.0, *backoff):
            if delay:
                log.warning("Edge TTS thử lại sau %s s (%s)", delay, last)
                await asyncio.sleep(delay)
            try:
                words = await _edge_once(" ".join(texts), voice, speed, mp3)
                await media.to_wav(mp3, wav)
                break
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - network errors come in many types
                last = exc
        else:
            raise VoiceError(
                f"Dịch vụ giọng Edge không phản hồi ({type(last).__name__}): mất mạng, hoặc "
                "Edge tạm chặn vì gọi quá nhiều — thử lại sau 1–2 phút."
            ) from last
    starts = align_starts(texts, words) if len(texts) > 1 else [0.0]
    pieces = []
    for index in range(len(texts)):
        end = starts[index + 1] if index + 1 < len(starts) else None
        pieces.append(media.trim_silence(media.wav_slice(wav, starts[index], end)))
    mp3.unlink(missing_ok=True)
    wav.unlink(missing_ok=True)
    return pieces


# ---- VieNeu (optional, offline) --------------------------------------------------------

_vieneu_model: Any = None
_vieneu_lock = threading.Lock()


def _vieneu_synthesize(texts: Sequence[str], name: str, work: Path) -> list[Path]:
    global _vieneu_model
    from vieneu import Vieneu  # type: ignore[import-not-found]

    with _vieneu_lock:
        if _vieneu_model is None:
            _vieneu_model = Vieneu()
        clips = _vieneu_model.infer_batch(list(texts), voice=name)
        paths = []
        for index, clip in enumerate(clips):
            path = work / f"vieneu_{abs(hash((name, texts[index]))) % 10**8}_{index}.wav"
            _vieneu_model.save(clip, str(path))
            paths.append(path)
    return paths


async def _vieneu_group(
    texts: Sequence[str], voice: Voice, speed: float, work: Path
) -> list[bytes]:
    if not vieneu_available():
        raise VoiceError("Chưa cài giọng offline VieNeu (pip install vieneu).")
    try:
        raw = await asyncio.to_thread(_vieneu_synthesize, texts, voice.model, work)
    except Exception as exc:  # noqa: BLE001
        raise VoiceError(f"Giọng VieNeu lỗi ({type(exc).__name__}: {exc})") from exc
    tempo = max(0.5, min(2.0, speed * (1 + voice.rate / 100)))
    pieces = []
    for path in raw:
        converted = path.with_name(path.stem + "_24k.wav")
        await media.to_wav(path, converted, tempo=tempo)
        pieces.append(media.trim_silence(media.wav_frames(converted)))
        path.unlink(missing_ok=True)
        converted.unlink(missing_ok=True)
    return pieces


# ---- public ----------------------------------------------------------------------------


# Offline stand-ins when Edge is unreachable / throttling (same gender).
EDGE_FALLBACK = {_HOAIMY: "Ngọc Huyền", _NAMMINH: "Hải Đăng"}
SHORT_BACKOFF = (4.0, 10.0)


async def synthesize(
    items: Sequence[tuple[str, str]],
    *,
    speed: float,
    work: Path,
    on_item: Callable[[int, int], None] | None = None,
    warnings: list[str] | None = None,
) -> list[Path]:
    """WAV (24 kHz mono) for each ``(text, voice_id)``; cached; same order as ``items``.

    When Edge fails and VieNeu is installed, the offline voice of the same gender is
    used instead (noted in ``warnings``)."""
    work.mkdir(parents=True, exist_ok=True)
    results: list[Path | None] = [None] * len(items)
    groups: dict[str, list[int]] = {}
    for index, (text, voice_id) in enumerate(items):
        path = _cache_path(get_voice(voice_id), speed, text)
        if path.is_file():
            results[index] = path
        else:
            groups.setdefault(get_voice(voice_id).id, []).append(index)
    done = sum(1 for r in results if r is not None)
    if on_item and done:
        on_item(done, len(items))
    for voice_id, indexes in groups.items():
        voice = get_voice(voice_id)
        # Edge: at most 12 texts per request keeps the alignment reliable.
        chunk = 12 if voice.engine == "edge" else 8
        for begin in range(0, len(indexes), chunk):
            part = indexes[begin : begin + chunk]
            texts = [items[i][0] for i in part]
            used = voice
            if voice.engine == "vieneu":
                pieces = await _vieneu_group(texts, voice, speed, work)
            elif vieneu_available():
                try:
                    pieces = await _edge_group(texts, voice, speed, work, SHORT_BACKOFF)
                except VoiceError:
                    name = EDGE_FALLBACK.get(voice.model, "Ngọc Huyền")
                    used = Voice(f"vieneu:{name}", name, "", "vieneu", name, rate=voice.rate)
                    if warnings is not None:
                        note = (f"Giọng Edge không phản hồi: đã dùng giọng offline "
                                f"'{name}' thay cho '{voice.name}'.")
                        if note not in warnings:
                            warnings.append(note)
                    log.warning("Edge failed, falling back to VieNeu %s", name)
                    pieces = await _vieneu_group(texts, used, speed, work)
            else:
                pieces = await _edge_group(texts, voice, speed, work)
            for index, frames in zip(part, pieces, strict=True):
                # A fallback voice is cached under its own key: Edge is tried again next time.
                path = _cache_path(used, speed, items[index][0])
                path.parent.mkdir(parents=True, exist_ok=True)
                media.write_wav(frames, path)
                results[index] = path
                done += 1
                if on_item:
                    on_item(done, len(items))
    return [r for r in results if r is not None]


SAMPLE_SENTENCE = "Xin chào, đây là giọng đọc thử cho video ngắn của bạn."
