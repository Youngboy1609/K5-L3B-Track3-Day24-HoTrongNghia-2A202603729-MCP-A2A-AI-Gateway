from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from student_agent.cases import CASE_ID_PATTERN

from .ui import REVIEW_HTML, REVIEW_URI

REASON_CODE_PATTERN = re.compile(r"^[A-Z][A-Z0-9_]{2,79}$")


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"invalid review JSON: {path.name}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"review JSON must be an object: {path.name}")
    return value


class CaseReviewService:
    """Read-only view over generated output/trace files plus an append-only flag log."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.outputs = self.root / "outputs"
        self.traces = self.root / "traces" / "trace.jsonl"
        self.flags = self.root / "review" / "flags.jsonl"

    @staticmethod
    def _case_id(case_id: str) -> str:
        if not isinstance(case_id, str) or not CASE_ID_PATTERN.fullmatch(case_id):
            raise ValueError("invalid case_id")
        return case_id

    def list_cases(self) -> list[str]:
        return sorted(path.stem for path in self.outputs.glob("*.json") if path.is_file()
                      and CASE_ID_PATTERN.fullmatch(path.stem))

    def _trace(self, case_id: str) -> list[dict[str, Any]]:
        if not self.traces.is_file():
            return []
        events: list[dict[str, Any]] = []
        for line in self.traces.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(event, dict) and event.get("case_id") == case_id:
                events.append(event)
        return events

    def review_case(self, case_id: str) -> dict[str, Any]:
        case_id = self._case_id(case_id)
        output_path = self.outputs / f"{case_id}.json"
        if not output_path.is_file():
            raise ValueError("case output not found")
        output = _read_json(output_path)
        events = self._trace(case_id)
        consumers: defaultdict[str, list[str]] = defaultdict(list)
        for event in events:
            if event.get("event_type") != "tool_result_consumed":
                continue
            actor = str(event.get("actor", "unknown"))
            for ref in event.get("evidence_refs", []):
                if isinstance(ref, str) and actor not in consumers[ref]:
                    consumers[ref].append(actor)
        references = [
            {"evidence_ref": ref, "consumers": consumers.get(ref, []),
             "linked": bool(consumers.get(ref))}
            for ref in output.get("evidence_refs", [])
            if isinstance(ref, str)
        ]
        payload = {
            "case_id": case_id,
            "assessment": output.get("assessment", {}),
            "financial_resolution": output.get("financial_resolution", {}),
            "responsible_parties": output.get("root_cause_analysis", {}).get(
                "responsible_parties", []),
            "data_conflicts": output.get("data_conflicts", []),
            "timeline": [
                {key: event[key] for key in ("occurred_at", "actor", "event_type")
                 if key in event} | {
                    key: event[key] for key in ("decision_code", "tool_name") if key in event
                }
                for event in events
            ],
            "evidence_refs": references,
        }
        return payload

    def flag_case(self, case_id: str, reason_code: str) -> dict[str, Any]:
        case_id = self._case_id(case_id)
        if not isinstance(reason_code, str) or not REASON_CODE_PATTERN.fullmatch(reason_code):
            raise ValueError("invalid reason_code")
        existing: set[tuple[str, str]] = set()
        if self.flags.is_file():
            for line in self.flags.read_text(encoding="utf-8").splitlines():
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(row, dict):
                    existing.add((row.get("case_id"), row.get("reason_code")))
        key = (case_id, reason_code)
        if key not in existing:
            self.flags.parent.mkdir(parents=True, exist_ok=True)
            with self.flags.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps({"case_id": case_id, "reason_code": reason_code},
                                        ensure_ascii=False) + "\n")
        return {"case_id": case_id, "reason_code": reason_code, "created": key not in existing}

    def list_flagged(self) -> list[dict[str, str]]:
        if not self.flags.is_file():
            return []
        rows: list[dict[str, str]] = []
        for line in self.flags.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict) and isinstance(row.get("case_id"), str):
                rows.append({"case_id": row["case_id"],
                             "reason_code": str(row.get("reason_code", ""))})
        return rows


def build_server(root: Path):
    """Build a standalone MCP Apps server for the generated review artifacts."""
    from mcp.server.apps import Apps
    from mcp.server.mcpserver import MCPServer

    service = CaseReviewService(root)
    apps = Apps()
    apps.add_html_resource(REVIEW_URI, REVIEW_HTML, title="Case review")

    @apps.tool(resource_uri=REVIEW_URI, description="Review one generated case result.")
    def review_case(case_id: str) -> dict[str, Any]:
        return service.review_case(case_id)

    @apps.tool(resource_uri=REVIEW_URI, visibility=["app"],
               description="Flag a case for human follow-up.")
    def flag_case(case_id: str, reason_code: str) -> dict[str, Any]:
        return service.flag_case(case_id, reason_code)

    @apps.tool(resource_uri=REVIEW_URI, description="List generated case IDs.")
    def list_cases() -> list[str]:
        return service.list_cases()

    @apps.tool(resource_uri=REVIEW_URI, description="List human review flags.")
    def list_flagged() -> list[dict[str, str]]:
        return service.list_flagged()

    return MCPServer("case-review", extensions=[apps])
