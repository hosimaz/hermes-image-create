"""``hermes image-create …``: the same operation from a shell, for the operator and for sub-agents.

    hermes image-create status
    hermes image-create create --width 1200 --height 628 --prompt "…" [--ref /abs/ref.png] [--out /abs/out.png]
    hermes image-create batch --jobs /abs/jobs.json     # a JSON list of {prompt, width, height, ...}, all at once

Exit codes: 0 ok, 1 error, 2 usage, 4 not allowed, 5 not configured, 6 the endpoint failed, 7 wrong shape or background.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Optional

from . import account, ops
from .client import ImageAPIError


def build_parser(p: Optional[argparse.ArgumentParser] = None) -> argparse.ArgumentParser:
    p = p or argparse.ArgumentParser(prog="hermes image-create")
    p.description = ("Images at an exact pixel size, from this Hermes profile's images endpoint. Use "
                     "`hermes -p <profile> image-create …` for another profile.")
    p.epilog = ("Exit codes: 0 ok, 1 error, 2 usage, 4 not allowed, 5 not configured, 6 the endpoint failed, "
                "7 wrong shape or background.")
    sub = p.add_subparsers(dest="image_create_command")
    sub.add_parser("status", help="endpoint, model, key and limits")
    sub.add_parser("version")
    s = sub.add_parser("create", help="create one image at an exact size")
    s.add_argument("--width", required=True, type=int)
    s.add_argument("--height", required=True, type=int)
    group = s.add_mutually_exclusive_group(required=True)
    group.add_argument("--prompt", help="what to draw (no size or aspect ratio)")
    group.add_argument("--prompt-file", help="file holding the prompt")
    s.add_argument("--ref", action="append", default=[], help="absolute path of a reference image (repeatable)")
    s.add_argument("--out", default="", help="absolute path to save to (.png, .jpg, .webp)")
    s.add_argument("--transparent", action="store_true", help="transparent background (.png or .webp)")
    s.add_argument("--session", default="", help="Hermes session id for the audit log (default: from the "
                                                 "environment the agent's terminal sets)")
    b = sub.add_parser("batch", help="create several images at once, in parallel")
    b.add_argument("--jobs", required=True, help="JSON file: a list of {prompt, width, height, transparent, "
                                                 "references, output_path}")
    b.add_argument("--session", default="", help="Hermes session id for the audit log")
    return p


_SESSION_ENV = ("HERMES_SESSION_ID", "HERMES_SESSION_KEY")


def _session(args: argparse.Namespace) -> str:
    """The calling agent's session, so the audit log can tie a shell run to its chat."""
    explicit = str(getattr(args, "session", "") or "").strip()
    if explicit:
        return explicit
    for name in _SESSION_ENV:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return ""


def _emit(data) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str))


def run_args(args: argparse.Namespace) -> int:
    cmd = getattr(args, "image_create_command", None)
    if cmd == "version":
        print(account.VERSION)
        return 0
    if cmd not in ("status", "create", "batch"):
        build_parser().print_help()
        return 2
    try:
        acct = account.require()
        if cmd == "status":
            _emit(ops.status(acct))
            return 0
        if cmd == "batch":
            with open(args.jobs, encoding="utf-8") as fh:
                try:
                    jobs = json.load(fh)
                except ValueError as exc:
                    raise ops.PolicyError(f"{args.jobs} is not valid JSON: {exc}") from None
            ops.set_session(_session(args), via="cli")
            result = ops.create_batch(acct, jobs, wait_seconds=None)
            _emit(result)
            return 0 if result["success"] else 7
        prompt = args.prompt
        if prompt is None:
            with open(args.prompt_file, encoding="utf-8") as fh:
                prompt = fh.read()
        ops.set_session(_session(args), via="cli")
        _emit(ops.create(acct, prompt=prompt, width=args.width, height=args.height, references=args.ref,
                         output_path=args.out, transparent=args.transparent))
        return 0
    except account.ConfigError as exc:
        print(f"image-create: {exc}", file=sys.stderr)
        return 5
    except ops.PolicyError as exc:
        print(f"image-create: {exc}", file=sys.stderr)
        return 4
    except ops.ResultError as exc:
        print(f"image-create: {exc}", file=sys.stderr)
        _emit({"kind": exc.kind, **exc.details})
        return 7
    except ImageAPIError as exc:
        print(f"image-create: {exc}", file=sys.stderr)
        return 6
    except OSError as exc:
        print(f"image-create: {exc}", file=sys.stderr)
        return 1


def handle(args: argparse.Namespace) -> None:
    """Hermes ignores a command's return value, so exit with it."""
    rc = run_args(args)
    if rc:
        sys.exit(rc)
