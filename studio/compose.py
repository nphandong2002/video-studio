"""Build the 9:16 MP4: background + cards one after another + voice + memes + music.

Steps (in the project folder, render_<time>/):
1. the voice of every box (cached per text/voice/speed);
2. the cards, drawn like the preview, fitted to the frame;
3. layout "card_meme": a strip of meme clips for the window under the card;
4. one ffmpeg run: background (random start, looped), meme window, cards in their time
   windows, narration, music that ducks under the voice and fades out at the end.
"""

from __future__ import annotations

import random
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from studio import backgrounds, cards, cloud, media, voice
from studio.capture import Project
from studio.paths import resolve
from studio.settings import Settings
from studio.text.speech import spoken

W, H, FPS = 1080, 1920, 30
LEAD_IN = 0.35
GAP = 0.4
TAIL = 1.0
SILENT_CARD = 2.5
STEP_GAP = 0.22  # pause between the lines of one box
STEP_SILENT = 1.2  # a line with no text to read
STICKER = 560  # largest side of a meme shown over the card
MUSIC_FADE = 1.5
MEME_W, MEME_H = 950, 600
MEME_TOP = 1060
STEREO = "aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo"
IMAGE_SUFFIXES = (".png", ".webp", ".jpg", ".jpeg")
MEME_SUFFIXES = (*backgrounds.VIDEO_SUFFIXES, ".gif", ".png", ".webp")
QUALITY = {"fast": ("veryfast", 24), "balanced": ("faster", 21), "high": ("medium", 19)}

Report = Callable[[str, str, float | None], None]  # (tag, message, overall percent)


class RenderError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass
class RenderResult:
    video: Path
    seconds: float
    background: str
    music: str | None
    warnings: list[str] = field(default_factory=list)
    elapsed: float = 0.0


def assign_voices(boxes: list[dict[str, Any]], settings: Settings, rng: random.Random) -> list[str]:
    known = {v.id for v in voice.all_voices()}
    if settings.voice_mode == "fixed":
        post = settings.voice_post if settings.voice_post in known else "edge:hoaimy"
        comment = settings.voice_comment if settings.voice_comment in known else "edge:namminh"
        return [post if b["kind"] == "post" else comment for b in boxes]
    pool = [v for v in settings.voice_pool if v in known] or ["edge:hoaimy"]
    return [rng.choice(pool) for _ in boxes]


def safe_name(text: str) -> str:
    return re.sub(r"[^\w.-]+", "_", text, flags=re.UNICODE).strip("_.")[:40] or "video"


async def _background(settings: Settings, rng: random.Random, warnings: list[str]) -> Path:
    if settings.bg_source == "file":
        path = resolve(settings.bg_file)
        if path is None or not path.is_file():
            raise RenderError("Chưa chọn file video nền (hoặc file không còn tồn tại).")
        return path
    if settings.bg_source == "folder":
        clips = cloud.library(settings, "backgrounds")
        if clips:
            return rng.choice(clips)
        warnings.append("Thư mục video nền (và thư viện Nextcloud) trống: dùng hiệu ứng 3D.")
    return await backgrounds.preset_clip(settings.bg_preset)


def _music(settings: Settings, rng: random.Random, warnings: list[str]) -> Path | None:
    if settings.bgm_mode == "off" or settings.bgm_volume <= 0:
        return None
    if settings.bgm_mode == "file":
        path = resolve(settings.bgm_file)
        if path is None or not path.is_file():
            warnings.append("Không tìm thấy file nhạc nền: video không có nhạc.")
            return None
        return path
    tracks = cloud.library(settings, "bgm")
    if not tracks:
        warnings.append("Thư mục nhạc nền (và thư viện Nextcloud) trống: video không có nhạc.")
        return None
    return rng.choice(tracks)




# ---- segments: a box, or one line of a box shown line by line -------------------------


@dataclass
class Segment:
    box: int  # index of its box
    card: dict[str, Any]  # what card.js draws (box + reveal_frac / show_footer)
    text: str  # what is spoken ("" = silent)
    voice: str
    meme: str | None  # "random", a file name, or None
    last_in_box: bool = False


