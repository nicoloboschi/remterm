"""Tests for the FastAPI server endpoints."""

from __future__ import annotations

from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

from remterm.iterm_bridge import ITermBridge, ScreenSnapshot, SessionInfo
from remterm.server import create_app


def make_mock_bridge() -> ITermBridge:
    bridge = MagicMock(spec=ITermBridge)
    bridge.list_sessions = AsyncMock(
        return_value=[
            SessionInfo(
                session_id="s1",
                name="bash",
                tab_id="t1",
                window_id="w1",
                columns=80,
                rows=24,
            ),
            SessionInfo(
                session_id="s2",
                name="vim",
                tab_id="t2",
                window_id="w1",
                columns=120,
                rows=40,
            ),
        ]
    )
    bridge.get_screen_snapshot = AsyncMock(
        return_value=ScreenSnapshot(
            lines=["$ hello", "world"],
            cursor_x=7,
            cursor_y=0,
        )
    )
    bridge.get_visible_screen = AsyncMock(return_value=None)
    bridge.send_text = AsyncMock(return_value=True)
    bridge.on_session_added = MagicMock()
    bridge.on_session_removed = MagicMock()
    bridge.on_screen_update = MagicMock()
    return bridge


@pytest.fixture
async def client():
    """Create test client with lifespan triggered."""
    bridge = make_mock_bridge()
    app = create_app(bridge)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        # Manually trigger lifespan startup
        scope = {"type": "lifespan", "asgi": {"version": "3.0"}}

        async def receive():
            return {"type": "lifespan.startup"}

        sent = []

        async def send(msg):
            sent.append(msg)

        await app(scope, receive, send)
        yield c


class TestRESTEndpoints:
    async def test_list_sessions(self, client):
        resp = await client.get("/api/sessions")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 2
        assert data[0]["session_id"] == "s1"
        assert data[1]["name"] == "vim"

    async def test_get_session_found(self, client):
        resp = await client.get("/api/sessions/s1")
        assert resp.status_code == 200
        data = resp.json()
        assert data["session_id"] == "s1"
        assert data["screen"]["lines"] == ["$ hello", "world"]

    async def test_get_session_not_found(self, client):
        resp = await client.get("/api/sessions/nonexistent")
        assert resp.status_code == 404
