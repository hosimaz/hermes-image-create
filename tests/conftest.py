"""Fixtures: the plugin bound as ``hermes_image_create``, a stand-in for Hermes, and a fake images endpoint.

The fake models what was measured on ChatGPT-login image backends: the ``size`` field is ignored, every
image is about 1.57 megapixels, and the shape follows the ``Output format: … R aspect ratio.`` line of
the prompt (square-ish when there is none). No network and no Hermes install needed.
"""
from __future__ import annotations

import base64
import importlib.util
import io
import json
import math
import os
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
PKG = "hermes_image_create"


def _bind():
    if PKG in sys.modules:
        return sys.modules[PKG]
    spec = importlib.util.spec_from_file_location(PKG, ROOT / "__init__.py", submodule_search_locations=[str(ROOT)])
    mod = importlib.util.module_from_spec(spec)
    sys.modules[PKG] = mod
    spec.loader.exec_module(mod)
    return mod


_bind()


def png(width, height, color=(200, 30, 30)):
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="PNG")
    return buf.getvalue()


def sprite(width, height, background, noise=False):
    """A red disc on ``background``: "transparent" (alpha 0 around, 253 inside, as the real models do),
    "green" (flat #00FF00) or "white". ``noise`` scatters alpha 1-6 pixels over the whole transparent
    canvas, edge to edge, as the real models do."""
    from PIL import ImageDraw
    mode = "RGBA" if background == "transparent" else "RGB"
    fill = {"transparent": (0, 0, 0, 0), "green": (0, 255, 0), "white": (255, 255, 255)}[background]
    img = Image.new(mode, (width, height), fill)
    disc = (200, 30, 30, 253) if mode == "RGBA" else (200, 30, 30)
    draw = ImageDraw.Draw(img)
    if noise and mode == "RGBA":
        for i in range(0, width * height, 37):
            draw.point((i % width, (i // width * 7) % height), fill=(90, 90, 90, 1 + i % 6))
        draw.point((0, 0), fill=(90, 90, 90, 2))
        draw.point((width - 1, height - 1), fill=(90, 90, 90, 2))
    draw.ellipse((width // 4, height // 4, 3 * width // 4, 3 * height // 4), fill=disc)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class FakeImages:
    KEY = "sk-test-SECRETSECRET"

    def __init__(self):
        self.url = ""
        self.requests = []              # (path, headers, parsed body or raw bytes)
        self.force = []                 # sizes to return first, whatever the prompt says
        self.fail = []                  # statuses to answer first
        self.redirect_to = None
        self.honour_size = False        # a backend that does what `size` says
        self.as_url = False
        self.body_override = None
        self.native_alpha = True        # honours background: transparent
        self.ignore_background = False  # draws a white background whatever it is asked
        self.noise = False              # faint alpha noise over a transparent canvas
        self.delay = 0.0                # seconds each image takes
        self.fail_prompts = ()          # prompts containing one of these get a 500
        self.hook = None                # called while an image is being made
        self.models_status = None       # what GET /models answers; None: 200 with the right key, else 401
        self.gets = []                  # (path, headers) of GET requests
        self.active = 0
        self.peak = 0
        self._lock = threading.Lock()

    def shape_for(self, prompt):
        m = re.search(r"Output format: \w+ image, ([\d.]+):([\d.]+) aspect ratio", prompt or "")
        ratio = float(m.group(1)) / float(m.group(2)) if m else 1312 / 1199
        h = math.sqrt(1_572_864 / ratio)
        return round(h * ratio), round(h)

    def handle(self, path, headers, body):
        with self._lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            if self.delay:                  # not time.sleep: the clean_env fixture turns that off
                threading.Event().wait(self.delay)
            return self._handle(path, headers, body)
        finally:
            with self._lock:
                self.active -= 1

    def _handle(self, path, headers, body):
        ctype = headers.get("Content-Type", "")
        parsed = json.loads(body) if ctype.startswith("application/json") else body
        self.requests.append((path, dict(headers), parsed))
        if self.hook:
            self.hook()
        if self.redirect_to:
            return 302, {"Location": self.redirect_to}, b""
        if self.fail:
            status = self.fail.pop(0)
            return status, {}, json.dumps({"error": {"message": f"upstream said no, key {self.KEY}"}}).encode()
        if headers.get("Authorization") != f"Bearer {self.KEY}":
            return 401, {}, json.dumps({"error": {"message": "bad key"}}).encode()
        if self.body_override is not None:
            return 200, {}, self.body_override
        if isinstance(parsed, dict):
            prompt, size = parsed.get("prompt"), parsed.get("size")
        else:
            text = parsed.decode("latin-1")
            prompt = re.search(r'name="prompt"\r\n\r\n(.*?)\r\n--', text, re.S).group(1)
            size = (re.search(r'name="size"\r\n\r\n(.*?)\r\n', text) or [None, None])[1]
        if any(word in (prompt or "") for word in self.fail_prompts):
            return 500, {}, json.dumps({"error": {"message": "this one failed"}}).encode()
        if self.force:
            w, h = self.force.pop(0)
        elif self.honour_size and size:
            w, h = (int(x) for x in size.split("x"))
        else:
            w, h = self.shape_for(prompt)
        wants_alpha = isinstance(parsed, dict) and parsed.get("background") == "transparent"
        if self.ignore_background:
            data = sprite(w, h, "white")
        elif wants_alpha and self.native_alpha:
            data = sprite(w, h, "transparent", noise=self.noise)
        elif "#00FF00" in (prompt or ""):
            data = sprite(w, h, "green")
        elif wants_alpha:
            data = sprite(w, h, "white")
        else:
            data = png(w, h)
        if self.as_url:
            return 200, {}, json.dumps({"data": [{"url": "https://images.invalid/x.png"}]}).encode()
        return 200, {}, json.dumps({"created": 1, "data": [{"b64_json": base64.b64encode(data).decode()}],
                                    "usage": {"total_tokens": 1}}).encode()


@pytest.fixture
def fake():
    state = FakeImages()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            status, headers, payload = state.handle(self.path, self.headers, body)
            self.send_response(status)
            for k, v in {"Content-Type": "application/json", **headers}.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            state.gets.append((self.path, dict(self.headers)))
            status = state.models_status or (200 if self.headers.get("Authorization") == f"Bearer {state.KEY}" else 401)
            payload = json.dumps({"data": []} if status == 200 else {"error": {"message": "no"}}).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    state.url = f"http://127.0.0.1:{httpd.server_address[1]}/v1"
    yield state
    httpd.shutdown()


class FakeHermes:
    """Per-profile settings, per-profile secrets, and which profile is being served."""

    def __init__(self, root: Path):
        self.root = root
        self.settings = {}
        self.secrets = {}
        self.active = "default"
        self.tools = {}
        self.skills = {}
        self.commands = {}

    @property
    def profile_name(self):
        return self.active

    def home(self, name=None):
        name = name or self.active
        return self.root / ".hermes" if name == "default" else self.root / ".hermes" / "profiles" / name

    def get_config(self, key, default=None):
        return self.settings.get(self.active, {}).get(key, default)

    def set_config(self, key, value):
        self.settings.setdefault(self.active, {})[key] = value

    def get_secret(self, name):
        return self.secrets.get(self.active, {}).get(name)

    def data_dir(self):
        path = self.home() / "plugin-data" / "image-create"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def register_tool(self, **kw):
        self.tools[kw["name"]] = kw

    def register_skill(self, name, path, description=""):
        self.skills[name] = path

    def register_cli_command(self, **kw):
        self.commands[kw["name"]] = kw


def hermes() -> FakeHermes:
    from hermes_image_create import account

    return account._CTX


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    for key in list(os.environ):
        if key.startswith("IMAGE_CREATE") or key == "HERMES_HOME" or key.endswith("_API_KEY"):
            monkeypatch.delenv(key, raising=False)
    home = tmp_path / "home"
    (home / ".hermes").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    from hermes_image_create import account, client

    fake_hermes = FakeHermes(home)
    account.bind(fake_hermes)
    monkeypatch.setattr(account, "get_secret", lambda name: account._CTX.get_secret(name))
    monkeypatch.setattr(account, "data_dir", lambda: account._CTX.data_dir())
    monkeypatch.setattr(account, "hermes_home", lambda: account._CTX.home())
    monkeypatch.setattr(client.time, "sleep", lambda s: None)
    yield home
    account.bind(None)


def configure(name, url, *, key=FakeImages.KEY, key_env="ROUTER_API_KEY", **settings):
    """Configure profile ``name`` and serve it."""
    h = hermes()
    h.settings[name] = {"base_url": url, "image_model": "codex/gpt-image-2", "key_env": key_env, **settings}
    h.secrets[name] = {key_env: key} if key else {}
    h.active = name
    return h.home(name)


def use(name):
    hermes().active = name
