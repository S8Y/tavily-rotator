"""
Tavily API Key Rotator — agent runtime integration.

Hooks into pre_tool_call and post_tool_call to:
  1. Ensure TAVILY_API_KEY is current in os.environ before every web_search call
  2. Detect Tavily errors in web_search results and auto-rotate/blacklist keys
"""
from __future__ import annotations
import json
import logging
import os
import sys
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

# Lazily-imported plugin API module
_api_module = None
_api_lock = threading.Lock()

HERMES_HOME = Path(os.environ.get("HERMES_HOME", str(Path.home() / ".hermes")))


def _get_plugin_api():
    """Lazy-import the dashboard's plugin_api.py using spec_from_file_location."""
    global _api_module
    if _api_module is not None:
        return _api_module

    with _api_lock:
        if _api_module is not None:
            return _api_module

        api_path = HERMES_HOME / "plugins" / "tavily-rotator" / "dashboard" / "plugin_api.py"
        if not api_path.exists():
            logger.warning("tavily-rotator: plugin_api.py not found at %s", api_path)
            return None

        try:
            import importlib.util

            mod_name = "tavily_rotator_dashboard_api"
            spec = importlib.util.spec_from_file_location(mod_name, str(api_path))
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                sys.modules[mod_name] = mod
                spec.loader.exec_module(mod)
                _api_module = mod
                logger.info("tavily-rotator: plugin API module loaded")
                return mod
        except Exception as exc:
            logger.error("tavily-rotator: failed to load plugin API: %s", exc)
            return None


# ---------------------------------------------------------------------------
# Hooks
# ---------------------------------------------------------------------------

# The Hermes hook system calls callbacks via invoke_hook() -> cb(**kwargs).
# Using **kwargs ensures forward-compatibility as new fields are added.
# The kwargs use 'args' (not 'params') as the key for tool call arguments.

def _on_pre_tool_call(tool_name: str, args: dict, **kwargs) -> None:
    """Before every tool call, ensure TAVILY_API_KEY is current for web_search."""
    if tool_name != "web_search":
        return
    try:
        api = _get_plugin_api()
        if api is not None:
            api.ensure_active_key()
    except Exception:
        pass


def _on_post_tool_call(
    tool_name: str, args: dict, result: str, **kwargs
) -> None:
    """After web_search, check result for Tavily errors and rotate/blacklist."""
    if tool_name != "web_search":
        return
    if not result:
        return
    try:
        data = json.loads(result) if isinstance(result, str) else result
        if isinstance(data, dict) and not data.get("success"):
            error_text = data.get("error", "")
            if error_text:
                api = _get_plugin_api()
                if api is not None:
                    outcome = api.handle_error({"error": error_text})
                    action = outcome.get("action", "none")
                    if action != "none":
                        logger.info(
                            "tavily-rotator: %s on web_search error — %s",
                            action, outcome.get("reason", "unknown"),
                        )
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Plugin entry point
# ---------------------------------------------------------------------------

def register(ctx):
    """Register hooks for Tavily key rotation."""
    ctx.register_hook("pre_tool_call", _on_pre_tool_call)
    ctx.register_hook("post_tool_call", _on_post_tool_call)
    logger.info("tavily-rotator: hooks registered (pre_tool_call + post_tool_call)")


def unregister(ctx):
    """Clean shutdown — no persistent state to tear down."""
    logger.info("tavily-rotator: unregistered")
