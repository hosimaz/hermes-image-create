"""Which images endpoint the active Hermes profile uses, and its settings.

* **Settings** live in the profile's ``config.yaml`` under
  ``plugins.entries.image-create.settings`` (declared in ``plugin.yaml`` as
  ``config_schema``). They are read with ``ctx.get_config`` on every call, so a
  gateway serving several profiles gives each its own endpoint.
* **The API key** is a secret in the profile's ``.env`` (or a secret source),
  under the name the ``key_env`` setting gives. It is read through Hermes'
  secret scope of that profile, never from the process environment.

The endpoint, the key name and the model come from these settings only, never
from a tool argument: a prompt must not be able to send the key to another host.

The model setting is ``image_model``, not ``model``: on Hermes 1.0.7 a plugin setting named ``model``
was saved to config.yaml but never reached the plugin (``get_config`` and the settings view both
skipped it; the cause was not traced).

A profile without a ``base_url`` setting is "not configured".
"""
from __future__ import annotations

import ipaddress
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Optional
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

PLUGIN_ID = "image-create"
VERSION = "0.5.0"
_TRUE = ("1", "true", "yes", "on")
_QUALITIES = ("", "low", "medium", "high", "auto")
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")

# Defaults of plugin.yaml's config_schema (a test keeps the two identical).
DEFAULTS: Dict[str, Any] = {
    "base_url": "", "image_model": "gpt-image-2", "key_env": "IMAGE_CREATE_API_KEY", "quality": "",
    "send_size": True, "edits_format": "json", "retries": 2, "shape_tolerance": 12, "max_references": 4,
    "timeout": 300, "user_agent": "", "output_dir": "", "allow_http": False, "audit_log": True,
    "transparency": "native", "opaque_alpha": 240, "clear_alpha": 8, "max_parallel": 6, "batch_wait": 360,
}


MAX_WAIT = 1800        # the longest batch_wait a profile can set, in seconds


class ConfigError(Exception):
    """The profile's settings are missing or invalid. Safe to show."""


# --------------------------------------------------------------------------- #
# Hermes routes (bound in register(); replaceable in tests)
# --------------------------------------------------------------------------- #
_CTX: Any = None


def bind(ctx: Any) -> None:
    global _CTX
    _CTX = ctx


def _get_config(key: str) -> Any:
    getter = getattr(_CTX, "get_config", None)
    if not callable(getter):
        return None
    try:
        return getter(key, default=None)
    except Exception:  # pragma: no cover - defensive
        logger.debug("image-create: could not read setting %s", key, exc_info=True)
        return None


def get_secret(name: str) -> Optional[str]:
    """The active profile's OWN secret, through Hermes (its ``.env``, secret sources, managed values).

    Never the process environment, so a profile cannot act with another profile's key. On a gateway
    serving several profiles, a call that belongs to no profile gets nothing.
    """
    try:
        from agent import secret_scope
        import hermes_constants
    except Exception:  # not running inside Hermes
        return None
    try:
        scope = secret_scope.current_secret_scope()
        if scope is not None:
            try:
                stamped = secret_scope.current_secret_scope_home()
                if not stamped or Path(stamped).resolve() == Path(
                        hermes_constants.get_process_hermes_home()).resolve():
                    scope = None  # the launch profile's scope also carries the launch environment
            except Exception:
                pass
        if scope is None:
            if secret_scope.is_multiplex_active():
                home = hermes_constants.get_hermes_home_override()
                if not home:
                    return None
            else:
                home = hermes_constants.get_hermes_home()
            scope = secret_scope.build_profile_secret_scope(Path(home))
        value = scope.get(name)
    except Exception:  # pragma: no cover - defensive: no secret is better than a wrong one
        logger.debug("image-create: could not read the profile's secrets", exc_info=True)
        return None
    value = None if value is None else str(value).strip()
    return value or None


def profile_name() -> str:
    try:
        return str(getattr(_CTX, "profile_name", "") or "default")
    except Exception:  # pragma: no cover - defensive
        return "default"


def hermes_home() -> Path:
    try:
        import hermes_constants
        return Path(hermes_constants.get_hermes_home())
    except Exception:
        return Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes")


def data_dir() -> Optional[Path]:
    """This plugin's data folder in the active profile (survives updates and removal)."""
    try:
        from plugins.plugin_storage import plugin_data_dir
        return Path(plugin_data_dir(PLUGIN_ID))
    except Exception:
        return None


