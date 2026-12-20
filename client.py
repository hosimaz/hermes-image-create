"""A small client for OpenAI-style images endpoints. Standard library only.

* ``POST {base_url}/images/generations`` (JSON) for a new image, and
  ``POST {base_url}/images/edits`` when reference images are sent: as JSON with
  data URLs, or as a multipart upload (``image[]``), whichever the endpoint takes.
* Redirects are never followed: urllib would replay the key to wherever a
  redirect points.
* A request the endpoint refused outright (429, 502, 503, 504) or that never
  connected is tried again a few times; anything else is an error at once.
* The key never appears in an error message.
"""
from __future__ import annotations

import base64
import json
import ssl
import time
import urllib.error
import urllib.request
import uuid
from typing import Any, Dict, List, Optional, Tuple

_MAX_RESPONSE = 80 * 1024 * 1024
_MAX_IMAGE = 40 * 1024 * 1024
_RETRY = (429, 502, 503, 504)
_ATTEMPTS = 3


class ImageAPIError(Exception):
    """An API call failed. ``status`` is the HTTP status (0 = no response). Safe to show."""

    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        raise ImageAPIError("the endpoint redirected to another address; set base_url to the final address "
                            "(redirects are not followed so the key cannot leak)", code)


def _opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(_NoRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context()))


def _clean(text: str, key: str) -> str:
    return (text.replace(key, "***") if key else text).strip()


def _error_text(raw: bytes, key: str) -> str:
    text = raw[:4000].decode("utf-8", "replace")
    try:
        data = json.loads(text)
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict) and err.get("message"):
            text = str(err["message"])
        elif isinstance(err, str):
            text = err
        elif isinstance(data, dict) and data.get("message"):
            text = str(data["message"])
    except ValueError:
        pass
    return _clean(text, key)[:500]


def _send(url: str, key: str, body: bytes, content_type: str, timeout: float, user_agent: str) -> Dict[str, Any]:
    headers = {"Authorization": f"Bearer {key}", "Content-Type": content_type, "Accept": "application/json",
               "User-Agent": user_agent}
    last: Optional[ImageAPIError] = None
    for attempt in range(_ATTEMPTS):
        if attempt:
            time.sleep(3 * attempt)
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with _opener().open(req, timeout=timeout) as resp:
                raw = resp.read(_MAX_RESPONSE + 1)
        except ImageAPIError:
            raise
        except urllib.error.HTTPError as exc:
            detail = _error_text(exc.read(8000), key)
            hint = ""
            if exc.code in (401, 403):
                hint = " (check the key, and that the endpoint accepts this client's User-Agent)"
            last = ImageAPIError(f"the images endpoint answered HTTP {exc.code}: {detail or exc.reason}{hint}", exc.code)
            if exc.code in _RETRY:
                continue
            raise last from None
        except (urllib.error.URLError, ConnectionError, ssl.SSLError) as exc:
            last = ImageAPIError(f"could not reach the images endpoint: {_clean(str(getattr(exc, 'reason', exc)), key)}")
            continue
        except TimeoutError:
            raise ImageAPIError(f"the images endpoint did not answer within {int(timeout)} seconds") from None
        if len(raw) > _MAX_RESPONSE:
            raise ImageAPIError("the images endpoint sent more data than the plugin accepts")
        try:
            data = json.loads(raw)
        except ValueError:
            raise ImageAPIError("the images endpoint did not answer with JSON: "
                                + _clean(raw[:200].decode("utf-8", "replace"), key)) from None
        if not isinstance(data, dict):
            raise ImageAPIError("the images endpoint answered with JSON that is not an object")
        return data
    assert last is not None
    raise last


def _multipart(fields: Dict[str, str], files: List[Tuple[str, str, bytes]]) -> Tuple[bytes, str]:
    boundary = "----hermes" + uuid.uuid4().hex
    out: List[bytes] = []
    for name, value in fields.items():
        out += [f"--{boundary}\r\n".encode(), f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode(),
                str(value).encode("utf-8"), b"\r\n"]
    for name, filename, data in files:
        out += [f"--{boundary}\r\n".encode(),
                f'Content-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'.encode(),
                b"Content-Type: image/png\r\n\r\n", data, b"\r\n"]
    out.append(f"--{boundary}--\r\n".encode())
    return b"".join(out), f"multipart/form-data; boundary={boundary}"


