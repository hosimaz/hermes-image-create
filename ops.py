"""The one operation: an image at exactly the pixels asked for. Shared by the tool and the CLI.

1. Add the ratio line to the prompt (the wording that sets the shape, see ``fit``).
2. Ask the profile's endpoint, with reference images when given.
3. Measure the pixels that came back. A wrong shape is asked for again, a bounded number of times.
4. Centre-crop to the shape, resize to the exact size, save, and report what was done, including
   whether the result is an upscale of a smaller image.
"""
from __future__ import annotations

import contextvars
import json
import logging
import os
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import client, fit
from .account import Account

logger = logging.getLogger(__name__)

_SESSION: contextvars.ContextVar[str] = contextvars.ContextVar("image_create_session", default="")
_FORMATS = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}
_MAX_PROMPT = 20_000
_MAX_REFERENCE_BYTES = 25 * 1024 * 1024


class PolicyError(Exception):
    """The request is not one the tool accepts. Safe to show."""


class ShapeError(Exception):
    """Every attempt came back in the wrong shape. ``details`` goes to the caller."""

    def __init__(self, message: str, details: Dict[str, Any]):
        super().__init__(message)
        self.details = details


def set_session(session_id: str):
    return _SESSION.set(session_id)


def _dimension(value: Any, name: str) -> int:
    if isinstance(value, bool):
        raise PolicyError(f"{name} must be a whole number of pixels")
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise PolicyError(f"{name} must be a whole number of pixels") from None
    if not fit.MIN_EDGE <= number <= fit.MAX_EDGE:
        raise PolicyError(f"{name} must be between {fit.MIN_EDGE} and {fit.MAX_EDGE} pixels, got {number}")
    return number


def _load_references(paths: List[str], limit: int) -> List[bytes]:
    if len(paths) > limit:
        raise PolicyError(f"at most {limit} reference images per call, got {len(paths)}")
    out = []
    for raw in paths:
        text = str(raw or "").strip()
        if text.startswith(("http://", "https://", "data:")):
            raise PolicyError("references must be image files on this machine; download a remote image first")
        path = Path(os.path.expanduser(text))
        if not path.is_absolute():
            raise PolicyError(f"reference paths must be absolute, got {text!r}")
        try:
            if not path.is_file():
                raise PolicyError(f"reference image not found: {path}")
            if path.stat().st_size > _MAX_REFERENCE_BYTES:
                raise PolicyError(f"reference image is larger than 25 MB: {path}")
            data = path.read_bytes()
        except OSError as exc:
            raise PolicyError(f"could not read the reference image {path}: {exc.strerror or exc}") from None
        try:
            out.append(fit.reference_png(data))
        except fit.ImageError as exc:
            raise PolicyError(f"{path} is {exc}; only image files can be sent as references") from None
    return out


def _output(acct: Account, output_path: str, width: int, height: int) -> Tuple[Path, str]:
    if output_path:
        path = Path(os.path.expanduser(output_path))
        if not path.is_absolute():
            raise PolicyError("output_path must be an absolute path")
        fmt = _FORMATS.get(path.suffix.lower())
        if fmt is None:
            raise PolicyError("output_path must end in .png, .jpg, .jpeg or .webp")
        if path.exists():
            raise PolicyError(f"{path} already exists; choose another name (existing files are never replaced)")
        return path, fmt
    name = f"image_{width}x{height}_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}.png"
    return acct.output_dir / name, "PNG"


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:6]}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def _audit(acct: Account, entry: Dict[str, Any]) -> None:
    path = acct.audit_path
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "profile": acct.profile,
                           "session": _SESSION.get(), **entry}, ensure_ascii=False, default=str)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:  # pragma: no cover - the log must never fail a call
        logger.debug("image-create: could not write the audit log", exc_info=True)


def status(acct: Account) -> Dict[str, Any]:
    warnings = []
    if not acct.has_key:
        warnings.append(f"no API key: {acct.key_env} is not set in this profile's .env")
    return {"profile": acct.profile, "endpoint": acct.base_url, "model": acct.model, "key_name": acct.key_env,
            "key_set": acct.has_key, "quality": acct.quality or "(endpoint decides)",
            "send_size": acct.flag("send_size"), "reference_upload": acct.edits_format,
            "shape_retries": acct.retries, "shape_tolerance_pct": round(acct.shape_tolerance * 100),
            "max_references": acct.max_references, "output_dir": str(acct.output_dir),
            "size_limits": f"{fit.MIN_EDGE} to {fit.MAX_EDGE} pixels per edge, shape between 1:3 and 3:1",
            "warnings": warnings}


