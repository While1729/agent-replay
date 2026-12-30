"""Core trace data models.

An :class:`AgentRun` is one recorded execution of an agent.  It is a sequence of
:class:`TraceEvent` objects: user/system messages, assistant thoughts, tool calls,
tool results, final answers and errors.  Every event is timestamped and may carry
token usage, latency and cost so that budgets can be asserted in CI.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def utc_now() -> datetime:
    """Return the current time as a timezone-aware UTC datetime."""
    return datetime.now(UTC)


class EventType(StrEnum):
    """Kinds of events that can appear in an agent trace."""

    system = "system"
    user_message = "user_message"
    assistant_message = "assistant_message"
    thought = "thought"
    tool_call = "tool_call"
    tool_result = "tool_result"
    final_answer = "final_answer"
    error = "error"


class RunStatus(StrEnum):
    """Terminal status of an agent run."""

    success = "success"
    failed = "failed"
    error = "error"


class TokenUsage(BaseModel):
    """Token accounting for one event or an entire run."""

    model_config = ConfigDict(extra="forbid")

    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    cost_usd: float = Field(default=0.0, ge=0.0)

    @property
    def total_tokens(self) -> int:
        """Sum of prompt and completion tokens."""
        return self.prompt_tokens + self.completion_tokens

    def __add__(self, other: TokenUsage) -> TokenUsage:
        if not isinstance(other, TokenUsage):
            return NotImplemented
        return TokenUsage(
            prompt_tokens=self.prompt_tokens + other.prompt_tokens,
            completion_tokens=self.completion_tokens + other.completion_tokens,
            cost_usd=round(self.cost_usd + other.cost_usd, 8),
        )


class TraceEvent(BaseModel):
    """A single step inside an agent run.

    ``tool_call`` events carry the model-provided ``arguments``; the matching
    ``tool_result`` event references the call through ``call_id`` and carries the
    tool ``result`` (or ``error``).
    """

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    event_id: str = Field(min_length=1)
    run_id: str = Field(min_length=1)
    seq: int = Field(ge=0)
    type: EventType
    name: str | None = None
    content: str | None = None
    arguments: dict[str, Any] | None = None
    result: Any | None = None
    error: str | None = None
    call_id: str | None = None
    started_at: datetime = Field(default_factory=utc_now)
    duration_ms: float | None = Field(default=None, ge=0.0)
    usage: TokenUsage | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_tool_events(self) -> Self:
        if self.type is EventType.tool_call:
            if not self.name:
                raise ValueError("tool_call events require a non-empty 'name'")
            if self.arguments is None:
                self.arguments = {}
        if self.type is EventType.tool_result and not self.name:
            raise ValueError("tool_result events require a non-empty 'name'")
        return self

    @field_validator("started_at")
    @classmethod
    def _ensure_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value


class ToolCall(BaseModel):
    """A resolved tool call: arguments joined with the observed result."""

    model_config = ConfigDict(extra="forbid")

    call_id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    result: Any | None = None
    error: str | None = None
    duration_ms: float | None = Field(default=None, ge=0.0)
    started_at: datetime | None = None
    usage: TokenUsage | None = None


class AgentRun(BaseModel):
    """A complete agent trajectory."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    run_id: str = Field(min_length=1)
    case_id: str | None = None
    agent: str = "unknown"
    input: str | None = None
    output: str | None = None
    status: RunStatus = RunStatus.success
    started_at: datetime = Field(default_factory=utc_now)
    duration_ms: float | None = Field(default=None, ge=0.0)
    """Wall-clock duration of the whole run.  Falls back to the sum of event
    durations when omitted."""
    events: list[TraceEvent] = Field(default_factory=list)
    usage: TokenUsage | None = None
    """Optional run-level usage.  Event-level usage is aggregated when omitted."""
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_events(self) -> Self:
        seen: set[int] = set()
        for event in self.events:
            if event.run_id != self.run_id:
                raise ValueError(
                    f"event {event.event_id!r} belongs to run {event.run_id!r}, not {self.run_id!r}"
                )
            if event.seq in seen:
                raise ValueError(f"duplicate event sequence number {event.seq}")
            seen.add(event.seq)
        sequences = [event.seq for event in self.events]
        if sequences != sorted(sequences):
            raise ValueError("events must be ordered by ascending 'seq'")
        return self

    # -- derived views -------------------------------------------------
    @property
    def tool_calls(self) -> list[ToolCall]:
        """Tool calls in execution order, each joined with its result."""
        calls: list[ToolCall] = []
        by_id: dict[str, ToolCall] = {}
        for event in self.events:
            if event.type is EventType.tool_call:
                call_id = event.call_id or event.event_id
                call = ToolCall(
                    call_id=call_id,
                    name=event.name or "",
                    arguments=event.arguments or {},
                    started_at=event.started_at,
                    duration_ms=event.duration_ms,
                    usage=event.usage,
                )
                calls.append(call)
                by_id[call_id] = call
            elif event.type is EventType.tool_result:
                call = self._match_tool_result(event, calls, by_id)
                if call is not None:
                    call.result = event.result
                    call.error = event.error
                    if event.duration_ms is not None:
                        call.duration_ms = event.duration_ms
        return calls

    @staticmethod
    def _match_tool_result(
        event: TraceEvent, calls: list[ToolCall], by_id: dict[str, ToolCall]
    ) -> ToolCall | None:
        if event.call_id and event.call_id in by_id:
            return by_id[event.call_id]
        for call in reversed(calls):
            if call.name == event.name and call.result is None and call.error is None:
                return call
        return None

    @property
    def tool_names(self) -> list[str]:
        """Names of the tools invoked by the agent, in call order."""
        return [call.name for call in self.tool_calls]

    @property
    def final_output(self) -> str | None:
        """Explicit output, else the last final_answer/assistant message."""
        if self.output is not None:
            return self.output
        for event in reversed(self.events):
            if event.type is EventType.final_answer and event.content is not None:
                return event.content
            if event.type is EventType.assistant_message and event.content is not None:
                return event.content
        return None

    @property
    def total_usage(self) -> TokenUsage:
        """Aggregated usage across all events (or the explicit run usage)."""
        if self.usage is not None:
            return self.usage
        total = TokenUsage()
        for event in self.events:
            if event.usage is not None:
                total = total + event.usage
        return total

    @property
    def total_cost_usd(self) -> float:
        """Total cost in USD."""
        return self.total_usage.cost_usd

    @property
    def total_latency_ms(self) -> float:
        """Wall-clock latency in milliseconds."""
        if self.duration_ms is not None:
            return self.duration_ms
        return sum(event.duration_ms or 0.0 for event in self.events)
