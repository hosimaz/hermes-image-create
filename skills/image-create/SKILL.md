---
name: image-create
description: Create an image at an exact pixel size (banner, store graphic, background, icon, any image with a spec) with the image_create tool, and report honestly what was produced.
version: 1.1.1
metadata:
  hermes:
    tags: [image, image-generation, design]
    category: creative
---
# Creating an image at an exact size

When an image has a required size or shape, create it with the `image_create`
tool. If the tool is not in your tool list, find it with `tool_search` (query
`image_create`). It is the only route that guarantees the pixels:

- You give `prompt`, `width` and `height`. The file you get back is exactly
  `width` x `height`.
- The tool tells the model which shape to draw, measures the pixels that came
  back, asks again if the shape is wrong, then crops and resizes to the exact
  size.

For several images (a set, variants, one banner in several sizes), use
**`image_create_batch`** with a list of images: they are made at the same
time, so the whole set takes about as long as one image. Up to 6 per call;
for more, make several batch calls. Separate `image_create` calls run one
after another, even in the same turn.

From a shell, the same operations are (JSON result):

    hermes image-create create --width 1200 --height 628 --prompt-file p1.txt --ref /abs/style.png --out /abs/v1.png [--transparent]
    hermes image-create batch --jobs /abs/jobs.json    # a list of {prompt, width, height, transparent, references, output_path}

The tools are better than the shell: a shell command is cut off after a few
minutes, while a tool call waits up to 6 minutes and then reports anything
still running with the path it will be saved to.

Do not call image endpoints from your own script, and do not load Hermes'
internal image code from Python. Those routes skip the size check, and image
models ignore a requested size: that is why this tool exists.

## How many images

Make **one** image unless:

1. the person asks for a number ("3 options", "a few variants"), or
2. the task is plainly about exploring options ("I need some ideas for the
   shop banner", "what could the new mascot look like?").

Then make what was asked, or 3 when no number was given. A set of different
things (a coin and a gem) is one image each, not variants of each. Your own
skills may name another count for a specific job; the person's words come
first.

## Where the size comes from

The size comes from the task, not from this skill:

1. the request itself ("a 1200x628 banner"),
2. otherwise your own skill for that kind of image (your banner skill, your
   icon skill, the game's art guide), which names the sizes your team uses,
3. otherwise ask. Do not guess a size for something that has a spec.

For an image with no spec at all (an illustration for a chat message), any
sensible size is fine, for example 1536x1024, 1024x1024 or 1024x1536.

## Transparent backgrounds

For anything placed on top of other art (game sprites, icons, stickers, UI
pieces), pass `transparent: true` and say nothing about the background in the
prompt. The tool gets the transparency from the model or, if the model draws
a background anyway, removes a green one itself, and makes the object fully
opaque. It also clears the near-invisible specks models scatter around the
subject, so the transparent area is really empty. The result's
`background_method` says which method was used, and `subject_box` /
`subject_margins` say where the visible subject sits (pixels from each
edge). Save as PNG or WebP (not JPG). Do not remove backgrounds, clear
specks or measure the subject with your own script.

## Writing the prompt

- Describe the picture: subject, style, composition, colours, exact text to
  show. Leave out sizes, pixel counts and aspect ratios. The tool adds them.
- Compose for the shape. For a wide banner say what sits left, centre and
  right; for a tall image say what is at the top and the bottom. A subject that
  needs the whole frame should be described as centred with space around it,
  because the edges may be trimmed by a few percent.
- With `references`, say what each one is for: "use the first image as the art
  style", "keep the character from the second image". Paths must be absolute.

## Reading the result

| Field | Meaning |
|---|---|
| `image` | Path of the finished file. This is what you deliver. |
| `source_pixels` | What the model really produced before the fit. |
| `cropped_away_pct` | Share of the picture trimmed to reach the shape. |
| `upscaled`, `scale` | `true` when the result was enlarged. Models return about 1.5 megapixels, so anything much larger (1920x1080 and up) is an enlargement and is softer. |
| `attempts` | How many times the model was asked. |
| `subject_box`, `subject_margins` | Transparent images only: where the visible subject is. A margin of 0 means it touches the edge (`note_edges` says so). |

Then:

1. Look at the file (your vision tool) before you send it. The fit keeps the
   centre: check that nothing important was cut and that any text is correct.
2. Deliver it the way your own rules say. Your team may want a small preview
   in the chat and the full file in shared storage: then do that. With no
   such rule, send the file itself with your platform's file tool. Do not
   describe an image you have not delivered.
3. If `upscaled` is true and the image is for print or a large screen, say so.

## When it fails

In a batch, each image has its own result: deliver the ones that worked and
handle the others as below. Do not redo the whole batch for one failure.

- `still_running`: the image was not ready when the call stopped waiting. It
  is still being made and is saved at `image` if it succeeds. Check for that
  file a little later before asking for it again.
- `wrong_shape`: the model kept drawing another shape. The closest attempt is
  saved uncropped at `unfitted_image`. Reword the composition for the shape and
  try again once or twice. Do not crop that file yourself and present it as
  the requested size without saying so.
- `no_transparency`: the model kept drawing a background that could not be
  removed. The image is saved at `unfitted_image`. Try once more with a
  simpler subject description, then report it.
- `not_allowed`: the request is outside what the tool accepts (shape beyond
  1:3 to 3:1, a reference that is not an image file, an existing output file).
  The message says which. An existing file is never replaced: if the name was
  taken while the image was being made, the result's `image` is a new name
  beside it with the time in it (`coin_20261221_101530.png`) and `note_path`
  says so. Use the name in the result, not the one you asked for.
- `endpoint_error`: the images service refused or is down. Report the message.
  Do not switch to your own script.
- `not_configured`: tell the person who runs you; `image_create_status` shows
  what is missing.

## Other jobs

Sprite sheets, padding to a frame and exact-size text overlays are finishing
steps: create the image here first, then finish it with your own image tools.
