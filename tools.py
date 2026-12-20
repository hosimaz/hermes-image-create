"""Agent tools. Failures are errors with a reason, never an image that silently has the wrong size."""
from __future__ import annotations

import json
import logging
from typing import Any, Callable, Dict, Optional

from . import account, ops
from .client import ImageAPIError

logger = logging.getLogger(__name__)

TOOLSET = "image_create"


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)


def _error(message: str, kind: str, **extra: Any) -> str:
    return _json({"success": False, "error": message, "kind": kind, **extra})


def _list(args: Dict[str, Any], key: str) -> list:
    """A list a model may have sent as a JSON string or a single value."""
    value = (args or {}).get(key)
    if isinstance(value, str) and value.strip()[:1] == "[":
        try:
            value = json.loads(value)
        except ValueError:
            raise ops.PolicyError(f"{key} is not a valid list") from None
    if value in (None, ""):
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def _run(fn: Callable[[account.Account], Any]) -> str:
    try:
        return _json(fn(account.require()))
    except account.ConfigError as exc:
        return _error(str(exc), "not_configured")
    except ops.PolicyError as exc:
        return _error(str(exc), "not_allowed")
    except ops.ResultError as exc:
        return _error(str(exc), exc.kind, **exc.details)
    except ImageAPIError as exc:
        return _error(str(exc), "endpoint_error", http_status=exc.status)
    except Exception as exc:  # never a traceback into the conversation
        logger.warning("image-create: unexpected failure", exc_info=True)
        return _error(f"image_create failed unexpectedly ({type(exc).__name__})", "error")


def available() -> bool:
    """Visible once the profile has a base_url, so a missing key is explained, not hidden."""
    try:
        return account.resolve() is not None
    except Exception:  # pragma: no cover - defensive
        return False


def image_create(args: Dict[str, Any], **_: Any) -> str:
    args = args or {}
    return _run(lambda acct: ops.create_in_time(
        acct, prompt=args.get("prompt"), width=args.get("width"), height=args.get("height"),
        references=_list(args, "references"), output_path=str(args.get("output_path") or ""),
        transparent=args.get("transparent", False)))


def image_create_batch(args: Dict[str, Any], **_: Any) -> str:
    images = _list(args, "images")
    for item in images:                       # a model may send each item's references as a JSON string
        if isinstance(item, dict) and "references" in item:
            item["references"] = _list(item, "references")
    return _run(lambda acct: ops.create_batch(acct, images))


def image_create_status(args: Optional[Dict[str, Any]] = None, **_: Any) -> str:
    return _run(ops.status)


TOOLS = [
    ("image_create", image_create, available, "🖼️"),
    ("image_create_batch", image_create_batch, available, "🖼️"),
    ("image_create_status", image_create_status, available, "🖼️"),
]
