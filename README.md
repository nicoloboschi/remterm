# remterm

View and interact with your iTerm2 sessions from any browser — phone, tablet, or another machine on your network.

## How it works

remterm runs a small local server that connects to iTerm2 via its Python API and streams your terminal sessions to a web UI over WebSocket. You get a fully interactive terminal in the browser, with the session list kept in sync automatically.

## Prerequisites

- **macOS** with [iTerm2](https://iterm2.com) installed
- **Python 3.11+**
- **[uv](https://docs.astral.sh/uv/)** (recommended) or pip
- iTerm2 Python API enabled:
  `iTerm2 → Settings → General → Magic → Enable Python API`

## Installation

```bash
git clone https://github.com/yourname/remterm
cd remterm
uv sync
```

## Usage

```bash
uv run remterm
```

Then open `http://localhost:8765` in your browser.

### Access from another device (phone, tablet)

remterm binds to `0.0.0.0` by default, so it's reachable from any device on your local network:

```
http://<your-mac-hostname>.local:8765
```

Or use your Mac's local IP address (`System Settings → Wi-Fi → Details`).

### Options

```
--host HOST        Host to bind to (default: 0.0.0.0)
--port PORT        Port to listen on (default: 8765)
--log-level LEVEL  Logging level: debug, info, warning, error (default: info)
--reload           Auto-reload on code changes (dev mode)
```

## Features

- **Live terminal output** — screen content streamed in real time with full colour
- **Full input** — type directly in the browser, including special keys
- **Multiple sessions** — all open iTerm2 windows and tabs listed in the sidebar
- **Auto-connect** — connects to the first session automatically on load
- **New session** — open a new iTerm2 tab from the browser with the `+` button
- **Session info** — shows current working directory and user@host per session
- **Keyboard shortcut** — `⌘↑` / `⌘↓` to cycle between sessions
- **Notifications** — browser notifications on terminal bell (when tab is in background)

### Mobile

The UI is optimised for phones:

- **Bottom handle bar** — shows the active session name and path; tap to open the session picker
- **Session sheet** — slides up with the full session list; tap a session to switch, drag the pill down to dismiss
- **New session button** — available in both the top bar and the session sheet

## Development

```bash
uv run remterm --reload
```

Changes to `src/` are picked up automatically. Changes to `ui/` take effect on browser refresh.
