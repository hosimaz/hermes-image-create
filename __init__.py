"""Image Create plugin for Hermes Agent: registration.

``image_create`` returns an image at exactly the width and height asked for
(``image_create_batch`` makes several at once), from any OpenAI-style images endpoint the profile is
configured with (base URL, key name, model).

Modules (standard library, plus Pillow, which Hermes ships):
  * ``schemas`` — what the model reads about each tool
  * ``tools``   — the tool handlers
  * ``ops``     — the operation (shared by the tool and the CLI)
  * ``fit``     — the ratio line, the size to request, crop and resize
  * ``client``  — the HTTP client (no redirects, key never in errors)
  * ``account`` — the active profile's settings and key, through Hermes
  * ``cli``     — ``hermes image-create …`` (``setup``, ``status``, ``create``, ``batch``)
"""
from __future__ import annotations

import functools
import logging
from pathlib import Path
from typing import Any, Callable

from . import account, cli, ops
from .schemas import SCHEMAS
from .tools import TOOLS, TOOLSET

logger = logging.getLogger(__name__)

PLUGIN_DIR = Path(__file__).resolve().parent
SKILL_PATH = PLUGIN_DIR / "skills" / "image-create" / "SKILL.md"


def _with_session(handler: Callable[..., str]) -> Callable[..., str]:
    """Record the Hermes session of each call for the audit log."""

    @functools.wraps(handler)
    def call(args: Any, **kwargs: Any) -> str:
        token = ops.set_session(str(kwargs.get("session_id") or ""))
        try:
            return handler(args, **kwargs)
        finally:
            ops._SESSION.reset(token)

    return call


def register(ctx: Any) -> None:
    account.bind(ctx)
    for name, handler, available, emoji in TOOLS:
        schema = SCHEMAS[name]
        try:
            ctx.register_tool(name=name, toolset=TOOLSET, schema=schema, handler=_with_session(handler),
                              check_fn=available, description=schema["description"], emoji=emoji)
        except Exception:  # one tool failing must not take the other down
            logger.warning("image-create: could not register %s", name, exc_info=True)
    if SKILL_PATH.exists():
        ctx.register_skill("image-create", SKILL_PATH,
                           description="Create an image at an exact pixel size with the image_create tool.")
    ctx.register_cli_command(
        name="image-create", help="Images at an exact pixel size from this profile's images endpoint",
        setup_fn=cli.build_parser, handler_fn=cli.handle,
        description="Each Hermes profile has its own images endpoint, key and model. Use "
                    "`hermes -p <profile> image-create …` for a named profile.")


__all__ = ["register"]
