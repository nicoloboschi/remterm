import asyncio
import logging
from collections import defaultdict

logger = logging.getLogger(__name__)


class SessionPubSub:
    def __init__(self) -> None:
        self._subs: defaultdict[str, list[asyncio.Queue]] = defaultdict(list)

    def subscribe(self, session_id: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=64)
        self._subs[session_id].append(q)
        return q

    def unsubscribe(self, session_id: str, q: asyncio.Queue) -> None:
        try:
            self._subs[session_id].remove(q)
        except ValueError:
            pass

    async def publish(self, session_id: str, msg: dict) -> None:
        dead = []
        for q in self._subs[session_id]:
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                dead.append(q)
                logger.warning("Dropped message for slow subscriber on session %s", session_id[:8])
        for q in dead:
            self._subs[session_id].remove(q)
