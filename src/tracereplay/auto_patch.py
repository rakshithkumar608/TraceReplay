"""Zero-code automatic client patching for TraceReplay.

Used by `tracereplay run` (and programmatic zero-boilerplate workflows) to
transparently intercept AI provider clients without editing application code.
"""

from __future__ import annotations

import contextlib
import functools
import importlib
import importlib.util
import os
from collections.abc import Callable, Iterator
from typing import Any

from tracereplay.core.session import get_current_session
from tracereplay.models import ReplayMode
from tracereplay.providers.patcher import patch

# (module_path, class_name, provider_hint, env_key_for_offline_replay)
_PROVIDER_TARGETS: tuple[tuple[str, str, str, str | None], ...] = (
    ("openai", "OpenAI", "openai", "OPENAI_API_KEY"),
    ("openai", "AsyncOpenAI", "openai", "OPENAI_API_KEY"),
    ("anthropic", "Anthropic", "anthropic", "ANTHROPIC_API_KEY"),
    ("anthropic", "AsyncAnthropic", "anthropic", "ANTHROPIC_API_KEY"),
    ("groq", "Groq", "groq", "GROQ_API_KEY"),
    ("groq", "AsyncGroq", "groq", "GROQ_API_KEY"),
    ("mistralai", "Mistral", "mistral", "MISTRAL_API_KEY"),
    ("google.generativeai", "GenerativeModel", "gemini", None),
)

_PATCHED_ATTR = "_tracereplay_orig_init"
_INSTALLED_CLASSES: list[type[Any]] = []


def _is_installed(module_name: str) -> bool:
    top_pkg = module_name.split(".", 1)[0]
    try:
        return importlib.util.find_spec(top_pkg) is not None
    except (ModuleNotFoundError, ValueError, AttributeError):
        return False


def patch_client_class(
    cls: type[Any],
    provider: str | None = None,
    offline_env_key: str | None = None,
) -> bool:
    """Wrap `cls.__init__` so every created instance is auto-patched by TraceReplay.

    Returns True if patched on this call, False if already patched.
    """
    if getattr(cls, _PATCHED_ATTR, None) is not None:
        return False

    orig_init: Callable[..., None] = cls.__init__

    @functools.wraps(orig_init)
    def wrapped_init(self: Any, *args: Any, **kwargs: Any) -> None:
        sess = get_current_session()
        if (
            sess is not None
            and sess.mode == ReplayMode.REPLAY
            and offline_env_key is not None
            and "api_key" not in kwargs
            and not os.getenv(offline_env_key)
        ):
            # Allow offline deterministic replay when no live API key is configured.
            kwargs = {**kwargs, "api_key": "tracereplay-offline-replay"}

        orig_init(self, *args, **kwargs)
        with contextlib.suppress(Exception):
            patch(self, provider=provider)

    setattr(cls, _PATCHED_ATTR, orig_init)
    cls.__init__ = wrapped_init
    _INSTALLED_CLASSES.append(cls)
    return True


def install_auto_patch() -> list[str]:
    """Patch all installed AI provider SDK client classes in the current process."""
    patched_names: list[str] = []
    for module_path, class_name, provider_hint, env_key in _PROVIDER_TARGETS:
        if not _is_installed(module_path):
            continue
        try:
            module = importlib.import_module(module_path)
        except Exception:
            continue
        cls = getattr(module, class_name, None)
        if isinstance(cls, type):
            patch_client_class(cls, provider=provider_hint, offline_env_key=env_key)
            patched_names.append(f"{module_path}.{class_name}")
    return patched_names


def uninstall_auto_patch() -> None:
    """Restore original `__init__` methods on all auto-patched client classes."""
    while _INSTALLED_CLASSES:
        cls = _INSTALLED_CLASSES.pop()
        orig_init = getattr(cls, _PATCHED_ATTR, None)
        if orig_init is not None:
            cls.__init__ = orig_init
            delattr(cls, _PATCHED_ATTR)


@contextlib.contextmanager
def auto_patched_providers() -> Iterator[list[str]]:
    """Context manager that installs auto-patching and cleanly restores on exit."""
    patched = install_auto_patch()
    try:
        yield patched
    finally:
        uninstall_auto_patch()
