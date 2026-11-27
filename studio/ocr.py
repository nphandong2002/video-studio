"""Vietnamese text recognition with VietOCR (https://github.com/pbcquoc/vietocr).

VietOCR reads ONE line of text per image; finding the lines is done by
``studio.lines.analyze``. The model config and weights come from vocr.vn (the
project's own host) and are kept in data/ocr/ after the first download:
vgg_seq2seq ~90 MB (fast, default) or vgg_transformer ~150 MB (a bit more accurate).
"""

from __future__ import annotations

import asyncio
import importlib.util
import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import yaml
from PIL import Image

from studio.paths import DATA

log = logging.getLogger(__name__)
OCR_DIR = DATA / "ocr"
HOST = "https://vocr.vn/data/vietocr"
MODELS = {"vgg_seq2seq": "vgg-seq2seq.yml", "vgg_transformer": "vgg-transformer.yml"}


class OcrError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def available() -> bool:
    return all(importlib.util.find_spec(m) is not None for m in ("vietocr", "torch"))


def model_ready(name: str) -> bool:
    return (OCR_DIR / f"{name}.pth").is_file() and (OCR_DIR / f"{name}.yml").is_file()


async def ensure_model(name: str, progress: Callable[[str], None] | None = None) -> Path:
    """Download the config + weights of ``name`` once; return the local config path."""
    if name not in MODELS:
        name = "vgg_seq2seq"
    OCR_DIR.mkdir(parents=True, exist_ok=True)
    config_path = OCR_DIR / f"{name}.yml"
    weights = OCR_DIR / f"{name}.pth"
    async with httpx.AsyncClient(timeout=httpx.Timeout(30, read=120), follow_redirects=True) as client:
        if not config_path.is_file():
            try:
                base = yaml.safe_load((await client.get(f"{HOST}/config/base.yml")).text)
                own = yaml.safe_load((await client.get(f"{HOST}/config/{MODELS[name]}")).text)
            except (httpx.HTTPError, yaml.YAMLError) as exc:
                raise OcrError(f"Không tải được cấu hình VietOCR ({type(exc).__name__}).") from exc
            base.update(own)
            config_path.write_text(yaml.safe_dump(base, allow_unicode=True), "utf-8")
        if not weights.is_file():
            partial = weights.with_suffix(".part")
            try:
                async with client.stream("GET", f"{HOST}/{name}.pth") as response:
                    response.raise_for_status()
                    size = int(response.headers.get("content-length") or 0)
                    done, shown = 0, -10
                    with partial.open("wb") as out:
                        async for chunk in response.aiter_bytes(1 << 20):
                            out.write(chunk)
                            done += len(chunk)
                            percent = done * 100 // size if size else 0
                            if progress and percent >= shown + 10:
                                shown = percent
                                progress(f"Đang tải model VietOCR {name} ({done / 1e6:.0f}/"
                                         f"{size / 1e6:.0f} MB)...")
                partial.replace(weights)
            except httpx.HTTPError as exc:
                raise OcrError(f"Không tải được model VietOCR ({type(exc).__name__}).") from exc
            finally:
                partial.unlink(missing_ok=True)
    return config_path


_predictors: dict[str, Any] = {}
_lock = threading.Lock()


def _predictor(name: str) -> Any:
    with _lock:
        if name not in _predictors:
            import torch
            from vietocr.tool.predictor import Predictor

            config = yaml.safe_load((OCR_DIR / f"{name}.yml").read_text("utf-8"))
            config["weights"] = str(OCR_DIR / f"{name}.pth")
            config["device"] = "cuda:0" if torch.cuda.is_available() else "cpu"
            config.setdefault("cnn", {})["pretrained"] = False  # weights come from the .pth
            config.setdefault("predictor", {})["beamsearch"] = False
            torch.set_num_threads(max(1, min(8, torch.get_num_threads())))
            _predictors[name] = Predictor(config)
        return _predictors[name]


def _read_lines(name: str, crops: list[Image.Image]) -> list[str]:
    predictor = _predictor(name)
    with _lock:  # one recognition at a time (torch uses all cores anyway)
        texts: list[str] = []
        for start in range(0, len(crops), 16):
            batch = [c.convert("RGB") for c in crops[start : start + 16]]
            try:
                texts += [str(t) for t in predictor.predict_batch(batch)]
            except Exception:  # noqa: BLE001 - odd sizes: fall back to one by one
                texts += [str(predictor.predict(c)) for c in batch]
    return [t.strip() for t in texts]


async def read_lines(name: str, crops: list[Image.Image],
                     progress: Callable[[str], None] | None = None) -> list[str]:
    """Text of each line image (VietOCR)."""
    if not crops:
        return []
    if not available():
        raise OcrError("Chưa cài VietOCR (pip install --no-deps vietocr; pip install torch torchvision einops gdown).")
    await ensure_model(name, progress)
    try:
        return await asyncio.to_thread(_read_lines, name, crops)
    except Exception as exc:  # noqa: BLE001
        log.exception("VietOCR failed")
        raise OcrError(f"VietOCR lỗi ({type(exc).__name__}: {exc}).") from exc
