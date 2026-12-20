# Changelog

## 0.3.0

- `image_create_batch` (CLI `hermes image-create batch --jobs file.json`): several
  images in one call, made at the same time. Hermes runs separate calls to a plugin
  tool one after another (only its own read-only tools may run in parallel), so the
  0.2.0 advice to put several `image_create` calls in one turn did not make them
  parallel; it is withdrawn. Each item is checked before any request is sent, one
  failure does not stop the others, and an item not done within `batch_wait`
  (default 360 s, under Hermes' 420 s tool deadline) is reported as `still_running`
  with the path it will be saved to. At most `max_parallel` (default 6) per call.
- `clear_alpha` (default 8): models scatter near-invisible pixels (alpha 1-8) over a
  transparent canvas; on a measured heart icon 77,000 of them put the subject's
  bounding box at the full width. They are now cleared, before and after the resize,
  with the colour under every clear pixel zeroed (smaller PNGs too).
- Transparent results report `subject_box` and `subject_margins`, and `note_edges`
  when the subject touches the canvas edge.

## 0.2.0

- `transparent: true` (CLI `--transparent`): a transparent background. By default the
  model is asked for an alpha channel (`background: transparent` and a prompt line);
  if it draws a background anyway, the plugin asks once more for flat chroma green and
  removes it itself. Setting `transparency: chroma` always uses green.
- `opaque_alpha` (default 240): models leave objects about 2% see-through (alpha
  252-254); pixels at least this opaque become fully opaque.
- The audit log records the session for shell runs too (from `HERMES_SESSION_ID` /
  `HERMES_SESSION_KEY`, or `--session`), and how each image was made (`via`).
- The tool description says to put several `image_create` calls in one turn for a
  batch; they run in parallel.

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
