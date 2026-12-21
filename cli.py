"""``hermes image-create …``: the same operation from a shell, for the operator and for sub-agents.

    hermes image-create setup                           # ask for the endpoint, model and key; save; check
    hermes image-create status [--check]
    hermes image-create create --width 1200 --height 628 --prompt "…" [--ref /abs/ref.png] [--out /abs/out.png]
    hermes image-create batch --jobs /abs/jobs.json     # a JSON list of {prompt, width, height, ...}, all at once

Exit codes: 0 ok, 1 error, 2 usage, 4 not allowed, 5 not configured, 6 the endpoint failed, 7 wrong shape or background.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from typing import Optional

from . import account, client, ops, tools
from .client import ImageAPIError


def build_parser(p: Optional[argparse.ArgumentParser] = None) -> argparse.ArgumentParser:
    p = p or argparse.ArgumentParser(prog="hermes image-create")
    p.description = ("Images at an exact pixel size, from this Hermes profile's images endpoint. Use "
                     "`hermes -p <profile> image-create …` for another profile.")
    p.epilog = ("Exit codes: 0 ok, 1 error, 2 usage, 4 not allowed, 5 not configured, 6 the endpoint failed, "
                "7 wrong shape or background.")
    sub = p.add_subparsers(dest="image_create_command")
    sub.add_parser("setup", help="configure this profile's images endpoint, model and key")
    st = sub.add_parser("status", help="endpoint, model, key and limits")
    st.add_argument("--check", action="store_true", help="also ask the endpoint whether it accepts the key "
                                                         "(GET /models; makes no image)")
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


def _check(acct: account.Account) -> dict:
    """Whether the endpoint answers and takes the key, without making an image."""
    status, message = client.probe(base_url=acct.base_url, key=acct.key(), timeout=acct.timeout,
                                   user_agent=acct.user_agent)
    if 200 <= status < 300:
        return {"ok": True, "http_status": status, "message": message}
    if status == 404:
        return {"ok": None, "http_status": status,
                "message": "this endpoint has no /models route, so the key cannot be checked without making an image"}
    if status in (401, 403):
        return {"ok": False, "http_status": status, "message": f"the endpoint refused the key: {message}"}
    return {"ok": False, "http_status": status, "message": message or "no answer"}


def _save_secret(name: str, value: str) -> bool:
    """Store a secret in the active profile's .env with Hermes' own writer."""
    try:
        from hermes_cli.config import save_env_value
    except Exception:
        return False
    try:
        save_env_value(name, value)
        return True
    except Exception as exc:
        print(f"could not save {name}: {exc}", file=sys.stderr)
        return False


def cmd_setup() -> int:
    ctx = account._CTX
    if ctx is None or not callable(getattr(ctx, "set_config", None)):
        print("hermes image-create setup must run inside Hermes (`hermes [-p <profile>] image-create setup`).",
              file=sys.stderr)
        return 5
    now = account.resolve() or account.Account(account.profile_name())
    print(f"Images endpoint for the Hermes profile '{account.profile_name()}'")
    print("Any OpenAI-style images API works (it must have /images/generations): OpenAI itself, a router, a")
    print("self-hosted gateway. Enter keeps the value in [brackets].\n")

    def ask(label: str, current: str) -> str:
        return input(f"{label} [{current}]: ").strip() or current

    values = {"base_url": ask("Base URL, for example https://api.openai.com/v1", now.base_url).rstrip("/"),
              "image_model": ask("Image model, as the endpoint names it", now.model),
              "key_env": ask("Name of the secret that holds the key", now.key_env)}
    key = getpass.getpass("API key (hidden; empty keeps the one already saved under that name): ").strip()
    candidate = account.Account(account.profile_name(), {**now.values, **values})
    try:
        candidate.validate()                     # before anything is saved
    except account.ConfigError as exc:
        print(f"\nNothing was saved: {exc}", file=sys.stderr)
        return 5
    for name, value in values.items():
        ctx.set_config(name, value)
    if key and not _save_secret(candidate.key_env, key):
        print(f"\nSet {candidate.key_env} in this profile's .env yourself; it was not saved.", file=sys.stderr)
        return 5
    acct = account.require()
    if not acct.has_key:
        print(f"\nNo key yet: set {acct.key_env} in this profile's .env.", file=sys.stderr)
        return 5
    print(f"\nSaved: settings in plugins.entries.{account.PLUGIN_ID}.settings, the key in this profile's .env.")
    check = _check(acct)
    print(("Check: " if check["ok"] else "Check failed: " if check["ok"] is False else "Not checked: ")
          + check["message"])
    print("Restart the gateway (or start a new session) so the agent sees the tools.")
    return 6 if check["ok"] is False else 0


def run_args(args: argparse.Namespace) -> int:
    cmd = getattr(args, "image_create_command", None)
    if cmd == "version":
        print(account.VERSION)
        return 0
    if cmd == "setup":
        return cmd_setup()
    if cmd not in ("status", "create", "batch"):
        build_parser().print_help()
        return 2
    try:
        acct = account.require()
        if cmd == "status":
            report = tools.status(acct)
            if getattr(args, "check", False):
                report["check"] = _check(acct)
            _emit(report)
            return 0 if report.get("check", {}).get("ok") is not False else 6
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