FALLBACK_OTHER = {"edge:hoaimy": "edge:namminh", "edge:namminh": "edge:hoaimy"}


def build_segments(
    boxes: list[dict[str, Any]], voices: list[str], dictionary: dict[str, str],
    alternates: list[str] | None = None,
) -> list[Segment]:
    """``alternates``: voices for the other speakers of a chat / comment screenshot (the
    first speaker keeps the box voice); None = one voice per box."""
    segments: list[Segment] = []
    for index, box in enumerate(boxes):
        steps = box.get("steps") or []
        speakers: dict[str, str] = {}
        others = [v for v in (alternates or []) if v != voices[index]]
        if alternates is not None and not others:
            others = [FALLBACK_OTHER.get(voices[index], "edge:namminh")]

        def voice_for(step: dict[str, Any], index: int = index,
                      speakers: dict[str, str] = speakers, others: list[str] = others) -> str:
            if alternates is None:
                return voices[index]
            key = (step.get("user") or "").strip().casefold() or step.get("side") or "center"
            if key == "center":
                return voices[index]
            if key not in speakers:
                count = len(speakers)
                speakers[key] = voices[index] if count == 0 else others[(count - 1) % len(others)]
            return speakers[key]

        if box.get("reveal") and steps and box.get("images"):
            caption = spoken(box.get("text", ""), dictionary)
            pending_meme = box.get("meme")
            if caption:
                segments.append(Segment(index, {**box, "reveal_frac": 0.0, "show_footer": False},
                                        caption, voices[index], pending_meme))
                pending_meme = None
            for number, step in enumerate(steps):
                last = number == len(steps) - 1
                segments.append(Segment(
                    index, {**box, "reveal_frac": float(step.get("y", 1.0)), "show_footer": last},
                    spoken(step.get("text", ""), dictionary), voice_for(step),
                    step.get("meme") or pending_meme,
                ))  # fmt: skip
                pending_meme = None
        else:
            segments.append(Segment(index, dict(box), spoken(box.get("text", ""), dictionary),
                                    voices[index], box.get("meme")))
        segments[-1].last_in_box = True
    return segments


@dataclass
class MemeUse:
    path: Path
    seconds: float  # how long it is shown
    has_audio: bool
    is_image: bool


def _meme_file(choice: str, library: list[Path], rng: random.Random) -> Path | None:
    if not library:
        return None
    if choice == "random":
        return rng.choice(library)
    return next((p for p in library if p.name == choice), None)


async def _resolve_memes(
    segments: list[Segment], settings: Settings, rng: random.Random, warnings: list[str]
) -> list[MemeUse | None]:
    library = cloud.library(settings, "memes")
    uses: list[MemeUse | None] = []
    recent: list[str] = []
    for segment in segments:
        if not segment.meme:
            uses.append(None)
            continue
        path = None
        for _ in range(4):  # avoid the same random meme twice in a row
            path = _meme_file(segment.meme, library, rng)
            if path is None or segment.meme != "random" or path.name not in recent[-2:]:
                break
        if path is None:
            note = ("Thư mục meme trống: bỏ qua meme." if not library
                    else f"Không tìm thấy meme '{segment.meme}': bỏ qua.")
            if note not in warnings:
                warnings.append(note)
            uses.append(None)
            continue
        recent.append(path.name)
        if path.suffix.lower() in IMAGE_SUFFIXES:
            uses.append(MemeUse(path, settings.meme_max_seconds, False, True))
            continue
        try:
            length, has_audio = await media.probe(path)
        except media.MediaError:
            warnings.append(f"Không đọc được meme {path.name}: bỏ qua.")
            uses.append(None)
            continue
        uses.append(MemeUse(path, min(max(0.5, length), settings.meme_max_seconds), has_audio,
                            False))
    return uses


