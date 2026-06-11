"""
Tavily Rotator — FastAPI backend for key rotation dashboard.

Thread-safe module-level state managing:
  - Tavily API key storage and rotation
  - Error classification (ratelimit, dead_key, quota)
  - Blacklist (24h for dead keys) and quota cooldown (~30d)
  - Env var persistence (os.environ + ~/.hermes/.env)
  - State persistence to ~/.hermes/tavily-state.json
"""
from __future__ import annotations
import json
import logging
import os
import threading
import time
from pathlib import Path

try:
    from fastapi import APIRouter, Query
except Exception:
    # Allow syntax/import tests outside the dashboard context
    class APIRouter:
        def get(self, *a, **kw):
            return lambda fn: fn
        def post(self, *a, **kw):
            return lambda fn: fn
    def Query(default=None, **kw):
        return default


logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

TAVILY_ENV_VAR = "TAVILY_API_KEY"
HERMES_HOME = Path(os.environ.get("HERMES_HOME", str(Path.home() / ".hermes")))
ENV_FILE = HERMES_HOME / ".env"
STATE_FILE = HERMES_HOME / "tavily-state.json"

DEFAULT_COOLDOWN_DAYS = 30  # cooldown after 432 Quota Exceeded
DEFAULT_BLACKLIST_HOURS = 24  # blacklist duration for dead keys

# Tavily error patterns (lowercased for matching)
_RATELIMIT_PATTERNS = [
    "rate limit", "ratelimit", "429", "too many requests",
    "too many", "request limit",
]
_DEAD_KEY_PATTERNS = [
    "401", "unauthorized", "invalid", "authentication failed",
    "433", "deactivated", "revoked", "disabled",
    "invalid_api_key", "not a valid key", "key is dead",
    "forbidden", "403", "permission denied",
]
_QUOTA_PATTERNS = [
    "432", "quota exceeded", "insufficient quota", "insufficient_quota",
    "quota", "no credits", "out of credits", "credit limit",
    "usage limit", "billing", "payment required",
]

# ---------------------------------------------------------------------------
# Thread-safe module-level state
# ---------------------------------------------------------------------------

_lock = threading.Lock()

_keys: list[str] = []
_blacklist: dict[str, float] = {}       # key -> expiry (time.monotonic)
_quota_cooldown: dict[str, float] = {}   # key -> cooldown end (time.monotonic)
_active_key: str | None = None
_active_key_index: int = 0
_total_rotations: int = 0
_total_blacklists: int = 0
_total_quota_hits: int = 0
_last_rotate_time: float = 0.0

_strategy: str = "api_call"          # api_call | session | timed
_interval_seconds: int = 600         # timed rotation interval
_api_calls_before_rotate: int = 1    # api_call threshold (1 = every call)
_api_call_counter: int = 0

router = APIRouter()

# ---------------------------------------------------------------------------
# Init from env / state file
# ---------------------------------------------------------------------------

def _init_from_env() -> None:
    """Load persisted state, then sync current env var."""
    global _keys, _blacklist, _quota_cooldown, _active_key, _active_key_index
    global _total_rotations, _total_blacklists, _total_quota_hits
    global _last_rotate_time, _strategy, _interval_seconds, _api_calls_before_rotate

    # 1. Load persisted state
    if STATE_FILE.exists():
        try:
            data = json.loads(STATE_FILE.read_text())
        except Exception:
            data = {}
        with _lock:
            _keys = data.get("keys", [])
            _blacklist = data.get("blacklist", {})
            _quota_cooldown = data.get("quota_cooldown", {})
            _active_key_index = data.get("active_key_index", 0)
            _total_rotations = data.get("total_rotations", 0)
            _total_blacklists = data.get("total_blacklists", 0)
            _total_quota_hits = data.get("total_quota_hits", 0)
            _strategy = data.get("strategy", "api_call")
            _interval_seconds = data.get("interval_seconds", 600)
            _api_calls_before_rotate = data.get("api_calls_before_rotate", 1)
            _last_rotate_time = data.get("last_rotate_time", time.monotonic())

    # 2. Sync current env var with state
    current = os.environ.get(TAVILY_ENV_VAR, "")
    if current and current not in _keys:
        with _lock:
            _keys.insert(0, current)
            _active_key = current
            _active_key_index = 0
    elif current and current in _keys:
        with _lock:
            _active_key = current
            _active_key_index = _keys.index(current)
    elif _keys:
        with _lock:
            _active_key = _keys[0]
            os.environ[TAVILY_ENV_VAR] = _active_key

    _save_state()

# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------

def _save_state() -> None:
    """Atomically write state to JSON file."""
    try:
        with _lock:
            data = {
                "keys": _keys,
                "blacklist": _blacklist,
                "quota_cooldown": _quota_cooldown,
                "active_key_index": _active_key_index,
                "total_rotations": _total_rotations,
                "total_blacklists": _total_blacklists,
                "total_quota_hits": _total_quota_hits,
                "strategy": _strategy,
                "interval_seconds": _interval_seconds,
                "api_calls_before_rotate": _api_calls_before_rotate,
                "last_rotate_time": _last_rotate_time,
            }
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        # atomic write via temp file
        tmp = STATE_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2))
        tmp.replace(STATE_FILE)
    except Exception as exc:
        logger.error("tavily-rotator: failed to save state: %s", exc)

# ---------------------------------------------------------------------------
# .env file management
# ---------------------------------------------------------------------------

def _read_env_file() -> dict[str, str]:
    """Parse ~/.hermes/.env manually — no python-dotenv dependency."""
    result: dict[str, str] = {}
    if not ENV_FILE.exists():
        return result
    for line in ENV_FILE.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        v = v.strip().strip("\"'")
        if v:
            result[k.strip()] = v
    return result

def _update_env_file(updates: dict[str, str]) -> None:
    """Update specific keys in .env atomically — preserves other keys."""
    try:
        current = _read_env_file()
        current.update(updates)
        lines = [f"{k}={v}" for k, v in current.items() if v]
        ENV_FILE.write_text("\n".join(lines) + "\n")
    except Exception as exc:
        logger.error("tavily-rotator: failed to update .env: %s", exc)

def _apply_key(key: str | None) -> None:
    """Set active key in os.environ and persist to .env."""
    global _active_key
    _active_key = key
    if key:
        os.environ[TAVILY_ENV_VAR] = key
    else:
        os.environ.pop(TAVILY_ENV_VAR, None)
    _update_env_file({TAVILY_ENV_VAR: key or ""})

# ---------------------------------------------------------------------------
# Rotation logic
# ---------------------------------------------------------------------------

def _rotate_to_next() -> str | None:
    """Advance to next valid (non-blacklisted, non-cooldown) key.

    When current key was just blacklisted, searches upward for the next
    valid index before wrapping around.
    """
    global _active_key_index, _total_rotations, _last_rotate_time

    with _lock:
        if not _keys:
            return None

        now = time.monotonic()

        # Determine which indices are usable
        valid_indices = set()
        for i, k in enumerate(_keys):
            in_bl = k in _blacklist and _blacklist[k] > now
            in_cd = k in _quota_cooldown and _quota_cooldown[k] > now
            if not in_bl and not in_cd:
                valid_indices.add(i)

        if not valid_indices:
            # Fallback: use first key even if restricted
            _active_key_index = 0
        elif _active_key_index in valid_indices:
            # Normal circular advance
            sorted_idx = sorted(valid_indices)
            cur = sorted_idx.index(_active_key_index)
            nxt = (cur + 1) % len(sorted_idx)
            _active_key_index = sorted_idx[nxt]
        else:
            # Current key just became invalid — search upward
            sorted_idx = sorted(valid_indices)
            nxt = None
            for idx in sorted_idx:
                if idx > _active_key_index:
                    nxt = idx
                    break
            if nxt is None:
                nxt = sorted_idx[0]  # wrap
            _active_key_index = nxt

        key = _keys[_active_key_index]
        _apply_key(key)
        _last_rotate_time = time.monotonic()
        _total_rotations += 1
        _save_state()
        return key

# ---------------------------------------------------------------------------
# Error classification
# ---------------------------------------------------------------------------