def create(acct: Account, *, prompt: Any, width: Any, height: Any, references: Optional[List[str]] = None,
           output_path: str = "") -> Dict[str, Any]:
    prompt = str(prompt or "").strip()
    if not prompt:
        raise PolicyError("prompt is required")
    if len(prompt) > _MAX_PROMPT:
        raise PolicyError(f"prompt is longer than {_MAX_PROMPT} characters")
    w, h = _dimension(width, "width"), _dimension(height, "height")
    if max(w, h) / min(w, h) > fit.MAX_RATIO + 1e-9:
        raise PolicyError(f"{w}x{h} is narrower than 1:3 or wider than 3:1, which image models do not draw "
                          "reliably. Create a 3:1 (or 1:3) image and crop it, or build the strip from parts.")
    if isinstance(references, str):
        references = [references]
    refs = _load_references([r for r in (references or []) if str(r or "").strip()], acct.max_references)
    path, fmt = _output(acct, str(output_path or "").strip(), w, h)
    key = acct.key()
    size = fit.request_size(w, h) if acct.flag("send_size") else None

    started = time.monotonic()
    tried: List[Dict[str, Any]] = []
    best: Optional[Tuple[float, bytes, Tuple[int, int], Dict[str, Any]]] = None
    for attempt in range(acct.retries + 1):
        full_prompt = f"{prompt}\n\n{fit.ratio_line(w, h, attempt)}"
        try:
            data, reported = client.generate(
                base_url=acct.base_url, key=key, model=acct.model, prompt=full_prompt, size=size,
                quality=acct.quality, references=refs, edits_format=acct.edits_format, timeout=acct.timeout,
                user_agent=acct.user_agent)
            source = fit.measure(data)
        except (client.ImageAPIError, fit.ImageError) as exc:
            _audit(acct, {"ok": False, "target": f"{w}x{h}", "model": acct.model, "host": acct.host,
                          "attempts": attempt + 1, "error": str(exc)[:300]})
            if isinstance(exc, fit.ImageError):
                raise client.ImageAPIError(f"the images endpoint sent something that is {exc}") from None
            raise
        off = fit.shape_error(source, w, h)
        tried.append({"pixels": f"{source[0]}x{source[1]}", "shape_off_pct": round(off * 100, 1)})
        if best is None or off < best[0]:
            best = (off, data, source, reported)
        if off <= acct.shape_tolerance:
            break
    assert best is not None
    off, data, source, reported = best
    seconds = round(time.monotonic() - started, 1)
    base = {"target": f"{w}x{h}", "model": acct.model, "host": acct.host, "attempts": len(tried),
            "references": len(refs), "seconds": seconds, "prompt_chars": len(prompt)}
    if off > acct.shape_tolerance:
        raw_path = path.with_name(f"{path.stem}_wrong-shape_{source[0]}x{source[1]}.png")
        _write(raw_path, data)
        _audit(acct, {"ok": False, **base, "error": "wrong shape", "returned": [t["pixels"] for t in tried]})
        raise ShapeError(
            f"the model kept returning the wrong shape for {w}x{h} ({fit.ratio_label(w, h)}): "
            + ", ".join(t["pixels"] for t in tried) + ". The closest one is saved uncropped.",
            {"unfitted_image": str(raw_path), "returned": tried,
             "hint": "Reword the prompt so the composition suits this shape (say what fills the width or the "
                     "height), or ask for a shape close to one that was returned and crop it."})
    final, info = fit.fit(data, w, h, fmt)
    _write(path, final)
    _audit(acct, {"ok": True, **base, "source": info["source_pixels"], "upscaled": info["upscaled"],
                  "image": str(path)})
    result: Dict[str, Any] = {
        "success": True, "image": str(path), "width": w, "height": h, "format": fmt.lower(),
        "source_pixels": info["source_pixels"], "cropped_away_pct": info["cropped_away_pct"],
        "scale": info["scale"], "upscaled": info["upscaled"], "attempts": len(tried),
        "references_sent": len(refs), "model": acct.model, "endpoint": acct.host, "seconds": seconds,
    }
    if reported:
        result["endpoint_reported"] = reported
    if info["upscaled"]:
        result["note"] = (f"The model returned {info['source_pixels']}; the result was enlarged {info['scale']}x "
                          f"to reach {w}x{h}, so fine detail is softer than a native render. Say so when it "
                          "matters (print, large displays).")
    return result
