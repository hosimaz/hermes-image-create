"""image_create_batch: several images in one call, at the same time; and the faint-alpha cleanup."""
import json
import time

from PIL import Image

from conftest import configure, sprite
import hermes_image_create as plugin
from hermes_image_create import cli, fit, ops, tools


def batch(images, session="s7"):
    return json.loads(plugin._with_session(tools.image_create_batch)({"images": images}, session_id=session))


def audit(home):
    return [json.loads(x) for x in (home / "plugin-data" / "image-create" / "audit.log").read_text().splitlines()]


def test_batch_runs_in_parallel_and_keeps_order(fake):
    home = configure("ava", fake.url)
    fake.delay = 0.8
    items = [{"prompt": f"Icon {n}", "width": 256, "height": 256, "transparent": True} for n in range(4)]
    started = time.monotonic()
    out = batch(items)
    took = time.monotonic() - started
    assert out["success"] and out["created"] == 4 and out["failed"] == 0
    assert fake.peak == 4 and took < 2.4                      # one after another would be 3.2 s or more
    paths = [r["image"] for r in out["images"]]
    assert len(set(paths)) == 4 and all(Image.open(p).size == (256, 256) for p in paths)
    prompts = [r[2]["prompt"].split("\n")[0] for r in fake.requests]
    assert sorted(prompts) == [f"Icon {n}" for n in range(4)]
    lines = audit(home)
    assert len(lines) == 4 and {e["session"] for e in lines} == {"s7"} and {e["via"] for e in lines} == {"tool"}


def test_one_failure_does_not_stop_the_others(fake):
    configure("ava", fake.url)
    fake.fail_prompts = ("broken",)
    out = batch([{"prompt": "fine", "width": 128, "height": 128},
                 {"prompt": "broken", "width": 128, "height": 128},
                 {"prompt": "", "width": 128, "height": 128},
                 {"prompt": "too thin", "width": 100, "height": 1000}])
    assert not out["success"] and out["created"] == 1 and out["failed"] == 3
    first, second, third, fourth = out["images"]
    assert first["success"] and second["kind"] == "endpoint_error"
    assert third["kind"] == "not_allowed" and fourth["kind"] == "not_allowed"
    assert len(fake.requests) == 2                            # bad items never reach the endpoint


def test_batch_limits(fake, tmp_path):
    configure("ava", fake.url, max_parallel=2)
    out = batch([{"prompt": "a", "width": 64, "height": 64}] * 3)
    assert out["kind"] == "not_allowed" and "at most 2" in out["error"]
    assert batch([])["kind"] == "not_allowed"
    same = str(tmp_path / "same.png")
    out = batch([{"prompt": "a", "width": 64, "height": 64, "output_path": same},
                 {"prompt": "b", "width": 64, "height": 64, "output_path": same}])
    assert out["images"][0]["success"] and out["images"][1]["kind"] == "not_allowed"
    assert len(fake.requests) == 1


def test_slow_item_is_reported_with_its_path_and_still_saved(fake):
    acct_home = configure("ava", fake.url)
    from hermes_image_create import account
    fake.delay = 1.5
    out = ops.create_batch(account.require(), [{"prompt": "slow", "width": 64, "height": 64}], wait_seconds=0.3)
    item = out["images"][0]
    assert item["kind"] == "still_running" and item["image"].endswith(".png")
    import threading
    from pathlib import Path
    for _ in range(100):                                      # the late item finishes on its own
        if Path(item["image"]).exists():
            break
        threading.Event().wait(0.1)
    assert Image.open(item["image"]).size == (64, 64)


def test_references_as_a_json_string_in_an_item(fake, tmp_path):
    configure("ava", fake.url)
    ref = tmp_path / "ref.png"
    ref.write_bytes(sprite(64, 64, "white"))
    out = batch([{"prompt": "like this", "width": 128, "height": 128, "references": json.dumps([str(ref)])}])
    assert out["success"] and out["images"][0]["references_sent"] == 1


def test_cli_batch(fake, tmp_path, capsys):
    home = configure("ava", fake.url)
    jobs = tmp_path / "jobs.json"
    jobs.write_text(json.dumps([{"prompt": "a", "width": 64, "height": 64},
                                {"prompt": "b", "width": 96, "height": 64, "transparent": True}]))
    args = cli.build_parser().parse_args(["batch", "--jobs", str(jobs), "--session", "cli-1"])
    assert cli.run_args(args) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["created"] == 2 and out["images"][1]["transparent"]
    assert {e["session"] for e in audit(home)} == {"cli-1"} and {e["via"] for e in audit(home)} == {"cli"}
    jobs.write_text("[not json")
    assert cli.run_args(cli.build_parser().parse_args(["batch", "--jobs", str(jobs)])) == 4


# --------------------------------------------------------------------------- #
# Faint pixels
# --------------------------------------------------------------------------- #
def test_faint_noise_is_cleared_and_the_subject_box_is_tight(fake):
    configure("ava", fake.url)
    fake.noise = True
    out = json.loads(plugin._with_session(tools.image_create)(
        {"prompt": "A coin", "width": 512, "height": 512, "transparent": True}, session_id="s1"))
    img = Image.open(out["image"])
    alpha = img.getchannel("A")
    assert alpha.getbbox() == tuple(out["subject_box"])
    left, top, right, bottom = out["subject_box"]
    assert 100 < left < 160 and 100 < top < 160 and 350 < right < 420 and 350 < bottom < 420
    assert out["subject_margins"]["left"] == left and "note_edges" not in out
    hist = alpha.histogram()
    assert sum(hist[1:9]) == 0                                # nothing faint left
    assert img.getpixel((0, 0)) == (0, 0, 0, 0)               # colour under clear pixels zeroed


def test_clear_alpha_zero_keeps_the_noise(fake):
    configure("ava", fake.url, clear_alpha=0)
    fake.noise = True
    out = json.loads(plugin._with_session(tools.image_create)(
        {"prompt": "A coin", "width": 512, "height": 512, "transparent": True}, session_id="s1"))
    left, top, right, bottom = Image.open(out["image"]).getchannel("A").getbbox()
    assert left <= 2 and top <= 2 and right >= 510 and bottom >= 510


def test_clean_alpha_keeps_soft_edges_above_the_threshold():
    img = Image.new("RGBA", (4, 1))
    for x, a in enumerate((3, 9, 200, 245)):
        img.putpixel((x, 0), (100, 100, 100, a))
    out = fit.clean_alpha(img, 240, 8)
    assert [out.getpixel((x, 0))[3] for x in range(4)] == [0, 9, 200, 255]
    assert out.getpixel((0, 0)) == (0, 0, 0, 0)
    assert fit.clean_alpha(img, 255, 0) is img


def test_subject_touching_the_edge_is_measured():
    import io
    full = Image.new("RGBA", (64, 64), (200, 30, 30, 255))
    buf = io.BytesIO()
    full.save(buf, format="PNG")
    final, info = fit.fit(buf.getvalue(), 64, 64, transparent=True, opaque_alpha=240, clear_alpha=8)
    assert info["subject_box"] == [0, 0, 64, 64] and min(info["subject_margins"].values()) == 0
