"""Session manager — maps browser WebSocket clients to iTerm2 sessions."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

from fastapi import WebSocket

from remterm.iterm_bridge import ITermBridge, ScreenSnapshot, SessionInfo

logger = logging.getLogger(__name__)


@dataclass
class BrowserClient:
    """A connected browser WebSocket client."""

    websocket: WebSocket
    session_id: str


class SessionManager:
    """Coordinates browser clients with iTerm2 sessions via the bridge."""

    def __init__(self, bridge: ITermBridge) -> None:
        self._bridge = bridge
        # session_id -> list of connected browser clients
        self._clients: dict[str, list[BrowserClient]] = {}
        # session_id -> SessionInfo cache
        self._sessions: dict[str, SessionInfo] = {}
        # Clients subscribed to session list changes (control channel)
        self._control_clients: list[WebSocket] = []
        # Throttle: session_id -> pending update flag
        self._pending_updates: dict[str, bool] = {}
        self._update_tasks: dict[str, asyncio.Task[None]] = {}

        # Wire up bridge callbacks
        self._bridge.on_session_added(self._handle_session_added)
        self._bridge.on_session_removed(self._handle_session_removed)
        self._bridge.on_screen_update(self._handle_screen_update)

    async def initialize(self) -> None:
        """Load initial session list from the bridge."""
        sessions = await self._bridge.list_sessions()
        for s in sessions:
            self._sessions[s.session_id] = s

    def get_sessions(self) -> list[SessionInfo]:
        return list(self._sessions.values())

    def get_session(self, session_id: str) -> SessionInfo | None:
        return self._sessions.get(session_id)

    async def get_screen_snapshot(self, session_id: str) -> ScreenSnapshot | None:
        return await self._bridge.get_screen_snapshot(session_id)

    # -- Browser client management -----------------------------------------

    async def register_client(self, websocket: WebSocket, session_id: str) -> BrowserClient:
        """Register a browser WebSocket for a specific session."""
        client = BrowserClient(websocket=websocket, session_id=session_id)
        if session_id not in self._clients:
            self._clients[session_id] = []
        self._clients[session_id].append(client)
        logger.info(
            "Browser client connected to session %s (total: %d)",
            session_id,
            len(self._clients[session_id]),
        )
        return client

    async def unregister_client(self, client: BrowserClient) -> None:
        """Remove a browser client."""
        clients = self._clients.get(client.session_id, [])
        if client in clients:
            clients.remove(client)
        if not clients:
            self._clients.pop(client.session_id, None)
        logger.info("Browser client disconnected from session %s", client.session_id)

    async def register_control_client(self, websocket: WebSocket) -> None:
        self._control_clients.append(websocket)

    async def unregister_control_client(self, websocket: WebSocket) -> None:
        if websocket in self._control_clients:
            self._control_clients.remove(websocket)

    # -- Input handling ----------------------------------------------------

    async def send_input(self, session_id: str, text: str) -> bool:
        """Forward browser input to iTerm2."""
        return await self._bridge.send_text(session_id, text)

    # -- Bridge callbacks --------------------------------------------------

    async def _handle_session_added(self, info: SessionInfo) -> None:
        """Called when iTerm2 creates a new session."""
        self._sessions[info.session_id] = info
        logger.info("Session added: %s (%s)", info.session_id, info.name)
        await self._broadcast_session_list()

    async def _handle_session_removed(self, session_id: str) -> None:
        """Called when an iTerm2 session is closed."""
        self._sessions.pop(session_id, None)
        logger.info("Session removed: %s", session_id)

        # Notify connected browser clients that this session is gone
        clients = self._clients.pop(session_id, [])
        for client in clients:
            try:
                await client.websocket.send_json({"type": "session_closed"})
                await client.websocket.close()
            except Exception:
                pass

        # Cancel any pending update tasks
        task = self._update_tasks.pop(session_id, None)
        if task:
            task.cancel()

        await self._broadcast_session_list()

    async def _handle_screen_update(
        self, session_id: str, snapshot: ScreenSnapshot
    ) -> None:
        """Called when a session's screen content changes. Throttled to ~30fps."""
        clients = self._clients.get(session_id, [])
        if not clients:
            return

        # Simple throttle: if an update is already pending, just mark dirty
        if session_id in self._update_tasks and not self._update_tasks[session_id].done():
            self._pending_updates[session_id] = True
            return

        await self._send_screen_to_clients(session_id, snapshot)

        # Schedule a delayed check for pending updates (~33ms = ~30fps)
        self._update_tasks[session_id] = asyncio.create_task(
            self._flush_pending_update(session_id)
        )

    async def _flush_pending_update(self, session_id: str) -> None:
        await asyncio.sleep(0.033)
        if self._pending_updates.pop(session_id, False):
            # Get fresh screen content
            snapshot = await self._bridge.get_visible_screen(session_id)
            if snapshot:
                await self._send_screen_to_clients(session_id, snapshot)

    async def _send_screen_to_clients(
        self, session_id: str, snapshot: ScreenSnapshot
    ) -> None:
        clients = self._clients.get(session_id, [])
        if not clients:
            return

        message = {
            "type": "screen_update",
            "lines": snapshot.lines,
            "cursor_x": snapshot.cursor_x,
            "cursor_y": snapshot.cursor_y,
        }

        dead_clients: list[BrowserClient] = []
        for client in clients:
            try:
                await client.websocket.send_json(message)
            except Exception:
                dead_clients.append(client)

        for client in dead_clients:
            await self.unregister_client(client)

    async def _broadcast_session_list(self) -> None:
        """Send updated session list to all control channel clients."""
        sessions = [
            {
                "session_id": s.session_id,
                "name": s.name,
                "tab_id": s.tab_id,
                "window_id": s.window_id,
                "columns": s.columns,
                "rows": s.rows,
            }
            for s in self._sessions.values()
        ]
        message = {"type": "session_list", "sessions": sessions}

        dead: list[WebSocket] = []
        for ws in self._control_clients:
            try:
                await ws.send_json(message)
            except Exception:
                dead.append(ws)

        for ws in dead:
            await self.unregister_control_client(ws)
