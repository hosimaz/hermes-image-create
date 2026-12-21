"""The one operation: an image at exactly the pixels asked for. Shared by the tool and the CLI.

1. Add the ratio line to the prompt (the wording that sets the shape, see ``fit``).
2. Ask the profile's endpoint, with reference images when given.
3. Measure the pixels that came back. A wrong shape is asked for again, a bounded number of times.
4. Centre-crop to the shape, resize to the exact size, save, and report what was done, including
   whether the result is an upscale of a smaller image.

``create_batch`` runs several of these at once in threads. Hermes runs separate calls to a plugin
tool one after another (only its own read-only tools may run in parallel), so a set of images has to
be one call for its requests to overlap.

A tool call must answer before Hermes' own deadline for a tool (``tools.sequential_call``, 420 s by
default), or the agent gets a bare timeout and asks again. So the tools wait ``batch_wait`` seconds
at most: an image not ready by then is reported as ``still_running`` with the path it will be saved
to, its request is left to finish, and no further attempt is started for it. A wait above the stock
deadline needs the deadline this plugin declares to Hermes for its two tools (``tools.wait_seconds``).
"""
from __future__ import annotations

import contextvars
import json
import logging
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import client, fit
from .account import Account

logger = logging.getLogger(__name__)

_SESSION: contextvars.ContextVar[str] = contextvars.ContextVar("image_create_session", default="")
_FORMATS = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}
_MAX_PROMPT = 20_000
_MAX_REFERENCE_BYTES = 25 * 1024 * 1024
_AUDIT_LOCK = threading.Lock()


class PolicyError(Exception):
    """The request is not one the tool accepts. Safe to show."""


class ResultError(Exception):
    """The model's output could not be made into what was asked for. ``kind`` and ``details`` go to the caller."""

    def __init__(self, message: str, kind: str, details: Dict[str, Any]):
        super().__init__(message)
        self.kind = kind
        self.details = details


class ShapeError(ResultError):
    """Every attempt came back in the wrong shape."""

    def __init__(self, message: str, details: Dict[str, Any]):
        super().__init__(message, "wrong_shape", details)


_VIA: contextvars.ContextVar[str] = contextvars.ContextVar("image_create_via", default="tool")


def set_session(session_id: str, via: str = "tool"):
    _VIA.set(via)
    return _SESSION.set(session_id)


