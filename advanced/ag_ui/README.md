# AG-UI bonus demo

This directory contains a standalone adapter around `student_agent.workflow.solve_case`.
It streams AG-UI-shaped server-sent events and leaves the course CLI and submission trace
untouched. Tool results contain only `evidence_ref`, domain, found status and retry count.

Install the optional dependency from the repository environment with
`python -m pip install -e ".[dev,advanced]"`. Run the tests with
`python -m pytest advanced/ag_ui/test_agui.py -q`.

The runnable entry point is `python -m advanced.ag_ui.serve --root .`. It loads the local
case set, connects to `MCP_ENDPOINT` using the student key from `.env`, and uses the repository
solver. It writes the demo trace to `traces/agui-trace.jsonl`. Start `day24 mock-server` in
another terminal first. The app factory is `advanced.ag_ui.server.create_app`. It serves a self-contained HTML/JS UI
at `/`. The UI parses the `/run` SSE stream, applies JSON Patch state deltas, shows the
investigation timeline and output, and posts follow-up questions to `/chat`. A host can provide a case loader,
gateway factory, trace factory and the repository's `solve_case` function, then run the
returned Starlette app with Uvicorn. The `/run` endpoint accepts `{"case_id": "..."}` and
streams SSE. The `/chat` endpoint accepts `{"threadId": "...", "question": "..."}` and answers
from the output saved when that investigation finished. The local demo keeps the latest 32
completed threads in memory.

The browser should apply `STATE_SNAPSHOT` and each JSON Patch `STATE_DELTA` in order. For a
real demo, start the course mock server with `--fault-rate 0.05`, pass an observing
`ResilientGateway`, and write the observing trace to `traces/agui-trace.jsonl`.
