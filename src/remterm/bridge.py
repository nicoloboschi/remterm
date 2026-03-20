import asyncio
import logging
import re
from dataclasses import dataclass, asdict
from typing import Optional

import iterm2
import iterm2.util
from iterm2.screen import CellStyle

from remterm.pubsub import SessionPubSub

logger = logging.getLogger(__name__)


@dataclass
class SessionInfo:
    id: str
    name: str
    window_id: str
    tab_id: str
    tab_index: int
    path: Optional[str] = None
    hostname: Optional[str] = None
    username: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)


# ── Color/style helpers ───────────────────────────────────────────────────────

def _color_to_sgr(color: CellStyle.Color, fg: bool) -> str:
    """Return the SGR parameter string for a color (no escape wrapper)."""
    prefix = 38 if fg else 48
    if color.is_rgb:
        c = color.rgb
        return f"{prefix};2;{c.red};{c.green};{c.blue}"
    if color.is_standard:
        n = color.standard
        if n < 8:
            return str((30 + n) if fg else (40 + n))
        if n < 16:
            return str((90 + n - 8) if fg else (100 + n - 8))
        return f"{prefix};5;{n}"
    return ""  # alternate/placement → use terminal default


def _style_to_sgr(style: CellStyle) -> str:
    """Return the full SGR parameter string for a CellStyle (starts with '0' reset)."""
    parts = ["0"]
    if style.bold:          parts.append("1")
    if style.faint:         parts.append("2")
    if style.italic:        parts.append("3")
    if style.underline:     parts.append("4")
    if style.blink:         parts.append("5")
    if style.inverse:       parts.append("7")
    if style.invisible:     parts.append("8")
    if style.strikethrough: parts.append("9")
    fg = style.fg_color
    if fg is not None:
        code = _color_to_sgr(fg, fg=True)
        if code:
            parts.append(code)
    bg = style.bg_color
    if bg is not None:
        code = _color_to_sgr(bg, fg=False)
        if code:
            parts.append(code)
    return ";".join(parts)


def _line_to_ansi(line: iterm2.LineContents) -> str:
    """Convert a LineContents to a colored ANSI string."""
    try:
        n_cells = len(line._LineContents__length_of_cell)  # noqa: SLF001
    except AttributeError:
        # Fallback: plain text if internal structure changed
        return line.string.replace("\r", "").replace("\n", "").replace("\x00", "")

    parts: list[str] = []
    prev_style = None  # tracks last emitted CellStyle object (identity comparison)

    for x in range(n_cells):
        try:
            char = line.string_at(x)
            if not char or "\x00" in char:
                char = " "
        except (IndexError, Exception):
            break

        style = line.style_at(x)

        if style is not prev_style:
            if style is None:
                parts.append("\x1b[0m")
            else:
                parts.append(f"\x1b[{_style_to_sgr(style)}m")
            prev_style = style

        parts.append(char)

    parts.append("\x1b[0m")  # reset at end of every line
    return "".join(parts)


def _screen_to_preview(contents: iterm2.ScreenContents, n_lines: int = 3) -> str:
    """Extract the last N content lines from the screen for tab preview.

    Cuts off at the last long separator line (e.g. Claude Code's ─── input divider)
    so that bottom UI chrome is excluded.
    """
    total = contents.number_of_lines
    lines = [
        contents.line(i).string.replace("\r", "").replace("\n", "").replace("\x00", " ").rstrip()
        for i in range(total)
    ]

    # Find the last horizontal-rule line and cut there to exclude TUI chrome
    # (Claude Code input area, etc.). A line qualifies if ≥80% of its
    # non-whitespace characters are the same separator glyph.
    _SEP_CHARS = frozenset('─━═-–—')
    cutoff = len(lines)
    for i in range(len(lines) - 1, -1, -1):
        non_ws = [c for c in lines[i] if not c.isspace()]
        if len(non_ws) >= 2:
            first = non_ws[0]
            if first in _SEP_CHARS and sum(1 for c in non_ws if c == first) / len(non_ws) >= 0.8:
                cutoff = i
                break

    content = [ln for ln in lines[:cutoff] if ln.strip()]
    return "\n".join(content[-n_lines:])


def _screen_to_ansi(contents: iterm2.ScreenContents) -> str:
    """Convert a ScreenContents snapshot to ANSI escape sequences for xterm.js."""
    parts = [
        "\x1b[?25l",  # hide cursor during update
        "\x1b[2J",    # clear entire screen
        "\x1b[H",     # move cursor to top-left
    ]
    for i in range(contents.number_of_lines):
        parts.append(f"\x1b[{i + 1};1H{_line_to_ansi(contents.line(i))}")

    cursor = contents.cursor_coord
    parts.append(f"\x1b[{cursor.y + 1};{cursor.x + 1}H")
    parts.append("\x1b[?25h")  # show cursor
    return "".join(parts)


_CURSOR_CHARS_RE = re.compile(r'[\u2588\u2589\u258a\u258b\u258c\u258d\u258e\u258f\u2502\u25ae\u25af|_]\s*$')

_SHELL_NAMES = {"zsh", "bash", "fish", "sh", "dash", "tcsh", "ksh", "csh", "nu"}


async def _get_session_name(session: iterm2.Session) -> str:
    for var in ("autoName", "name", "jobName"):
        try:
            val = await session.async_get_variable(var)
            if val:
                return _CURSOR_CHARS_RE.sub('', str(val)).strip() or str(val).strip()
        except Exception:
            pass
    return session.session_id[:8]


