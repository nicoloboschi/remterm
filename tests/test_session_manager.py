"""Tests for the session manager."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from remterm.iterm_bridge import ITermBridge, ScreenSnapshot, SessionInfo
from remterm.session_manager import SessionManager


def make_bridge() -> ITermBridge:
    """Create a mock ITermBridge."""
    bridge = MagicMock(spec=ITermBridge)
    bridge.list_sessions = AsyncMock(return_value=[])
    bridge.get_screen_snapshot = AsyncMock(return_value=None)
    bridge.get_visible_screen = AsyncMock(return_value=None)
    bridge.send_text = AsyncMock(return_value=True)
    bridge.on_session_added = MagicMock()
    bridge.on_session_removed = MagicMock()
    bridge.on_screen_update = MagicMock()
    return bridge


def make_session_info(
    session_id: str = "session-1",
    name: str = "bash",
) -> SessionInfo:
    return SessionInfo(
        session_id=session_id,
        name=name,
        tab_id="tab-1",
        window_id="window-1",
        columns=80,
        rows=24,
    )


@pytest.fixture
def bridge():
    return make_bridge()


@pytest.fixture
def manager(bridge):
    return SessionManager(bridge)


class TestSessionManager:
    async def test_initialize_loads_sessions(self, bridge, manager):
        bridge.list_sessions.return_value = [
            make_session_info("s1", "bash"),
            make_session_info("s2", "zsh"),
        ]
        await manager.initialize()
        sessions = manager.get_sessions()
        assert len(sessions) == 2
        assert sessions[0].session_id == "s1"
        assert sessions[1].session_id == "s2"

    async def test_get_session_returns_none_for_unknown(self, manager):
        await manager.initialize()
        assert manager.get_session("nonexistent") is None

    async def test_get_session_returns_info(self, bridge, manager):
        bridge.list_sessions.return_value = [make_session_info("s1")]
        await manager.initialize()
        info = manager.get_session("s1")
        assert info is not None
        assert info.session_id == "s1"

    async def test_send_input_delegates_to_bridge(self, bridge, manager):
        result = await manager.send_input("s1", "ls\n")
        bridge.send_text.assert_called_once_with("s1", "ls\n")
        assert result is True

    async def test_register_unregister_client(self, manager):
        ws = AsyncMock()
        client = await manager.register_client(ws, "s1")
        assert client.session_id == "s1"

        await manager.unregister_client(client)
        # Should not raise


class TestSessionManagerCallbacks:
    async def test_session_added_updates_list(self, bridge, manager):
        await manager.initialize()

        # Get the callback that was registered
        on_added = bridge.on_session_added.call_args[0][0]
        info = make_session_info("new-session", "new-bash")
        await on_added(info)

        sessions = manager.get_sessions()
        assert any(s.session_id == "new-session" for s in sessions)

    async def test_session_removed_updates_list(self, bridge, manager):
        bridge.list_sessions.return_value = [make_session_info("s1")]
        await manager.initialize()

        on_removed = bridge.on_session_removed.call_args[0][0]
        await on_removed("s1")

        sessions = manager.get_sessions()
        assert not any(s.session_id == "s1" for s in sessions)
