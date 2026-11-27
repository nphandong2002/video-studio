"""Background sources: a random clip from a folder, one file, or a generated effect.

Effects are drawn by ffmpeg (geq / lavfi sources) at 360x640, 10 s, seamlessly looping
(every motion uses a 10 s period), cached in data/presets and scaled up when rendering.
"""

from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass
from pathlib import Path

from studio import media
from studio.paths import PRESETS as PRESET_DIR

VIDEO_SUFFIXES = (".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi")
AUDIO_SUFFIXES = (".mp3", ".m4a", ".aac", ".wav", ".ogg", ".flac", ".opus")
W, H, SECONDS, FPS = 360, 640, 10, 30
P = "(2*PI*T/10)"  # one full turn every 10 s -> seamless loop


@dataclass(frozen=True, slots=True)
class Preset:
    id: str
    name: str
    desc: str
    color: str  # dot shown in the UI
    source: str  # ffmpeg -f lavfi input graph


def _geq(r: str, g: str, b: str) -> str:
    return (
        f"nullsrc=s={W}x{H}:r={FPS}:d={SECONDS},format=gbrp,"
        f"geq=r='clip({r},0,255)':g='clip({g},0,255)':b='clip({b},0,255)'"
    )


# Shared sub-expressions (geq: X, Y, W, H, T).
_DX = "(X-W/2)"
_DY = "(Y-H/2)"
_D = f"hypot({_DX},{_DY})"
_A = f"atan2({_DY},{_DX})"
_PLASMA = (
    f"(sin(X/37+2*{P})+sin(Y/29-{P})+sin((X+Y)/45+{P})+sin(hypot(X-180,Y-320)/31-2*{P}))/4"
)

PRESETS: list[Preset] = [
    Preset("aurora", "Cực Quang Xanh", "Dải màu trôi chậm", "#22d3ee",
           f"gradients=s={W}x{H}:r={FPS}:d={SECONDS}:c0=0x06142e:c1=0x0e7490:c2=0x22c55e:"
           "c3=0x312e81:n=4:speed=0.012:type=linear,format=yuv420p"),
    Preset("synth-grid", "Lưới Synthwave", "Mặt trời & lưới chạy", "#f472b6",
           _geq(
               "if(lt(Y,H*0.45),70+120*Y/(H*0.45)+if(lt(hypot(X-W/2,Y-H*0.36),70),120,0),"
               "if(lt(mod(abs(X-W/2)*40/(Y-H*0.45+1),24),2.2)+"
               f"lt(mod(4000/(Y-H*0.45+1)+T*24,40),3),255,40))",
               "if(lt(Y,H*0.45),20+if(lt(hypot(X-W/2,Y-H*0.36),70),140*(1-Y/(H*0.45)),0),"
               "if(lt(mod(abs(X-W/2)*40/(Y-H*0.45+1),24),2.2)+"
               f"lt(mod(4000/(Y-H*0.45+1)+T*24,40),3),60,10))",
               "if(lt(Y,H*0.45),90+80*(1-Y/(H*0.45))-if(lt(hypot(X-W/2,Y-H*0.36),70),110,0),"
               "if(lt(mod(abs(X-W/2)*40/(Y-H*0.45+1),24),2.2)+"
               f"lt(mod(4000/(Y-H*0.45+1)+T*24,40),3),230,45))",
           )),
    Preset("tunnel", "Hầm Lưới Cyber", "Đường hầm 3D lao tới", "#38bdf8",
           _geq(
               f"20+200*lt(mod(900/({_D}+12)+T*3,1),0.12)",
               f"30+200*lt(mod(900/({_D}+12)+T*3,1),0.12)+120*lt(mod({_A}*8/PI+T*0.4,1),0.08)",
               f"60+190*lt(mod({_A}*8/PI+T*0.4,1),0.08)+60*lt(mod(900/({_D}+12)+T*3,1),0.12)",
           )),
    Preset("plasma", "Plasma Neon", "Sóng màu tâm lý", "#a855f7",
           _geq(f"128+127*sin(PI*{_PLASMA})", f"128+127*sin(PI*{_PLASMA}+2.1)",
                f"128+127*sin(PI*{_PLASMA}+4.2)")),
    Preset("lava", "Lửa Tàn Hỏa", "Dung nham đỏ cam", "#f97316",
           _geq(f"200+55*sin(PI*{_PLASMA})", f"70+70*sin(PI*{_PLASMA}+0.8)",
                f"10+20*sin(PI*{_PLASMA}+1.6)")),
    Preset("ocean", "Đáy Biển Sâu", "Ánh sáng dưới nước", "#06b6d4",
           _geq(
               f"10+40*pow(abs(sin(X/41+{P})*sin(Y/37-{P})),2)",
               f"70+90*pow(abs(sin(X/41+{P})*sin(Y/37-{P})+0.4*sin((X-Y)/53+2*{P})),1.5)",
               f"120+110*pow(abs(sin(X/41+{P})*sin(Y/37-{P})),0.8)",
           )),
    Preset("rings", "Vòng Sóng Âm", "Vòng tròn lan toả", "#818cf8",
           _geq(f"60+60*sin({_D}/14-3*{P})", f"40+50*sin({_D}/14-3*{P}+1)",
                f"150+100*sin({_D}/14-3*{P}+2)")),
    Preset("galaxy", "Xoáy Ngân Hà", "Thiên hà xoắn ốc", "#c084fc",
           _geq(
               f"40+110*pow(abs(sin(3*{_A}+{_D}/22-2*{P})),3)*exp(-{_D}/260)+30*lt(random(1),0.002)*255",
               f"20+60*pow(abs(sin(3*{_A}+{_D}/22-2*{P})),3)*exp(-{_D}/260)+30*lt(random(1),0.002)*255",
               f"70+160*pow(abs(sin(3*{_A}+{_D}/22-2*{P})),3)*exp(-{_D}/300)+30*lt(random(1),0.002)*255",
           )),
    Preset("radar", "Radar Không Gian", "HUD quét sci-fi", "#4ade80",
           _geq(
               "8",
               f"15+200*exp(-mod({_A}-T*2*PI/5+4*PI,2*PI)*2.5)*lt({_D},300)"
               f"+120*lt(mod({_D},50),1.5)+80*lt(abs({_DX}),1)+80*lt(abs({_DY}),1)",
               f"20+90*exp(-mod({_A}-T*2*PI/5+4*PI,2*PI)*2.5)*lt({_D},300)+60*lt(mod({_D},50),1.5)",
           )),
    Preset("stripes", "Sọc Chéo Retro", "Sọc màu trượt chéo", "#facc15",
           _geq(f"if(lt(mod((X+Y)/40+T*0.6,3),1),250,if(lt(mod((X+Y)/40+T*0.6,3),2),240,40))",
                f"if(lt(mod((X+Y)/40+T*0.6,3),1),200,if(lt(mod((X+Y)/40+T*0.6,3),2),80,40))",
                f"if(lt(mod((X+Y)/40+T*0.6,3),1),40,if(lt(mod((X+Y)/40+T*0.6,3),2),120,70))")),
    Preset("checker", "Bàn Cờ Vô Tận", "Sàn caro 3D chạy", "#e5e7eb",
           _geq(
               "if(lt(Y,H*0.4),20+30*Y/H,"
               "40+170*abs(lt(mod(abs(X-W/2)*14/(Y-H*0.4+1),2),1)-"
               "lt(mod(700/(Y-H*0.4+1)+T*1.2,2),1))*min(1,(Y-H*0.4)/200))",
               "if(lt(Y,H*0.4),25+40*Y/H,"
               "40+170*abs(lt(mod(abs(X-W/2)*14/(Y-H*0.4+1),2),1)-"
               "lt(mod(700/(Y-H*0.4+1)+T*1.2,2),1))*min(1,(Y-H*0.4)/200))",
               "if(lt(Y,H*0.4),60+60*Y/H,"
               "60+170*abs(lt(mod(abs(X-W/2)*14/(Y-H*0.4+1),2),1)-"
               "lt(mod(700/(Y-H*0.4+1)+T*1.2,2),1))*min(1,(Y-H*0.4)/200))",
           )),
    Preset("hex", "Tổ Ong Neon", "Ma trận lục giác", "#2dd4bf",
           _geq(
               "10",
               f"20+200*lt(abs(sin(X/18)+sin(X/36+Y/31)+sin(Y/31-X/36)),0.35)*(0.6+0.4*sin({_D}/30-2*{P}))",
               f"40+180*lt(abs(sin(X/18)+sin(X/36+Y/31)+sin(Y/31-X/36)),0.35)*(0.6+0.4*sin({_D}/30-2*{P}+1))",
           )),
    Preset("life", "Tế Bào Sống", "Game of Life neon", "#34d399",
           "life=s=180x320:r=30:ratio=0.12:mold=18:life_color=#00ffcc:death_color=#ff3399:"
           f"mold_color=#1a0033:stitch=1,scale={W}:{H}:flags=neighbor,format=yuv420p,"
           f"trim=duration={SECONDS}"),
    Preset("fractal", "Vũ Trụ Fractal", "Mandelbrot phóng to", "#fb7185",
           f"mandelbrot=s={W}x{H}:r={FPS}:end_scale=0.02:end_pts=600,format=yuv420p,"
           f"trim=duration={SECONDS}"),
]  # fmt: skip
PRESET_BY_ID = {p.id: p for p in PRESETS}
_locks: dict[str, asyncio.Lock] = {}


