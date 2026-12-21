# Changelog

## 0.5.0

- `batch_wait` can be longer than Hermes' deadline for a tool call. Hermes ends every
  tool call at `timeouts.tools.sequential_call` (420 s by default), which is why the
  wait had to stay under it. Hermes' tool registry also lets one tool say how long its
  calls may take, and that only lengthens the deadline for that tool. `image_create`
  and `image_create_batch` now declare the profile's `batch_wait` plus 30 s there, so a
  profile with a slow endpoint can set, say, `batch_wait: 900` without raising the
  deadline for every other tool. The default stays 360.
- Where the deadline cannot be declared (a Hermes without it), the two tools wait 360 s
  at most whatever `batch_wait` says. `image_create_status` reports the wait in use as
  `wait_seconds`, says whether the tools have their own deadline (`own_deadline`), and
  warns when `batch_wait` was cut.
- An image saved beside a taken name now has the time in its name
  (`coin_20261221_101530.png`, then `_2`, `_3` within the same second) in place of six
  random letters, so the files of one name sort in the order they were made.

## 0.4.0

- `image_create` answers in time. One image used to wait as long as its attempts took
  (up to 3 shape attempts, each up to `timeout` seconds), which can pass Hermes' own
  deadline for a tool call (420 s by default); the agent then gets a bare timeout and
  asks again. Now the tool waits `batch_wait` seconds at most, like a batch does, and
  reports an image that is not ready as `still_running` with the path it will be saved
  to. `hermes image-create create` still waits until the image is done.
- Once a call has stopped waiting, no further attempt is started for its images: the
  request in flight finishes and saves its file, but a wrong shape is not asked for
  again in the background.
- An existing file is never replaced, also when it appears while the image is being
  made (two calls with the same `output_path`, or a retry of a `still_running` image).
  The later image is saved beside it under a new name, and the result says so
  (`note_path`). The same holds for the `_wrong-shape_` and `_not-keyed` leftovers.
- `hermes image-create setup`: asks for the base URL, the model, the key's name and the
  key, checks them before anything is saved, stores the settings in the profile's
  `config.yaml` and the key in its `.env`, then asks the endpoint whether it takes the
  key (`GET /models`, which makes no image). `hermes image-create status --check` runs
  that check on its own.
- The skill no longer tells the agent to send the full file into the chat whatever its
  team's rules say: it delivers as its own rules say, and sends the file itself only
  when there are none.
- `image_create_status` reports the wait as `wait_seconds` (was `batch_wait_seconds`).
- NOTICE, SECURITY.md, CONTRIBUTING.md and a test workflow, as the other Agentic
  Company Desk plugins have.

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
