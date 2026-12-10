from __future__ import annotations

import asyncio
import json
import uuid
from collections import defaultdict, deque
from collections.abc import AsyncIterator, Callable
from copy import deepcopy
from html import escape
from pathlib import Path
from typing import Any

# Embedded HTML/JavaScript is kept readable as a single self-contained document.
# ruff: noqa: E501

MAX_CHAT_THREADS = 32


def _event(event_type: str, **fields: Any) -> dict[str, Any]:
    return {"type": event_type, **fields}


def _sse(event: dict[str, Any]) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False, separators=(',', ':'))}\n\n"


class EventEncoder:
    """Use the official encoder when installed, while keeping the demo runnable offline."""

    def encode(self, event: dict[str, Any]) -> str:
        try:
            from ag_ui.core import Event
            from ag_ui.encoder import EventEncoder as OfficialEncoder

            return OfficialEncoder().encode(Event.model_validate(event))
        except (ImportError, AttributeError, TypeError, ValueError):
            return _sse(event)


class ObservingGateway:
    """Proxy a ResilientGateway and publish safe tool-call summaries."""

    def __init__(self, inner: Any, publish: Callable[[dict[str, Any]], None]) -> None:
        self._inner = inner
        self._publish = publish
        self._counter = 0

    async def call(self, tool_name: str, *, case_id: str, **arguments: str) -> dict[str, Any]:
        self._counter += 1
        tool_call_id = f"tool-{self._counter}"
        self._publish(_event("TOOL_CALL_START", tool_call_id=tool_call_id, tool_name=tool_name))
        self._publish(_event("TOOL_CALL_ARGS", tool_call_id=tool_call_id,
                             delta=json.dumps(arguments, sort_keys=True)))
        before = getattr(getattr(self._inner, "stats", None), "retries", 0)
        try:
            evidence = await self._inner.call(tool_name, case_id=case_id, **arguments)
        except Exception as exc:
            self._publish(_event("TOOL_CALL_END", tool_call_id=tool_call_id))
            self._publish(_event("TOOL_CALL_RESULT", tool_call_id=tool_call_id,
                                 message_id=f"msg-{tool_call_id}", content=json.dumps({
                                     "error": type(exc).__name__, "message": str(exc)
                                 })))
            raise
        after = getattr(getattr(self._inner, "stats", None), "retries", before)
        self._publish(_event("TOOL_CALL_END", tool_call_id=tool_call_id))
        data = evidence.get("data", {})
        summary = {"evidence_ref": evidence.get("evidence_ref"),
                   "domain": evidence.get("domain"), "found": data.get("found"),
                   "retries": max(0, after - before)}
        self._publish(_event("TOOL_CALL_RESULT", tool_call_id=tool_call_id,
                             message_id=f"msg-{tool_call_id}", content=json.dumps(summary)))
        return evidence

    async def try_call(self, tool_name: str, *, case_id: str, **arguments: str) -> Any:
        # The observation contract is the same as call(). A solver receives the
        # original ToolOutcome from the resilient gateway.
        return await self._inner.try_call(tool_name, case_id=case_id, **arguments)

    async def list_tools(self) -> list[str]:
        return await self._inner.list_tools()

    def forget_case(self, case_id: str) -> None:
        self._inner.forget_case(case_id)


class ObservingTrace:
    """TraceWriter-compatible adapter that publishes safe timeline deltas."""

    def __init__(self, inner: Any, publish: Callable[[dict[str, Any]], None]) -> None:
        self._inner = inner
        self._publish = publish
        self._steps: dict[tuple[str, str], deque[str]] = defaultdict(deque)

    def emit(self, **kwargs: Any) -> dict[str, Any]:
        event = self._inner.emit(**kwargs)
        event_type = event["event_type"]
        if event_type == "task_assigned":
            name = event.get("decision_code", "task")
            self._steps[(event["actor"], event.get("target", ""))].append(name)
            self._publish(_event("STEP_STARTED", step_name=name))
        elif event_type == "handoff":
            steps = self._steps.get((event.get("target", ""), event["actor"]))
            if steps:
                self._publish(_event("STEP_FINISHED", step_name=steps.popleft()))
        self._publish(_event("STATE_DELTA", delta=[{"op": "add", "path": "/timeline/-",
                                                    "value": {key: event[key] for key in (
                                                        "actor", "event_type", "decision_code"
                                                    ) if key in event}}]))
        return event

    def finish_pending_steps(self) -> None:
        for steps in self._steps.values():
            while steps:
                self._publish(_event("STEP_FINISHED", step_name=steps.popleft()))


def _summary(output: dict[str, Any]) -> str:
    assessment = output.get("assessment", {})
    issue = assessment.get("primary_issue", "unknown")
    refund = output.get("financial_resolution", {}).get("recommended_refund_brl", 0)
    return (
        f"Case {output.get('case_id')} concluded as {issue}; "
        f"recommended refund BRL {refund:.2f}."
    )


