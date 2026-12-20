# Contributing

Thanks for helping. Bug reports, fixes and well-scoped features are welcome.

## Before you start

- For anything larger than a small fix, open an issue first so we can agree on
  the approach.
- **Never another key.** A profile with no key of its own must get an error.
  Any change to how the key is found needs a test with someone else's key in
  the process environment.
- **The endpoint is a setting, never an argument.** The base URL, the key's
  name and the model come from the profile's settings. No tool argument may
  choose where the key is sent.
- **Zero core edits, documented routes only.** The plugin talks to Hermes through
  the plugin API (`ctx.register_tool`, `ctx.register_skill`,
  `ctx.register_cli_command`, `ctx.get_config`/`ctx.set_config`), reads the key
  through `agent.secret_scope` (the profile's own scope) and keeps data in
  `plugin_data_dir()`. It never reads `.env` or other credential files itself.
- **The key stays out of everything.** No tool result, log line, error or
  command-line argument may carry it.
- **A wrong size is an error, never a quiet result.** The file the tool returns
  has exactly the pixels asked for, or the call fails with a reason.
- **No file is replaced or deleted.** The tool only creates files.
- **No presets and no delivery rules.** Sizes per kind of image, and where a
  finished image goes, belong in each agent's own skills.
- **Standard library plus Pillow.** Hermes ships Pillow. Add no dependencies.
- **One endpoint per profile.** Settings come from `ctx.get_config` and the key
  from the profile's secrets, at call time. Never cache them across calls.

## Running the tests

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest
```

The suite never touches the network: `tests/conftest.py` runs a fake images
endpoint that behaves as the measured backends do (it ignores `size`, returns
about 1.57 megapixels, and follows the ratio line of the prompt). When you
change how the plugin talks to an endpoint, check a real one first and update
the fake to match.

Before a release, also run Hermes' own checks against a Hermes install:

```bash
hermes plugins validate /path/to/hermes-image-create
hermes plugins doctor /path/to/hermes-image-create --ci
```

Every behaviour change needs a test. A bug fix starts with a test that fails
without it.
