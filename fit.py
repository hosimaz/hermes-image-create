"""Shapes and pixels: the ratio line for the prompt, the size to request, and the fit to exact pixels.

Measured on ChatGPT-login image backends (direct and through a router): the ``size`` field is ignored,
every image is about 1.57 megapixels, and the shape follows the wording of the prompt. One line,
``Output format: landscape image, 16:9 aspect ratio.``, set the shape in every test between 1:3 and
3:1. So the plugin always adds that line, measures what came back, and crops and resizes to the exact
size. Endpoints that do honour ``size`` get the nearest size the images API accepts as well.

Pillow is imported on first use (Hermes ships it).
"""
from __future__ import annotations

import io
import math
from typing import Any, Dict, Tuple

MIN_EDGE, MAX_EDGE = 16, 8192          # what the tool accepts as a target
MAX_RATIO = 3.0                        # long:short; outside 1:3..3:1 is untested and refused
# What the OpenAI images API accepts for gpt-image-2 (its bundled reference): both edges multiples of
# 16, longest edge <= 3840, 655,360 to 8,294,400 pixels in all.
API_STEP, API_MAX_EDGE, API_MIN_PIXELS, API_MAX_PIXELS = 16, 3840, 655_360, 8_294_400
_MAX_SOURCE_PIXELS = 64_000_000


class ImageError(Exception):
    """The bytes are not an image the plugin can use. Safe to show."""


def _pil():
    try:
        from PIL import Image
    except Exception as exc:  # pragma: no cover - Hermes ships Pillow
        raise ImageError(f"Pillow is not available in this Hermes ({exc}); image_create needs it") from None
    Image.MAX_IMAGE_PIXELS = _MAX_SOURCE_PIXELS
    return Image


def orientation(width: int, height: int) -> str:
    return "square" if width == height else "landscape" if width > height else "portrait"


def ratio_label(width: int, height: int) -> str:
    """``16:9`` when the ratio reduces to small numbers, else a decimal such as ``1.91:1`` / ``1:1.5``."""
    g = math.gcd(width, height)
    a, b = width // g, height // g
    if max(a, b) <= 21:
        return f"{a}:{b}"
    num = f"{max(width, height) / min(width, height):.2f}".rstrip("0").rstrip(".")
    return f"{num}:1" if width >= height else f"1:{num}"


def ratio_line(width: int, height: int, attempt: int = 0) -> str:
    """The line appended to the prompt. Later attempts say it more firmly."""
    word, label = orientation(width, height), ratio_label(width, height)
    line = f"Output format: {word} image, {label} aspect ratio."
    if attempt > 0:
        shape = {"landscape": "clearly wider than it is tall", "portrait": "clearly taller than it is wide",
                 "square": "exactly as wide as it is tall"}[word]
        line += f" This is required: the canvas must be {shape}, {label}."
    return line


def request_size(width: int, height: int) -> str:
    """The size nearest the target that the images API accepts, never smaller than it when it can be."""
    scale = 1.0
    if width * height < API_MIN_PIXELS:
        scale = math.sqrt(API_MIN_PIXELS / (width * height))
    scale = min(scale, API_MAX_EDGE / max(width, height)) if max(width, height) * scale > API_MAX_EDGE else scale
    if width * height * scale * scale > API_MAX_PIXELS:
        scale = math.sqrt(API_MAX_PIXELS / (width * height))
    w = max(API_STEP, min(API_MAX_EDGE, math.ceil(width * scale / API_STEP) * API_STEP))
    h = max(API_STEP, min(API_MAX_EDGE, math.ceil(height * scale / API_STEP) * API_STEP))
    while w * h > API_MAX_PIXELS:
        if w >= h:
            w -= API_STEP
        else:
            h -= API_STEP
    while w * h < API_MIN_PIXELS:
        if w >= h and w < API_MAX_EDGE:
            w += API_STEP
        else:
            h += API_STEP
    return f"{w}x{h}"


def shape_error(source: Tuple[int, int], width: int, height: int) -> float:
    """How far the source's shape is from the target's: 0 = same; 0.12 = 12% wider or taller."""
    return abs(math.log((source[0] / source[1]) / (width / height)))


def measure(data: bytes) -> Tuple[int, int]:
    Image = _pil()
    try:
        with Image.open(io.BytesIO(data)) as img:
            img.verify()
        with Image.open(io.BytesIO(data)) as img:
            return img.size
    except ImageError:
        raise
    except Exception as exc:
        raise ImageError(f"not a readable image ({type(exc).__name__})") from None


def fit(data: bytes, width: int, height: int, fmt: str = "PNG") -> Tuple[bytes, Dict[str, Any]]:
    """Centre-crop ``data`` to the target shape, resize to exactly ``width`` x ``height``, encode.

    Returns the bytes and what was done: source pixels, the crop box, the share of the picture cropped
    away, the scale factor, and whether that was an upscale (pixels were invented, not generated).
    """
    Image = _pil()
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception as exc:
        raise ImageError(f"not a readable image ({type(exc).__name__})") from None
    sw, sh = img.size
    target = width / height
    if sw / sh > target:                      # too wide: trim the sides
        cw, ch = max(1, round(sh * target)), sh
    else:                                     # too tall: trim top and bottom
        cw, ch = sw, max(1, round(sw / target))
    left, top = (sw - cw) // 2, (sh - ch) // 2
    box = (left, top, left + cw, top + ch)
    out = img.crop(box) if (cw, ch) != (sw, sh) else img
    if out.size != (width, height):
        out = out.resize((width, height), Image.Resampling.LANCZOS)
    fmt = fmt.upper()
    if fmt == "JPEG":
        if out.mode in ("RGBA", "LA", "P"):
            rgba = out.convert("RGBA")
            flat = Image.new("RGB", rgba.size, (255, 255, 255))
            flat.paste(rgba, mask=rgba.split()[-1])
            out = flat
        else:
            out = out.convert("RGB")
    elif out.mode not in ("RGB", "RGBA"):
        out = out.convert("RGBA" if "A" in out.getbands() or out.mode == "P" else "RGB")
    buf = io.BytesIO()
    out.save(buf, format=fmt, **({"quality": 92} if fmt in ("JPEG", "WEBP") else {}))
    scale = width / cw
    return buf.getvalue(), {
        "source_pixels": f"{sw}x{sh}", "crop_box": list(box),
        "cropped_away_pct": round(100 * (1 - (cw * ch) / (sw * sh)), 1),
        "scale": round(scale, 3), "upscaled": scale > 1.001,
    }


def reference_png(data: bytes, max_edge: int = 2048) -> bytes:
    """A reference image re-encoded as PNG (so only real pixels are ever uploaded), shrunk to ``max_edge``."""
    Image = _pil()
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception as exc:
        raise ImageError(f"not a readable image ({type(exc).__name__})") from None
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGBA" if "A" in img.getbands() or img.mode == "P" else "RGB")
    if max(img.size) > max_edge:
        k = max_edge / max(img.size)
        img = img.resize((max(1, round(img.size[0] * k)), max(1, round(img.size[1] * k))), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