async def _get_session_var(session: iterm2.Session, var: str) -> Optional[str]:
    try:
        val = await session.async_get_variable(var)
        return str(val) if val else None
    except Exception:
        return None


class ITerm2Bridge:
    def __init__(self) -> None:
        self.connection: Optional[iterm2.Connection] = None
        self._streamer_tasks: dict[str, asyncio.Task] = {}
        self._pubsub: Optional[SessionPubSub] = None

    async def connect(self) -> None:
        self.connection = await iterm2.Connection.async_create()
        logger.info("Connected to iTerm2")

    async def get_screen_snapshot(self, session_id: str) -> Optional[str]:
        """Return current screen content as ANSI without waiting for a change."""
        try:
            session = await self._find_session(session_id)
            if session is None:
                return None
            contents = await session.async_get_screen_contents()
            return _screen_to_ansi(contents)
        except Exception as e:
            logger.warning("Could not get screen snapshot for %s: %s", session_id[:8], e)
            return None

    async def list_sessions(self) -> list[SessionInfo]:
        app = await iterm2.async_get_app(self.connection)
        result = []
        for window in app.windows:
            for tab_index, tab in enumerate(window.tabs):
                for session in tab.sessions:
                    name = await _get_session_name(session)
                    path, hostname, username = await asyncio.gather(
                        _get_session_var(session, "path"),
                        _get_session_var(session, "hostname"),
                        _get_session_var(session, "username"),
                    )
                    result.append(SessionInfo(
                        id=session.session_id,
                        name=name,
                        window_id=window.window_id,
                        tab_id=tab.tab_id,
                        tab_index=tab_index,
                        path=path,
                        hostname=hostname,
                        username=username,
                    ))
        return result

    async def create_session(self) -> Optional[str]:
        """Open a new tab in the current iTerm2 window and return its session id."""
        app = await iterm2.async_get_app(self.connection)
        window = app.current_window
        if window is None and app.windows:
            window = app.windows[0]
        if window is None:
            return None
        tab = await window.async_create_tab()
        sessions = tab.sessions
        return sessions[0].session_id if sessions else None

    async def _find_session(self, session_id: str) -> Optional[iterm2.Session]:
        app = await iterm2.async_get_app(self.connection)
        for window in app.windows:
            for tab in window.tabs:
                for session in tab.sessions:
                    if session.session_id == session_id:
                        return session
        return None

    async def close_session(self, session_id: str) -> None:
        session = await self._find_session(session_id)
        if session:
            await session.async_close(force=True)

    async def send_input(self, session_id: str, text: str) -> None:
        session = await self._find_session(session_id)
        if session:
            await session.async_send_text(text)

    async def resize_session(self, session_id: str, cols: int, rows: int) -> None:
        session = await self._find_session(session_id)
        if session:
            try:
                await session.async_set_grid_size(iterm2.util.Size(cols, rows))
            except Exception as e:
                logger.warning("Could not resize session %s: %s", session_id[:8], e)

    async def run_streamers(self, pubsub: SessionPubSub) -> None:
        """Discover sessions and maintain per-session streamer tasks. Runs forever."""
        self._pubsub = pubsub
        await self._sync_streamers()

        async def watch_new() -> None:
            async with iterm2.NewSessionMonitor(self.connection) as mon:
                while True:
                    await mon.async_get()
                    await self._sync_streamers()

        async def watch_terminated() -> None:
            async with iterm2.SessionTerminationMonitor(self.connection) as mon:
                while True:
                    await mon.async_get()
                    await self._sync_streamers()

        await asyncio.gather(watch_new(), watch_terminated())

    async def _sync_streamers(self) -> None:
        try:
            sessions = await self.list_sessions()
            current_ids = {s.id for s in sessions}

            for sid in current_ids:
                if sid not in self._streamer_tasks or self._streamer_tasks[sid].done():
                    self._streamer_tasks[sid] = asyncio.create_task(
                        self._run_streamer(sid), name=f"streamer-{sid[:8]}"
                    )

            for sid in list(self._streamer_tasks):
                if sid not in current_ids and not self._streamer_tasks[sid].done():
                    self._streamer_tasks.pop(sid).cancel()

            if self._pubsub:
                await self._pubsub.publish("__sessions__", {
                    "type": "sessions",
                    "sessions": [s.to_dict() for s in sessions],
                })
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error("Streamer sync error: %s", e)

    async def _run_streamer(self, session_id: str) -> None:
        logger.debug("Streamer started: %s", session_id[:8])
        try:
            session = await self._find_session(session_id)
            async with iterm2.ScreenStreamer(
                self.connection, session_id, want_contents=True
            ) as streamer:
                while True:
                    contents = await streamer.async_get(style=True)
                    if self._pubsub:
                        await self._pubsub.publish(
                            session_id,
                            {"type": "output", "data": _screen_to_ansi(contents)},
                        )
                        try:
                            preview = _screen_to_preview(contents)
                            busy = False
                            if session is not None:
                                job = await _get_session_var(session, "jobName") or ""
                                busy = job.lower() not in _SHELL_NAMES
                            await self._pubsub.publish(
                                "__sessions__",
                                {"type": "preview", "session_id": session_id, "preview": preview, "busy": busy},
                            )
                        except Exception as e:
                            logger.debug("Preview error for %s: %s", session_id[:8], e)
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error("Streamer error for %s: %s", session_id[:8], e)
        logger.debug("Streamer stopped: %s", session_id[:8])
