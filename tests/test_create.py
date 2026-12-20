import json
import re
from pathlib import Path

import pytest
import yaml
from PIL import Image

from conftest import FakeImages, ROOT, configure, hermes, png, use
import hermes_image_create as plugin
from hermes_image_create import account, cli, tools


def call(**args):
    return json.loads(plugin._with_session(tools.image_create)(args, session_id="s1"))


def test_exact_size_from_a_backend_that_ignores_size(fake):
    home = configure("ava", fake.url)
    out = call(prompt="A wheel of fortune", width=1200, height=628)
    assert out["success"] and out["width"] == 1200 and out["height"] == 628
    assert Image.open(out["image"]).size == (1200, 628)
    assert out["source_pixels"] == "1733x907" and out["upscaled"] is False and out["attempts"] == 1
    assert out["model"] == "codex/gpt-image-2" and out["endpoint"] == "127.0.0.1"
    assert Path(out["image"]).parent == home / "cache" / "generated" / "images"
    path, headers, body = fake.requests[0]
    assert path == "/v1/images/generations"
    assert body["model"] == "codex/gpt-image-2" and body["n"] == 1 and body["size"] == "1200x640"
    assert body["prompt"] == "A wheel of fortune\n\nOutput format: landscape image, 1.91:1 aspect ratio."
    assert "quality" not in body
    assert headers["User-Agent"].startswith("hermes-image-create/")
    assert FakeImages.KEY not in json.dumps(out)
    log = (home / "plugin-data" / "image-create" / "audit.log").read_text()
    entry = json.loads(log.splitlines()[-1])
    assert entry["ok"] and entry["session"] == "s1" and entry["target"] == "1200x628" and FakeImages.KEY not in log


def test_large_target_is_flagged_as_upscaled(fake):
    configure("ava", fake.url)
    out = call(prompt="A castle", width=1920, height=1080)
    assert Image.open(out["image"]).size == (1920, 1080)
    assert out["upscaled"] is True and "enlarged" in out["note"]


def test_backend_that_honours_size(fake):
    configure("ava", fake.url, quality="high")
    fake.honour_size = True
    out = call(prompt="A castle", width=1920, height=1080)
    assert out["source_pixels"] == "1920x1088" and out["upscaled"] is False
    assert fake.requests[0][2]["quality"] == "high"


def test_send_size_off(fake):
    configure("ava", fake.url, send_size=False)
    call(prompt="x", width=512, height=512)
    assert "size" not in fake.requests[0][2]


def test_wrong_shape_is_asked_again(fake):
    configure("ava", fake.url)
    fake.force = [(1312, 1199)]
    out = call(prompt="A tall tower", width=1080, height=1920)
    assert out["success"] and out["attempts"] == 2 and Image.open(out["image"]).size == (1080, 1920)
    assert "required" not in fake.requests[0][2]["prompt"] and "required" in fake.requests[1][2]["prompt"]


def test_wrong_shape_every_time_is_an_error_not_a_crop(fake):
    home = configure("ava", fake.url, retries=1)
    fake.force = [(1312, 1199), (1254, 1254)]
    out = call(prompt="A tall tower", width=1080, height=1920)
    assert out["success"] is False and out["kind"] == "wrong_shape" and len(fake.requests) == 2
    assert Image.open(out["unfitted_image"]).size == (1254, 1254)      # the closest attempt
    assert [t["pixels"] for t in out["returned"]] == ["1312x1199", "1254x1254"]
    assert all("wrong-shape" in p.name for p in (home / "cache" / "generated" / "images").iterdir())


def test_references_json_and_multipart(fake, tmp_path):
    a, b = tmp_path / "a.png", tmp_path / "b.jpg"
    a.write_bytes(png(600, 300))
    Image.new("RGB", (300, 300), (0, 0, 255)).save(b, format="JPEG")
    configure("ava", fake.url)
    out = call(prompt="Combine them", width=1280, height=720, references=[str(a), str(b)])
    assert out["success"] and out["references_sent"] == 2
    path, _, body = fake.requests[0]
    assert path == "/v1/images/edits" and len(body["images"]) == 2
    assert all(i["image_url"].startswith("data:image/png;base64,") for i in body["images"])

    configure("ava", fake.url, edits_format="multipart")
    out = call(prompt="Combine them", width=1280, height=720, references=json.dumps([str(a), str(b)]))
    assert out["success"] and Image.open(out["image"]).size == (1280, 720)
    path, headers, raw = fake.requests[1]
    assert path == "/v1/images/edits" and headers["Content-Type"].startswith("multipart/form-data")
    assert raw.count(b'name="image[]"') == 2 and b'name="model"\r\n\r\ncodex/gpt-image-2' in raw


def test_references_must_be_local_image_files(fake, tmp_path):
    configure("ava", fake.url, max_references=1)
    secret = tmp_path / "id_rsa"
    secret.write_text("-----BEGIN OPENSSH PRIVATE KEY-----")
    good = tmp_path / "g.png"
    good.write_bytes(png(10, 10))
    for refs, word in (([str(secret)], "only image files"), (["https://example.com/a.png"], "on this machine"),
                       (["relative.png"], "absolute"), ([str(tmp_path / "none.png")], "not found"),
                       ([str(good), str(good)], "at most 1")):
        out = call(prompt="x", width=512, height=512, references=refs)
        assert out["kind"] == "not_allowed" and word in out["error"], out
    assert fake.requests == []


