"""Tool schemas: what the model reads to decide when and how to call each tool."""
from __future__ import annotations

from typing import Any, Dict, List


def _schema(name: str, description: str, properties: Dict[str, Any], required: List[str]) -> Dict[str, Any]:
    return {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required}}


# The fields of one image, for image_create and for each item of image_create_batch.
ITEM: Dict[str, Any] = {
    "prompt": {"type": "string", "description": "What to draw: subject, style, composition, colours, any text "
                                                "to show. No size or aspect ratio."},
    "width": {"type": "integer", "description": "Exact width of the final image in pixels."},
    "height": {"type": "integer", "description": "Exact height of the final image in pixels."},
    "references": {"type": "array", "items": {"type": "string"},
                   "description": "Absolute paths of image files on this machine to guide the result (a style "
                                  "sheet, a character, the image to edit). Say in the prompt what each one is for."},
    "transparent": {"type": "boolean", "description": "True for a transparent background (a game sprite, icon or "
                                                     "sticker to place on other art). Do not ask for a background "
                                                     "colour in the prompt then; the tool handles it."},
    "output_path": {"type": "string", "description": "Absolute path to save to, ending in .png, .jpg or .webp. "
                                                     "Default: a new PNG in the generated-images folder. An existing "
                                                     "file is never replaced."},
}


SCHEMAS = {
    "image_create": _schema(
        "image_create",
        "Create an image file at an EXACT pixel size (any width and height, e.g. 1200x628, 1080x1920, 512x512), "
        "optionally guided by reference images. Use this whenever the size or shape of an image matters: "
        "banners, store graphics, backgrounds, icons, anything with a spec. The tool sets the shape, checks "
        "the pixels the model returned, and crops and resizes to the exact size, so do not write sizes or "
        "aspect ratios in the prompt. For several images at once (a set, variants), use image_create_batch "
        "instead: separate image_create calls run one after another. Returns the saved file's path, the "
        "pixels the model actually produced (source_pixels) and whether the result had to be enlarged "
        "(upscaled). An image that is not ready in time comes back as kind still_running with the path it "
        "will be saved to: look for that file later, do not ask again.",
        ITEM,
        ["prompt", "width", "height"]),
    "image_create_batch": _schema(
        "image_create_batch",
        "Create several images at once, in parallel (an icon set, a few variants, one banner in several "
        "sizes): each at an EXACT pixel size, exactly as image_create makes one. All of them take about as "
        "long as the slowest one. Up to 6 images per call (image_create_status gives the limit); for more, "
        "make several calls. One image failing does not stop the others. Returns one result per image, in "
        "the order given, each like image_create's.",
        {"images": {"type": "array", "minItems": 1, "description": "The images to create.",
                    "items": {"type": "object", "required": ["prompt", "width", "height"],
                              "properties": ITEM}}},
        ["images"]),
    "image_create_status": _schema(
        "image_create_status", "Which images endpoint and model image_create uses for this agent, whether its "
        "key is set, the size limits, and any configuration warnings.", {}, []),
}