async def run_case_events(case: dict[str, Any], gateway: Any, trace: Any,
                          solver: Callable[..., Any], trace_path: Path | None = None
                          ) -> AsyncIterator[dict[str, Any]]:
    """Run one case and yield a complete AG-UI event sequence."""
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
    timeline: list[dict[str, Any]] = []

    def publish(event: dict[str, Any]) -> None:
        if event["type"] == "STATE_DELTA":
            value = event["delta"][0].get("value")
            if value is not None:
                timeline.append(value)
        queue.put_nowait(event)

    run_id = f"run-{uuid.uuid4().hex[:12]}"
    thread_id = str(uuid.uuid4())
    yield _event("RUN_STARTED", thread_id=thread_id, run_id=run_id)
    yield _event("STATE_SNAPSHOT", snapshot={"status": "running", "timeline": [], "output": None})

    async def worker() -> None:
        observed_trace = ObservingTrace(trace, publish)
        try:
            observed_gateway = ObservingGateway(gateway, publish)
            case_id = case["case_id"]
            observed_trace.emit(case_id=case_id, event_type="case_received", actor="coordinator")
            output = await solver(case, observed_gateway, observed_trace)
            observed_trace.finish_pending_steps()
            observed_trace.emit(case_id=case_id, event_type="case_finalized", actor="coordinator")
            publish(_event("STATE_DELTA", delta=[{"op": "replace", "path": "/output",
                                                  "value": output}]))
            publish(_event("STATE_DELTA", delta=[{"op": "replace", "path": "/status",
                                                  "value": "done"}]))
            msg_id = f"msg-{uuid.uuid4().hex[:8]}"
            publish(_event("TEXT_MESSAGE_START", message_id=msg_id, role="assistant"))
            publish(_event("TEXT_MESSAGE_CONTENT", message_id=msg_id, delta=_summary(output)))
            publish(_event("TEXT_MESSAGE_END", message_id=msg_id))
            publish(_event("RUN_FINISHED", thread_id=thread_id, run_id=run_id))
        except Exception as exc:
            observed_trace.finish_pending_steps()
            publish(_event("RUN_ERROR", message=str(exc), code=type(exc).__name__))
        finally:
            await queue.put(None)

    task = asyncio.create_task(worker())
    try:
        while True:
            item = await queue.get()
            if item is None:
                break
            yield item
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def apply_json_patch(document: dict[str, Any], operations: list[dict[str, Any]]) -> dict[str, Any]:
    result = deepcopy(document)
    for operation in operations:
        path = operation["path"].strip("/").split("/") if operation["path"] != "/" else []
        target: Any = result
        for component in path[:-1]:
            target = target[int(component)] if isinstance(target, list) else target[component]
        if not path:
            result = operation.get("value")
            continue
        key: Any = path[-1]
        if isinstance(target, list):
            if key == "-":
                target.append(deepcopy(operation.get("value")))
            elif operation["op"] == "remove":
                target.pop(int(key))
            else:
                target[int(key)] = deepcopy(operation.get("value"))
        elif operation["op"] == "remove":
            target.pop(key, None)
        else:
            target[key] = deepcopy(operation.get("value"))
    return result


def chat_answer(output: dict[str, Any] | None, question: str) -> str:
    if not output:
        return "Run an investigation before asking about its result."
    text = question.lower()
    if "hoàn" in text or "refund" in text:
        amount = output.get("financial_resolution", {}).get("recommended_refund_brl", 0)
        return f"The recorded recommendation is BRL {amount:.2f}."
    if "chịu trách nhiệm" in text or "responsible" in text:
        parties = output.get("root_cause_analysis", {}).get("responsible_parties", [])
        names = ", ".join(str(p.get("party_type")) for p in parties) or "unknown"
        return "Responsible parties: " + names
    refs = output.get("evidence_refs", [])
    return "Evidence references: " + (", ".join(refs) or "none recorded")