def _flag(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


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


_NAME_TRIES = 12        # more than a batch can hold (max_parallel is 10 at most)


def _write(path: Path, data: bytes) -> Path:
    """Save ``data`` at ``path`` and return where it went. A file that is already there is never
    replaced: ``prepare`` refused an existing path, but minutes can pass before the image is ready, and
    another call may have taken the name meanwhile. Then the image goes beside it with the time in its
    name (``coin_20261221_101530.png``; a counter follows when that second is taken too)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:6]}.tmp")
    try:
        tmp.write_bytes(data)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        for n in range(_NAME_TRIES + 1):                 # the name asked for, then the stamped ones
            tail = "" if n == 0 else f"_{stamp}" if n == 1 else f"_{stamp}_{n}"
            target = path.with_name(f"{path.stem}{tail}{path.suffix}")
            try:
                os.link(tmp, target)                     # fails when target exists: no replace, no race
                return target
            except FileExistsError:
                continue
            except OSError:                              # a filesystem without hard links
                if not target.exists():
                    os.replace(tmp, target)
                    return target
        raise OSError(f"could not find a free name next to {path}")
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
                           "session": _SESSION.get(), "via": _VIA.get(), **entry}, ensure_ascii=False, default=str)
        with _AUDIT_LOCK, open(path, "a", encoding="utf-8") as fh:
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
            "transparent_backgrounds": acct.transparency, "opaque_alpha": acct.opaque_alpha,
            "clear_alpha": acct.clear_alpha, "batch_max_images": acct.max_parallel,
            "wait_seconds": acct.batch_seconds,
            "size_limits": f"{fit.MIN_EDGE} to {fit.MAX_EDGE} pixels per edge, shape between 1:3 and 3:1",
            "warnings": warnings}


@dataclass(frozen=True)
class Job:
    """One checked request: everything ``render`` needs, and where the image will be saved."""
    prompt: str
    width: int
    height: int
    transparent: bool
    refs: Tuple[bytes, ...]
    path: Path
    fmt: str


def prepare(acct: Account, *, prompt: Any, width: Any, height: Any, references: Optional[List[str]] = None,
            output_path: str = "", transparent: Any = False) -> Job:
    """Check a request and choose its file, without calling the endpoint. Raises ``PolicyError``."""
    prompt = str(prompt or "").strip()
    if not prompt:
        raise PolicyError("prompt is required")
    if len(prompt) > _MAX_PROMPT:
        raise PolicyError(f"prompt is longer than {_MAX_PROMPT} characters")
    w, h = _dimension(width, "width"), _dimension(height, "height")
    if max(w, h) / min(w, h) > fit.MAX_RATIO + 1e-9:
        raise PolicyError(f"{w}x{h} is narrower than 1:3 or wider than 3:1, which image models do not draw "
                          "reliably. Create a 3:1 (or 1:3) image and crop it, or build the strip from parts.")
    transparent = _flag(transparent)
    if isinstance(references, str):
        references = [references]
    refs = _load_references([r for r in (references or []) if str(r or "").strip()], acct.max_references)
    path, fmt = _output(acct, str(output_path or "").strip(), w, h)
    if transparent and fmt == "JPEG":
        raise PolicyError("a transparent image cannot be saved as .jpg; use .png or .webp")
    return Job(prompt, w, h, transparent, tuple(refs), path, fmt)


def create(acct: Account, *, prompt: Any, width: Any, height: Any, references: Optional[List[str]] = None,
           output_path: str = "", transparent: Any = False) -> Dict[str, Any]:
    """One image, waiting as long as it takes (the CLI). Raises on failure."""
    job = prepare(acct, prompt=prompt, width=width, height=height, references=references,
                  output_path=output_path, transparent=transparent)
    return render(acct, job, acct.key())


def create_in_time(acct: Account, *, wait_seconds: Optional[float] = None, **request: Any) -> Dict[str, Any]:
    """One image, for the tool: it answers within the call's time. A request the tool refuses raises
    ``PolicyError``; any other failure comes back as the result (``success: false`` and a ``kind``),
    and an image not ready in time as ``still_running`` with the path it will be saved to."""
    job = prepare(acct, **request)
    budget = acct.batch_seconds if wait_seconds is None else wait_seconds
    return _run_jobs(acct, {0: job}, budget)[0]


def render(acct: Account, job: Job, key: str, deadline: Optional[float] = None) -> Dict[str, Any]:
    """Ask the endpoint for ``job``, check and fit what comes back, save it. Raises on failure.

    ``deadline`` (``time.monotonic()``): once it has passed, no further attempt is started; the
    attempt in flight is left to finish.
    """
    prompt, w, h, transparent, refs, path, fmt = (job.prompt, job.width, job.height, job.transparent,
                                                  list(job.refs), job.path, job.fmt)
    size = fit.request_size(w, h) if acct.flag("send_size") else None
    mode = acct.transparency if transparent else ""          # "", "native" or "chroma"

    started = time.monotonic()
    tried: List[Dict[str, Any]] = []
    best: Optional[Tuple[float, bytes, Tuple[int, int], Dict[str, Any], str]] = None
    shape_tries = 0
    out_of_time = False
    while shape_tries <= acct.retries:
        if tried and deadline is not None and time.monotonic() >= deadline:
            out_of_time = True                                 # the caller has stopped waiting
            break
        lines = [fit.ratio_line(w, h, shape_tries)]
        if mode == "native":
            lines.append(fit.TRANSPARENT_LINE)
        elif mode == "chroma":
            lines.append(fit.CHROMA_LINE)
        full_prompt = prompt + "\n\n" + "\n".join(lines)
        try:
            data, reported = client.generate(
                base_url=acct.base_url, key=key, model=acct.model, prompt=full_prompt, size=size,
                quality=acct.quality, references=refs, edits_format=acct.edits_format, timeout=acct.timeout,
                user_agent=acct.user_agent, background="transparent" if mode == "native" else "")
            source = fit.measure(data)
        except (client.ImageAPIError, fit.ImageError) as exc:
            _audit(acct, {"ok": False, "target": f"{w}x{h}", "model": acct.model, "host": acct.host,
                          "attempts": len(tried) + 1, "transparent": transparent, "error": str(exc)[:300]})
            if isinstance(exc, fit.ImageError):
                raise client.ImageAPIError(f"the images endpoint sent something that is {exc}") from None
            raise
        off = fit.shape_error(source, w, h)
        entry = {"pixels": f"{source[0]}x{source[1]}", "shape_off_pct": round(off * 100, 1)}
        if mode:
            entry["background"] = mode
        tried.append(entry)
        if mode == "native" and off <= acct.shape_tolerance and not fit.transparency(data)["transparent"]:
            entry["background"] = "native, but the model drew a background"
            mode = "chroma"                                    # once: this does not count as a shape try
            continue
        if best is None or off < best[0]:
            best = (off, data, source, reported, mode)
        if off <= acct.shape_tolerance:
            break
        shape_tries += 1
    if best is None:                                           # a background miss, and no time to ask again
        _audit(acct, {"ok": False, "target": f"{w}x{h}", "model": acct.model, "host": acct.host,
                      "attempts": len(tried), "transparent": transparent, "error": "background drawn, out of time"})
        raise ResultError("the model drew a background, and the time for this call ran out before it could be "
                          "asked again", "no_transparency", {"returned": tried})
    off, data, source, reported, used = best
    seconds = round(time.monotonic() - started, 1)
    base = {"target": f"{w}x{h}", "model": acct.model, "host": acct.host, "attempts": len(tried),
            "references": len(refs), "seconds": seconds, "prompt_chars": len(prompt), "transparent": transparent}
    if off > acct.shape_tolerance:
        raw_path = _write(path.with_name(f"{path.stem}_wrong-shape_{source[0]}x{source[1]}.png"), data)
        _audit(acct, {"ok": False, **base, "error": "wrong shape", "returned": [t["pixels"] for t in tried]})
        raise ShapeError(
            f"the model {'returned' if out_of_time else 'kept returning'} the wrong shape for {w}x{h} "
            f"({fit.ratio_label(w, h)}): " + ", ".join(t["pixels"] for t in tried)
            + (". The time for this call ran out before it could be asked again." if out_of_time else ".")
            + " The closest one is saved uncropped.",
            {"unfitted_image": str(raw_path), "returned": tried,
             "hint": "Reword the prompt so the composition suits this shape (say what fills the width or the "
                     "height), or ask for a shape close to one that was returned and crop it."})
    if used == "chroma":
        data = fit.chroma_key(data)
        if not fit.transparency(data)["transparent"]:
            raw_path = _write(path.with_name(f"{path.stem}_not-keyed.png"), data)
            _audit(acct, {"ok": False, **base, "error": "chroma background could not be removed"})
            raise ResultError("the model did not draw a flat green background, so it could not be removed. "
                              "The image is saved as it came back.", "no_transparency",
                              {"unfitted_image": str(raw_path), "returned": tried})
    final, info = fit.fit(data, w, h, fmt, transparent=transparent, opaque_alpha=acct.opaque_alpha,
                          clear_alpha=acct.clear_alpha)
    asked, path = path, _write(path, final)
    _audit(acct, {"ok": True, **base, "source": info["source_pixels"], "upscaled": info["upscaled"],
                  **({"background": used} if transparent else {}), "image": str(path)})
    result: Dict[str, Any] = {
        "success": True, "image": str(path), "width": w, "height": h, "format": fmt.lower(),
        "source_pixels": info["source_pixels"], "cropped_away_pct": info["cropped_away_pct"],
        "scale": info["scale"], "upscaled": info["upscaled"], "attempts": len(tried),
        "references_sent": len(refs), "model": acct.model, "endpoint": acct.host, "seconds": seconds,
    }
    if transparent:
        result["transparent"] = True
        result["background_method"] = {"native": "drawn transparent by the model",
                                       "chroma": "drawn on green, green removed by the plugin"}[used]
        result["subject_box"] = info["subject_box"]
        result["subject_margins"] = info["subject_margins"]
        if info["subject_box"] and min(info["subject_margins"].values()) == 0:
            result["note_edges"] = ("The subject touches the edge of the canvas. If it needs breathing room, "
                                    "ask again with that in the prompt, or pad it.")
    if path != asked:
        result["note_path"] = (f"{asked.name} appeared while the image was being made, so this one was saved "
                               f"beside it as {path.name}. No file was replaced.")
    if reported:
        result["endpoint_reported"] = reported
    if info["upscaled"]:
        result["note"] = (f"The model returned {info['source_pixels']}; the result was enlarged {info['scale']}x "
                          f"to reach {w}x{h}, so fine detail is softer than a native render. Say so when it "
                          "matters (print, large displays).")
    return result


# --------------------------------------------------------------------------- #
# Several images at once
# --------------------------------------------------------------------------- #
def _item_error(exc: BaseException) -> Dict[str, Any]:
    """The same error shape the single tool returns, for one item of a batch."""
    from .account import ConfigError
    if isinstance(exc, PolicyError):
        return {"success": False, "error": str(exc), "kind": "not_allowed"}
    if isinstance(exc, ResultError):
        return {"success": False, "error": str(exc), "kind": exc.kind, **exc.details}
    if isinstance(exc, client.ImageAPIError):
        return {"success": False, "error": str(exc), "kind": "endpoint_error", "http_status": exc.status}
    if isinstance(exc, ConfigError):
        return {"success": False, "error": str(exc), "kind": "not_configured"}
    logger.warning("image-create: unexpected failure in a batch item", exc_info=exc)
    return {"success": False, "error": f"failed unexpectedly ({type(exc).__name__})", "kind": "error"}


def _render_item(acct: Account, job: Job, key: str, deadline: Optional[float]) -> Dict[str, Any]:
    try:
        return render(acct, job, key, deadline)
    except Exception as exc:
        return _item_error(exc)


def _run_jobs(acct: Account, jobs: Dict[int, Job], budget: float) -> Dict[int, Dict[str, Any]]:
    """Render ``jobs`` at the same time, one thread each, and wait ``budget`` seconds for them.

    Returns one result per job, under the job's own number. A job not done in time is ``still_running``:
    its request is left to finish and its file is still saved, but no further attempt is started.
    """
    key = acct.key()                             # read once, here, where the profile's secrets are in scope
    fixed = replace(acct, secret=lambda name, _k=key, _n=acct.key_env: _k if name == _n else None)
    deadline = time.monotonic() + budget
    pool = ThreadPoolExecutor(max_workers=len(jobs), thread_name_prefix="image-create")
    futures = {pool.submit(contextvars.copy_context().run, _render_item, fixed, job, key, deadline): i
               for i, job in jobs.items()}
    done, pending = wait(futures, timeout=budget)
    pool.shutdown(wait=False)                    # a late image still finishes and saves its file
    results = {futures[future]: future.result() for future in done}
    for future in pending:
        job = jobs[futures[future]]
        results[futures[future]] = {
            "success": False, "kind": "still_running", "image": str(job.path),
            "error": f"not finished after {round(budget)} seconds; it keeps running and is saved to this "
                     "path if it succeeds. Check for the file later instead of asking again."}
    return results


def create_batch(acct: Account, items: Any, *, wait_seconds: Optional[float] = None) -> Dict[str, Any]:
    """Create several images at once: every item is checked first, then all run in parallel.

    One item failing does not fail the others. Results come back in the order of ``items``. An item
    still running when the wait ends is reported with the path it will be saved to.
    """
    if not isinstance(items, list) or not items:
        raise PolicyError("images must be a non-empty list of {prompt, width, height, ...}")
    limit = acct.max_parallel
    if len(items) > limit:
        raise PolicyError(f"at most {limit} images per batch, got {len(items)}; split them over several "
                          "image_create_batch calls")
    results: List[Optional[Dict[str, Any]]] = [None] * len(items)
    jobs: Dict[int, Job] = {}
    taken = set()
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            results[i] = {"success": False, "error": "each image must be an object", "kind": "not_allowed"}
            continue
        try:
            job = prepare(acct, prompt=item.get("prompt"), width=item.get("width"), height=item.get("height"),
                          references=item.get("references"), output_path=str(item.get("output_path") or ""),
                          transparent=item.get("transparent", False))
        except PolicyError as exc:
            results[i] = _item_error(exc)
            continue
        if job.path in taken:
            results[i] = {"success": False, "kind": "not_allowed",
                          "error": f"another image in this batch is also saved to {job.path}"}
            continue
        taken.add(job.path)
        jobs[i] = job

    started = time.monotonic()
    if jobs:
        budget = acct.batch_seconds if wait_seconds is None else wait_seconds
        for i, result in _run_jobs(acct, jobs, budget).items():
            results[i] = result
    ok = sum(1 for r in results if r and r.get("success"))
    return {"success": ok == len(items), "created": ok, "failed": len(items) - ok,
            "seconds": round(time.monotonic() - started, 1), "images": results}
