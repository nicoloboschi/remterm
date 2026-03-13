# remterm — iTerm2 Remote Terminal Web UI

## Vision

A lightweight daemon that bridges iTerm2's native Python API to a browser-based terminal UI, letting you view and interact with your real iTerm2 tabs from any browser — no iTerm2 fork required.

---

## Architecture

```
┌─────────────┐       Python API        ┌──────────────────┐
│   iTerm2     │◄──────(websocket)──────►│   remterm daemon  │
│   (macOS)    │       protobuf          │   (Python)        │
└─────────────┘                          │                   │
                                         │  ┌─────────────┐  │
                                         │  │ FastAPI/     │  │
                                         │  │ WebSocket    │  │
                                         │  │ server       │  │
                                         │  └──────┬──────┘  │
                                         └─────────┼─────────┘
                                                   │
                                           WS + HTTP
                                                   │
                                         ┌─────────▼─────────┐
                                         │   Browser UI       │
                                         │   (xterm.js)       │
                                         │   React/vanilla    │
                                         └───────────────────┘
```

### Components

1. **`remterm` daemon** (Python) — the core bridge
2. **Web server** (FastAPI) — serves UI + WebSocket endpoints
3. **Browser client** (xterm.js) — renders terminals in the browser

---

## Milestones

### M0: Project Scaffolding
- [x] Initialize repo
- [ ] Python project setup (pyproject.toml, uv/pip)
- [ ] Basic directory structure
- [ ] Dev tooling (ruff, mypy, pytest)

### M1: iTerm2 API Integration (Backend Core)
Connect to iTerm2 and prove we can read/write sessions.

- [ ] Connect to iTerm2 via `iterm2` Python library
- [ ] List all windows → tabs → sessions
- [ ] Read screen content from a session (`Session.async_get_screen_contents()`)
- [ ] Send keystrokes to a session (`Session.async_send_text()`)
- [ ] Subscribe to session lifecycle events (new/closed tabs)
- [ ] Subscribe to screen updates via `ScreenStreamer` for real-time output
- [ ] Handle reconnection if iTerm2 restarts

**Key iTerm2 API methods:**
```python
import iterm2

async def main(connection):
    app = await iterm2.async_get_app(connection)

    # List sessions
    for window in app.windows:
        for tab in window.tabs:
            for session in tab.sessions:
                # Get screen contents (full buffer)
                contents = await session.async_get_screen_contents()

                # Send input
                await session.async_send_text("ls\n")

    # Stream screen updates
    async with iterm2.ScreenStreamer(connection, session.session_id) as streamer:
        while True:
            contents = await streamer.async_get()
            # relay to browser
```

### M2: WebSocket Bridge
Expose sessions to the browser via WebSocket.

- [ ] FastAPI app with HTTP endpoints:
  - `GET /api/sessions` — list all sessions (id, name, tab, window)
  - `GET /api/sessions/{id}` — session details + current screen snapshot
- [ ] WebSocket endpoint per session:
  - `WS /api/sessions/{id}/ws` — bidirectional stream
  - Server→client: screen updates (raw text or terminal escape sequences)
  - Client→server: keystrokes / input
- [ ] Session manager that maps browser connections to iTerm2 sessions
- [ ] Handle multiple browser clients viewing the same session

### M3: Browser UI (MVP)
Minimal but functional browser terminal.

- [ ] Static file serving from FastAPI
- [ ] xterm.js terminal instance per session
- [ ] Tab bar showing all available iTerm2 sessions
- [ ] Click a tab → opens WebSocket → renders live terminal
- [ ] Keyboard input forwarded to iTerm2 session
- [ ] Basic styling (dark theme matching iTerm2 defaults)

### M4: Polish & Features
- [ ] Session auto-discovery (new tabs appear in browser automatically)
- [ ] Session metadata (profile name, working directory, title)
- [ ] Reconnection handling (browser ↔ daemon, daemon ↔ iTerm2)
- [ ] Split pane support (mirror iTerm2 splits in browser layout)
- [ ] Resize handling (terminal dimensions sync)
- [ ] Copy/paste support
- [ ] Auth (optional token-based auth for non-localhost access)

### M5: Packaging & Distribution
- [ ] CLI entry point: `remterm serve --port 8080`
- [ ] pip-installable package
- [ ] README with setup instructions
- [ ] Optional: Homebrew formula

---

## Tech Stack

| Component | Choice | Rationale |
|-----------|--------|-----------|
| Language | Python 3.11+ | iTerm2 API is Python-native |
| iTerm2 bridge | `iterm2` PyPI package | Official API |
| Web framework | FastAPI | Async-native, WebSocket support |
| WebSocket | `websockets` (via FastAPI) | Already a FastAPI dep |
| Terminal renderer | xterm.js | Industry standard browser terminal |
| Frontend | Vanilla JS (no build step) | Keep it simple for MVP |
| Packaging | pyproject.toml + uv | Modern Python packaging |

---

## Directory Structure

```
remterm/
├── pyproject.toml
├── README.md
├── PLAN.md
├── src/
│   └── remterm/
│       ├── __init__.py
│       ├── __main__.py          # CLI entry point
│       ├── iterm_bridge.py      # iTerm2 API connection & session management
│       ├── server.py            # FastAPI app, routes, WebSocket handlers
│       ├── session_manager.py   # Maps browser clients ↔ iTerm2 sessions
│       └── static/
│           ├── index.html       # Main UI page
│           ├── app.js           # xterm.js setup, WebSocket client, tab logic
│           └── style.css        # Minimal dark theme
└── tests/
    ├── test_iterm_bridge.py
    └── test_server.py
```

---

## Data Flow

### Screen output (iTerm2 → Browser)
1. `ScreenStreamer` fires with new screen contents
2. Daemon serializes terminal lines (with escape sequences) to JSON
3. Sends over WebSocket to connected browser(s)
4. xterm.js renders the content

### User input (Browser → iTerm2)
1. xterm.js captures keystrokes
2. Sends raw key data over WebSocket
3. Daemon calls `session.async_send_text(data)`
4. iTerm2 processes the input

### Session discovery
1. Daemon subscribes to `iterm2.EachSessionOnceMonitor`
2. New sessions broadcast to all connected browsers via a control WebSocket
3. Browser UI updates tab bar

---

## Open Questions / Risks

1. **Screen content format**: `ScreenStreamer` returns structured screen contents (lines with styled text). Need to decide whether to re-encode as ANSI escape sequences for xterm.js or use a custom protocol. ANSI is probably simpler.

2. **Performance**: Streaming every screen update over WebSocket could be chatty for fast-scrolling output. May need to throttle/debounce updates.

3. **iTerm2 must be running**: This is inherently a companion tool — iTerm2 must be open on the Mac. The daemon connects to it.

4. **macOS only**: Since this depends on iTerm2's API, the daemon must run on the same Mac. The browser client can be anywhere.

5. **API version**: Currently targeting `iterm2` package v0.26. Need to handle API version mismatches gracefully.

---

## Implementation Order

**Start with M0 + M1** — get the iTerm2 connection working and prove the concept.
Then **M2** (WebSocket bridge) and **M3** (browser UI) can be developed in parallel.
**M4 and M5** are polish phases.

Total estimated complexity: ~2000-3000 lines of Python + ~500 lines of JS/HTML/CSS for the MVP (M0-M3).
