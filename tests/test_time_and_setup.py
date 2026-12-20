"""A tool call answers in time, an existing file is never replaced, and the guided setup."""
import json
import threading
from pathlib import Path

from PIL import Image

from conftest import FakeImages, configure, hermes
import hermes_image_create as plugin
from hermes_image_create import account, cli, ops, tools


def call(**args):
    return json.loads(plugin._with_session(tools.image_create)(args, session_id="s1"))


def wait_for(check, seconds=10.0):
    for _ in range(int(seconds * 10)):
        if check():
            return True
        threading.Event().wait(0.1)
    return False


def test_one_image_that_is_not_ready_in_time_is_reported_and_still_saved(fake, tmp_path):
    configure("ava", fake.url)
    fake.delay = 1.2
    target = tmp_path / "slow.png"
    out = ops.create_in_time(account.require(), prompt="slow", width=64, height=64, output_path=str(target),
                             wait_seconds=0.2)
    assert out["success"] is False and out["kind"] == "still_running" and out["image"] == str(target)
    assert wait_for(target.exists) and Image.open(target).size == (64, 64)


def test_the_tool_goes_through_the_timed_path(fake, monkeypatch):
    configure("ava", fake.url)
    seen = {}
    real = ops._run_jobs
    monkeypatch.setattr(ops, "_run_jobs", lambda acct, jobs, budget: seen.update(budget=budget) or real(acct, jobs, budget))
    assert call(prompt="x", width=64, height=64)["success"]
    assert seen["budget"] == 360.0                      # the batch_wait default, under Hermes' 420 s deadline


def test_no_new_attempt_once_the_caller_has_stopped_waiting(fake, tmp_path):
    configure("ava", fake.url)
    fake.delay = 0.6
    fake.force = [(1312, 1199), (1312, 1199), (1312, 1199)]      # a wrong shape for a tall target, every time
    target = tmp_path / "tall.png"
    out = ops.create_in_time(account.require(), prompt="tower", width=1080, height=1920, output_path=str(target),
                             wait_seconds=0.2)
    assert out["kind"] == "still_running"
    leftover = lambda: list(tmp_path.glob("tall_wrong-shape_*.png"))
    assert wait_for(leftover)                                    # the attempt in flight finished ...
    threading.Event().wait(0.8)
    assert len(fake.requests) == 1 and not target.exists()       # ... and no second one was started
    entries = [json.loads(x) for x in (hermes().home() / "plugin-data" / "image-create" / "audit.log")
               .read_text().splitlines()]
    assert entries[-1]["ok"] is False and entries[-1]["error"] == "wrong shape" and entries[-1]["attempts"] == 1


def test_a_file_that_appears_while_the_image_is_made_is_not_replaced(fake, tmp_path):
    configure("ava", fake.url)
    target = tmp_path / "icon.png"
    fake.hook = lambda: target.write_bytes(b"someone else's file")
    out = call(prompt="x", width=64, height=64, output_path=str(target))
    assert out["success"] and out["image"] != str(target) and "No file was replaced" in out["note_path"]
    assert target.read_bytes() == b"someone else's file"
    saved = Path(out["image"])
    assert saved.parent == tmp_path and saved.name.startswith("icon_") and Image.open(saved).size == (64, 64)
    assert sorted(p.name for p in tmp_path.iterdir() if p.is_file()) == sorted([target.name, saved.name])  # no temp file


def test_write_without_hard_links(tmp_path, monkeypatch):
    def no_links(src, dst):
        raise OSError("links are not supported here")
    monkeypatch.setattr(ops.os, "link", no_links)
    first = ops._write(tmp_path / "a.png", b"one")
    second = ops._write(tmp_path / "a.png", b"two")
    assert first == tmp_path / "a.png" and first.read_bytes() == b"one"
    assert second != first and second.read_bytes() == b"two"


def answers(monkeypatch, typed, key):
    typed = iter(typed)
    monkeypatch.setattr("builtins.input", lambda prompt="": next(typed))
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": key)
    saved = {}
    monkeypatch.setattr(cli, "_save_secret", lambda name, value: (
        saved.update({name: value}), hermes().secrets.setdefault(hermes().active, {}).update({name: value}))[0] is None)
    return saved


def test_setup_saves_the_settings_and_the_key_and_checks_them(fake, monkeypatch, capsys):
    hermes().active = "ava"
    saved = answers(monkeypatch, [fake.url + "/", "codex/gpt-image-2", "ROUTER_API_KEY"], FakeImages.KEY)
    assert cli.run_args(cli.build_parser().parse_args(["setup"])) == 0
    assert hermes().settings["ava"] == {"base_url": fake.url, "image_model": "codex/gpt-image-2",
                                        "key_env": "ROUTER_API_KEY"}
    assert saved == {"ROUTER_API_KEY": FakeImages.KEY}
    text = capsys.readouterr()
    assert "accepted the key" in text.out and FakeImages.KEY not in text.out + text.err
    assert fake.gets[0][0] == "/v1/models" and fake.requests == []          # checked without making an image
    assert call(prompt="x", width=64, height=64)["success"]


def test_setup_keeps_what_is_there_on_enter_and_reports_a_refused_key(fake, monkeypatch, capsys):
    configure("ava", fake.url, key="a-wrong-key")
    saved = answers(monkeypatch, ["", "", ""], "")
    assert cli.run_args(cli.build_parser().parse_args(["setup"])) == 6
    assert hermes().settings["ava"]["base_url"] == fake.url and saved == {}
    text = capsys.readouterr()
    assert "refused the key" in text.out and "a-wrong-key" not in text.out + text.err


def test_setup_saves_nothing_when_the_address_is_not_usable(fake, monkeypatch, capsys):
    hermes().active = "ava"
    saved = answers(monkeypatch, ["http://images.example.com/v1", "m", "SOME_KEY"], "k")
    assert cli.run_args(cli.build_parser().parse_args(["setup"])) == 5
    assert "ava" not in hermes().settings and saved == {} and "Nothing was saved" in capsys.readouterr().err


def test_status_check(fake, capsys):
    configure("ava", fake.url)
    parser = cli.build_parser()
    assert cli.run_args(parser.parse_args(["status", "--check"])) == 0
    assert json.loads(capsys.readouterr().out)["check"]["ok"] is True
    fake.models_status = 404                                     # a service without the /models route
    assert cli.run_args(parser.parse_args(["status", "--check"])) == 0
    check = json.loads(capsys.readouterr().out)["check"]
    assert check["ok"] is None and "cannot be checked" in check["message"]
    fake.models_status = None
    configure("ava", fake.url, key="a-wrong-key")
    assert cli.run_args(parser.parse_args(["status", "--check"])) == 6
    out = capsys.readouterr().out
    assert json.loads(out)["check"]["ok"] is False and "a-wrong-key" not in out
    assert "check" not in json.loads(tools.image_create_status({}))     # the agent's status tool makes no request
