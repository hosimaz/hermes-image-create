import io

import pytest
from PIL import Image

from conftest import png
from hermes_image_create import fit


@pytest.mark.parametrize("w,h,label,word", [
    (1920, 1080, "16:9", "landscape"), (1080, 1920, "9:16", "portrait"), (1024, 1024, "1:1", "square"),
    (1536, 1024, "3:2", "landscape"), (1200, 628, "1.91:1", "landscape"), (628, 1200, "1:1.91", "portrait"),
    (1200, 400, "3:1", "landscape"), (1080, 2160, "1:2", "portrait"), (1000, 700, "10:7", "landscape"),
])
def test_ratio_line(w, h, label, word):
    assert fit.ratio_label(w, h) == label
    assert fit.ratio_line(w, h) == f"Output format: {word} image, {label} aspect ratio."
    assert fit.ratio_line(w, h, 1).startswith(fit.ratio_line(w, h)) and "required" in fit.ratio_line(w, h, 1)


@pytest.mark.parametrize("w,h", [(1200, 628), (64, 64), (16, 48), (512, 512), (1920, 1080), (1080, 1920),
                                 (3840, 2160), (8192, 8192), (8192, 2731), (300, 250), (1024, 1024), (2400, 800)])
def test_request_size_is_one_the_images_api_accepts(w, h):
    rw, rh = (int(x) for x in fit.request_size(w, h).split("x"))
    assert rw % 16 == 0 and rh % 16 == 0
    assert max(rw, rh) <= 3840
    assert 655_360 <= rw * rh <= 8_294_400
    assert abs((rw / rh) / (w / h) - 1) < 0.08
    if w <= 3840 and h <= 3840 and w * h <= 8_000_000:
        assert rw >= w and rh >= h      # never smaller than the target when the API allows it


def test_fit_crops_the_centre_and_reports():
    out, info = fit.fit(png(1734, 907), 1200, 628)
    assert Image.open(io.BytesIO(out)).size == (1200, 628)
    assert info["source_pixels"] == "1734x907" and info["upscaled"] is False and info["cropped_away_pct"] < 1
    out, info = fit.fit(png(1672, 941), 1920, 1080)
    assert Image.open(io.BytesIO(out)).size == (1920, 1080)
    assert info["upscaled"] is True and info["scale"] == pytest.approx(1.148, abs=0.01)
    out, info = fit.fit(png(1000, 1000), 500, 250)
    assert info["crop_box"] == [0, 250, 1000, 750] and info["cropped_away_pct"] == 50.0


def test_fit_formats():
    rgba = io.BytesIO()
    Image.new("RGBA", (400, 400), (0, 0, 0, 0)).save(rgba, format="PNG")
    out, _ = fit.fit(rgba.getvalue(), 200, 200, "JPEG")
    img = Image.open(io.BytesIO(out))
    assert img.format == "JPEG" and img.getpixel((5, 5))[0] > 240      # transparency flattened on white
    out, _ = fit.fit(rgba.getvalue(), 200, 200, "PNG")
    assert Image.open(io.BytesIO(out)).mode == "RGBA"
    out, _ = fit.fit(png(300, 300), 100, 100, "WEBP")
    assert Image.open(io.BytesIO(out)).format == "WEBP"


def test_not_an_image():
    with pytest.raises(fit.ImageError):
        fit.measure(b"hello, not an image")
    with pytest.raises(fit.ImageError):
        fit.reference_png(b"ssh-rsa AAAA not an image")


def test_reference_is_reencoded_and_shrunk():
    out = fit.reference_png(png(4000, 1000))
    img = Image.open(io.BytesIO(out))
    assert img.format == "PNG" and img.size == (2048, 512)