def preset_clip_path(preset_id: str) -> Path:
    return PRESET_DIR / f"{preset_id}.mp4"


async def preset_clip(preset_id: str) -> Path:
    """The (cached) effect clip; generated on first use (a few seconds)."""
    preset = PRESET_BY_ID.get(preset_id) or PRESETS[0]
    target = preset_clip_path(preset.id)
    lock = _locks.setdefault(preset.id, asyncio.Lock())
    async with lock:
        if not target.is_file():
            partial = target.with_name(f".{preset.id}.part.mp4")
            await media.run_ffmpeg(
                "-y", "-f", "lavfi", "-i", preset.source, "-t", str(SECONDS),
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                "-movflags", "+faststart", "-an", str(partial),
            )  # fmt: skip
            partial.replace(target)
    return target


async def preset_thumb(preset_id: str) -> Path:
    preset = PRESET_BY_ID.get(preset_id) or PRESETS[0]
    target = PRESET_DIR / f"{preset.id}.jpg"
    if not target.is_file():
        clip = preset_clip_path(preset.id)
        if clip.is_file():
            args = ["-y", "-ss", "2", "-i", str(clip)]
        else:
            args = ["-y", "-f", "lavfi", "-i", preset.source, "-ss", "2"]
        await media.run_ffmpeg(*args, "-frames:v", "1", "-vf", "scale=120:-2", "-q:v", "4",
                               str(target))
    return target


def files_in(folder: Path | None, suffixes: tuple[str, ...]) -> list[Path]:
    if folder is None or not folder.is_dir():
        return []
    return sorted(
        p for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() in suffixes and not p.name.startswith(".")
    )  # fmt: skip


def pick(folder: Path | None, suffixes: tuple[str, ...], rng: random.Random) -> Path | None:
    items = files_in(folder, suffixes)
    return rng.choice(items) if items else None
