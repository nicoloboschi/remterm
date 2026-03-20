import argparse
import logging

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(description="remterm - iTerm2 in your browser")
    parser.add_argument("--host", default="0.0.0.0", help="Host to bind to")
    parser.add_argument("--port", type=int, default=8765, help="Port to listen on")
    parser.add_argument("--log-level", default="info", choices=["debug", "info", "warning", "error"])
    parser.add_argument("--reload", action="store_true", help="Auto-reload on code changes")
    args = parser.parse_args()

    logging.basicConfig(level=args.log_level.upper())

    print(f"Starting remterm at http://{args.host}:{args.port}")
    print("Make sure iTerm2 is running with Python API enabled:")
    print("  iTerm2 → Preferences → General → Magic → Enable Python API")

    uvicorn.run(
        "remterm.server:app",
        host=args.host,
        port=args.port,
        log_level=args.log_level,
        reload=args.reload,
        reload_dirs=["src"] if args.reload else None,
    )
