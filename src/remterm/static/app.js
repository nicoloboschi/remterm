/**
 * remterm — Browser client
 *
 * Connects to the remterm daemon via WebSockets and renders iTerm2 sessions
 * using xterm.js.
 */

(function () {
  "use strict";

  const RECONNECT_DELAY_MS = 2000;
  const WS_PROTOCOL = location.protocol === "https:" ? "wss:" : "ws:";
  const WS_BASE = `${WS_PROTOCOL}//${location.host}`;

  // State
  let sessions = [];
  let activeSessionId = null;
  const terminals = {}; // session_id -> { term, fitAddon, ws, wrapper }
  let controlWs = null;
  let controlReconnectTimer = null;

  // DOM refs
  const tabsEl = document.getElementById("tabs");
  const containerEl = document.getElementById("terminal-container");
  const emptyStateEl = document.getElementById("empty-state");
  const statusDot = document.getElementById("status-dot");
  const statusText = document.getElementById("status-text");

  // ── Control channel ──────────────────────────────────────────────────

  function connectControl() {
    if (controlWs) {
      controlWs.close();
    }

    controlWs = new WebSocket(`${WS_BASE}/api/control`);

    controlWs.onopen = () => {
      setStatus(true, "Connected");
      if (controlReconnectTimer) {
        clearTimeout(controlReconnectTimer);
        controlReconnectTimer = null;
      }
    };

    controlWs.onmessage = (event) => {
      const msg = JSON.parse(event.data);
      if (msg.type === "session_list") {
        handleSessionList(msg.sessions);
      }
    };

    controlWs.onclose = () => {
      setStatus(false, "Disconnected");
      controlReconnectTimer = setTimeout(connectControl, RECONNECT_DELAY_MS);
    };

    controlWs.onerror = () => {
      controlWs.close();
    };
  }

  // ── Session list management ──────────────────────────────────────────

  function handleSessionList(newSessions) {
    const oldIds = new Set(sessions.map((s) => s.session_id));
    const newIds = new Set(newSessions.map((s) => s.session_id));

    // Remove sessions that are gone
    for (const id of oldIds) {
      if (!newIds.has(id)) {
        destroyTerminal(id);
      }
    }

    sessions = newSessions;
    renderTabs();

    // If active session was removed, switch to first available
    if (activeSessionId && !newIds.has(activeSessionId)) {
      activeSessionId = null;
      if (sessions.length > 0) {
        switchToSession(sessions[0].session_id);
      }
    }

    // Auto-select first session if none active
    if (!activeSessionId && sessions.length > 0) {
      switchToSession(sessions[0].session_id);
    }

    updateEmptyState();
  }

  function renderTabs() {
    tabsEl.innerHTML = "";
    for (const session of sessions) {
      const tab = document.createElement("div");
      tab.className = "tab" + (session.session_id === activeSessionId ? " active" : "");
      tab.innerHTML = `<span class="dot"></span>${escapeHtml(session.name)}`;
      tab.addEventListener("click", () => switchToSession(session.session_id));
      tabsEl.appendChild(tab);
    }
  }

  function switchToSession(sessionId) {
    if (activeSessionId === sessionId) return;

    // Hide current
    if (activeSessionId && terminals[activeSessionId]) {
      terminals[activeSessionId].wrapper.classList.remove("active");
    }

    activeSessionId = sessionId;

    // Create terminal if needed
    if (!terminals[sessionId]) {
      createTerminal(sessionId);
    }

    terminals[sessionId].wrapper.classList.add("active");

    // Fit after making visible
    requestAnimationFrame(() => {
      terminals[sessionId].fitAddon.fit();
      terminals[sessionId].term.focus();
    });

    renderTabs();
    updateEmptyState();
  }

  function updateEmptyState() {
    emptyStateEl.style.display = activeSessionId ? "none" : "flex";
  }

  // ── Terminal instances ───────────────────────────────────────────────

  function createTerminal(sessionId) {
    const wrapper = document.createElement("div");
    wrapper.className = "terminal-wrapper";
    wrapper.id = `term-${sessionId}`;
    containerEl.appendChild(wrapper);

    const term = new Terminal({
      cursorBlink: true,
      fontSize: 14,
      fontFamily: '"SF Mono", "Fira Code", "Cascadia Code", Menlo, monospace',
      theme: {
        background: "#1e1e2e",
        foreground: "#cdd6f4",
        cursor: "#f5e0dc",
        selectionBackground: "#45475a",
        black: "#45475a",
        red: "#f38ba8",
        green: "#a6e3a1",
        yellow: "#f9e2af",
        blue: "#89b4fa",
        magenta: "#cba6f7",
        cyan: "#94e2d5",
        white: "#bac2de",
        brightBlack: "#585b70",
        brightRed: "#f38ba8",
        brightGreen: "#a6e3a1",
        brightYellow: "#f9e2af",
        brightBlue: "#89b4fa",
        brightMagenta: "#cba6f7",
        brightCyan: "#94e2d5",
        brightWhite: "#a6adc8",
      },
    });

    const fitAddon = new FitAddon.FitAddon();
    term.loadAddon(fitAddon);

    const webLinksAddon = new WebLinksAddon.WebLinksAddon();
    term.loadAddon(webLinksAddon);

    term.open(wrapper);
    fitAddon.fit();

    // Connect WebSocket for this session
    const ws = connectSession(sessionId, term);

    // Forward keyboard input
    term.onData((data) => {
      if (ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: "input", data }));
      }
    });

    // Handle resize
    term.onResize(({ cols, rows }) => {
      if (ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: "resize", cols, rows }));
      }
    });

    terminals[sessionId] = { term, fitAddon, ws, wrapper };
  }

  function destroyTerminal(sessionId) {
    const entry = terminals[sessionId];
    if (!entry) return;

    entry.ws.close();
    entry.term.dispose();
    entry.wrapper.remove();
    delete terminals[sessionId];
  }

  // ── Session WebSocket ────────────────────────────────────────────────

  function connectSession(sessionId, term) {
    const ws = new WebSocket(`${WS_BASE}/api/sessions/${encodeURIComponent(sessionId)}/ws`);

    ws.onmessage = (event) => {
      const msg = JSON.parse(event.data);

      if (msg.type === "screen_update") {
        renderScreen(term, msg);
      } else if (msg.type === "session_closed") {
        term.writeln("\r\n\x1b[31m[Session closed]\x1b[0m");
      }
    };

    ws.onclose = () => {
      // Don't auto-reconnect session WebSockets; control channel handles lifecycle
    };

    ws.onerror = () => {
      ws.close();
    };

    return ws;
  }

  /**
   * Render a screen update into the xterm.js terminal.
   *
   * Since iTerm2's ScreenStreamer returns plain text lines (not raw ANSI),
   * we clear and rewrite the visible area. For a more efficient approach,
   * we'd diff against the previous state.
   */
  function renderScreen(term, msg) {
    const lines = msg.lines || [];
    const cursorX = msg.cursor_x || 0;
    const cursorY = msg.cursor_y || 0;

    // Reset terminal and write all lines
    term.reset();
    for (let i = 0; i < lines.length; i++) {
      if (i > 0) term.write("\r\n");
      term.write(lines[i]);
    }

    // Position cursor
    term.write(`\x1b[${cursorY + 1};${cursorX + 1}H`);
  }

  // ── Utilities ────────────────────────────────────────────────────────

  function setStatus(connected, text) {
    statusDot.className = connected ? "connected" : "disconnected";
    statusText.textContent = text;
  }

  function escapeHtml(str) {
    const div = document.createElement("div");
    div.textContent = str;
    return div.innerHTML;
  }

  // ── Window resize handling ───────────────────────────────────────────

  let resizeTimer = null;
  window.addEventListener("resize", () => {
    if (resizeTimer) clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      if (activeSessionId && terminals[activeSessionId]) {
        terminals[activeSessionId].fitAddon.fit();
      }
    }, 100);
  });

  // ── Bootstrap ────────────────────────────────────────────────────────

  // Fetch initial session list, then connect control channel for live updates
  fetch("/api/sessions")
    .then((res) => res.json())
    .then((data) => {
      handleSessionList(data);
      connectControl();
    })
    .catch(() => {
      // Server might not be connected to iTerm2 yet; control channel will provide updates
      connectControl();
    });
})();
