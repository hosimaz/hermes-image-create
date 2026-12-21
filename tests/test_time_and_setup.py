"""A tool call answers in time, an existing file is never replaced, and the guided setup."""
import json
import threading
from pathlib import Path

from PIL import Image

from conftest import FakeImages, configure, hermes, use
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


# --------------------------------------------------------------------------- the name of a file saved beside
def test_the_name_beside_a_taken_one_carries_the_time(fake, tmp_path, monkeypatch):
    configure("ava", fake.url)
    monkeypatch.setattr(ops.time, "strftime", lambda fmt, *a: "20261221_101530" if fmt == "%Y%m%d_%H%M%S" else "t")
    target = tmp_path / "coin.png"
    fake.hook = lambda: target.write_bytes(b"first")
    out = call(prompt="x", width=64, height=64, output_path=str(target))
    assert out["image"] == str(tmp_path / "coin_20261221_101530.png") and target.read_bytes() == b"first"


def test_two_files_in_the_same_second_get_a_counter(tmp_path, monkeypatch):
    monkeypatch.setattr(ops.time, "strftime", lambda fmt, *a: "20261221_101530")
    target = tmp_path / "coin.png"
    names = [ops._write(target, bytes([n])).name for n in range(4)]
    assert names == ["coin.png", "coin_20261221_101530.png", "coin_20261221_101530_2.png",
                     "coin_20261221_101530_3.png"]
    assert [(tmp_path / name).read_bytes() for name in names] == [bytes([n]) for n in range(4)]   # none replaced


# --------------------------------------------------------------------------- how long Hermes lets the tool run
class Entry:
    """What Hermes' tool registry keeps for one tool."""

    def __init__(self, handler):
        self.handler, self.deadline_floor = handler, None


class Registry:
    def __init__(self):
        self.entries = {}

    def get_entry(self, name, scope=None):
        return self.entries.get(name)


class HermesWithFloors:
    """A Hermes whose registry takes a per-tool deadline, as 1.0.4 and later do."""

    def __init__(self, monkeypatch):
        import sys
        import types
        self.registry = Registry()
        package, module = types.ModuleType("tools"), types.ModuleType("tools.registry")
        package.__path__ = []
        module.registry = package.registry = self.registry
        monkeypatch.setitem(sys.modules, "tools", package)
        monkeypatch.setitem(sys.modules, "tools.registry", module)
        monkeypatch.setattr(tools, "OWN_DEADLINE", set())
        fake_ctx = hermes()
        real = fake_ctx.register_tool

        def register_tool(**kw):
            real(**kw)
            self.registry.entries[kw["name"]] = Entry(kw["handler"])

        monkeypatch.setattr(fake_ctx, "register_tool", register_tool)
        plugin.register(fake_ctx)


def budget_of_a_call(monkeypatch):
    seen = {}
    real = ops._run_jobs
    monkeypatch.setattr(ops, "_run_jobs", lambda acct, jobs, budget: seen.update(budget=budget) or real(acct, jobs, budget))
    assert call(prompt="x", width=64, height=64)["success"]
    return seen["budget"]


def test_a_long_wait_is_declared_to_hermes_and_used(fake, monkeypatch):
    configure("ava", fake.url, batch_wait=900)
    host = HermesWithFloors(monkeypatch)
    assert tools.OWN_DEADLINE == {"image_create", "image_create_batch"}
    for name in tools.WAITING:
        assert host.registry.entries[name].deadline_floor({}) == 930.0       # the wait, and time to answer
    assert host.registry.entries["image_create_status"].deadline_floor is None
    assert budget_of_a_call(monkeypatch) == 900.0
    status = json.loads(tools.image_create_status({}))
    assert status["wait_seconds"] == 900.0 and status["own_deadline"] is True and not status["warnings"]


def test_the_declared_deadline_follows_each_profile(fake, monkeypatch):
    configure("ava", fake.url, batch_wait=900)
    configure("kaveh", fake.url, batch_wait=120)
    host = HermesWithFloors(monkeypatch)
    floor = host.registry.entries["image_create"].deadline_floor
    use("ava")
    assert floor({}) == 930.0
    use("kaveh")
    assert floor({}) == 150.0
    use("nobody")
    assert floor({}) == 1830.0                  # profile unknown here: the longest wait, never a short deadline


def test_without_a_per_tool_deadline_the_wait_stays_under_the_stock_one(fake, monkeypatch):
    configure("ava", fake.url, batch_wait=900)
    monkeypatch.setattr(tools, "OWN_DEADLINE", set())
    plugin.register(hermes())                                               # the test Hermes has no tool registry
    assert tools.OWN_DEADLINE == set()
    assert budget_of_a_call(monkeypatch) == 360.0
    status = json.loads(tools.image_create_status({}))
    assert status["wait_seconds"] == 360.0 and status["own_deadline"] is False
    assert "batch_wait is 900 s" in status["warnings"][0]


def test_another_plugins_tool_of_the_same_name_is_left_alone(fake, monkeypatch):
    import sys
    import types
    configure("ava", fake.url)
    registry = Registry()
    registry.entries["image_create"] = other = Entry(lambda args, **kw: "{}")
    package, module = types.ModuleType("tools"), types.ModuleType("tools.registry")
    package.__path__ = []
    module.registry = registry
    monkeypatch.setitem(sys.modules, "tools", package)
    monkeypatch.setitem(sys.modules, "tools.registry", module)
    assert plugin._declare_deadline(hermes(), "image_create", plugin._with_session(tools.image_create)) is False
    assert other.deadline_floor is None
