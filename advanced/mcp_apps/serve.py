from __future__ import annotations

import argparse
from pathlib import Path

import uvicorn
from starlette.middleware.cors import CORSMiddleware

from .server import build_server


def main() -> None:
    parser = argparse.ArgumentParser(description="Day24 MCP Apps case review server")
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=3001)
    args = parser.parse_args()
    app = build_server(args.root).streamable_http_app(stateless_http=True, json_response=True)
    app = CORSMiddleware(
        app,
        allow_origins=["http://localhost:8080", "http://127.0.0.1:8080"],
        allow_methods=["*"],
        allow_headers=["*"],
        allow_credentials=True,
    )
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