def classify_error(error_text: str) -> str | None:
    """Classify Tavily error text.

    Returns one of: 'quota', 'dead_key', 'ratelimit', or None.
    """
    lower = error_text.lower()
    # Check quota first (most severe — monthly limit)
    for pat in _QUOTA_PATTERNS:
        if pat in lower:
            return "quota"
    # Check dead key patterns
    for pat in _DEAD_KEY_PATTERNS:
        if pat in lower:
            return "dead_key"
    # Check rate-limit patterns
    for pat in _RATELIMIT_PATTERNS:
        if pat in lower:
            return "ratelimit"
    return None

# ---------------------------------------------------------------------------
# Error handler
# ---------------------------------------------------------------------------

def handle_error(data: dict) -> dict:
    """Classify error and take action.

    Endpoint-compatible: accepts dict with 'error' key, returns action dict.
    Also callable directly from the integration module.
    """
    global _total_blacklists, _total_quota_hits

    error_text = data.get("error", "") if isinstance(data, dict) else str(data)
    classification = classify_error(error_text)

    with _lock:
        current_key = _active_key

    if classification == "dead_key":
        with _lock:
            if current_key and current_key not in _blacklist:
                _blacklist[current_key] = time.monotonic() + (
                    DEFAULT_BLACKLIST_HOURS * 3600
                )
                _total_blacklists += 1
        new_key = _rotate_to_next()
        return {
            "action": "blacklisted_and_rotated",
            "reason": "dead_key",
            "new_key": new_key,
        }

    elif classification == "quota":
        with _lock:
            if current_key and current_key not in _quota_cooldown:
                _quota_cooldown[current_key] = time.monotonic() + (
                    DEFAULT_COOLDOWN_DAYS * 86400
                )
                _total_quota_hits += 1
        new_key = _rotate_to_next()
        return {
            "action": "cooldown_and_rotated",
            "reason": "quota_exceeded",
            "new_key": new_key,
        }

    elif classification == "ratelimit":
        new_key = _rotate_to_next()
        return {
            "action": "rotated",
            "reason": "ratelimit",
            "new_key": new_key,
        }

    return {"action": "none", "reason": "unknown"}

# ---------------------------------------------------------------------------
# Ensure active key is set
# ---------------------------------------------------------------------------

def ensure_active_key() -> dict:
    """Sync TAVILY_API_KEY in os.environ with current active key.

    Called from the pre_tool_call hook before every web_search invocation.
    """
    with _lock:
        if _active_key:
            os.environ[TAVILY_ENV_VAR] = _active_key
            return {"status": "ok", "key": _mask_key(_active_key)}
        if _keys:
            _apply_key(_keys[0])
            return {"status": "activated_first", "key": _mask_key(_keys[0])}
        return {"status": "no_keys"}

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _mask_key(key: str) -> str:
    if not key:
        return ""
    if len(key) > 12:
        return key[:8] + "..." + key[-4:]
    return key[:8] + "..."

# ---------------------------------------------------------------------------
# API Endpoints
# ---------------------------------------------------------------------------

@router.get("/status")
async def get_status() -> dict:
    with _lock:
        now = time.monotonic()
        valid = 0
        blacklisted = 0
        cooldown = 0
        for k in _keys:
            in_bl = k in _blacklist and _blacklist[k] > now
            in_cd = k in _quota_cooldown and _quota_cooldown[k] > now
            if in_bl:
                blacklisted += 1
            elif in_cd:
                cooldown += 1
            else:
                valid += 1

        return {
            "active_key": _mask_key(_active_key) if _active_key else None,
            "active_key_index": _active_key_index,
            "total_keys": len(_keys),
            "valid_keys": valid,
            "blacklisted_keys": blacklisted,
            "cooldown_keys": cooldown,
            "total_rotations": _total_rotations,
            "total_blacklists": _total_blacklists,
            "total_quota_hits": _total_quota_hits,
            "strategy": _strategy,
            "interval_seconds": _interval_seconds,
            "api_calls_before_rotate": _api_calls_before_rotate,
            "api_call_counter": _api_call_counter,
        }


