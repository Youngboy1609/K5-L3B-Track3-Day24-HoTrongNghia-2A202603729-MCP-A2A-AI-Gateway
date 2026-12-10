from __future__ import annotations

import asyncio
import json
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import pytest

from .server import CaseReviewService


def _fixture(root: Path) -> None:
    (root / "outputs").mkdir()
    (root / "traces").mkdir()
    output = {
        "case_id": "L3A_MOCK_001",
        "assessment": {
            "primary_issue": "insufficient_evidence",
            "case_status": "needs_investigation",
            "confidence": 0.1,
        },
        "evidence_refs": ["ev_aaaaaaaaaaaaaaaaaaaa", "ev_bbbbbbbbbbbbbbbbbbbb"],
        "financial_resolution": {
            "currency": "BRL", "recommended_refund_brl": 0, "refund_lines": []
        },
        "root_cause_analysis": {"responsible_parties": []}, "data_conflicts": [],
    }
    (root / "outputs" / "L3A_MOCK_001.json").write_text(json.dumps(output), encoding="utf-8")
    events = [
        {
            "case_id": "L3A_MOCK_001",
            "event_type": "tool_result_consumed",
            "actor": "order-agent",
            "evidence_refs": ["ev_aaaaaaaaaaaaaaaaaaaa"],
        },
    ]
    trace_text = "\n".join(json.dumps(row) for row in events)
    (root / "traces" / "trace.jsonl").write_text(trace_text, encoding="utf-8")


def test_review_marks_unlinked_evidence(tmp_path: Path) -> None:
    _fixture(tmp_path)
    review = CaseReviewService(tmp_path).review_case("L3A_MOCK_001")
    assert review["evidence_refs"] == [
        {"evidence_ref": "ev_aaaaaaaaaaaaaaaaaaaa", "consumers": ["order-agent"], "linked": True},
        {"evidence_ref": "ev_bbbbbbbbbbbbbbbbbbbb", "consumers": [], "linked": False},
    ]


def test_case_id_is_validated_before_path_access(tmp_path: Path) -> None:
    service = CaseReviewService(tmp_path)
    with pytest.raises(ValueError, match="invalid case_id"):
        service.review_case("../secrets")


def test_flag_is_idempotent(tmp_path: Path) -> None:
    service = CaseReviewService(tmp_path)
    assert service.flag_case("L3A_MOCK_001", "HUMAN_REVIEW")["created"] is True
    assert service.flag_case("L3A_MOCK_001", "HUMAN_REVIEW")["created"] is False
    assert len((tmp_path / "review" / "flags.jsonl").read_text().splitlines()) == 1


try:
    _MCP_VERSION = version("mcp")
except PackageNotFoundError:
    _MCP_VERSION = "0"
try:
    from mcp import Client as _InProcessClient  # type: ignore
except ImportError:
    _InProcessClient = None


@pytest.mark.skipif(_InProcessClient is None or _MCP_VERSION.startswith("1."),
                    reason="MCP v2 Client is required")
def test_in_process_mcp_client_contract(tmp_path: Path) -> None:
    # MCP v2 exposes an in-process Client(server) transport for this contract check.
    from .server import build_server

    async def exercise() -> None:
        async with _InProcessClient(build_server(tmp_path)) as client:
            tools = await client.list_tools()
            names = {tool.name for tool in tools.tools}
            assert {"review_case", "flag_case", "list_cases", "list_flagged"} <= names
            resource = await client.read_resource("ui://case-review/review.html")
            content = resource.contents[0]
            mime_type = getattr(content, "mimeType", None) or getattr(content, "mime_type", None)
            assert mime_type == "text/html;profile=mcp-app"

    asyncio.run(exercise())
