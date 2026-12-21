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

from . import account, cli, ops, tools as own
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


def _own_deadline(_args: Any = None) -> Any:
    """Seconds one call may block: the profile's wait, plus the time to write the answer.

    When the profile cannot be read here, the longest wait a profile can set is declared: the tool
    still answers at its own wait, and a deadline that is too long costs nothing, while one that is
    too short ends a call the tool was still right to wait for."""
    try:
        acct = account.resolve()
    except Exception:
        acct = None
    return (acct.batch_seconds if acct is not None else float(account.MAX_WAIT)) + own.ANSWER_SECONDS


def _declare_deadline(ctx: Any, name: str, handler: Callable[..., str]) -> bool:
    """Tell Hermes how long this tool may run, so a wait longer than its deadline for every tool
    (``timeouts.tools.sequential_call``, 420 s) does not end in a bare timeout.

    Hermes' tool registry has this per tool (``ToolEntry.deadline_floor``: "plugin tools can declare
    one too"), and it only ever lengthens the deadline. ``ctx.register_tool`` has no argument for it on
    Hermes 1.0.7, so it is set on the entry this plugin just registered. On a Hermes without it nothing
    is declared, and the tool handlers keep the wait under the stock deadline instead.
    """
    try:
        from tools.registry import registry
        scope = getattr(getattr(ctx, "_manager", None), "scope_key", None)
        for entry in (registry.get_entry(name, scope=scope) if scope else None, registry.get_entry(name)):
            if entry is not None and entry.handler is handler and hasattr(entry, "deadline_floor"):
                entry.deadline_floor = _own_deadline
                return True
    except Exception:
        logger.debug("image-create: this Hermes has no per-tool deadline", exc_info=True)
    return False


def register(ctx: Any) -> None:
    account.bind(ctx)
    for name, handler, available, emoji in TOOLS:
        schema = SCHEMAS[name]
        wrapped = _with_session(handler)
        try:
            ctx.register_tool(name=name, toolset=TOOLSET, schema=schema, handler=wrapped,
                              check_fn=available, description=schema["description"], emoji=emoji)
        except Exception:  # one tool failing must not take the other down
            logger.warning("image-create: could not register %s", name, exc_info=True)
            continue
        if name in own.WAITING and _declare_deadline(ctx, name, wrapped):
            own.OWN_DEADLINE.add(name)
        else:
            own.OWN_DEADLINE.discard(name)
    if SKILL_PATH.exists():
        ctx.register_skill("image-create", SKILL_PATH,
                           description="Create an image at an exact pixel size with the image_create tool.")
    ctx.register_cli_command(
        name="image-create", help="Images at an exact pixel size from this profile's images endpoint",
        setup_fn=cli.build_parser, handler_fn=cli.handle,
        description="Each Hermes profile has its own images endpoint, key and model. Use "
                    "`hermes -p <profile> image-create …` for a named profile.")


__all__ = ["register"]
