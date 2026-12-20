"""Shapes and pixels: the ratio line for the prompt, the size to request, and the fit to exact pixels.

Measured on ChatGPT-login image backends (direct and through a router): the ``size`` field is ignored,
every image is about 1.57 megapixels, and the shape follows the wording of the prompt. One line,
``Output format: landscape image, 16:9 aspect ratio.``, set the shape in every test between 1:3 and
3:1. So the plugin always adds that line, measures what came back, and crops and resizes to the exact
size. Endpoints that do honour ``size`` get the nearest size the images API accepts as well.

Transparent backgrounds: models reached through a ChatGPT login draw a real alpha channel when asked
(``background: transparent`` plus a line in the prompt), but leave the object itself at alpha 252-254,
about 2% see-through, and scatter near-invisible noise (alpha 1-8) over the whole canvas: on a
measured 1254x1254 heart, 77,000 such pixels put the subject's bounding box at the full width. ``clean_alpha``
makes near-opaque pixels fully opaque and clears the faint ones (alpha <= 8 gave the exact subject outline
in every test; the colour under a cleared pixel is zeroed too, which also makes the PNG smaller). A model that
ignores the request gets a flat chroma-green background instead, which ``chroma_key`` removes.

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


TRANSPARENT_LINE = ("Background: fully transparent (PNG with an alpha channel). Draw only the subject, with no "
                    "backdrop, floor, frame or cast shadow behind it.")
CHROMA_LINE = ("Background: one flat, solid, pure chroma green (#00FF00) with no gradient, texture, floor or shadow. "
               "Do not use that green anywhere in the subject.")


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


def _open(data: bytes):
    Image = _pil()
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
        return img
    except Exception as exc:
        raise ImageError(f"not a readable image ({type(exc).__name__})") from None


def transparency(data: bytes) -> Dict[str, Any]:
    """Whether the image has a usable transparent background: an alpha channel, transparent corners, and
    at least 3% of its pixels clear."""
    img = _open(data)
    if "A" not in img.getbands() and not (img.mode == "P" and "transparency" in img.info):
        return {"transparent": False, "clear_pct": 0.0}
    alpha = img.convert("RGBA").getchannel("A")
    w, h = alpha.size
    k = max(2, min(w, h) // 50)
    corners = [alpha.crop(box) for box in ((0, 0, k, k), (w - k, 0, w, k), (0, h - k, k, h), (w - k, h - k, w, h))]
    clear_corners = sum(1 for c in corners if max(c.getdata()) <= 16)
    hist = alpha.histogram()
    clear_pct = 100.0 * sum(hist[:17]) / (w * h)
    return {"transparent": clear_corners >= 3 and clear_pct >= 3.0, "clear_pct": round(clear_pct, 1)}


def chroma_key(data: bytes) -> bytes:
    """Remove a flat chroma-green background: alpha from how much greener a pixel is than its red and blue,
    green spill pulled out of the edges, the edge eroded by one pixel. Returns RGBA PNG bytes."""
    Image = _pil()
    from PIL import ImageChops, ImageFilter
    img = _open(data).convert("RGB")
    r, g, b = img.split()
    other = ImageChops.lighter(r, b)
    excess = ImageChops.subtract(g, other)                       # g - max(r, b), floored at 0
    alpha = excess.point(lambda v: 255 if v <= 20 else 0 if v >= 90 else int(255 * (90 - v) / 70))
    spill = excess.point(lambda v: 255 if v > 0 else 0)          # pixels greener than red and blue
    g = Image.composite(ImageChops.darker(g, other), g, ImageChops.darker(spill, ImageChops.invert(alpha)))
    out = Image.merge("RGBA", (r, g, b, alpha.filter(ImageFilter.MinFilter(3))))
    buf = io.BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()


def clean_alpha(img, opaque: int = 255, clear: int = 0):
    """In an RGBA image: alpha at or above ``opaque`` becomes 255, alpha at or below ``clear`` becomes 0
    (with the colour under it zeroed). ``opaque=255, clear=0`` leaves the image as it is."""
    if img.mode != "RGBA" or (opaque >= 255 and clear <= 0):
        return img
    Image = _pil()
    r, g, b, a = img.split()
    a = a.point(lambda v: 0 if v <= clear else 255 if v >= opaque else v)
    if clear > 0:
        gone = a.point(lambda v: 255 if v == 0 else 0)
        black = Image.new("L", a.size, 0)
        r, g, b = (Image.composite(black, band, gone) for band in (r, g, b))
    return Image.merge("RGBA", (r, g, b, a))


def solidify(img, threshold: int):
    """Make every pixel with alpha at or above ``threshold`` fully opaque (255 = leave alpha alone)."""
    return clean_alpha(img, threshold, 0)


def subject(img) -> Tuple[Any, Dict[str, int]]:
    """The box around the visible pixels of an RGBA image, and its distance from each edge."""
    box = img.getchannel("A").getbbox() if img.mode == "RGBA" else None
    if not box:
        return None, {}
    w, h = img.size
    return list(box), {"left": box[0], "top": box[1], "right": w - box[2], "bottom": h - box[3]}


def fit(data: bytes, width: int, height: int, fmt: str = "PNG", *, transparent: bool = False,
        opaque_alpha: int = 255, clear_alpha: int = 0) -> Tuple[bytes, Dict[str, Any]]:
    """Centre-crop ``data`` to the target shape, resize to exactly ``width`` x ``height``, encode.

    Returns the bytes and what was done: source pixels, the crop box, the share of the picture cropped
    away, the scale factor, and whether that was an upscale (pixels were invented, not generated).
    """
    Image = _pil()
    img = _open(data)
    if transparent:                           # before the resize, so the noise is not smeared into the edges
        img = clean_alpha(img.convert("RGBA"), opaque_alpha, clear_alpha)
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
    elif transparent:                         # and after it: resampling makes new faint and near-opaque values
        out = clean_alpha(out.convert("RGBA"), opaque_alpha, clear_alpha)
    elif out.mode not in ("RGB", "RGBA"):
        out = out.convert("RGBA" if "A" in out.getbands() or out.mode == "P" else "RGB")
    buf = io.BytesIO()
    out.save(buf, format=fmt, **({"quality": 92} if fmt in ("JPEG", "WEBP") else {}))
    scale = width / cw
    seen, margins = subject(out) if transparent and out.mode == "RGBA" else (None, {})
    return buf.getvalue(), {
        "subject_box": seen, "subject_margins": margins,
        "source_pixels": f"{sw}x{sh}", "crop_box": list(box),
        "cropped_away_pct": round(100 * (1 - (cw * ch) / (sw * sh)), 1),
        "scale": round(scale, 3), "upscaled": scale > 1.001,
    }


def reference_png(data: bytes, max_edge: int = 2048) -> bytes:
    """A reference image re-encoded as PNG (so only real pixels are ever uploaded), shrunk to ``max_edge``."""
    Image = _pil()
    img = _open(data)
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGBA" if "A" in img.getbands() or img.mode == "P" else "RGB")
    if max(img.size) > max_edge:
        k = max_edge / max(img.size)
        img = img.resize((max(1, round(img.size[0] * k)), max(1, round(img.size[1] * k))), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
