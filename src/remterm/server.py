import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from remterm.bridge import ITerm2Bridge
from remterm.pubsub import SessionPubSub
from remterm.api import router

logger = logging.getLogger(__name__)


def _find_ui_dir() -> Path:
    # Dev layout: src/remterm/server.py → src/remterm → src → project_root
    dev_path = Path(__file__).parents[2] / "ui"
    if dev_path.exists():
        return dev_path
    # Installed package: ui is bundled alongside the package
    pkg_path = Path(__file__).parent / "ui"
    if pkg_path.exists():
        return pkg_path
    raise RuntimeError(
        f"ui/ directory not found.\n  Checked: {dev_path}\n  Checked: {pkg_path}"
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    bridge = ITerm2Bridge()
    pubsub = SessionPubSub()

    try:
        await bridge.connect()
    except Exception as e:
        logger.error("Failed to connect to iTerm2: %s", e)
        logger.error(
            "Make sure iTerm2 is running with Python API enabled:\n"
            "  iTerm2 → Preferences → General → Magic → Enable Python API"
        )
        raise

    app.state.bridge = bridge
    app.state.pubsub = pubsub

    streamer_task = asyncio.create_task(bridge.run_streamers(pubsub), name="streamers")
    yield
    streamer_task.cancel()
    try:
        await streamer_task
    except asyncio.CancelledError:
        pass


app = FastAPI(title="remterm", lifespan=lifespan)
app.include_router(router)

ui_dir = _find_ui_dir()
app.mount("/", StaticFiles(directory=str(ui_dir), html=True), name="ui")
