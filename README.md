# remterm

Bridge your iTerm2 sessions to a browser-based terminal UI. View and interact with your real iTerm2 tabs from any browser.

## Prerequisites

- macOS with [iTerm2](https://iterm2.com/) installed
- iTerm2 Python API enabled: **Preferences > General > Magic > Enable Python API**
- Python 3.11+

## Install

```bash
pip install -e .
```

Or with dev dependencies:

```bash
pip install -e ".[dev]"
```

## Usage

```bash
# Start the daemon (connects to iTerm2 + starts web server)
remterm --port 8080

# Then open http://localhost:8080 in your browser
```

### Options

```
--port PORT      Web server port (default: 8080)
--host HOST      Bind address (default: 127.0.0.1)
--log-level LVL  debug | info | warning | error (default: info)
```

## How it works

1. `remterm` connects to iTerm2 via its native Python API (websocket + protobuf)
2. It discovers all open sessions (windows, tabs, split panes)
3. A FastAPI web server exposes these sessions via HTTP + WebSocket
4. The browser UI uses xterm.js to render terminal output and forward keyboard input

```
iTerm2 ←→ remterm daemon ←→ Browser (xterm.js)
         (Python)          (WebSocket)
```

## Development

```bash
pip install -e ".[dev]"
pytest
ruff check src/ tests/
```

## Architecture

- `src/remterm/iterm_bridge.py` — iTerm2 API connection and session I/O
- `src/remterm/session_manager.py` — Maps browser clients to iTerm2 sessions
- `src/remterm/server.py` — FastAPI app with REST + WebSocket endpoints
- `src/remterm/static/` — Browser UI (xterm.js + vanilla JS)
