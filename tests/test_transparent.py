import json

from PIL import Image

from conftest import configure, hermes, sprite
import hermes_image_create as plugin
from hermes_image_create import cli, fit, tools


def call(**args):
    return json.loads(plugin._with_session(tools.image_create)(args, session_id="s9"))


def audit(home):
    return [json.loads(x) for x in (home / "plugin-data" / "image-create" / "audit.log").read_text().splitlines()]


def test_native_transparency(fake):
    home = configure("ava", fake.url)
    out = call(prompt="A coin", width=512, height=512, transparent=True)
    assert out["success"] and out["transparent"] and out["background_method"].startswith("drawn transparent")
    body = fake.requests[0][2]
    assert body["background"] == "transparent" and body["output_format"] == "png"
    assert fit.TRANSPARENT_LINE in body["prompt"] and "#00FF00" not in body["prompt"]
    img = Image.open(out["image"])
    assert img.mode == "RGBA" and img.size == (512, 512)
    assert img.getpixel((2, 2))[3] == 0 and img.getpixel((256, 256))[3] == 255     # 253 made opaque
    entry = audit(home)[-1]
    assert entry["transparent"] and entry["background"] == "native" and entry["via"] == "tool"


def test_opaque_alpha_off_keeps_model_alpha(fake):
    configure("ava", fake.url, opaque_alpha=255)
    out = call(prompt="A coin", width=512, height=512, transparent=True)
    assert Image.open(out["image"]).getpixel((256, 256))[3] == 253


def test_falls_back_to_chroma_once_when_the_model_draws_a_background(fake):
    configure("ava", fake.url)
    fake.native_alpha = False
    out = call(prompt="A coin", width=512, height=512, transparent=True)
    assert out["success"] and out["attempts"] == 2 and out["background_method"].startswith("drawn on green")
    assert "background" not in fake.requests[1][2] and fit.CHROMA_LINE in fake.requests[1][2]["prompt"]
    img = Image.open(out["image"])
    assert img.getpixel((2, 2))[3] == 0 and img.getpixel((256, 256)) == (200, 30, 30, 255)


def test_chroma_mode(fake):
    configure("ava", fake.url, transparency="chroma")
    out = call(prompt="A coin", width=1200, height=628, transparent=True)
    assert out["success"] and out["attempts"] == 1 and "background" not in fake.requests[0][2]
    img = Image.open(out["image"])
    assert img.size == (1200, 628) and img.getpixel((3, 3))[3] == 0 and img.getpixel((600, 314))[3] == 255
    r, g, b, a = img.getpixel((600, 314))
    assert g < 60


def test_background_that_cannot_be_removed_is_an_error(fake):
    configure("ava", fake.url)
    fake.ignore_background = True
    out = call(prompt="A coin", width=512, height=512, transparent=True)
    assert out["success"] is False and out["kind"] == "no_transparency" and len(fake.requests) == 2
    assert Image.open(out["unfitted_image"]).size == (1254, 1254)


def test_transparent_needs_png_or_webp(fake, tmp_path):
    configure("ava", fake.url)
    out = call(prompt="x", width=64, height=64, transparent=True, output_path=str(tmp_path / "a.jpg"))
    assert out["kind"] == "not_allowed" and ".png" in out["error"]
    out = call(prompt="x", width=64, height=64, transparent="true", output_path=str(tmp_path / "a.webp"))
    assert out["success"] and Image.open(out["image"]).mode == "RGBA"


def test_opaque_request_sends_no_background_field(fake):
    configure("ava", fake.url)
    call(prompt="x", width=64, height=64)
    body = fake.requests[0][2]
    assert "background" not in body and "Background:" not in body["prompt"]


def test_transparency_check():
    assert fit.transparency(sprite(400, 400, "transparent"))["transparent"] is True
    assert fit.transparency(sprite(400, 400, "white"))["transparent"] is False
    keyed = fit.chroma_key(sprite(400, 400, "green"))
    assert fit.transparency(keyed)["transparent"] is True


def test_cli_session_from_environment_and_flag(fake, tmp_path, monkeypatch):
    home = configure("ava", fake.url)
    parser = cli.build_parser()
    monkeypatch.setenv("HERMES_SESSION_ID", "20261220_101306_abc")
    assert cli.run_args(parser.parse_args(["create", "--width", "64", "--height", "64", "--prompt", "x",
                                           "--transparent", "--out", str(tmp_path / "a.png")])) == 0
    entry = audit(home)[-1]
    assert entry["session"] == "20261220_101306_abc" and entry["via"] == "cli" and entry["transparent"]
    assert cli.run_args(parser.parse_args(["create", "--width", "64", "--height", "64", "--prompt", "x",
                                           "--session", "explicit", "--out", str(tmp_path / "b.png")])) == 0
    assert audit(home)[-1]["session"] == "explicit"
    monkeypatch.delenv("HERMES_SESSION_ID")
    monkeypatch.setenv("HERMES_SESSION_KEY", "agent:main:rocketchat:dm:x")
    assert cli.run_args(parser.parse_args(["create", "--width", "64", "--height", "64", "--prompt", "x",
                                           "--out", str(tmp_path / "c.png")])) == 0
    assert audit(home)[-1]["session"] == "agent:main:rocketchat:dm:x"
