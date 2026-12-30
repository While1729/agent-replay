"""Helpers for addressing values inside a run (evaluator targets)."""

from __future__ import annotations

import json
import re
from typing import Any

from agent_replay.models import AgentRun


class TargetError(ValueError):
    """Raised when an evaluator target cannot be resolved."""


_FENCE_RE = re.compile(r"^```[a-zA-Z0-9_-]*\s*\n?(?P<body>.*?)\n?```$", re.DOTALL)


def parse_json_value(value: Any) -> Any:
    """Parse JSON out of a string, tolerating Markdown code fences."""
    if not isinstance(value, str):
        return value
    text = value.strip()
    match = _FENCE_RE.match(text)
    if match:
        text = match.group("body").strip()
    return json.loads(text)


def resolve_target(run: AgentRun, target: str) -> Any:
    """Resolve an evaluator target against a run.

    Supported targets::

        output | final_output      the run's final answer
        input                      the user input
        tool_args:<tool_name>      arguments of the last call to the tool
        tool_result:<tool_name>    result of the last call to the tool
        metadata.<key>             a metadata entry
    """
    target = target.strip()
    if target in ("output", "final_output"):
        return run.final_output
    if target == "input":
        return run.input
    if target.startswith("tool_args:"):
        return _last_call(run, target.split(":", 1)[1], "arguments")
    if target.startswith("tool_result:"):
        return _last_call(run, target.split(":", 1)[1], "result")
    if target.startswith("metadata."):
        key = target.split(".", 1)[1]
        if key not in run.metadata:
            raise TargetError(f"metadata key {key!r} not found")
        return run.metadata[key]
    raise TargetError(
        f"unknown target {target!r}; expected output, input, tool_args:<name>, "
        "tool_result:<name> or metadata.<key>"
    )


def _last_call(run: AgentRun, tool_name: str, attribute: str) -> Any:
    for call in reversed(run.tool_calls):
        if call.name == tool_name:
            return getattr(call, attribute)
    raise TargetError(f"tool {tool_name!r} was not called")


def as_text(value: Any) -> str:
    """Render a value as text for regex/judge evaluation."""
    if isinstance(value, str):
        return value
    if value is None:
        return ""
    return json.dumps(value, ensure_ascii=False, sort_keys=True)