def audio_mix(cues: list[tuple[int, float, float, float]], music: int | None, *,
              total: float, volume: float) -> str:
    """Narration (input 1) + meme sounds ``(input, start, seconds, volume)`` + music."""
    parts = [f"[1:a]{STEREO}[nar]"]
    voice_label = "[nar]"
    if cues:
        labels = ["[nar]"]
        for number, (index, start, seconds, level) in enumerate(cues):
            delay = round(start * 1000)
            parts.append(
                f"[{index}:a]atrim=0:{seconds:.3f},asetpts=PTS-STARTPTS,{STEREO},"
                f"volume={level:.2f},adelay={delay}|{delay}[fx{number}]"
            )
            labels.append(f"[fx{number}]")
        parts.append(f"{''.join(labels)}amix=inputs={len(labels)}:duration=first:normalize=0[voice]")
        voice_label = "[voice]"
    if music is None:
        parts.append(f"{voice_label}anull[aout]")
        return ";".join(parts)
    fade_at = max(0.0, total - MUSIC_FADE)
    parts += [
        f"{voice_label}asplit=2[vmix][vkey]",
        f"[{music}:a]{STEREO},volume={volume:.3f}[mus]",
        "[mus][vkey]sidechaincompress=threshold=0.02:ratio=6:attack=20:release=450[duck]",
        f"[duck]afade=t=out:st={fade_at:.3f}:d={MUSIC_FADE}[bgm]",
        "[vmix][bgm]amix=inputs=2:duration=first:normalize=0[aout]",
    ]
    return ";".join(parts)


