# Changelog

## 0.1.0

First version.

- `image_create`: an image at an exact width and height from any OpenAI-style
  images endpoint (base URL, key name and model per profile). Adds the ratio
  line to the prompt, measures the pixels returned, asks again when the shape
  is wrong, then crops and resizes to the exact size.
- Reference images (local files, re-encoded before upload), as JSON data URLs
  or a multipart upload.
- `image_create_status`, `hermes image-create status|create`, an audit log, and
  a read-only skill for agents.
