"""Agent tools. Failures are errors with a reason, never an image that silently has the wrong size."""
from __future__ import annotations

import json
import logging
from typing import Any, Callable, Dict, Optional

from . import account, ops
from .client import ImageAPIError

logger = logging.getLogger(__name__)

TOOLSET = "image_create"

# How long a call waits. Hermes ends any tool call at its own deadline (``timeouts.tools.sequential_call``,
# 420 s unless the profile changed it) and the agent then gets a bare timeout. ``register()`` tells
# Hermes that these tools may run for the profile's ``batch_wait``; where it could, the tool is in
# ``OWN_DEADLINE`` and waits that long. Where it could not, the wait stays under the stock deadline.
WAITING = ("image_create", "image_create_batch")
OWN_DEADLINE: set = set()
STOCK_WAIT = 360.0
ANSWER_SECONDS = 30.0


def wait_seconds(acct: account.Account, tool: str) -> float:
    return acct.batch_seconds if tool in OWN_DEADLINE else min(acct.batch_seconds, STOCK_WAIT)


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
        acct, wait_seconds=wait_seconds(acct, "image_create"), prompt=args.get("prompt"),
        width=args.get("width"), height=args.get("height"),
        references=_list(args, "references"), output_path=str(args.get("output_path") or ""),
        transparent=args.get("transparent", False)))


def image_create_batch(args: Dict[str, Any], **_: Any) -> str:
    images = _list(args, "images")
    for item in images:                       # a model may send each item's references as a JSON string
        if isinstance(item, dict) and "references" in item:
            item["references"] = _list(item, "references")
    return _run(lambda acct: ops.create_batch(acct, images,
                                              wait_seconds=wait_seconds(acct, "image_create_batch")))


def status(acct: account.Account) -> Dict[str, Any]:
    """The profile's settings, with the wait the tools really use under this Hermes."""
    out = ops.status(acct)
    waits = wait_seconds(acct, "image_create")
    if waits < acct.batch_seconds:
        out["warnings"].append(
            f"batch_wait is {round(acct.batch_seconds)} s, but this Hermes ends a tool call at its own "
            f"deadline, so the tools wait {round(waits)} s")
    return {**out, "wait_seconds": waits, "own_deadline": "image_create" in OWN_DEADLINE}


def image_create_status(args: Optional[Dict[str, Any]] = None, **_: Any) -> str:
    return _run(status)


TOOLS = [
    ("image_create", image_create, available, "🖼️"),
    ("image_create_batch", image_create_batch, available, "🖼️"),
    ("image_create_status", image_create_status, available, "🖼️"),
]
