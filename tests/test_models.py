"""Tests for the core trace data models."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from agent_replay.models import (
    EventType,
    RunStatus,
    TokenUsage,
    ToolCall,
    TraceEvent,
    utc_now,
)

from .conftest import make_event, make_run


def test_token_usage_totals_and_addition() -> None:
    usage = TokenUsage(prompt_tokens=10, completion_tokens=5, cost_usd=0.25)
    assert usage.total_tokens == 15
    combined = usage + TokenUsage(prompt_tokens=1, completion_tokens=2, cost_usd=0.05)
    assert combined.prompt_tokens == 11
    assert combined.completion_tokens == 7
    assert combined.cost_usd == pytest.approx(0.3)


def test_token_usage_rejects_other_types() -> None:
    usage = TokenUsage()
    with pytest.raises(TypeError):
        usage + 1  # type: ignore[operator]


def test_utc_now_is_timezone_aware() -> None:
    assert utc_now().tzinfo is not None


def test_event_defaults_and_timezone_coercion() -> None:
    event = TraceEvent(
        event_id="e",
        run_id="r",
        seq=0,
        type=EventType.thought,
        started_at=datetime(2026, 1, 1, 12, 0, 0),
    )
    assert event.started_at.tzinfo is not None
    assert event.started_at.utcoffset() == UTC.utcoffset(event.started_at)
    assert event.arguments is None
    assert event.metadata == {}


def test_tool_call_requires_name_and_defaults_arguments() -> None:
    event = TraceEvent(
        event_id="e",
        run_id="r",
        seq=0,
        type=EventType.tool_call,
        name="lookup",
    )
    assert event.arguments == {}
    with pytest.raises(ValidationError):
        TraceEvent(event_id="e", run_id="r", seq=0, type=EventType.tool_call)


def test_tool_result_requires_name() -> None:
    with pytest.raises(ValidationError):
        TraceEvent(event_id="e", run_id="r", seq=0, type=EventType.tool_result)


def test_run_rejects_event_from_another_run() -> None:
    event = make_event("other", 0, "thought")
    with pytest.raises(ValidationError):
        make_run("run-1", events=[event])


def test_run_rejects_duplicate_and_unsorted_sequences() -> None:
    with pytest.raises(ValidationError):
        make_run(events=[make_event("run-1", 0, "thought"), make_event("run-1", 0, "thought")])
    with pytest.raises(ValidationError):
        make_run(events=[make_event("run-1", 1, "thought"), make_event("run-1", 0, "thought")])


def test_tool_calls_join_results_by_call_id_and_name() -> None:
    events = [
        make_event("r", 0, "tool_call", name="alpha", arguments={"a": 1}, call_id="c1"),
        make_event("r", 1, "tool_call", name="beta", arguments={"b": 2}, call_id="c2"),
        make_event("r", 2, "tool_result", name="alpha", call_id="c1", result="A"),
        make_event("r", 3, "tool_result", name="beta", result="B"),
        make_event("r", 4, "tool_result", name="gamma", call_id="missing", result="ignored"),
    ]
    run = make_run(events=events)
    calls = run.tool_calls
    assert [call.name for call in calls] == ["alpha", "beta"]
    assert calls[0].result == "A"
    assert calls[1].result == "B"
    assert run.tool_names == ["alpha", "beta"]


def test_tool_result_updates_duration_and_error() -> None:
    events = [
        make_event("r", 0, "tool_call", name="alpha", call_id="c1", duration_ms=10),
        make_event("r", 1, "tool_result", name="alpha", call_id="c1", error="boom", duration_ms=99),
    ]
    call = make_run(events=events).tool_calls[0]
    assert call.error == "boom"
    assert call.duration_ms == 99


def test_final_output_precedence() -> None:
    assert make_run(output="explicit").final_output == "explicit"
    run = make_run(
        events=[
            make_event("r", 0, "assistant_message", content="assistant"),
            make_event("r", 1, "final_answer", content="final"),
        ]
    )
    assert run.final_output == "final"
    run = make_run(events=[make_event("r", 0, "assistant_message", content="assistant")])
    assert run.final_output == "assistant"
    assert make_run().final_output is None


def test_usage_and_latency_aggregation() -> None:
    events = [
        make_event(
            "r",
            0,
            "thought",
            duration_ms=100,
            usage=TokenUsage(prompt_tokens=2, completion_tokens=1, cost_usd=0.1),
        ),
        make_event(
            "r",
            1,
            "thought",
            duration_ms=50,
            usage=TokenUsage(prompt_tokens=3, completion_tokens=4, cost_usd=0.2),
        ),
    ]
    run = make_run(events=events)
    assert run.total_usage.total_tokens == 10
    assert run.total_cost_usd == pytest.approx(0.3)
    assert run.total_latency_ms == 150

    explicit = make_run(
        events=events,
        usage=TokenUsage(prompt_tokens=100, completion_tokens=100, cost_usd=9.0),
        duration_ms=999,
    )
    assert explicit.total_usage.total_tokens == 200
    assert explicit.total_cost_usd == 9.0
    assert explicit.total_latency_ms == 999


def test_tool_call_model_fields() -> None:
    call = ToolCall(call_id="c", name="n", arguments={"x": 1})
    assert call.result is None
    assert call.error is None
    assert call.started_at is None


def test_status_enum_values() -> None:
    assert RunStatus.success.value == "success"
    assert RunStatus.failed.value == "failed"
    assert RunStatus.error.value == "error"
    assert EventType.error.value == "error"
