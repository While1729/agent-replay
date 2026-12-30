"""Shared fixtures and trace-building helpers."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from agent_replay.models import AgentRun, EventType, TraceEvent

PROJECT_ROOT = Path(__file__).resolve().parents[1]
EXAMPLES_DIR = PROJECT_ROOT / "examples"
GOLDEN_PATH = EXAMPLES_DIR / "golden_eval_suite.jsonl"
SAMPLE_SUITE = EXAMPLES_DIR / "sample_suite.yaml"


def make_event(
    run_id: str,
    seq: int,
    event_type: EventType | str,
    **fields: Any,
) -> TraceEvent:
    """Build a TraceEvent with sensible defaults for tests."""
    return TraceEvent(
        event_id=fields.pop("event_id", f"{run_id}-e{seq}"),
        run_id=run_id,
        seq=seq,
        type=EventType(event_type),
        **fields,
    )


def make_run(
    run_id: str | None = None,
    events: list[TraceEvent] | None = None,
    **fields: Any,
) -> AgentRun:
    """Build an AgentRun with sensible defaults for tests.

    When ``run_id`` is omitted, it is inferred from the first event so tests can
    build a run without repeating the identifier.
    """
    resolved = run_id or (events[0].run_id if events else "run-1")
    return AgentRun(run_id=resolved, events=events or [], **fields)


def write_jsonl(path: Path, runs: list[AgentRun]) -> Path:
    """Write runs to a JSONL file using the public serializer."""
    from agent_replay.trace import dump_runs

    return dump_runs(runs, path)


@pytest.fixture(scope="session")
def golden_cases() -> list[Any]:
    """The bundled 40-case golden dataset, loaded once per session."""
    from agent_replay.golden import load_golden_suite

    return load_golden_suite(GOLDEN_PATH)


@pytest.fixture
def sample_suite_path() -> Path:
    """Path to the checked-in sample suite."""
    assert SAMPLE_SUITE.exists()
    return SAMPLE_SUITE
