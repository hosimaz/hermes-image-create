# hermes-image-create

Images at an exact pixel size for [Hermes Agent](https://github.com/NousResearch/hermes-agent).

`image_create(prompt, width, height, references)` returns a file of exactly
`width` x `height` pixels from any OpenAI-style images endpoint.
`image_create_batch(images)` makes several at the same time.

## Why

Image backends reached through a ChatGPT login (directly, through the Codex
CLI, or through a router) ignore the `size` field. Every image is about
1.57 megapixels and the shape follows the wording of the prompt. Hermes'
built-in `image_generate` offers three shapes and reports the size it asked
for, not the size it got. Agents that need a real spec end up writing their own
scripts.

This plugin does the whole job in one call:

1. adds one line to the prompt that sets the shape
   (`Output format: landscape image, 16:9 aspect ratio.`),
2. calls the endpoint (`/images/generations`, or `/images/edits` with
   reference images), also sending the nearest size the images API accepts,
   for endpoints that honour it,
3. measures the pixels that came back and asks again, up to `retries` times,
   when the shape is wrong,
4. centre-crops and resizes to the exact size, saves the file, and reports the
   pixels the model really produced and whether the result is an upscale.

With `transparent: true` the model is asked for an alpha channel; if it draws
a background anyway the plugin asks once for flat chroma green and removes it.
Near-opaque pixels (alpha at or above `opaque_alpha`) are made fully opaque,
because models leave objects slightly see-through, and near-invisible specks
(alpha at or below `clear_alpha`) are cleared, because models scatter them
over the whole canvas.

Hermes runs separate calls to a plugin tool one after another, so
`image_create_batch` takes a list and runs it in threads inside one call: a
set of six icons takes about as long as one.

A shape the model never gets right is an error (`wrong_shape`) with the closest
attempt saved uncropped. It is never a silent heavy crop.

## Install

    hermes plugins install hosimaz/hermes-image-create --enable

Needs Pillow, which Hermes ships.

## Configure (per profile)

Settings live in the profile's `config.yaml` under
`plugins.entries.image-create.settings`. The key is a secret in the profile's
`.env`, under the name `key_env` gives.

    hermes config set plugins.entries.image-create.settings.base_url https://api.example.com/v1
    hermes config set plugins.entries.image-create.settings.image_model gpt-image-2
    hermes config set plugins.entries.image-create.settings.key_env EXAMPLE_API_KEY
    hermes image-create status

| Setting | Default | Meaning |
|---|---|---|
| `base_url` | (none) | Base URL of the images API. Required; without it the tools stay hidden. |
| `image_model` | `gpt-image-2` | Model id, exactly as the endpoint names it. |
| `key_env` | `IMAGE_CREATE_API_KEY` | Name of the secret that holds the key. |
| `quality` | (empty) | `low`, `medium`, `high`, `auto`. Empty: not sent. |
| `send_size` | `true` | Also send the nearest size the images API accepts. |
| `edits_format` | `json` | How references are uploaded: `json` or `multipart` (api.openai.com). |
| `retries` | `2` | Times to ask again for a wrong shape (0 to 4). |
| `shape_tolerance` | `12` | Percent the shape may be off and still be cropped to fit. |
| `max_references` | `4` | Most reference images per call (1 to 8). |
| `timeout` | `300` | Seconds to wait for one image. |
| `user_agent` | (empty) | User-Agent to send. Some routers refuse Python's default. |
| `output_dir` | (empty) | Folder for results. Empty: `<profile>/cache/generated/images`. |
| `transparency` | `native` | Transparent backgrounds: `native` (model alpha, chroma fallback) or `chroma` (always green, removed by the plugin). |
| `opaque_alpha` | `240` | In a transparent image, alpha at or above this becomes 255. `255`: leave alpha alone. |
| `clear_alpha` | `8` | In a transparent image, alpha at or below this becomes 0 (and the colour under it is zeroed). `0`: leave it. |
| `max_parallel` | `6` | Most images one `image_create_batch` call makes, all at once (1 to 10). |
| `batch_wait` | `360` | Seconds a batch waits before it answers; later images still finish and are saved. Keep it under Hermes' tool deadline (`tools.sequential_call`, 420 by default). |
| `allow_http` | `false` | Allow plain http to a host that is not localhost. |
| `audit_log` | `true` | One line per request in `<profile>/plugin-data/image-create/audit.log`. |

The endpoint, key name and model come from these settings only, never from a
tool argument, so a prompt cannot send the key to another host. Redirects are
not followed. Reference images must be local image files; they are re-encoded
before upload, so a file that is not an image is never sent.

## Limits

- Shapes between 1:3 and 3:1. Outside that the tool refuses.
- Backends that ignore `size` return about 1.5 megapixels, so a larger target
  (1920x1080 and up) is an enlargement. The result says `upscaled: true`.
- Sizes and rules per kind of image (banner, icon) belong in each agent's own
  skills. The plugin holds no presets.

## Use from a shell

    hermes image-create create --width 1200 --height 628 --prompt "…" --ref /abs/style.png --out /abs/banner.png [--transparent] [--session ID]
    hermes image-create batch --jobs /abs/jobs.json [--session ID]    # a JSON list of {prompt, width, height, ...}

## Tests

    pip install -r requirements-dev.txt pillow
    pytest

## License

GPL-3.0-only.