def generate(*, base_url: str, key: str, model: str, prompt: str, size: Optional[str], quality: str,
             references: List[bytes], edits_format: str, timeout: float, user_agent: str,
             background: str = "") -> Tuple[bytes, Dict[str, Any]]:
    """One image. ``references`` are PNG bytes. ``background`` is sent as the images API's ``background``
    field (``transparent``) with ``output_format: png``. Returns the image bytes and what the endpoint reported."""
    fields: Dict[str, Any] = {"model": model, "prompt": prompt, "n": 1}
    if size:
        fields["size"] = size
    if quality:
        fields["quality"] = quality
    if background:
        fields["background"] = background
        fields["output_format"] = "png"
    if not references:
        data = _send(f"{base_url}/images/generations", key, json.dumps(fields).encode(), "application/json",
                     timeout, user_agent)
    elif edits_format == "multipart":
        body, ctype = _multipart({k: str(v) for k, v in fields.items()},
                                 [("image[]", f"reference-{i + 1}.png", ref) for i, ref in enumerate(references)])
        data = _send(f"{base_url}/images/edits", key, body, ctype, timeout, user_agent)
    else:
        fields["images"] = [{"image_url": "data:image/png;base64," + base64.b64encode(ref).decode()}
                            for ref in references]
        data = _send(f"{base_url}/images/edits", key, json.dumps(fields).encode(), "application/json",
                     timeout, user_agent)
    if isinstance(data.get("error"), (dict, str)) and not data.get("data"):
        raise ImageAPIError("the images endpoint reported an error: " + _error_text(json.dumps(data).encode(), key))
    items = data.get("data")
    item = items[0] if isinstance(items, list) and items and isinstance(items[0], dict) else None
    if item is None:
        raise ImageAPIError("the images endpoint answered without an image")
    reported = {k: item.get(k, data.get(k)) for k in ("size", "quality") if item.get(k) or data.get(k)}
    if item.get("b64_json"):
        try:
            image = base64.b64decode(item["b64_json"], validate=False)
        except Exception:
            raise ImageAPIError("the images endpoint sent image data that is not valid base64") from None
    elif isinstance(item.get("url"), str) and item["url"].startswith("https://"):
        image = _download(item["url"], timeout, user_agent)
    else:
        raise ImageAPIError("the images endpoint answered without image data")
    if not image or len(image) > _MAX_IMAGE:
        raise ImageAPIError("the images endpoint sent an empty or oversized image")
    return image, reported


def probe(*, base_url: str, key: str, timeout: float, user_agent: str) -> Tuple[int, str]:
    """Ask ``GET {base_url}/models`` with the key: a check of the address and the key that makes no image.

    Returns the HTTP status (0 = no answer) and a short message. Many OpenAI-style services have this
    route; one that does not answers 404, which says nothing about the key.
    """
    req = urllib.request.Request(f"{base_url}/models", method="GET", headers={
        "Authorization": f"Bearer {key}", "Accept": "application/json", "User-Agent": user_agent})
    try:
        with _opener().open(req, timeout=min(timeout, 30)) as resp:
            resp.read(_MAX_RESPONSE // 80)
            return resp.status, "the endpoint answered and accepted the key"
    except ImageAPIError as exc:
        return exc.status, str(exc)
    except urllib.error.HTTPError as exc:
        return exc.code, _error_text(exc.read(8000), key) or str(exc.reason)
    except Exception as exc:
        return 0, _clean(str(getattr(exc, "reason", exc)), key) or type(exc).__name__


def _download(url: str, timeout: float, user_agent: str) -> bytes:
    """Fetch a result the endpoint returned as a URL. The key is not sent here."""
    req = urllib.request.Request(url, headers={"User-Agent": user_agent})
    try:
        with _opener().open(req, timeout=min(timeout, 120)) as resp:
            return resp.read(_MAX_IMAGE + 1)
    except ImageAPIError:
        raise
    except Exception as exc:
        raise ImageAPIError(f"could not download the image the endpoint pointed to ({type(exc).__name__})") from None
