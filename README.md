# tavily-rotator

Hermes Agent plugin for Tavily API key rotation — load-balance across multiple keys, auto-blacklist dead/unauthorized keys, cooldown on monthly quota exhaustion.

## Features

- **Key rotation** — rotate across N Tavily API keys on every call (or per session, or on a timer)
- **Auto-blacklist** — 401 Unauthorized / 403 Forbidden / 433 Deactivated → blacklist for 24h, rotate to next key
- **Monthly quota cooldown** — 432 Quota Exceeded → cooldown for 30 days, rotate to next key
- **Rate-limit evasion** — 429 Too Many Requests → instant rotation, no blacklist
- **Dashboard tab** — manage keys, view status, test error detection, change strategy
- **Zero deps** — uses `os.environ` only, no SDK patches, no monkey-patching of Tavily client

## How it works

Hermes's built-in Tavily provider reads `TAVILY_API_KEY` from `os.environ` on every `web_search` call.
This plugin registers two hooks:

1. **pre_tool_call** — before `web_search`, ensures `TAVILY_API_KEY` holds the current rotated key
2. **post_tool_call** — after `web_search`, inspects the result for Tavily error codes and triggers rotation/blacklist/cooldown

No modifications to the existing Tavily provider. No dependency on the Tavily SDK.

## Installation

```bash
# 1. Extract the plugin into your Hermes plugins directory
tar xzf tavily-rotator.tar.gz -C ~/.hermes/plugins/

# 2. Enable in config.yaml
hermes config set --yaml 'plugins.enabled: ["tavily-rotator"]'
# or manually add to ~/.hermes/config.yaml:
# plugins:
#   enabled:
#     - tavily-rotator
```

### If you already have other plugins enabled

```yaml
plugins:
  enabled:
    - zenshift
    - tavily-rotator
    # ... any others
```

### One initial key is optional

Set at least one Tavily API key in `~/.hermes/.env` or the environment:

```
TAVILY_API_KEY=tvly-your-first-key
```

If you skip this, the plugin loads but shows "no keys" — add them through the dashboard.

## Usage

### Dashboard

Open your Hermes dashboard and navigate to the **Tavily Keys** tab (positioned after Config).

**Key management:**
1. Paste one Tavily key per line into the textarea
2. Click "Save Keys" — keys are persisted to `~/.hermes/tavily-state.json`
3. The first key is activated immediately
4. Add more keys for load-balancing

**Strategy:**
- **Per API Call** (default) — rotates every N `web_search` calls (N=1 rotates on every call)
- **Per Session** — rotates when a new agent session starts
- **Timed** — rotates at a configurable interval (default 600s)

**Status dashboard shows:**
- Active key (masked)
- Total / valid / blacklisted / cooldown counts
- Total rotations performed
- Per-key status with remaining time on blocks

### Error simulation

Type error messages into the "Error Detection Test" card to verify classification:

```
432 Quota Exceeded      → blacklists + cooldown
401 Unauthorized        → blacklists 24h
433 API Key Deactivated → blacklists 24h
429 Too Many Requests   → rotates immediately
```

### CLI verification

```bash
# Check plugin is loaded
hermes plugins list

# Tavily web search will now automatically rotate keys
hermes tools           # verify web_search is available
```

## Tavily error codes handled

| Code | Meaning | Action | Duration |
|------|---------|--------|----------|
| 200 | Success | — | — |
| 400 | Bad Request | Not handled (client error) | — |
| 401 | Unauthorized | Blacklist + rotate | 24h |
| 403 | Forbidden | Blacklist + rotate | 24h |
| 429 | Rate Limit | Rotate (no blacklist) | — |
| 432 | Quota Exceeded | Cooldown + rotate | 30 days |
| 433 | Key Deactivated | Blacklist + rotate | 24h |
| 500 | Server Error | Not handled (server-side) | — |

## File layout

```
~/.hermes/plugins/tavily-rotator/
├── plugin.yaml                    # Manifest (hooks + optional env)
├── __init__.py                    # Hook registration (pre + post tool_call)
└── dashboard/
    ├── manifest.json              # Dashboard tab config
    ├── plugin_api.py              # FastAPI backend (state, rotation, error handling)
    └── dist/
        ├── index.js               # React IIFE frontend
        └── style.css              # Dark theme dashboard styles
```

State persistence: `~/.hermes/tavily-state.json` (keys, blacklist, cooldown, counters)

## Uninstall

```bash
rm -rf ~/.hermes/plugins/tavily-rotator
# Remove from config.yaml plugins.enabled
hermes config set --yaml 'plugins.enabled: []'
# Optionally delete state
rm -f ~/.hermes/tavily-state.json
```

## License

MIT
