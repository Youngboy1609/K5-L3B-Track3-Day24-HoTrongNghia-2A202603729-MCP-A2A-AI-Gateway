from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from student_agent.contracts import Contracts
from student_agent.workflow import solve_case


class Evidence:
    def __init__(self, responses):
        self.responses = responses
        self.refs = []

    async def call(self, tool, **_args):
        ref = f"ev_core_test_{len(self.refs):020d}"
        self.refs.append(ref)
        return {"data": self.responses[tool], "evidence_ref": ref}


class Trace:
    def __init__(self):
        self.events = []

    def emit(self, **event):
        self.events.append(event)


def run_case(message, overrides):
    order_id = "order-one"
    responses = {"get_order": {"order_id": order_id, "order_status": "processing"},
                 "get_order_items": {"items": [{"item_id": "item-one", "price": 10}]},
                 "get_payments": {"payments": [{"payment_reference": "pay-one", "value": 10}]},
                 "get_shipment": {"found": False}, "get_policy": {}}
    gateway, trace = Evidence({**responses, **overrides}), Trace()
    out = asyncio.run(solve_case({"case_id": "CASE_TEST", "referenced_order_ids": [order_id],
                                  "customer_message": message}, gateway, trace))
    schemas = Path(__file__).resolve().parents[2] / "contracts" / "schemas"
    Contracts(schemas).validate_output(out, "test output")
    return out, trace.events, gateway.refs


def test_verifier_downgrades_a_no_action_result_with_a_refund():
    out, events, refs = run_case("I was charged twice", {"get_policy": {"refund_amount_brl": 2}})
    assert out["assessment"] == {"primary_issue": "insufficient_evidence",
                                 "case_status": "needs_investigation", "confidence": 0.2}
    assert out["financial_resolution"]["recommended_refund_brl"] == 0
    assert events[-1]["decision_code"] == "REFUND_WITHOUT_ACTION"
    assert events[-1]["evidence_refs"] == refs


@pytest.mark.parametrize(("status", "issue", "action"), [
    ("pending", "refund_pending", "MONITOR_REFUND_SLA"),
    ("failed", "refund_failed", "RETRY_REFUND"),
])
def test_refund_outcomes_use_evidence(status, issue, action):
    out, events, _ = run_case("Where is my refund?",
                              {"get_refunds": {"refunds": [{"status": status}]}})
    assert out["assessment"]["primary_issue"] == issue
    assert out["resolution_actions"] == [action]
    assert events[-1]["decision_code"] == "PASS"


def test_verifier_rejects_nonfinite_or_unbacked_draft():
    from student_agent.workflow import _verification_issue

    result, _, refs = run_case("I was charged twice", {})
    result["assessment"]["confidence"] = float("nan")
    assert _verification_issue(result, refs, {}) == "INVALID_CONFIDENCE"
    result["assessment"]["confidence"] = 0.75
    assert _verification_issue(result, [], {}) == "UNSUPPORTED_EVIDENCE_REFS"
    known = result["affected_entities"]
    assert _verification_issue(result, refs, {**known, "order_ids": []}) == "UNSUPPORTED_ENTITY"
    result["financial_resolution"]["refund_lines"] = [{"amount_brl": 1}]
    assert _verification_issue(result, refs, known) == "REFUND_TOTAL_MISMATCH"