# --------------------------------------------------------------------------- #
# The account
# --------------------------------------------------------------------------- #
@dataclass
class Account:
    profile: str
    values: Dict[str, Any] = field(default_factory=dict)
    secret: Callable[[str], Optional[str]] = field(default=lambda name: get_secret(name))

    def get(self, key: str) -> str:
        value = self.values.get(key)
        if value is None:
            value = DEFAULTS.get(key, "")
        return str(value).strip()

    def flag(self, key: str) -> bool:
        value = self.values.get(key)
        if value is None:
            return bool(DEFAULTS[key])
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in _TRUE

    def number(self, key: str, lo: int, hi: int) -> int:
        try:
            return max(lo, min(hi, int(float(self.get(key)))))
        except (TypeError, ValueError):
            return max(lo, min(hi, int(DEFAULTS[key])))

    @property
    def base_url(self) -> str:
        return self.get("base_url").rstrip("/")

    @property
    def host(self) -> str:
        return urlparse(self.base_url).hostname or ""

    @property
    def model(self) -> str:
        return self.get("image_model") or str(DEFAULTS["image_model"])

    @property
    def key_env(self) -> str:
        return self.get("key_env") or str(DEFAULTS["key_env"])

    @property
    def quality(self) -> str:
        return self.get("quality").lower()

    @property
    def edits_format(self) -> str:
        return self.get("edits_format").lower() or "json"

    @property
    def transparency(self) -> str:
        return self.get("transparency").lower() or "native"

    @property
    def opaque_alpha(self) -> int:
        return self.number("opaque_alpha", 128, 255)

    @property
    def clear_alpha(self) -> int:
        return self.number("clear_alpha", 0, 64)

    @property
    def max_parallel(self) -> int:
        return self.number("max_parallel", 1, 10)

    @property
    def batch_seconds(self) -> float:
        return float(self.number("batch_wait", 30, MAX_WAIT))

    @property
    def retries(self) -> int:
        return self.number("retries", 0, 4)

    @property
    def shape_tolerance(self) -> float:
        return self.number("shape_tolerance", 1, 40) / 100.0

    @property
    def max_references(self) -> int:
        return self.number("max_references", 1, 8)

    @property
    def timeout(self) -> float:
        return float(self.number("timeout", 10, 1800))

    @property
    def user_agent(self) -> str:
        return self.get("user_agent") or f"hermes-image-create/{VERSION}"

    @property
    def output_dir(self) -> Path:
        value = self.get("output_dir")
        return Path(os.path.expanduser(value)) if value else hermes_home() / "cache" / "generated" / "images"

    @property
    def audit_path(self) -> Optional[Path]:
        if not self.flag("audit_log"):
            return None
        folder = data_dir()
        return folder / "audit.log" if folder is not None else None

    @property
    def has_key(self) -> bool:
        return bool(self.secret(self.key_env))

    def key(self) -> str:
        value = self.secret(self.key_env)
        if not value:
            raise ConfigError(f"no API key for the Hermes profile '{self.profile}': set {self.key_env} in that "
                              "profile's .env (the key_env setting names it)")
        return value

    def validate(self) -> None:
        parsed = urlparse(self.base_url)
        if parsed.scheme not in ("https", "http") or not parsed.hostname:
            raise ConfigError(f"the base_url setting must be an http(s) URL, got {self.base_url!r}")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ConfigError("the base_url setting must be a plain URL, with no credentials or query in it")
        if parsed.scheme == "http" and not (_is_local(parsed.hostname) or self.flag("allow_http")):
            raise ConfigError("the base_url setting uses plain http, which would send the key and images "
                              "unencrypted. Use https, or turn on allow_http for a trusted private network.")
        if not _ENV_NAME.match(self.key_env):
            raise ConfigError(f"the key_env setting must be the NAME of a secret, got {self.key_env[:40]!r}")
        if self.quality not in _QUALITIES:
            raise ConfigError(f"the quality setting must be one of low, medium, high, auto or empty, "
                              f"got {self.quality!r}")
        if self.transparency not in ("native", "chroma"):
            raise ConfigError(f"the transparency setting must be native or chroma, got {self.transparency!r}")
        if self.edits_format not in ("json", "multipart"):
            raise ConfigError(f"the edits_format setting must be json or multipart, got {self.edits_format!r}")
        if self.get("output_dir") and not self.output_dir.is_absolute():
            raise ConfigError("the output_dir setting must be an absolute path")


def _is_local(host: str) -> bool:
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def resolve() -> Optional[Account]:
    """The active profile's account, or None when this profile has no base_url."""
    values = {key: _get_config(key) for key in DEFAULTS}
    values = {k: v for k, v in values.items() if v is not None}
    if not str(values.get("base_url") or "").strip():
        return None
    return Account(profile_name(), values)


def require() -> Account:
    acct = resolve()
    if acct is None:
        raise ConfigError(not_configured_message())
    acct.validate()
    return acct


def not_configured_message() -> str:
    return (f"Image Create is not configured for the Hermes profile '{profile_name()}'. Set "
            f"plugins.entries.{PLUGIN_ID}.settings.base_url, .image_model and .key_env in that profile's config.yaml, "
            "and the key in its .env.")
