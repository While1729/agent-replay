"""AgentReplay: regression testing for AI agents."""

from __future__ import annotations

from agent_replay.golden import (
    GoldenCase,
    GoldenSuiteError,
    golden_bridge,
    load_golden_suite,
)
from agent_replay.models import (
    AgentRun,
    EventType,
    RunStatus,
    TokenUsage,
    ToolCall,
    TraceEvent,
)
from agent_replay.trace import (
    TraceFormatError,
    dump_run,
    dump_runs,
    dumps_run,
    load_run,
    load_runs,
    loads_runs,
)

__all__ = [
    "AgentRun",
    "EventType",
    "GoldenCase",
    "GoldenSuiteError",
    "RunStatus",
    "TokenUsage",
    "ToolCall",
    "TraceEvent",
    "TraceFormatError",
    "dump_run",
    "dump_runs",
    "dumps_run",
    "golden_bridge",
    "load_golden_suite",
    "load_run",
    "load_runs",
    "loads_runs",
]

__version__ = "0.1.0"