def create_app(case_loader: Callable[[str], dict[str, Any]], gateway_factory: Callable[[], Any],
               trace_factory: Callable[[], Any], solver: Callable[..., Any], *,
               default_case_id: str = "") -> Any:
    """Create a small Starlette app exposing POST /run and POST /chat."""
    from starlette.applications import Starlette
    from starlette.responses import HTMLResponse, JSONResponse, StreamingResponse
    from starlette.routing import Route

    completed_outputs: dict[str, dict[str, Any]] = {}

    index_html = r"""<!doctype html>
<meta charset="utf-8"><title>Day24 AG-UI review</title>
<style>body{font:15px system-ui;max-width:900px;margin:2rem auto;padding:0 1rem}button,input{font:inherit;padding:.45rem}#timeline{height:18rem;overflow:auto;background:#f4f4f4;padding:1rem;white-space:pre-wrap}pre{white-space:pre-wrap}</style>
<h1>Case investigation</h1>
<form id="run"><input id="case" value="__DEFAULT_CASE_ID__" aria-label="Case ID" required><button>Run</button></form>
<p id="status">Idle</p><h2>Timeline</h2><div id="timeline"></div><h2>Output</h2><pre id="output">No output</pre>
<section id="chat" hidden><h2>Chat</h2><form id="ask"><input id="question" value="How much refund?" aria-label="Question"><button>Ask</button></form><p id="answer"></p></section>
<script>
let state={status:"idle",timeline:[],output:null},threadId=null;
function patch(doc,ops){for(const o of ops){const parts=o.path.split('/').slice(1).map(x=>x.replaceAll('~1','/').replaceAll('~0','~'));let t=doc;for(const p of parts.slice(0,-1))t=t[p];const k=parts.at(-1);if(o.op==='add'&&k==='-')t.push(o.value);else if(o.op==='remove')Array.isArray(t)?t.splice(+k,1):delete t[k];else t[k]=o.value;}return doc;}
function render(){statusElement.textContent=state.status;timeline.textContent=state.timeline.map(x=>JSON.stringify(x)).join('\n');output.textContent=state.output?JSON.stringify(state.output,null,2):'No output';chat.hidden=!threadId;}
async function run(e){e.preventDefault();if(state.status==='running')return;threadId=null;answer.textContent='';state={status:'running',timeline:[],output:null};render();const response=await fetch('/run',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({case_id:caseId.value})});const reader=response.body.getReader(),decoder=new TextDecoder();let buffer='';while(true){const part=await reader.read();if(part.done)break;buffer+=decoder.decode(part.value,{stream:true});for(const block of buffer.split('\n\n').slice(0,-1)){const line=block.split('\n').find(x=>x.startsWith('data: '));if(!line)continue;const event=JSON.parse(line.slice(6));if(event.type==='STATE_SNAPSHOT')state=event.snapshot;if(event.type==='STATE_DELTA')state=patch(state,event.delta);if(event.type==='TOOL_CALL_RESULT'){try{const summary=JSON.parse(event.content);state.timeline.push({event_type:'tool_result_summary',tool_call_id:event.tool_call_id,domain:summary.domain,evidence_ref:summary.evidence_ref,retries:summary.retries});}catch(_error){state.timeline.push({event_type:'tool_result_summary',tool_call_id:event.tool_call_id});}}if(event.type==='RUN_FINISHED')threadId=event.thread_id;if(event.type==='RUN_ERROR')state.status='error';render();}buffer=buffer.split('\n\n').at(-1);}}
async function ask(e){e.preventDefault();const currentThread=threadId;const response=await fetch('/chat',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({threadId:currentThread,question:question.value})});const data=await response.json();if(threadId===currentThread)answer.textContent=data.answer;}
const runForm=document.getElementById('run'),caseId=document.getElementById('case'),statusElement=document.getElementById('status'),timeline=document.getElementById('timeline'),output=document.getElementById('output'),chat=document.getElementById('chat'),question=document.getElementById('question'),answer=document.getElementById('answer');
runForm.addEventListener('submit',run);document.getElementById('ask').addEventListener('submit',ask);render();
</script>""".replace("__DEFAULT_CASE_ID__", escape(default_case_id, quote=True))

    async def run(request: Any) -> Any:
        payload = await request.json()
        case = case_loader(payload["case_id"])

        async def body() -> AsyncIterator[str]:
            output = None
            async for event in run_case_events(case, gateway_factory(), trace_factory(), solver):
                if event["type"] == "STATE_DELTA":
                    for patch in event["delta"]:
                        if patch["path"] == "/output":
                            output = patch["value"]
                elif event["type"] == "RUN_FINISHED" and output is not None:
                    completed_outputs[event["thread_id"]] = output
                    if len(completed_outputs) > MAX_CHAT_THREADS:
                        del completed_outputs[next(iter(completed_outputs))]
                yield _sse(event)

        return StreamingResponse(body(), media_type="text/event-stream")

    async def chat(request: Any) -> Any:
        payload = await request.json()
        thread_id, question = payload.get("threadId"), payload.get("question")
        if not isinstance(thread_id, str) or not isinstance(question, str):
            return JSONResponse({"answer": "A thread ID and question are required."}, status_code=400)
        output = completed_outputs.get(thread_id)
        if output is None:
            return JSONResponse({"answer": "Run an investigation before asking about its result."},
                                status_code=404)
        answer = chat_answer(output, question)
        return JSONResponse({"answer": answer})

    async def index(request: Any) -> Any:
        return HTMLResponse(index_html)

    return Starlette(routes=[Route("/", index, methods=["GET"]),
                             Route("/run", run, methods=["POST"]),
                             Route("/chat", chat, methods=["POST"])])
