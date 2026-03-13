"""FastAPI web server — HTTP API + WebSocket endpoints for the browser UI."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from remterm.iterm_bridge import ITermBridge
from remterm.session_manager import SessionManager

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"


def create_app(bridge: ITermBridge) -> FastAPI:
    """Create and configure the FastAPI application."""
    manager = SessionManager(bridge)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await manager.initialize()
        yield

    app = FastAPI(title="remterm", version="0.1.0", lifespan=lifespan)

    # -- REST API ----------------------------------------------------------

    @app.get("/api/sessions")
    async def list_sessions() -> JSONResponse:
        """List all iTerm2 sessions."""
        sessions = manager.get_sessions()
        return JSONResponse(
            [
                {
                    "session_id": s.session_id,
                    "name": s.name,
                    "tab_id": s.tab_id,
                    "window_id": s.window_id,
                    "columns": s.columns,
                    "rows": s.rows,
                }
                for s in sessions
            ]
        )

    @app.get("/api/sessions/{session_id}")
    async def get_session(session_id: str) -> JSONResponse:
        """Get session details with a current screen snapshot."""
        info = manager.get_session(session_id)
        if not info:
            return JSONResponse({"error": "Session not found"}, status_code=404)

        snapshot = await manager.get_screen_snapshot(session_id)
        return JSONResponse(
            {
                "session_id": info.session_id,
                "name": info.name,
                "tab_id": info.tab_id,
                "window_id": info.window_id,
                "columns": info.columns,
                "rows": info.rows,
                "screen": {
                    "lines": snapshot.lines if snapshot else [],
                    "cursor_x": snapshot.cursor_x if snapshot else 0,
                    "cursor_y": snapshot.cursor_y if snapshot else 0,
                },
            }
        )

    # -- WebSocket: session terminal stream --------------------------------

    @app.websocket("/api/sessions/{session_id}/ws")
    async def session_ws(websocket: WebSocket, session_id: str) -> None:
        """Bidirectional WebSocket for a terminal session.

        Server → Client: {"type": "screen_update", "lines": [...], "cursor_x": N, "cursor_y": N}
                         {"type": "session_closed"}
        Client → Server: {"type": "input", "data": "..."}
                         {"type": "resize", "cols": N, "rows": N}
        """
        info = manager.get_session(session_id)
        if not info:
            await websocket.close(code=4004, reason="Session not found")
            return

        await websocket.accept()
        client = await manager.register_client(websocket, session_id)

        # Send initial screen snapshot
        snapshot = await manager.get_screen_snapshot(session_id)
        if snapshot:
            await websocket.send_json(
                {
                    "type": "screen_update",
                    "lines": snapshot.lines,
                    "cursor_x": snapshot.cursor_x,
                    "cursor_y": snapshot.cursor_y,
                }
            )

        try:
            while True:
                data = await websocket.receive_json()
                msg_type = data.get("type")

                if msg_type == "input":
                    text = data.get("data", "")
                    if text:
                        await manager.send_input(session_id, text)
                elif msg_type == "resize":
                    # Future: could resize the iTerm2 session
                    pass
                else:
                    logger.warning("Unknown message type: %s", msg_type)
        except WebSocketDisconnect:
            pass
        except Exception:
            logger.exception("WebSocket error for session %s", session_id)
        finally:
            await manager.unregister_client(client)

    # -- WebSocket: control channel (session list updates) -----------------

    @app.websocket("/api/control")
    async def control_ws(websocket: WebSocket) -> None:
        """Control channel for real-time session list updates.

        Server → Client: {"type": "session_list", "sessions": [...]}
        """
        await websocket.accept()
        await manager.register_control_client(websocket)

        # Send initial session list
        sessions = manager.get_sessions()
        await websocket.send_json(
            {
                "type": "session_list",
                "sessions": [
                    {
                        "session_id": s.session_id,
                        "name": s.name,
                        "tab_id": s.tab_id,
                        "window_id": s.window_id,
                        "columns": s.columns,
                        "rows": s.rows,
                    }
                    for s in sessions
                ],
            }
        )

        try:
            while True:
                # Keep connection alive; we don't expect client messages here
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        except Exception:
            logger.exception("Control WebSocket error")
        finally:
            await manager.unregister_control_client(websocket)

    # -- Static files (must be last) ---------------------------------------

    app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")

    return app