@router.get("/keys")
async def list_keys() -> dict:
    with _lock:
        now = time.monotonic()
        items = []
        for i, k in enumerate(_keys):
            def_status = "active" if k == _active_key else "inactive"
            remaining = 0
            if k in _blacklist and _blacklist[k] > now:
                def_status = "blacklisted"
                remaining = int(_blacklist[k] - now)
            elif k in _quota_cooldown and _quota_cooldown[k] > now:
                def_status = "cooldown"
                remaining = int(_quota_cooldown[k] - now)
            items.append({
                "index": i,
                "masked": _mask_key(k),
                "status": def_status,
                "remaining_seconds": remaining,
            })
        return {"keys": items}


@router.post("/keys")
async def set_keys(data: dict) -> dict:
    """Replace all managed keys with a new list."""
    global _keys, _active_key_index, _last_rotate_time, _api_call_counter

    raw = data.get("keys", [])
    cleaned = [k.strip() for k in raw if k.strip()]
    with _lock:
        _keys = cleaned
        _blacklist.clear()
        _quota_cooldown.clear()
        _active_key_index = 0
        _last_rotate_time = time.monotonic()
        _api_call_counter = 0
        if _keys:
            _apply_key(_keys[0])
    _save_state()
    return {"status": "ok", "count": len(cleaned)}


@router.post("/rotate")
async def rotate() -> dict:
    """Force immediate rotation to next valid key."""
    key = _rotate_to_next()
    return {"status": "ok", "key": _mask_key(key) if key else None}


@router.post("/config")
async def set_config(data: dict) -> dict:
    """Update rotation strategy / interval / call threshold."""
    global _strategy, _interval_seconds, _api_calls_before_rotate

    with _lock:
        if "strategy" in data and data["strategy"] in ("api_call", "session", "timed"):
            _strategy = data["strategy"]
        if "interval_seconds" in data:
            _interval_seconds = max(30, int(data["interval_seconds"]))
        if "api_calls_before_rotate" in data:
            _api_calls_before_rotate = max(1, int(data["api_calls_before_rotate"]))
    _save_state()
    return await get_status()


@router.post("/report-error")
async def report_error(data: dict) -> dict:
    """Feed an error string from the agent runtime for auto-handling."""
    return handle_error(data)


@router.post("/report-tool-call")
async def report_tool_call() -> dict:
    """Tick the API call counter (for api_call strategy)."""
    global _api_call_counter
    rotated = False

    with _lock:
        _api_call_counter += 1
        if _strategy == "api_call" and _api_call_counter >= _api_calls_before_rotate:
            _api_call_counter = 0
            rotated = True

    if rotated:
        _rotate_to_next()
    return {"rotated": rotated, "counter": _api_call_counter}


@router.get("/check-timed")
async def check_timed() -> dict:
    """Polled by frontend every ~5s — triggers rotation if timed interval elapsed."""
    rotated = False
    with _lock:
        if _strategy == "timed" and _keys:
            elapsed = time.monotonic() - _last_rotate_time
            if elapsed >= _interval_seconds:
                rotated = True
    if rotated:
        _rotate_to_next()
    return {"status": "rotated" if rotated else "ok", "strategy": _strategy}


@router.post("/reset-session")
async def reset_session() -> dict:
    """Called at agent session start — rotates if strategy is 'session'."""
    rotated = False
    with _lock:
        if _strategy == "session" and _keys:
            rotated = True
    if rotated:
        _rotate_to_next()
    return {
        "status": "rotated_for_new_session" if rotated else "no_rotation_needed",
        "strategy": _strategy,
    }


@router.post("/clear-blacklist")
async def clear_blacklist() -> dict:
    """Clear all blacklist and cooldown entries."""
    with _lock:
        _blacklist.clear()
        _quota_cooldown.clear()
    _save_state()
    return await get_status()


@router.post("/unblacklist-key")
async def unblacklist_key(data: dict) -> dict:
    """Remove a specific key from blacklist/cooldown."""
    key = data.get("key", "")
    with _lock:
        _blacklist.pop(key, None)
        _quota_cooldown.pop(key, None)
    _save_state()
    return await get_status()


# ---------------------------------------------------------------------------
# Module-level init
# ---------------------------------------------------------------------------
# Must be guarded — a single exception at module level kills ALL routes
try:
    _init_from_env()
except Exception as exc:
    logger.error("tavily-rotator: _init_from_env failed: %s", exc)
