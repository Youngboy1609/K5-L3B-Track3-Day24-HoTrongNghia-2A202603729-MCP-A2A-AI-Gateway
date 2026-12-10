"""AG-UI demo adapter for the Day 24 student workflow."""

from .server import (
    ObservingGateway,
    ObservingTrace,
    apply_json_patch,
    chat_answer,
    run_case_events,
)

__all__ = [
    "ObservingGateway",
    "ObservingTrace",
    "apply_json_patch",
    "chat_answer",
    "run_case_events",
]
