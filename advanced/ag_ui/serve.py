from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from student_agent.cases import load_case_set
from student_agent.config import Settings
from student_agent.contracts import Contracts
from student_agent.mcp_gateway import connect_gateway
from student_agent.resilience import ResilientGateway
from student_agent.trace import TraceWriter
from student_agent.workflow import solve_case

from .server import create_app


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the Day 24 AG-UI demo")
    parser.add_argument("--root", default=".", help="repository root")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    return parser


async def serve(root: Path, host: str, port: int) -> None:
    import uvicorn

    root = root.resolve()
    settings = Settings.load(root)
    contracts = Contracts(root / "contracts" / "schemas")
    case_set = load_case_set(root)
    trace_path = root / "traces" / "agui-trace.jsonl"

    async with connect_gateway(settings.mcp_endpoint, settings.team_api_key, contracts) as raw:
        gateway = ResilientGateway(raw)

        def case_loader(case_id: str):
            try:
                return case_set.cases[case_id]
            except KeyError as exc:
                raise ValueError(f"unknown case_id: {case_id}") from exc

        def gateway_factory():
            return gateway

        def trace_factory():
            return TraceWriter(trace_path, contracts)

        app = create_app(case_loader, gateway_factory, trace_factory, solve_case,
                         default_case_id=case_set.case_ids[0])
        config = uvicorn.Config(app, host=host, port=port, log_level="info")
        await uvicorn.Server(config).serve()


def main() -> None:
    args = build_parser().parse_args()
    asyncio.run(serve(Path(args.root), args.host, args.port))


if __name__ == "__main__":
    main()
