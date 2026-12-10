from __future__ import annotations

import re
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from math import isfinite
from typing import Any

from .fallback import insufficient_evidence_output
from .resilience import ResilientGateway
from .trace import TraceWriter


def _data(evidence: dict[str, Any]) -> dict[str, Any]:
    value = evidence.get("data", {})
    return value if isinstance(value, dict) else {}


def _rows(value: Any, *names: str) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [row for row in value if isinstance(row, dict)]
    if isinstance(value, dict):
        for name in names:
            rows = value.get(name)
            if isinstance(rows, list):
                return [row for row in rows if isinstance(row, dict)]
    return []


def _money(value: Any) -> Decimal:
    try:
        amount = Decimal(str(value or 0))
        if amount.is_finite():
            return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except Exception:
        pass
    return Decimal("0.00")


def _date(value: Any) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _field(row: dict[str, Any], *names: str, default: Any = None) -> Any:
    for name in names:
        if row.get(name) is not None:
            return row[name]
    return default


def _text(value: Any) -> str:
    return str(value or "").lower()


def _policy_value(policy: dict[str, Any], names: tuple[str, ...]) -> Any:
    stack: list[Any] = [policy]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            for key, value in current.items():
                if key.lower() in names:
                    return value
                stack.append(value)
        elif isinstance(current, list):
            stack.extend(current)
    return None


def _amount_from_policy(policy: dict[str, Any], default: Decimal) -> Decimal:
    value = _policy_value(policy, ("amount_brl", "refund_amount_brl", "recommended_refund_brl"))
    return _money(value) if isinstance(value, (int, float, str)) else default


def _issue_from_text(message: str) -> str:
    text = _text(message)
    if any(word in text for word in ("refund failed", "refund error", "refund did not")):
        return "refund_failed"
    if any(word in text for word in ("refund pending", "still waiting", "waiting for refund")):
        return "refund_pending"
    if any(word in text for word in ("double", "twice", "duplicate", "more than one charge")):
        return "duplicate_charge"
    if any(
        word in text
        for word in ("charged more", "overcharged", "too much", "does not match what i bought")
    ):
        return "payment_mismatch"
    if any(word in text for word in ("split", "installment", "multiple payments")):
        return "valid_split_payment"
    if any(
        word in text
        for word in ("late", "delayed", "overdue", "came way after the promised date")
    ):
        return "late_delivery_logistics"
    if any(word in text for word in ("unavailable", "out of stock", "no stock")):
        return "unavailable_order_paid"
    if any(word in text for word in ("cancel", "cancelled", "canceled")):
        return "canceled_order_paid"
    return "insufficient_evidence"


def _entity_ids(rows: list[dict[str, Any]], *names: str) -> list[str]:
    result: list[str] = []
    for row in rows:
        value = _field(row, *names)
        if value and str(value) not in result:
            result.append(str(value))
    return result


def _verification_issue(
    result: dict[str, Any], refs: list[str], entities: dict[str, list[str]]
) -> str | None:
    assessment = result["assessment"]
    confidence = assessment["confidence"]
    insufficient = assessment["primary_issue"] == "insufficient_evidence"
    status = assessment["case_status"]
    if not 0 <= confidence <= 1 or (insufficient and confidence > 0.3):
        return "INVALID_CONFIDENCE"
    cited = set(result["evidence_refs"])
    if cited - set(refs) or (not insufficient and not cited):
        return "UNSUPPORTED_EVIDENCE_REFS"
    if any(set(ids) - set(entities.get(key, []))
           for key, ids in result["affected_entities"].items()):
        return "UNSUPPORTED_ENTITY"
    financial = result["financial_resolution"]
    total = financial["recommended_refund_brl"]
    lines = financial["refund_lines"]
    amounts = [line["amount_brl"] for line in lines]
    if any(not isfinite(amount) or amount < 0 for amount in [total, *amounts]):
        return "INVALID_REFUND_AMOUNT"
    if sum((_money(amount) for amount in amounts), Decimal("0")) != _money(total):
        return "REFUND_TOTAL_MISMATCH"
    if status != "action_required" and total > 0:
        return "REFUND_WITHOUT_ACTION"
    if status == "action_required" and not result["resolution_actions"]:
        return "MISSING_RESOLUTION_ACTION"
    if insufficient and status != "needs_investigation":
        return "INVALID_INSUFFICIENT_EVIDENCE_STATUS"
    return None


