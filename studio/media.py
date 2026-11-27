"""ffmpeg helpers: run with progress, probe, WAV assembly, encoder detection."""

from __future__ import annotations

import asyncio
import re
import subprocess
import sys
import wave
from collections.abc import Callable
from pathlib import Path

from studio.paths import ffmpeg_exe

SAMPLE_RATE = 24_000
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


class MediaError(Exception):
    pass


async def run_ffmpeg(
    *args: str,
    total: float | None = None,
    on_progress: Callable[[float], None] | None = None,
    timeout: float = 1800.0,
) -> str:
    """Run ffmpeg; report progress 0-100 when ``total`` seconds is known. Returns stderr."""
    command = [ffmpeg_exe(), "-hide_banner", "-nostdin"]
    if on_progress is not None and total:
        command += ["-progress", "pipe:1", "-nostats"]
    command += list(args)
    process = await asyncio.create_subprocess_exec(
        *command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        creationflags=_NO_WINDOW,
    )
    assert process.stdout is not None and process.stderr is not None
    stderr_task = asyncio.create_task(process.stderr.read())

    async def read_progress() -> None:
        assert process.stdout is not None
        while True:
            line = await process.stdout.readline()
            if not line:
                return
            if on_progress is not None and total and line.startswith(b"out_time_us="):
                try:
                    seconds = int(line.split(b"=", 1)[1]) / 1_000_000
                except ValueError:
                    continue
                on_progress(max(0.0, min(100.0, seconds / total * 100)))

    try:
        await asyncio.wait_for(asyncio.gather(read_progress(), process.wait()), timeout)
    except (TimeoutError, asyncio.CancelledError):
        process.kill()
        await process.wait()
        stderr_task.cancel()
        raise
    output = (await stderr_task).decode("utf-8", errors="replace")
    if process.returncode != 0:
        tail = "\n".join(output.strip().splitlines()[-8:])
        raise MediaError(f"ffmpeg lỗi ({process.returncode}): {tail}")
    return output


_DURATION = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")


async def probe(path: Path) -> tuple[float, bool]:
    """(duration in seconds, has audio) from ffmpeg's stream summary."""
    process = await asyncio.create_subprocess_exec(
        ffmpeg_exe(), "-hide_banner", "-nostdin", "-i", str(path),
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
        creationflags=_NO_WINDOW,
    )  # fmt: skip
    _, stderr = await process.communicate()
    summary = stderr.decode("utf-8", errors="replace")
    match = _DURATION.search(summary)
    if not match:
        raise MediaError(f"Không đọc được độ dài của {path.name}")
    hours, minutes, seconds = match.groups()
    total = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    return total, re.search(r"Stream #\S+.*: Audio:", summary) is not None


async def duration(path: Path) -> float:
    return (await probe(path))[0]


async def to_wav(source: Path, target: Path, *, tempo: float = 1.0) -> float:
    """Decode to 24 kHz mono 16-bit WAV (optionally sped up); return its duration."""
    args = ["-y", "-i", str(source)]
    if abs(tempo - 1.0) > 0.001:
        args += ["-filter:a", f"atempo={tempo:.3f}"]
    args += ["-ac", "1", "-ar", str(SAMPLE_RATE), str(target)]
    await run_ffmpeg(*args)
    return wav_seconds(target)


def wav_seconds(path: Path) -> float:
    with wave.open(str(path), "rb") as audio:
        return audio.getnframes() / audio.getframerate()


def wav_frames(path: Path) -> bytes:
    with wave.open(str(path), "rb") as audio:
        return audio.readframes(audio.getnframes())


def wav_slice(path: Path, start: float, end: float | None) -> bytes:
    with wave.open(str(path), "rb") as audio:
        rate = audio.getframerate()
        total = audio.getnframes()
        first = max(0, min(total, round(start * rate)))
        last = total if end is None else max(first, min(total, round(end * rate)))
        audio.setpos(first)
        return audio.readframes(last - first)


def write_wav(frames: bytes, target: Path) -> float:
    with wave.open(str(target), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(SAMPLE_RATE)
        out.writeframes(frames)
    return len(frames) / 2 / SAMPLE_RATE


def silence(seconds: float) -> bytes:
    return b"\x00\x00" * round(max(0.0, seconds) * SAMPLE_RATE)


def trim_silence(frames: bytes, *, threshold: int = 500, keep: float = 0.06) -> bytes:
    """Cut leading/trailing near-silence of 16-bit mono frames (keeps a short margin)."""
    count = len(frames) // 2
    if count == 0:
        return frames
    samples = memoryview(frames).cast("h")
    step = 120  # 5 ms windows
    first = 0
    while first < count and max(abs(s) for s in samples[first : first + step]) < threshold:
        first += step
    last = count
    while last > first and max(abs(s) for s in samples[max(first, last - step) : last]) < threshold:
        last -= step
    margin = round(keep * SAMPLE_RATE)
    first = max(0, first - margin)
    last = min(count, last + margin)
    return frames[first * 2 : last * 2]


_encoders: dict[str, bool] = {}


async def encoder_works(name: str) -> bool:
    """Whether ffmpeg can really encode with ``name`` here (NVENC needs an NVIDIA GPU)."""
    if name not in _encoders:
        try:
            await run_ffmpeg(
                "-f", "lavfi", "-i", "color=black:s=256x256:d=0.2", "-c:v", name,
                "-f", "null", "-", timeout=30,
            )  # fmt: skip
            _encoders[name] = True
        except (MediaError, OSError, TimeoutError):
            _encoders[name] = False
    return _encoders[name]
