import asyncio
import logging

from fastapi import APIRouter, Request, WebSocket
from fastapi.websockets import WebSocketDisconnect

from remterm.bridge import ITerm2Bridge
from remterm.pubsub import SessionPubSub

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/api/sessions")
async def get_sessions(request: Request) -> list[dict]:
    bridge: ITerm2Bridge = request.app.state.bridge
    try:
        sessions = await bridge.list_sessions()
        return [s.to_dict() for s in sessions]
    except Exception as e:
        logger.error("Failed to list sessions: %s", e)
        return []


@router.websocket("/ws")
async def ws_endpoint(websocket: WebSocket) -> None:
    await websocket.accept()
    bridge: ITerm2Bridge = websocket.app.state.bridge
    pubsub: SessionPubSub = websocket.app.state.pubsub

    # Single outbound queue — everything going to the browser flows through here
    out_q: asyncio.Queue[dict] = asyncio.Queue()

    # Mutable state shared between recv_loop closures
    active: dict = {"session_id": None, "queue": None, "forwarder": None}

    # Subscribe to session list broadcasts
    sessions_q = pubsub.subscribe("__sessions__")

    async def forwarder(q: asyncio.Queue) -> None:
        """Forward messages from a session queue to the outbound queue."""
        try:
            while True:
                await out_q.put(await q.get())
        except asyncio.CancelledError:
            pass

    sessions_forwarder = asyncio.create_task(forwarder(sessions_q), name="fwd-sessions")

    async def recv_loop() -> None:
        while True:
            msg = await websocket.receive_json()
            t = msg.get("type")

            if t == "list_sessions":
                sessions = await bridge.list_sessions()
                await out_q.put({"type": "sessions", "sessions": [s.to_dict() for s in sessions]})

            elif t == "connect":
                # Tear down previous subscription
                if active["forwarder"]:
                    active["forwarder"].cancel()
                if active["queue"] and active["session_id"]:
                    pubsub.unsubscribe(active["session_id"], active["queue"])

                sid = msg["session_id"]
                q = pubsub.subscribe(sid)
                active.update(
                    session_id=sid,
                    queue=q,
                    forwarder=asyncio.create_task(forwarder(q), name=f"fwd-{sid[:8]}"),
                )
                await out_q.put({"type": "connected", "session_id": sid})

                # Send immediate screen snapshot so the terminal isn't blank while
                # waiting for the next screen-change event from the streamer
                snapshot = await bridge.get_screen_snapshot(sid)
                if snapshot:
                    await out_q.put({"type": "output", "data": snapshot})

            elif t == "create_session":
                new_sid = await bridge.create_session()
                sessions = await bridge.list_sessions()
                await out_q.put({"type": "sessions", "sessions": [s.to_dict() for s in sessions]})
                if new_sid:
                    await out_q.put({"type": "session_created", "session_id": new_sid})

            elif t == "close_session":
                await bridge.close_session(msg["session_id"])

            elif t == "input" and active["session_id"]:
                await bridge.send_input(active["session_id"], msg["data"])

            elif t == "resize" and active["session_id"]:
                await bridge.resize_session(active["session_id"], msg["cols"], msg["rows"])

    async def send_loop() -> None:
        while True:
            await websocket.send_json(await out_q.get())

    recv_task = asyncio.create_task(recv_loop())
    send_task = asyncio.create_task(send_loop())
    try:
        await asyncio.wait([recv_task, send_task], return_when=asyncio.FIRST_COMPLETED)
    finally:
        recv_task.cancel()
        send_task.cancel()
        sessions_forwarder.cancel()
        pubsub.unsubscribe("__sessions__", sessions_q)
        if active["forwarder"]:
            active["forwarder"].cancel()
        if active["queue"] and active["session_id"]:
            pubsub.unsubscribe(active["session_id"], active["queue"])