async def render_video(
    project: Project,
    boxes: list[dict[str, Any]],
    settings: Settings,
    report: Report,
    *,
    output_dir: Path | None = None,
) -> RenderResult:
    """``boxes``: the selected boxes in order, as in ``Project.as_dict()`` (edited)."""
    started = time.time()
    if not boxes:
        raise RenderError("Chưa chọn box nào để dựng video.")
    rng = random.Random()  # noqa: S311 - not security related
    work = project.folder / time.strftime("render_%H%M%S")
    work.mkdir(parents=True, exist_ok=True)
    warnings: list[str] = []

    voices = assign_voices(boxes, settings, rng)
    alternates = None
    if settings.speaker_voices:
        known = {v.id for v in voice.all_voices()}
        if settings.voice_mode == "fixed":
            alternates = [v for v in (settings.voice_comment, settings.voice_post) if v in known]
        else:
            alternates = [v for v in settings.voice_pool if v in known]
            rng.shuffle(alternates)
    segments = build_segments(boxes, voices, settings.dictionary, alternates)
    n = len(segments)

    # 1. voices
    items = [(s.text, s.voice) for s in segments if s.text]

    def on_tts(done: int, total: int) -> None:
        report("TTS", f"Đang tạo giọng đọc đoạn {done}/{total}...", 35 * done / max(1, total))

    report("TTS", f"Đang tạo giọng đọc ({len(boxes)} box, {len(items)} đoạn có lời)...", 1)
    wavs = await voice.synthesize(items, speed=settings.speed, work=work, on_item=on_tts,
                                  warnings=warnings)

    # 2. cards (one per segment; a line-by-line box draws its picture uncovered step by step)
    report("RENDER", f"Đang vẽ {n} khung thẻ...", 38)
    for segment in segments:
        if segment.card.get("shot"):
            segment.card["shot_path"] = str(project.folder / segment.card["shot"])
    drawn = await cards.draw_cards([s.card for s in segments], work / "cards",
                                   theme=settings.card_theme, style=settings.card_style)

    meme_window = settings.layout == "card_meme"
    card_w = round(W * settings.card_width / 100)
    if meme_window:
        region_top, region_bottom = 110, MEME_TOP - 30
        max_h = region_bottom - region_top
    else:
        region_top, region_bottom = 0, H
        max_h = round(H * 0.76)
    center_y = (region_top + region_bottom) / 2

    # Same scale and same top for every segment of a box: the card grows downwards.
    placed: list[tuple[Path, int, int, int]] = [None] * n  # type: ignore[list-item]
    for box_index in range(len(boxes)):
        members = [i for i, s in enumerate(segments) if s.box == box_index]
        sizes = [cards.image_size(drawn[i][0]) for i in members]
        ratio = drawn[members[0]][1]
        widest = max(w for w, _ in sizes)
        tallest = max(h for _, h in sizes)
        scale = min(card_w * ratio / widest, max_h * ratio / tallest)
        top = round(center_y - tallest * scale / 2)
        for i in members:
            fitted = work / f"fit_{i:02d}.png"
            width, height = cards.scale_card(drawn[i][0], fitted, scale)
            placed[i] = (fitted, (W - width) // 2, top, top + height)

    # 3. memes, then the narration timeline (a segment lasts at least as long as its meme)
    memes = await _resolve_memes(segments, settings, rng, warnings)
    frames = bytearray(media.silence(LEAD_IN))
    windows: list[tuple[float, float]] = []
    clock = LEAD_IN
    wav_iter = iter(wavs)
    for index, segment in enumerate(segments):
        if segment.text:
            piece = media.wav_frames(next(wav_iter))
        else:
            silent = SILENT_CARD if segment.card.get("reveal_frac") is None else STEP_SILENT
            piece = media.silence(silent)
        if index == n - 1:
            pause_s = TAIL
        else:
            pause_s = GAP if segment.last_in_box else STEP_GAP
        use = memes[index]
        speech_s = len(piece) / 2 / media.SAMPLE_RATE
        if use is not None and speech_s + pause_s < use.seconds:
            pause_s = use.seconds - speech_s
        pause = media.silence(pause_s)
        frames += piece + pause
        seconds = (len(piece) + len(pause)) / 2 / media.SAMPLE_RATE
        windows.append((clock, clock + seconds))
        clock += seconds
    narration = work / "narration.wav"
    total = media.write_wav(bytes(frames), narration)

    # 4. background, music
    report("RENDER", "Đang chuẩn bị video nền...", 42)
    clip = await _background(settings, rng, warnings)
    clip_seconds = await media.duration(clip)
    start_at = rng.uniform(0, clip_seconds - total - 1) if clip_seconds > total + 1 else 0.0
    music = _music(settings, rng, warnings)

    args = ["-y"]
    if clip_seconds < total:
        args += ["-stream_loop", "-1"]
    args += ["-ss", f"{start_at:.2f}", "-i", str(clip), "-i", str(narration)]
    for fitted, *_ in placed:
        args += ["-i", str(fitted)]
    next_input = 2 + n
    graph = [
        f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
        f"fps={FPS},setsar=1[bg0]"
    ]
    current = "[bg0]"
    for index, ((_, x, y, _), (begin, end)) in enumerate(zip(placed, windows, strict=True)):
        label = f"[v{index}]"
        graph.append(
            f"{current}[{index + 2}:v]overlay=x={x}:y={y}:"
            f"enable='between(t,{begin:.3f},{end:.3f})'{label}"
        )
        current = label

    # Memes: a sticker over the card, or the window under it ("card_meme" layout).
    shown = [(i, use) for i, use in enumerate(memes) if use is not None]
    cues: list[tuple[int, float, float, float]] = []
    mask_labels: list[str] = []
    if shown and meme_window:
        mask = cards.rounded_mask(MEME_W, MEME_H, 36, work / "meme_mask.png")
        args += ["-loop", "1", "-i", str(mask)]
        mask_labels = [f"[mask{k}]" for k in range(len(shown))]
        graph.append(f"[{next_input}:v]format=gray,split={len(shown)}{''.join(mask_labels)}"
                     if len(shown) > 1 else f"[{next_input}:v]format=gray{mask_labels[0]}")
        next_input += 1
    for k, (index, use) in enumerate(shown):
        begin = windows[index][0]
        seconds = min(use.seconds, windows[index][1] - begin)
        if use.is_image:
            args += ["-loop", "1", "-t", f"{seconds:.3f}", "-i", str(use.path)]
        else:
            if use.path.suffix.lower() == ".webm":
                args += ["-c:v", "libvpx-vp9"]  # keeps the transparency of VP9 stickers
            args += ["-t", f"{seconds:.3f}", "-i", str(use.path)]
        chain = f"[{next_input}:v]setpts=PTS-STARTPTS+{begin:.3f}/TB,fps={FPS},format=rgba"
        if settings.meme_chroma:
            chain += ",colorkey=0x00FF00:0.32:0.12"
        if meme_window:
            chain += (f",scale={MEME_W}:{MEME_H}:force_original_aspect_ratio=increase,"
                      f"crop={MEME_W}:{MEME_H},format=yuva420p[mraw{k}];"
                      f"[mraw{k}]{mask_labels[k]}alphamerge[m{k}]")
            x_expr, y_expr = str((W - MEME_W) // 2), str(MEME_TOP)
        else:
            chain += (f",scale={STICKER}:{STICKER}:force_original_aspect_ratio=decrease[m{k}]")
            _, _, card_top, card_bottom = placed[index]
            # Bottom-right of the card, overlapping it a little, always inside the frame.
            x_expr = f"min(W-w-40\\,W*0.66-w/2)"
            y_expr = (f"max({card_top + 60}\\,min(H-h-120\\,{card_bottom}-h*0.55))")
        graph.append(chain)
        label = f"[vm{k}]"
        graph.append(
            f"{current}[m{k}]overlay=x={x_expr}:y={y_expr}:eof_action=pass:"
            f"enable='between(t,{begin:.3f},{begin + seconds:.3f})'{label}"
        )
        current = label
        if use.has_audio:
            cues.append((next_input, begin, seconds, settings.meme_volume / 100))
        next_input += 1

    music_input = None
    if music is not None:
        args += ["-stream_loop", "-1", "-i", str(music)]
        music_input = next_input
    graph.append(audio_mix(cues, music_input, total=total, volume=settings.bgm_volume / 100))

    out_dir = output_dir or resolve(settings.output_dir) or project.folder
    out_dir.mkdir(parents=True, exist_ok=True)
    author = next((b.get("author") for b in boxes if b.get("kind") == "post"), None)
    video = out_dir / f"{safe_name(author or 'threads')}_{time.strftime('%Y%m%d_%H%M%S')}.mp4"
    counter = 1
    while video.exists():
        counter += 1
        video = video.with_name(f"{video.stem}_{counter}.mp4")

    if settings.nvenc and await media.encoder_works("h264_nvenc"):
        _, crf = QUALITY[settings.quality]
        codec = ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", str(crf + 2),
                 "-b:v", "0"]  # fmt: skip
        report("RENDER", "Dùng GPU NVENC để mã hoá.", None)
    else:
        if settings.nvenc:
            warnings.append("Không dùng được GPU NVENC trên máy này: đã mã hoá bằng CPU.")
        preset, crf = QUALITY[settings.quality]
        codec = ["-c:v", "libx264", "-preset", preset, "-crf", str(crf)]
    args += [
        "-filter_complex", ";".join(graph),
        "-map", current, "-map", "[aout]",
        "-t", f"{total:.3f}", "-r", str(FPS),
        *codec, "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "160k", "-ar", "44100",
        "-movflags", "+faststart", str(video),
    ]  # fmt: skip

    def on_progress(percent: float) -> None:
        report("RENDER", f"Đang render video MP4... {percent:.0f}%", 50 + percent * 0.5)

    report("RENDER", f"Đang render video MP4 ({total:.1f} giây, {len(boxes)} box, "
                     f"{len(shown)} meme)...", 50)
    try:
        await media.run_ffmpeg(*args, total=total, on_progress=on_progress)
    except media.MediaError as exc:
        video.unlink(missing_ok=True)
        raise RenderError(str(exc)) from exc
    return RenderResult(
        video=video, seconds=total, background=clip.name,
        music=music.name if music else None, warnings=warnings,
        elapsed=time.time() - started,
    )  # fmt: skip