@pytest.mark.parametrize("args,word", [
    (dict(prompt="x", width=4000, height=1000), "3:1"), (dict(prompt="x", width=8, height=8), "between"),
    (dict(prompt="x", width="wide", height=8), "whole number"), (dict(prompt=" ", width=64, height=64), "prompt"),
    (dict(prompt="x", width=64, height=64, output_path="out.png"), "absolute"),
    (dict(prompt="x", width=64, height=64, output_path="/tmp/out.gif"), ".png"),
])
def test_requests_the_tool_refuses(fake, args, word):
    configure("ava", fake.url)
    out = call(**args)
    assert out["kind"] == "not_allowed" and word in out["error"] and fake.requests == []


def test_output_path_and_no_overwrite(fake, tmp_path):
    configure("ava", fake.url)
    target = tmp_path / "deep" / "banner.jpg"
    out = call(prompt="x", width=1200, height=628, output_path=str(target))
    assert out["image"] == str(target) and out["format"] == "jpeg"
    img = Image.open(target)
    assert img.format == "JPEG" and img.size == (1200, 628)
    again = call(prompt="x", width=1200, height=628, output_path=str(target))
    assert again["kind"] == "not_allowed" and "already exists" in again["error"]


def test_endpoint_errors_never_show_the_key(fake):
    configure("ava", fake.url)
    fake.fail = [400]
    out = call(prompt="x", width=512, height=512)
    assert out["kind"] == "endpoint_error" and out["http_status"] == 400 and "upstream said no" in out["error"]
    assert FakeImages.KEY not in json.dumps(out)
    fake.fail = [503, 429]                       # refused outright: tried again
    assert call(prompt="x", width=512, height=512)["success"]
    fake.fail = [401]
    out = call(prompt="x", width=512, height=512)
    assert out["http_status"] == 401 and "User-Agent" in out["error"]


def test_redirects_are_not_followed(fake):
    configure("ava", fake.url)
    fake.redirect_to = "http://127.0.0.1:9/steal"
    out = call(prompt="x", width=512, height=512)
    assert out["kind"] == "endpoint_error" and "redirect" in out["error"] and len(fake.requests) == 1


def test_bad_answers(fake):
    configure("ava", fake.url)
    for body, word in ((b"<html>blocked</html>", "JSON"), (b'{"data": []}', "without an image"),
                       (b'{"data": [{"b64_json": "aGVsbG8="}]}', "not a readable image"),
                       (b'{"error": {"message": "model not supported"}}', "model not supported")):
        fake.body_override = body
        out = call(prompt="x", width=512, height=512)
        assert out["kind"] == "endpoint_error" and word in out["error"], out


def test_configuration(fake):
    assert tools.available() is False
    out = call(prompt="x", width=512, height=512)
    assert out["kind"] == "not_configured"
    configure("ava", fake.url, key=None)
    assert tools.available() is True
    out = call(prompt="x", width=512, height=512)
    assert out["kind"] == "not_configured" and "ROUTER_API_KEY" in out["error"]
    status = json.loads(tools.image_create_status({}))
    assert status["key_set"] is False and status["warnings"] and status["model"] == "codex/gpt-image-2"
    for settings, word in ((dict(key_env="sk-live-not-a-name!"), "NAME"), (dict(quality="ultra"), "quality"),
                           (dict(edits_format="xml"), "edits_format"), (dict(output_dir="rel/dir"), "absolute")):
        configure("ava", fake.url, **settings)
        assert word in call(prompt="x", width=512, height=512)["error"]
    for url in ("http://images.example.com/v1", "ftp://x/v1", "https://user:pw@x.example/v1"):
        configure("ava", url)
        assert call(prompt="x", width=512, height=512)["kind"] == "not_configured"
    assert fake.requests == []


def test_profiles_use_their_own_endpoint_and_key(fake):
    configure("ava", fake.url)
    configure("kaveh", fake.url, key="another-key", key_env="OTHER_KEY", image_model="m2")
    assert call(prompt="x", width=512, height=512)["http_status"] == 401
    assert fake.requests[-1][2]["model"] == "m2"
    use("ava")
    assert call(prompt="x", width=512, height=512)["success"]
    use("nobody")
    assert tools.available() is False


def test_registration_and_manifest():
    ctx = hermes()
    plugin.register(ctx)
    manifest = yaml.safe_load((ROOT / "plugin.yaml").read_text())
    assert set(ctx.tools) == set(manifest["provides_tools"]) == {"image_create", "image_create_batch", "image_create_status"}
    assert all(t["toolset"] == "image_create" for t in ctx.tools.values())
    assert ctx.skills["image-create"].exists() and "image-create" in ctx.commands
    assert {k: v["default"] for k, v in manifest["config_schema"].items()} == account.DEFAULTS
    assert manifest["version"] == account.VERSION
    assert re.search(rf"^## {re.escape(account.VERSION)}\b", (ROOT / "CHANGELOG.md").read_text(), re.M)


def test_cli(fake, tmp_path, capsys):
    parser = cli.build_parser()
    assert cli.run_args(parser.parse_args(["status"])) == 5
    configure("ava", fake.url)
    capsys.readouterr()
    assert cli.run_args(parser.parse_args(["status"])) == 0
    assert json.loads(capsys.readouterr().out)["key_set"] is True
    out = tmp_path / "o.png"
    pf = tmp_path / "p.txt"
    pf.write_text("A red ball")
    rc = cli.run_args(parser.parse_args(["create", "--width", "1080", "--height", "1920", "--prompt-file", str(pf),
                                         "--out", str(out)]))
    assert rc == 0 and Image.open(out).size == (1080, 1920)
    assert cli.run_args(parser.parse_args(["create", "--width", "9000", "--height", "1920", "--prompt", "x"])) == 4
    fake.fail = [400]
    assert cli.run_args(parser.parse_args(["create", "--width", "512", "--height", "512", "--prompt", "x"])) == 6