async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    cid = str(case["case_id"])
    order_id = (case.get("referenced_order_ids") or [None])[0]
    refs: list[str] = []
    conflicts: list[dict[str, Any]] = []
    entities = {
        "order_ids": [],
        "item_ids": [],
        "seller_ids": [],
        "payment_references": [],
        "shipment_ids": [],
    }

    def assign(agent: str, code: str) -> None:
        trace.emit(
            case_id=cid,
            event_type="task_assigned",
            actor="coordinator",
            target=agent,
            decision_code=code,
        )

    async def call(agent: str, tool: str, **args: str) -> dict[str, Any]:
        assign(agent, tool.upper())
        result = await gateway.call(tool, case_id=cid, **args)
        ref = result.get("evidence_ref")
        if isinstance(ref, str):
            refs.append(ref)
            trace.emit(
                case_id=cid,
                event_type="tool_result_consumed",
                actor=agent,
                tool_name=tool,
                evidence_refs=[ref],
            )
        trace.emit(
            case_id=cid,
            event_type="handoff",
            actor=agent,
            target="coordinator",
            decision_code=f"{tool.upper()}_FOUND",
        )
        return result

    def base(
        issue: str,
        status: str,
        confidence: float,
        cause: str,
        party_type: str = "unknown",
        party_id: str | None = None,
    ) -> dict[str, Any]:
        return {
            "schema_version": "day24-l3a-output-v2",
            "case_id": cid,
            "assessment": {
                "primary_issue": issue,
                "case_status": status,
                "confidence": confidence,
            },
            "affected_entities": {
                key: list(dict.fromkeys(value)) for key, value in entities.items()
            },
            "root_cause_analysis": {
                "ranked_causes": [{"cause_code": cause[:80], "rank": 1}],
                "responsible_parties": [{"party_type": party_type, "party_id": party_id}],
            },
            "evidence_refs": list(dict.fromkeys(refs))[:30],
            "data_conflicts": conflicts[:5],
            "financial_resolution": {
                "currency": "BRL",
                "recommended_refund_brl": 0,
                "refund_lines": [],
            },
            "resolution_actions": ["ESCALATE_TO_MANUAL_REVIEW"],
        }

    def finalize(result: dict[str, Any], decision: str = "PASS") -> dict[str, Any]:
        reason = _verification_issue(result, refs, entities)
        if reason:
            result = insufficient_evidence_output(cid, reason=reason, evidence_refs=refs)
            decision = reason
        trace.emit(
            case_id=cid,
            event_type="verification_completed",
            actor="verifier",
            decision_code=decision,
            evidence_refs=result["evidence_refs"],
        )
        return result

    if not order_id:
        return finalize(insufficient_evidence_output(cid, reason="MISSING_ORDER_ID"),
                        "INSUFFICIENT_EVIDENCE")

    order_ev = await call("order-agent", "get_order", order_id=str(order_id))
    order = _data(order_ev)
    if order.get("found") is False or order.get("order_id") != str(order_id):
        reason = "ORDER_NOT_FOUND" if order.get("found") is False else "ORDER_ID_UNVERIFIED"
        return finalize(
            insufficient_evidence_output(cid, reason=reason, evidence_refs=refs),
            "INSUFFICIENT_EVIDENCE",
        )
    entities["order_ids"] = [order["order_id"]]
    items_ev = await call("order-agent", "get_order_items", order_id=str(order_id))
    items = _rows(_data(items_ev), "items")
    entities["item_ids"] = _entity_ids(items, "item_id", "id")
    entities["seller_ids"] = _entity_ids(items, "seller_id")
    requested = _issue_from_text(case.get("customer_message", ""))
    payments_ev = await call("payment-agent", "get_payments", order_id=str(order_id))
    payments = _rows(_data(payments_ev), "payments", "captures", "transactions")
    entities["payment_references"] = _entity_ids(payments, "payment_reference", "reference", "id")
    captures = [
        row
        for row in payments
        if _text(_field(row, "status", default="captured"))
        not in ("failed", "declined", "voided", "refunded")
    ]
    payment_total = sum(
        (
            _money(_field(row, "value", "payment_value", "amount", "amount_brl"))
            for row in captures
        ),
        Decimal("0"),
    )
    item_total = sum((_money(_field(row, "price")) for row in items), Decimal("0"))
    freight = sum((_money(_field(row, "freight_value", "freight")) for row in items), Decimal("0"))
    order_status = _text(_field(order, "order_status", "status"))
    issue, cause, status, confidence = requested, requested.upper(), "needs_investigation", 0.55
    party_type, party_id, refund_default, action = (
        "unknown",
        None,
        Decimal("0"),
        "ESCALATE_TO_MANUAL_REVIEW",
    )

    if order_status in ("canceled", "cancelled") and payment_total > 0:
        issue, cause, status, confidence = (
            "canceled_order_paid",
            "CANCELED_ORDER_PAYMENT",
            "action_required",
            0.95,
        )
        refund_default, party_type, action = payment_total, "platform", "ISSUE_FULL_REFUND"
    elif order_status == "unavailable" and payment_total > 0:
        issue, cause, status, confidence = (
            "unavailable_order_paid",
            "UNAVAILABLE_ORDER_PAYMENT",
            "action_required",
            0.95,
        )
        refund_default, party_type, action = payment_total, "platform", "ISSUE_FULL_REFUND"
    elif requested in ("duplicate_charge", "payment_mismatch", "valid_split_payment"):
        groups: dict[tuple[str, Decimal], int] = {}
        for row in captures:
            key = (
                str(_field(row, "authorization_id", "authorization", default="")),
                _money(_field(row, "value", "payment_value", "amount", "amount_brl")),
            )
            groups[key] = groups.get(key, 0) + 1
        duplicate = any(auth and count > 1 for (auth, _), count in groups.items())
        if duplicate:
            issue, cause, status, confidence = (
                "duplicate_charge",
                "DUPLICATE_CAPTURE",
                "action_required",
                0.95,
            )
            refund_default = next(
                (amount for (auth, amount), count in groups.items() if auth and count > 1),
                Decimal("0"),
            )
            party_type, action = "payment_provider", "REFUND_DUPLICATE_CAPTURE"
        elif payment_total > item_total + freight:
            issue, cause, status, confidence = (
                "payment_mismatch",
                "PAYMENT_TOTAL_MISMATCH",
                "action_required",
                0.9,
            )
            refund_default, party_type, action = (
                payment_total - item_total - freight,
                "payment_provider",
                "REVIEW_OVERCHARGE",
            )
        elif len(captures) > 1:
            issue, cause, status, confidence = (
                "valid_split_payment",
                "VALID_SPLIT_PAYMENT",
                "no_action",
                0.9,
            )
            action = "NO_ACTION"
        else:
            issue, cause, status, confidence, action = (
                "unsupported_claim",
                "PAYMENT_CLAIM_UNSUPPORTED",
                "no_action",
                0.75,
                "NO_ACTION",
            )
    else:
        shipment_ev = await call("shipment-agent", "get_shipment", order_id=str(order_id))
        shipment = _data(shipment_ev)
        shipment_id = _field(shipment, "shipment_id", "tracking_id", "id")
        if shipment_id:
            entities["shipment_ids"] = [str(shipment_id)]
        shipment_delivered = _field(shipment, "delivered_at")
        order_delivered = _field(order, "order_delivered_customer_date", "delivered_at")
        delivered_value = shipment_delivered or order_delivered
        if shipment_delivered and order_delivered and shipment_delivered != order_delivered:
            source_ev = await call("policy-agent", "get_policy", topic="data_sources")
            source_policy = _data(source_ev)
            preferred = _policy_value(
                source_policy,
                ("authoritative_source", "preferred_source", "source_of_truth"),
            )
            preferred_text = _text(preferred)
            if "order" in preferred_text and "shipment" not in preferred_text:
                selected_source, delivered_value = "order", order_delivered
            elif "shipment" in preferred_text or "carrier" in preferred_text:
                selected_source, delivered_value = "shipment", shipment_delivered
            else:
                selected_source, delivered_value = "shipment", shipment_delivered
            conflicts.append(
                {
                    "field": "delivered_at",
                    "sources": ["order.delivered_at", "shipment.delivered_at"],
                    "selected_source": selected_source,
                    "resolution_code": "POLICY_SELECTED_AUTHORITATIVE_SOURCE",
                }
            )
        delivered = _date(delivered_value)
        estimated = _date(_field(shipment, "estimated_delivery_date", "estimated_at")) or _date(
            _field(order, "order_estimated_delivery_date", "estimated_delivery_date")
        )
        late = bool(delivered and estimated and delivered.date() > estimated.date())
        if requested in ("late_delivery_seller", "late_delivery_logistics") and late:
            handed = _date(_field(shipment, "handed_to_carrier_at", "shipped_at"))
            limits = [_date(_field(row, "shipping_limit_date")) for row in items]
            limit = max((value for value in limits if value), default=None)
            seller_late = bool(handed and limit and handed > limit)
            issue = "late_delivery_seller" if seller_late else "late_delivery_logistics"
            cause = "SELLER_HANDOFF_DELAY" if seller_late else "LOGISTICS_DELIVERY_DELAY"
            party_type = "seller" if seller_late else "logistics_provider"
            party_id = entities["seller_ids"][0] if seller_late and entities["seller_ids"] else None
            status, confidence, action = "action_required", 0.9, "REVIEW_LATE_DELIVERY"
            refund_default = freight
        elif requested in ("late_delivery_seller", "late_delivery_logistics") and not late:
            issue, cause, status, confidence, action = (
                "unsupported_claim",
                "DELIVERY_CLAIM_UNSUPPORTED",
                "no_action",
                0.9,
                "NO_ACTION",
            )
        else:
            refunds_ev = await call("refund-agent", "get_refunds", order_id=str(order_id))
            refunds = _rows(_data(refunds_ev), "refunds")
            refund_status = _text(_field(refunds[0], "status", "refund_status")) if refunds else ""
            if refund_status in ("pending", "processing", "requested"):
                issue, cause, status, confidence, action = (
                    "refund_pending",
                    "REFUND_IN_PROGRESS",
                    "no_action",
                    0.9,
                    "MONITOR_REFUND_SLA",
                )
            elif refund_status in ("failed", "error", "rejected"):
                issue, cause, status, confidence, action, party_type = (
                    "refund_failed",
                    "REFUND_PROCESSING_FAILURE",
                    "action_required",
                    0.9,
                    "RETRY_REFUND",
                    "payment_provider",
                )
            else:
                issue, cause, status, confidence, action = (
                    "insufficient_evidence",
                    "UNCLASSIFIED_CASE",
                    "needs_investigation",
                    0.25,
                    "ESCALATE_TO_MANUAL_REVIEW",
                )

    topic = (
        "payments"
        if issue in ("duplicate_charge", "payment_mismatch", "valid_split_payment")
        else "late_delivery"
        if issue in ("late_delivery_seller", "late_delivery_logistics", "unsupported_claim")
        else "refund_sla"
        if issue in ("refund_pending", "refund_failed")
        else "refund"
    )
    policy_ev = await call("policy-agent", "get_policy", topic=topic)
    amount = _amount_from_policy(_data(policy_ev), refund_default)
    result = base(issue, status, confidence, cause, party_type, party_id)
    if amount > 0:
        reason = re.sub(r"[^A-Z0-9_]", "_", issue.upper())[:80]
        result["financial_resolution"] = {
            "currency": "BRL",
            "recommended_refund_brl": float(amount),
            "refund_lines": [
                {"reason_code": reason, "amount_brl": float(amount), "entity_id": str(order_id)}
            ],
        }
    result["resolution_actions"] = [action]
    trace.emit(
        case_id=cid,
        event_type="policy_decided",
        actor="policy-agent",
        decision_code=issue.upper(),
        evidence_refs=[policy_ev["evidence_ref"]],
    )
    return finalize(result)
