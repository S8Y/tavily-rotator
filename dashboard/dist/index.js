(function () {
  "use strict";

  var SDK = window.__HERMES_PLUGIN_SDK__;
  if (!SDK) return;

  var React = SDK.React;
  var e = React.createElement;
  var useState = SDK.hooks.useState;
  var useEffect = SDK.hooks.useEffect;
  var useRef = SDK.hooks.useRef;
  var Card = SDK.components.Card;
  var CardContent = SDK.components.CardContent;
  var CardHeader = SDK.components.CardHeader;
  var CardTitle = SDK.components.CardTitle;
  var Badge = SDK.components.Badge;
  var Button = SDK.components.Button;
  var Input = SDK.components.Input;
  var Label = SDK.components.Label;
  var Separator = SDK.components.Separator;
  var Select = SDK.components.Select;
  var Tabs = SDK.components.Tabs;
  var TabsList = SDK.components.TabsList;
  var TabsTrigger = SDK.components.TabsTrigger;
  var cn = SDK.cn;
  var fetchJSON = SDK.fetchJSON;

  var API_BASE = "/api/plugins/tavily-rotator";

  // -----------------------------------------------------------------------
  // Helpers
  // -----------------------------------------------------------------------

  function maskKey(k) {
    if (!k) return "";
    return k.length > 12 ? k.slice(0, 8) + "..." + k.slice(-4) : k.slice(0, 8) + "...";
  }

  function formatSeconds(s) {
    if (s <= 0) return "";
    var h = Math.floor(s / 3600);
    var m = Math.floor((s % 3600) / 60);
    if (h > 24) return Math.floor(h / 24) + "d " + (h % 24) + "h";
    if (h > 0) return h + "h " + m + "m";
    if (m > 0) return m + "m " + Math.floor(s % 60) + "s";
    return s + "s";
  }

  function statusBadge(status) {
    var tones = {
      active: "success",
      inactive: "secondary",
      blacklisted: "destructive",
      cooldown: "warning",
    };
    return e(Badge, { tone: tones[status] || "outline" }, status);
  }

  function ErrorBox(p) {
    if (!p.error) return null;
    return e("div", { className: "tr-error-box" },
      e("span", null, p.error),
      e("button", {
        className: "tr-error-close",
        onClick: function () { p.onClear(); },
      }, "\u00d7")
    );
  }

  function SuccessBox(p) {
    if (!p.msg) return null;
    return e("div", { className: "tr-success-box" },
      e("span", null, p.msg),
      e("button", {
        className: "tr-success-close",
        onClick: function () { p.onClear(); },
      }, "\u00d7")
    );
  }

  // -----------------------------------------------------------------------
  // Main page
  // -----------------------------------------------------------------------

  function TavilyRotatorPage() {
    var state = useState({ loading: true, status: null, keysList: null, error: null, success: null });
    var loading = state[0].loading, status = state[0].status, keysList = state[0].keysList;
    var error = state[0].error, success = state[0].success;
    var setState = state[1];

    // Form state
    var keysTextState = useState("");
    var keysText = keysTextState[0]; var setKeysText = keysTextState[1];

    var strategyState = useState("api_call");
    var strategy = strategyState[0]; var setStrategy = strategyState[1];

    var intervalState = useState("600");
    var interval = intervalState[0]; var setInterval = intervalState[1];

    var apiCallsState = useState("1");
    var apiCalls = apiCallsState[0]; var setApiCalls = apiCallsState[1];

    var reportErrorState = useState("");
    var reportError = reportErrorState[0]; var setReportError = reportErrorState[1];

    var pollingRef = useRef(null);

    // Fetch all data
    function fetchAll() {
      setState(function (s) { return Object.assign({}, s, { loading: true }); });
      Promise.all([
        fetchJSON(API_BASE + "/status").catch(function () { return null; }),
        fetchJSON(API_BASE + "/keys").catch(function () { return null; }),
      ]).then(function (results) {
        var newStatus = results[0];
        var newKeys = results[1];
        setState(function (s) {
          var next = Object.assign({}, s, { loading: false, status: newStatus, keysList: newKeys });
          return next;
        });
        if (newStatus) {
          setStrategy(newStatus.strategy || "api_call");
          setInterval(String(newStatus.interval_seconds || 600));
          setApiCalls(String(newStatus.api_calls_before_rotate || 1));
        }
      });
    }

    // Initial load
    useEffect(function () { fetchAll(); }, []);

    // Timed polling
    useEffect(function () {
      if (strategy !== "timed") {
        if (pollingRef.current) { clearInterval(pollingRef.current); pollingRef.current = null; }
        return;
      }
      pollingRef.current = setInterval(function () {
        fetchJSON(API_BASE + "/check-timed").then(function (data) {
          if (data.status === "rotated") {
            fetchAll();
            setState(function (s) { return Object.assign({}, s, { success: "Timed rotation: swapped to next key" }); });
          }
        }).catch(function () {});
      }, 5000);
      return function () { if (pollingRef.current) { clearInterval(pollingRef.current); } };
    }, [strategy]);

    // Handlers
    function handleSaveKeys() {
      var lines = keysText.split("\n").map(function (l) { return l.trim(); }).filter(Boolean);
      if (lines.length === 0) {
        setState(function (s) { return Object.assign({}, s, { error: "Enter at least one API key." }); });
        return;
      }
      setState(function (s) { return Object.assign({}, s, { loading: true, error: null }); });
      fetchJSON(API_BASE + "/keys", {
        method: "POST",
        body: JSON.stringify({ keys: lines }),
        headers: { "Content-Type": "application/json" },
      }).then(function () {
        return fetchJSON(API_BASE + "/rotate", { method: "POST" });
      }).then(function () {
        setKeysText("");
        return fetchAll();
      }).then(function () {
        setState(function (s) { return Object.assign({}, s, { success: "Saved " + lines.length + " key(s) and activated first." }); });
      }).catch(function (err) {
        setState(function (s) { return Object.assign({}, s, { loading: false, error: "Failed to save keys: " + (err.message || err) }); });
      });
    }

    function handleForceRotate() {
      setState(function (s) { return Object.assign({}, s, { error: null }); });
      fetchJSON(API_BASE + "/rotate", { method: "POST" }).then(function () {
        return fetchAll();
      }).then(function () {
        setState(function (s) { return Object.assign({}, s, { success: "Rotated to next key." }); });
      }).catch(function (err) {
        setState(function (s) { return Object.assign({}, s, { error: "Rotate failed: " + (err.message || err) }); });
      });
    }

    function handleUpdateConfig() {
      var body = { strategy: strategy };
      if (strategy === "timed") body.interval_seconds = parseInt(interval, 10) || 600;
      if (strategy === "api_call") body.api_calls_before_rotate = parseInt(apiCalls, 10) || 1;
      setState(function (s) { return Object.assign({}, s, { error: null }); });
      fetchJSON(API_BASE + "/config", {
        method: "POST",
        body: JSON.stringify(body),
        headers: { "Content-Type": "application/json" },
      }).then(function () {
        return fetchAll();
      }).then(function () {
        setState(function (s) { return Object.assign({}, s, { success: "Config updated." }); });
      }).catch(function (err) {
        setState(function (s) { return Object.assign({}, s, { error: "Config update failed: " + (err.message || err) }); });
      });
    }

    function handleReportError() {
      if (!reportError.trim()) {
        setState(function (s) { return Object.assign({}, s, { error: "Enter an error message to simulate." }); });
        return;
      }
      fetchJSON(API_BASE + "/report-error", {
        method: "POST",
        body: JSON.stringify({ error: reportError }),
        headers: { "Content-Type": "application/json" },
      }).then(function (data) {
        setReportError("");
        return fetchAll().then(function () {
          return data;
        });
      }).then(function (data) {
        var msg = "Error classified as: " + (data.reason || "unknown") + " \u2014 action: " + (data.action || "none");
        setState(function (s) { return Object.assign({}, s, { success: msg }); });
      }).catch(function (err) {
        setState(function (s) { return Object.assign({}, s, { error: "Report failed: " + (err.message || err) }); });
      });
    }

    function handleClearBlacklist() {
      fetchJSON(API_BASE + "/clear-blacklist", { method: "POST" }).then(function () {
        return fetchAll();
      }).then(function () {
        setState(function (s) { return Object.assign({}, s, { success: "Blacklist and cooldown cleared." }); });
      }).catch(function (err) {
        setState(function (s) { return Object.assign({}, s, { error: "Clear failed: " + (err.message || err) }); });
      });
    }

    function handleUnblacklist(idx) {
      fetchJSON(API_BASE + "/unblacklist-key", {
        method: "POST",
        body: JSON.stringify({ key: (keysList.keys[idx] || {}).masked }),
        headers: { "Content-Type": "application/json" },
      }).then(function () { return fetchAll(); });
    }

    // Loading state
    if (loading && !status) {
      return e("div", { className: "tr-loading" }, "Loading Tavily Rotator...");
    }

    // Status card data
    var activeKey = status ? maskKey(status.active_key || "") : "";
    var totalKeys = status ? status.total_keys : 0;
    var validKeys = status ? status.valid_keys : 0;
    var blacklisted = status ? status.blacklisted_keys : 0;
    var cooldown = status ? status.cooldown_keys : 0;
    var rotations = status ? status.total_rotations : 0;
    var currStrategy = status ? status.strategy : "api_call";

    return e("div", { className: "tr-page" },

      // Header
      e("div", { className: "tr-header" },
        e("div", { className: "tr-header-left" },
          e("h2", { className: "tr-title" }, "Tavily API Key Rotator"),
          e("p", { className: "tr-subtitle" }, "Load-balance across keys, auto-blacklist dead keys, cooldown on quota exceeded."),
        ),
        e("div", { className: "tr-header-actions" },
          e(Button, { variant: "outline", size: "sm", onClick: fetchAll, disabled: loading }, "Refresh"),
          e(Button, { variant: "default", size: "sm", onClick: handleForceRotate, disabled: loading || !totalKeys }, "Force Rotate"),
        ),
      ),

      e(ErrorBox, { error: error, onClear: function () { setState(function (s) { return Object.assign({}, s, { error: null }); }); } }),
      e(SuccessBox, { msg: success, onClear: function () { setState(function (s) { return Object.assign({}, s, { success: null }); }); } }),

      // Summary grid
      e("div", { className: "tr-summary-grid" },
        e(Card, null,
          e(CardContent, null,
            e("div", { className: "tr-stat" },
              e("span", { className: "tr-stat-value" }, activeKey || "None"),
              e("span", { className: "tr-stat-label" }, "Active Key"),
            ),
          ),
        ),
        e(Card, null,
          e(CardContent, null,
            e("div", { className: "tr-stat" },
              e("span", { className: "tr-stat-value" }, String(totalKeys)),
              e("span", { className: "tr-stat-label" }, "Keys (" + validKeys + " valid, " + blacklisted + " bl, " + cooldown + " cd)"),
            ),
          ),
        ),
        e(Card, null,
          e(CardContent, null,
            e("div", { className: "tr-stat" },
              e("span", { className: "tr-stat-value" }, currStrategy),
              e("span", { className: "tr-stat-label" }, "Rotation Strategy"),
            ),
          ),
        ),
        e(Card, null,
          e(CardContent, null,
            e("div", { className: "tr-stat" },
              e("span", { className: "tr-stat-value" }, String(rotations)),
              e("span", { className: "tr-stat-label" }, "Total Rotations"),
            ),
          ),
        ),
      ),

      // Registered keys
      e(Card, null,
        e(CardHeader, null,
          e("div", { className: "tr-card-header-row" },
            e(CardTitle, null, "Registered Keys"),
            e(Button, { variant: "ghost", size: "sm", onClick: handleClearBlacklist, disabled: (blacklisted + cooldown) === 0 }, "Clear Blacklist"),
          ),
        ),
        e(CardContent, null,
          (!keysList || !keysList.keys || keysList.keys.length === 0)
            ? e("p", { className: "tr-empty" }, "No keys configured.")
            : e("div", { className: "tr-key-list" },
                keysList.keys.map(function (item) {
                  var isActive = item.status === "active";
                  var isBlocked = item.status === "blacklisted" || item.status === "cooldown";
                  return e("div", {
                    key: item.index,
                    className: cn("tr-key-row", isActive && "tr-key-active", isBlocked && "tr-key-blocked"),
                  },
                    e("span", { className: "tr-key-index" }, "#" + item.index),
                    e("span", { className: "tr-key-masked" }, item.masked),
                    statusBadge(item.status),
                    item.remaining_seconds > 0
                      ? e("span", { className: "tr-key-remaining" }, formatSeconds(item.remaining_seconds))
                      : null,
                    isBlocked
                      ? e(Button, { variant: "ghost", size: "sm", onClick: function () { handleUnblacklist(item.index); } }, "Unblock")
                      : null,
                  );
                }),
              ),
        ),
      ),

      // Key input
      e(Card, null,
        e(CardHeader, null, e(CardTitle, null, "Add / Replace API Keys")),
        e(CardContent, null,
          e("p", { className: "tr-field-hint" }, "Paste one Tavily API key per line (tvly-...). Replaces all existing keys."),
          e("textarea", {
            className: "tr-textarea",
            placeholder: "tvly-xxxxxxxxxxxx...\ntvly-yyyyyyyyyyyy...",
            rows: 5,
            value: keysText,
            onChange: function (ev) { setKeysText(ev.target.value); },
          }),
          e("div", { className: "tr-field-actions" },
            e(Button, { onClick: handleSaveKeys, disabled: loading || !keysText.trim() }, "Save Keys"),
          ),
        ),
      ),

      // Strategy config
      e(Card, null,
        e(CardHeader, null, e(CardTitle, null, "Rotation Strategy")),
        e(CardContent, null,
          e("div", { className: "tr-config-row" },
            e(Label, null, "Strategy"),
            e(Select, {
              value: strategy,
              onChange: function (ev) { setStrategy(ev.target.value); },
              options: [
                { value: "api_call", label: "Per API Call" },
                { value: "session", label: "Per Session" },
                { value: "timed", label: "Timed" },
              ],
            }),
          ),
          strategy === "timed"
            ? e("div", { className: "tr-config-row" },
                e(Label, null, "Interval (seconds)"),
                e(Input, {
                  type: "number", min: 30, value: interval,
                  onChange: function (ev) { setInterval(ev.target.value); },
                }),
              )
            : null,
          strategy === "api_call"
            ? e("div", { className: "tr-config-row" },
                e(Label, null, "API calls before rotate"),
                e(Input, {
                  type: "number", min: 1, value: apiCalls,
                  onChange: function (ev) { setApiCalls(ev.target.value); },
                }),
              )
            : null,
          e(Button, { onClick: handleUpdateConfig, disabled: loading }, "Update Config"),
        ),
      ),

      // Error simulation
      e(Card, null,
        e(CardHeader, null, e(CardTitle, null, "Error Detection Test")),
        e(CardContent, null,
          e("p", { className: "tr-field-hint" }, "Type an error message to test classification. Matches Tavily-specific codes:"),
          e("div", { className: "tr-error-codes" },
            e(Badge, { tone: "warning" }, "429 rate-limit"),
            e(Badge, { tone: "destructive" }, "401/403 dead key"),
            e(Badge, { tone: "destructive" }, "433 deactivated"),
            e(Badge, { tone: "warning" }, "432 quota exceeded"),
          ),
          e("textarea", {
            className: "tr-textarea",
            placeholder: 'e.g. "432 Quota Exceeded" or "401 Unauthorized"',
            rows: 2,
            value: reportError,
            onChange: function (ev) { setReportError(ev.target.value); },
          }),
          e(Button, { onClick: handleReportError, disabled: !reportError.trim() }, "Report Error"),
        ),
      ),

      // How it works
      e(Card, null,
        e(CardHeader, null, e(CardTitle, null, "How It Works")),
        e(CardContent, null,
          e("ul", { className: "tr-help-list" },
            e("li", null, e("strong", null, "Pre-call hook"), " \u2014 Before each web_search call, TAVILY_API_KEY is synced from the active managed key."),
            e("li", null, e("strong", null, "Post-call hook"), " \u2014 After web_search, the result is inspected for Tavily error codes."),
            e("li", null, e("strong", null, "Error classification"), " \u2014 429 (rate-limit) rotates immediately. 401/403/433 (dead key) blacklists for 24h. 432 (quota) cooldown for ~30d."),
            e("li", null, e("strong", null, "Env var persistence"), " \u2014 Active key is written to ~/.hermes/.env so it survives restarts."),
          ),
        ),
      ),

    );
  }

  // Register
  var reg = window.__HERMES_PLUGINS__;
  if (reg && reg.register) {
    reg.register("tavily-rotator", TavilyRotatorPage);
  }
})();
