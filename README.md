# Image Create plugin for Hermes Agent

Give a [Hermes](https://github.com/NousResearch/hermes-agent) agent images at an **exact pixel size**. `image_create(prompt, width, height)` returns a file of exactly `width` x `height` pixels, from any OpenAI-style images endpoint you configure. `image_create_batch` makes several at the same time. Each Hermes profile has its own endpoint, model and key.

> A community plugin, not affiliated with Nous Research or OpenAI. Part of [Agentic Company Desk](https://github.com/hosimaz/agentic-company-desk).

Tested in Hermes v1.0.7, against an OpenAI-style router that serves `gpt-image-2`. It has not been run on older Hermes versions, or against api.openai.com itself. Needs Pillow, which Hermes ships; nothing else to install.

**Contents**

- [Why a plugin](#why-a-plugin)
- [What the agent gets](#what-the-agent-gets)
- [Set it up](#set-it-up)
- [Settings](#settings)
- [Limits](#limits)
- [Security](#security)
- [Troubleshooting](#troubleshooting)

---

## Why a plugin

Image backends reached through a ChatGPT login (directly, through the Codex CLI, or through a router) ignore the `size` field. Every image is about 1.57 megapixels, and its shape follows the wording of the prompt. Hermes' built-in `image_generate` offers three shapes and reports the size it asked for, not the size it got. An agent that needs a real spec (a 1200x628 banner, a 1080x2160 background, a 256x256 icon) ends up writing its own scripts.

This plugin does the whole job in one call:

1. It adds one line to the prompt that sets the shape (`Output format: landscape image, 16:9 aspect ratio.`).
2. It calls the endpoint (`/images/generations`, or `/images/edits` with reference images). It also sends the nearest size the images API accepts, for endpoints that honour it.
3. It measures the pixels that came back, and asks again, up to `retries` times, when the shape is wrong.
4. It centre-crops and resizes to the exact size, saves the file, and reports the pixels the model really produced and whether the result is an enlargement.

A shape the model never gets right is an error (`wrong_shape`), with the closest attempt saved uncropped. It is never a silent heavy crop.

## What the agent gets

**Tools** (toolset `image_create`). They stay hidden until the profile has a `base_url`.

| Tool | Does |
|---|---|
| `image_create` | One image at an exact width and height, optionally guided by reference images, optionally with a transparent background. |
| `image_create_batch` | Several images in one call, made at the same time (6 by default). One failing does not stop the others. |
| `image_create_status` | Which endpoint and model this agent uses, whether its key is set, the limits. |

- **Transparent backgrounds.** With `transparent: true` the model is asked for an alpha channel. If it draws a background anyway, the plugin asks once for flat chroma green and removes it. Models leave objects slightly see-through and scatter near-invisible specks over the canvas; the plugin makes the object fully opaque (`opaque_alpha`) and clears the specks (`clear_alpha`). The result says where the subject sits (`subject_box`, `subject_margins`).
- **Batches.** Hermes runs separate calls to a plugin tool one after another, so a set of images has to be one call for its requests to overlap. Six icons take about as long as one.
- **An answer in time.** Hermes ends any tool call at its deadline (420 seconds unless changed) and the agent then gets a bare timeout. So a tool call waits `batch_wait` seconds at most (360 by default). Set it higher for a slow endpoint: the two image tools tell Hermes they may run that long, so only they get the longer deadline. An image that is not ready by then comes back as `still_running` with the path it will be saved to, and is still saved when it finishes.
- **No file is replaced.** An existing `output_path` is refused. If the name is taken while the image is being made, the image is saved beside it with the time in its name (`coin_20261221_101530.png`).

**A skill**, `image-create:image-create`, teaches the agent when to use the tools, how to write the prompt, how to read the result and what to do when a call fails. It holds no sizes and no delivery rules: those belong in your agents' own skills.

**`hermes image-create` commands**, for you and for the agent's terminal:

```bash
hermes image-create setup                      # endpoint, model, key: asked, saved, checked
hermes image-create status --check             # settings, plus whether the endpoint takes the key
hermes image-create create --width 1200 --height 628 --prompt "…" --ref /abs/style.png --out /abs/banner.png [--transparent]
hermes image-create batch --jobs /abs/jobs.json   # a JSON list of {prompt, width, height, ...}, all at once
```

## Set it up

Run these as the user Hermes runs as. Add `-p <profile>` for a named profile.

```bash
hermes plugins install hosimaz/hermes-image-create --enable
```

```bash
hermes image-create setup
```

Setup asks for the base URL (for example `https://api.openai.com/v1`), the model id as the endpoint names it, the name of the secret that holds the key, and the key. It checks them before anything is saved, then asks the endpoint whether it takes the key (`GET /models`, which makes no image).

```bash
hermes gateway restart
```

Then ask the agent: *"Make a 1200x628 banner of a lighthouse at dusk."*

Without the guided setup, the same settings are:

```bash
hermes config set plugins.entries.image-create.settings.base_url https://api.example.com/v1
```

```bash
hermes config set plugins.entries.image-create.settings.image_model gpt-image-2
```

```bash
hermes config set plugins.entries.image-create.settings.key_env EXAMPLE_API_KEY
```

and the key under that name in the profile's `.env`.

## Settings

In the profile's `config.yaml`, under `plugins.entries.image-create.settings`.

| Setting | Default | Meaning |
|---|---|---|
| `base_url` | (none) | Base URL of the images API. Required; without it the tools stay hidden. |
| `image_model` | `gpt-image-2` | Model id, exactly as the endpoint names it. |
| `key_env` | `IMAGE_CREATE_API_KEY` | Name of the secret that holds the key. |
| `quality` | (empty) | `low`, `medium`, `high`, `auto`. Empty: not sent, the endpoint decides. |
| `send_size` | `true` | Also send the nearest size the images API accepts. |
| `edits_format` | `json` | How references are uploaded: `json` (data URLs) or `multipart` (the form api.openai.com expects). |
| `retries` | `2` | Times to ask again for a wrong shape (0 to 4). |
| `shape_tolerance` | `12` | Percent the shape may be off and still be cropped to fit. |
| `max_references` | `4` | Most reference images per image (1 to 8). |
| `timeout` | `300` | Seconds to wait for one request to the endpoint. |
| `batch_wait` | `360` | Seconds a tool call waits before it answers (30 to 1800). Above 360, the two image tools tell Hermes they may run this long. On a Hermes that has no per-tool deadline they wait 360 at most, and `image_create_status` says so. |
| `max_parallel` | `6` | Most images one `image_create_batch` call makes, all at once (1 to 10). |
| `transparency` | `native` | `native` (model alpha, chroma fallback) or `chroma` (always green, removed by the plugin). |
| `opaque_alpha` | `240` | In a transparent image, alpha at or above this becomes 255. `255`: leave alpha alone. |
| `clear_alpha` | `8` | In a transparent image, alpha at or below this becomes 0, and the colour under it is zeroed. `0`: leave it. |
| `user_agent` | (empty) | User-Agent to send. Some routers refuse Python's default. |
| `output_dir` | (empty) | Folder for results. Empty: `<profile>/cache/generated/images`. |
| `allow_http` | `false` | Allow plain http to a host that is not localhost. |
| `audit_log` | `true` | One line per request in `<profile>/plugin-data/image-create/audit.log`. |

## Limits

- Shapes between 1:3 and 3:1. Outside that the tool refuses.
- Backends that ignore `size` return about 1.5 megapixels, so a larger target (1920x1080 and up) is an enlargement. The result says `upscaled: true`.
- The plugin holds no size presets and no delivery rules. Sizes per kind of image (banner, icon) and where finished images go (a chat preview, shared storage) belong in each agent's own skills.
- Nothing is deleted. Results, and the `_wrong-shape_` and `_not-keyed` leftovers of failed calls, stay where they were saved until the agent or you remove them.
- An image that is `still_running` when the gateway stops is lost.

## Security

- **The endpoint, the key's name and the model come from the profile's settings only**, never from a tool argument. A prompt cannot send the key to another host.
- **One profile, one key.** The key is read through Hermes' secret scope of the calling profile, never from the process environment. A profile with no key of its own gets `not_configured`, never another profile's key.
- **The key stays out of results, errors and the audit log.** Redirects are not followed, so the key is never replayed to another address. Plain http is refused unless the host is local or `allow_http` is on.
- **Reference images must be local image files.** They are re-encoded before upload, so a file that is not an image is never sent. Prompts and reference images go to the endpoint you configured: choose one you trust with them.
- **The key is not hidden from the agent's own shell.** It sits in the profile's `.env`, Hermes decides which variables a terminal command inherits, and an agent with a terminal can read its own profile's files. Use a key that is limited to what the agent may do.

See [SECURITY.md](SECURITY.md) for how to report a problem.

## Troubleshooting

| What you see | What it means |
|---|---|
| The agent has no `image_create` tool | The profile has no `base_url`, or the gateway was not restarted after setup. `hermes image-create status` shows what the profile has. |
| `not_configured` | No key under the name `key_env` gives in this profile's `.env`. |
| `endpoint_error` with HTTP 401 or 403 | The endpoint refused the key, or refuses this client's User-Agent (set `user_agent`). |
| `endpoint_error`: the endpoint redirected | Set `base_url` to the final address. Redirects are never followed. |
| `wrong_shape` | The model kept drawing another shape. The closest attempt is saved uncropped; reword the composition for the shape. |
| `no_transparency` | The model kept drawing a background that could not be removed. Try `transparency: chroma`. |
| `still_running` | The image was not ready within `batch_wait` seconds. It is saved to the path in the result when it finishes. |
| Reference images fail on api.openai.com | Set `edits_format` to `multipart`. |

## Tests

```bash
pip install -r requirements-dev.txt
```

```bash
python -m pytest
```

The suite uses a fake images endpoint and a stand-in for Hermes. It never touches the network.

## License

GPL-3.0-only, see [LICENSE](LICENSE) and [NOTICE](NOTICE).
