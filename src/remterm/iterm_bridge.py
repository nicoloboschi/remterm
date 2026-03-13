"""iTerm2 API bridge — connects to iTerm2 and manages session I/O."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Coroutine

import iterm2

logger = logging.getLogger(__name__)


@dataclass
class SessionInfo:
    """Snapshot of an iTerm2 session's metadata."""

    session_id: str
    name: str
    tab_id: str
    window_id: str
    columns: int = 80
    rows: int = 24


@dataclass
class ScreenSnapshot:
    """A point-in-time capture of a session's screen contents."""

    lines: list[str]
    cursor_x: int = 0
    cursor_y: int = 0
    scrollback_overflow: int = 0


class ITermBridge:
    """Manages the connection to iTerm2 and provides session operations."""

    def __init__(self) -> None:
        self._connection: iterm2.Connection | None = None
        self._app: iterm2.App | None = None
        self._screen_streamers: dict[str, asyncio.Task[None]] = {}
        self._on_session_added: Callable[[SessionInfo], Coroutine[Any, Any, None]] | None = None
        self._on_session_removed: Callable[[str], Coroutine[Any, Any, None]] | None = None
        self._on_screen_update: Callable[
            [str, ScreenSnapshot], Coroutine[Any, Any, None]
        ] | None = None
        self._monitor_task: asyncio.Task[None] | None = None
        self._running = False

    @property
    def connected(self) -> bool:
        return self._connection is not None and self._app is not None

    # -- Callbacks ---------------------------------------------------------

    def on_session_added(
        self, cb: Callable[[SessionInfo], Coroutine[Any, Any, None]]
    ) -> None:
        self._on_session_added = cb

    def on_session_removed(
        self, cb: Callable[[str], Coroutine[Any, Any, None]]
    ) -> None:
        self._on_session_removed = cb

    def on_screen_update(
        self, cb: Callable[[str, ScreenSnapshot], Coroutine[Any, Any, None]]
    ) -> None:
        self._on_screen_update = cb

    # -- Connection --------------------------------------------------------

    async def connect(self, connection: iterm2.Connection) -> None:
        """Called by iterm2.run_forever with an established connection."""
        self._connection = connection
        self._app = await iterm2.async_get_app(connection)
        self._running = True
        logger.info("Connected to iTerm2")

        # Start monitoring session lifecycle
        self._monitor_task = asyncio.create_task(self._monitor_sessions())

        # Start screen streamers for all existing sessions
        for info in await self.list_sessions():
            self._start_screen_streamer(info.session_id)

    async def disconnect(self) -> None:
        """Clean up all resources."""
        self._running = False
        if self._monitor_task:
            self._monitor_task.cancel()
        for task in self._screen_streamers.values():
            task.cancel()
        self._screen_streamers.clear()
        self._connection = None
        self._app = None

    # -- Session enumeration -----------------------------------------------

    async def list_sessions(self) -> list[SessionInfo]:
        """Return metadata for all open iTerm2 sessions."""
        if not self._app:
            return []

        sessions: list[SessionInfo] = []
        for window in self._app.terminal_windows:
            for tab in window.tabs:
                for session in tab.sessions:
                    sessions.append(
                        SessionInfo(
                            session_id=session.session_id,
                            name=session.name or "(unnamed)",
                            tab_id=tab.tab_id,
                            window_id=window.window_id,
                            columns=session.grid_size.width,
                            rows=session.grid_size.height,
                        )
                    )
        return sessions

    def _get_session(self, session_id: str) -> iterm2.Session | None:
        if not self._app:
            return None
        return self._app.get_session_by_id(session_id)

    # -- Screen reading ----------------------------------------------------

    async def get_screen_snapshot(self, session_id: str) -> ScreenSnapshot | None:
        """Read the full screen buffer (scrollback + visible) for a session."""
        session = self._get_session(session_id)
        if not session or not self._connection:
            return None

        try:
            async with iterm2.Transaction(self._connection) as _txn:
                li = await session.async_get_line_info()
                total = li.scrollback_buffer_height + li.mutable_area_height
                first_line = li.overflow
                contents = await session.async_get_contents(first_line, total)

            lines = [line.string for line in contents]
            cursor = contents.cursor_coord if hasattr(contents, "cursor_coord") else None
            return ScreenSnapshot(
                lines=lines,
                cursor_x=cursor.x if cursor else 0,
                cursor_y=cursor.y if cursor else 0,
                scrollback_overflow=li.overflow,
            )
        except Exception:
            logger.exception("Failed to read screen for session %s", session_id)
            return None

    async def get_visible_screen(self, session_id: str) -> ScreenSnapshot | None:
        """Read just the visible (mutable) area of a session."""
        session = self._get_session(session_id)
        if not session or not self._connection:
            return None

        try:
            contents = await session.async_get_contents()
            lines = [line.string for line in contents]
            cursor = contents.cursor_coord if hasattr(contents, "cursor_coord") else None
            return ScreenSnapshot(
                lines=lines,
                cursor_x=cursor.x if cursor else 0,
                cursor_y=cursor.y if cursor else 0,
            )
        except Exception:
            logger.exception("Failed to read visible screen for session %s", session_id)
            return None

    # -- Input sending -----------------------------------------------------

    async def send_text(self, session_id: str, text: str) -> bool:
        """Send text (keystrokes) to a session. Returns True on success."""
        session = self._get_session(session_id)
        if not session:
            return False
        try:
            await session.async_send_text(text)
            return True
        except Exception:
            logger.exception("Failed to send text to session %s", session_id)
            return False

    # -- Screen streaming --------------------------------------------------

    def _start_screen_streamer(self, session_id: str) -> None:
        """Start a background task that streams screen updates for a session."""
        if session_id in self._screen_streamers:
            return
        task = asyncio.create_task(self._stream_screen(session_id))
        self._screen_streamers[session_id] = task

    def _stop_screen_streamer(self, session_id: str) -> None:
        task = self._screen_streamers.pop(session_id, None)
        if task:
            task.cancel()

    async def _stream_screen(self, session_id: str) -> None:
        """Continuously stream screen updates for a session."""
        session = self._get_session(session_id)
        if not session or not self._connection:
            return

        try:
            async with session.get_screen_streamer(want_contents=True) as streamer:
                while self._running:
                    contents = await streamer.async_get()
                    if not contents:
                        continue

                    lines: list[str] = []
                    for i in range(contents.number_of_lines):
                        lines.append(contents.line(i).string)

                    cursor = contents.cursor_coord
                    snapshot = ScreenSnapshot(
                        lines=lines,
                        cursor_x=cursor.x,
                        cursor_y=cursor.y,
                    )

                    if self._on_screen_update:
                        try:
                            await self._on_screen_update(session_id, snapshot)
                        except Exception:
                            logger.exception("Error in screen update callback")
        except asyncio.CancelledError:
            pass
        except Exception:
            logger.exception("Screen streamer error for session %s", session_id)
        finally:
            self._screen_streamers.pop(session_id, None)

    # -- Session lifecycle monitoring --------------------------------------

    async def _monitor_sessions(self) -> None:
        """Monitor for new and terminated sessions."""
        if not self._connection or not self._app:
            return

        async def _handle_new_session(session_id: str) -> None:
            session = self._get_session(session_id)
            if not session:
                return
            # Refresh app state to pick up new sessions
            await self._app.async_refresh()  # type: ignore[union-attr]

            window, tab = self._find_window_tab_for_session(session_id)
            info = SessionInfo(
                session_id=session_id,
                name=session.name or "(unnamed)",
                tab_id=tab.tab_id if tab else "",
                window_id=window.window_id if window else "",
                columns=session.grid_size.width,
                rows=session.grid_size.height,
            )

            self._start_screen_streamer(session_id)

            if self._on_session_added:
                await self._on_session_added(info)

        async def _handle_session_end(session_id: str) -> None:
            self._stop_screen_streamer(session_id)
            if self._on_session_removed:
                await self._on_session_removed(session_id)

        try:
            # Monitor new sessions
            new_mon_task = asyncio.create_task(
                self._watch_new_sessions(_handle_new_session)
            )
            # Monitor terminated sessions
            term_mon_task = asyncio.create_task(
                self._watch_terminated_sessions(_handle_session_end)
            )
            await asyncio.gather(new_mon_task, term_mon_task)
        except asyncio.CancelledError:
            pass

    async def _watch_new_sessions(
        self,
        handler: Callable[[str], Coroutine[Any, Any, None]],
    ) -> None:
        assert self._connection is not None
        async with iterm2.NewSessionMonitor(self._connection) as mon:
            while self._running:
                session_id = await mon.async_get()
                await handler(session_id)

    async def _watch_terminated_sessions(
        self,
        handler: Callable[[str], Coroutine[Any, Any, None]],
    ) -> None:
        assert self._connection is not None
        async with iterm2.SessionTerminationMonitor(self._connection) as mon:
            while self._running:
                session_id = await mon.async_get()
                await handler(session_id)

    def _find_window_tab_for_session(
        self, session_id: str
    ) -> tuple[iterm2.Window | None, iterm2.Tab | None]:
        if not self._app:
            return None, None
        for window in self._app.terminal_windows:
            for tab in window.tabs:
                for session in tab.sessions:
                    if session.session_id == session_id:
                        return window, tab
        return None, None
