"""CLI entry point for remterm."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

import iterm2
import uvicorn

from remterm.iterm_bridge import ITermBridge
from remterm.server import create_app

logger = logging.getLogger("remterm")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="remterm",
        description="Bridge iTerm2 sessions to a browser-based terminal UI",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8080,
        help="Port for the web server (default: 8080)",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Host to bind (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--log-level",
        default="info",
        choices=["debug", "info", "warning", "error"],
        help="Logging level (default: info)",
    )
    return parser.parse_args(argv)


async def _run_server(bridge: ITermBridge, host: str, port: int) -> None:
    """Run the uvicorn server as an asyncio task."""
    app = create_app(bridge)
    config = uvicorn.Config(app, host=host, port=port, log_level="info")
    server = uvicorn.Server(config)
    await server.serve()


async def _main_with_connection(
    connection: iterm2.Connection,
    host: str,
    port: int,
) -> None:
    """Called once iTerm2 connection is established."""
    bridge = ITermBridge()
    await bridge.connect(connection)

    logger.info("Starting web server on http://%s:%d", host, port)
    try:
        await _run_server(bridge, host, port)
    finally:
        await bridge.disconnect()


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)

    logging.basicConfig(
        level=getattr(logging, args.log_level.upper()),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    host = args.host
    port = args.port

    logger.info("remterm starting — connecting to iTerm2...")
    logger.info("Once connected, open http://%s:%d in your browser", host, port)

    # iterm2.run_forever establishes a websocket connection to iTerm2
    # and calls our coroutine with the connection object.
    iterm2.run_forever(
        lambda connection: _main_with_connection(connection, host, port),
        retry=True,
    )


if __name__ == "__main__":
    main()
