from __future__ import annotations

import asyncio
import json

import httpx2
from advanced.ag_ui.server import apply_json_patch, chat_answer, create_app, run_case_events


class FakeStats:
    retries = 1


class FakeGateway:
    stats = FakeStats()

    async def call(self, tool_name: str, *, case_id: str, **arguments: str):
        return {"evidence_ref": "ev_demo", "domain": "order", "data": {"found": True}}

    async def try_call(self, tool_name: str, *, case_id: str, **arguments: str):
        return await self.call(tool_name, case_id=case_id, **arguments)

    async def list_tools(self):
        return ["get_order"]

    def forget_case(self, case_id: str):
        return None


class FakeTrace:
    def emit(self, **kwargs):
        return kwargs


async def good_solver(case, gateway, trace):
    trace.emit(case_id=case["case_id"], event_type="task_assigned", actor="coordinator",
               target="order-agent", decision_code="LOOKUP")
    await gateway.call("get_order", case_id=case["case_id"], order_id="o1")
    trace.emit(case_id=case["case_id"], event_type="handoff", actor="order-agent",
               target="coordinator", decision_code="DONE")
    trace.emit(case_id=case["case_id"], event_type="verification_completed", actor="verifier")
    return {"case_id": case["case_id"], "assessment": {"primary_issue": "unsupported_claim"},
            "financial_resolution": {"recommended_refund_brl": 0.0},
            "root_cause_analysis": {"responsible_parties": []}, "evidence_refs": ["ev_demo"]}


def test_index_prefills_case_from_active_manifest():
    app = create_app(dict.__getitem__, FakeGateway, FakeTrace, good_solver,
                     default_case_id="L3B_SAMPLE_042")
    response = asyncio.run(app.routes[0].endpoint(None))
    assert b'id="case" value="L3B_SAMPLE_042"' in response.body
    assert b'L3A_MOCK_001' not in response.body


def test_run_event_order_and_safe_tool_summary():
    async def collect():
        return [event async for event in run_case_events({"case_id": "C1"}, FakeGateway(),
                                                         FakeTrace(), good_solver)]

    events = asyncio.run(collect())
    types = [event["type"] for event in events]
    assert types[0] == "RUN_STARTED"
    assert types[-1] == "RUN_FINISHED"
    assert [event for event in types if event.startswith("TOOL_CALL_")] == [
        "TOOL_CALL_START", "TOOL_CALL_ARGS", "TOOL_CALL_END", "TOOL_CALL_RESULT",
    ]
    steps = [event for event in events if event["type"].startswith("STEP_")]
    assert [(event["type"], event["step_name"]) for event in steps] == [
        ("STEP_STARTED", "LOOKUP"), ("STEP_FINISHED", "LOOKUP"),
    ]
    result = next(event for event in events if event["type"] == "TOOL_CALL_RESULT")
    assert "ev_demo" in result["content"]
    assert "data" not in result["content"]
    assert "STATE_DELTA" in types


def test_state_snapshot_and_deltas_reconstruct_done_output():
    async def collect():
        return [event async for event in run_case_events({"case_id": "C2"}, FakeGateway(),
                                                         FakeTrace(), good_solver)]

    events = asyncio.run(collect())
    state = next(event["snapshot"] for event in events if event["type"] == "STATE_SNAPSHOT")
    for event in events:
        if event["type"] == "STATE_DELTA":
            state = apply_json_patch(state, event["delta"])
    assert state["status"] == "done"
    assert state["output"]["case_id"] == "C2"
    assert [event["event_type"] for event in state["timeline"]] == [
        "case_received", "task_assigned", "handoff", "verification_completed", "case_finalized",
    ]


def test_solver_error_finishes_with_run_error():
    async def broken(case, gateway, trace):
        trace.emit(case_id=case["case_id"], event_type="task_assigned", actor="coordinator",
                   target="order-agent", decision_code="LOOKUP")
        raise RuntimeError("solver unavailable")

    async def collect():
        return [event async for event in run_case_events({"case_id": "C3"}, FakeGateway(),
                                                         FakeTrace(), broken)]

    events = asyncio.run(collect())
    assert events[-1]["type"] == "RUN_ERROR"
    assert "solver unavailable" in events[-1]["message"]
    assert events[-2] == {"type": "STEP_FINISHED", "step_name": "LOOKUP"}


def test_chat_reads_only_existing_output():
    output = {"financial_resolution": {"recommended_refund_brl": 12.5},
              "evidence_refs": ["ev_demo"], "root_cause_analysis": {
                  "responsible_parties": [{"party_type": "seller"}]}}
    assert "12.50" in chat_answer(output, "How much refund?")
    assert "seller" in chat_answer(output, "who is responsible?")
    assert chat_answer(None, "anything")


def test_chat_uses_the_output_from_the_requested_thread():
    async def exercise():
        async def solver(case, *_args):
            return {"case_id": case["case_id"], "financial_resolution": {
                "recommended_refund_brl": case["amount"],
            }}

        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=create_app(
            {"C1": {"case_id": "C1", "amount": 12.5},
             "C2": {"case_id": "C2", "amount": 42}}.__getitem__,
            FakeGateway, FakeTrace, solver,
        )), base_url="http://app") as client:
            threads = []
            for case_id in ("C1", "C2", "C1"):
                response = await client.post("/run", json={"case_id": case_id})
                events = [json.loads(line[6:]) for line in response.text.splitlines()
                          if line.startswith("data: ")]
                assert events[0]["thread_id"] == events[-1]["thread_id"]
                threads.append(events[0]["thread_id"])
            assert len(set(threads)) == 3
            for thread, expected in zip(threads, ("12.50", "42.00", "12.50"), strict=True):
                answer = await client.post("/chat", json={"threadId": thread, "question": "Refund?",
                    "output": {"financial_resolution": {"recommended_refund_brl": 999}}})
                assert expected in answer.json()["answer"]
                assert "999" not in answer.json()["answer"]
            missing = await client.post("/chat", json={"threadId": "unknown", "question": "Refund?"}
                                        )
            assert missing.status_code == 404

    asyncio.run(exercise())
