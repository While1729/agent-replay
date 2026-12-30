"""JSONL serialization for agent traces.

Format
------
Each ``.jsonl`` file is a stream of records.  A run starts with a ``run`` record,
followed by one ``event`` record per line::

    {"record": "run", "run_id": "checkout-001", "agent": "support", ...}
    {"record": "event", "event_id": "e0", "run_id": "checkout-001", ...}
    {"record": "event", "event_id": "e1", "run_id": "checkout-001", ...}

Multiple runs may live in the same file.  A directory is loaded by reading every
``*.jsonl`` file inside it in sorted order.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from agent_replay.models import AgentRun, TraceEvent


class TraceFormatError(ValueError):
    """Raised when a trace file is malformed."""


RUN_RECORD = "run"
EVENT_RECORD = "event"


def run_to_record(run: AgentRun) -> dict[str, Any]:
    """Serialize the run header (everything except its events)."""
    payload = run.model_dump(mode="json", exclude={"events"})
    return {"record": RUN_RECORD, **payload}


def event_to_record(event: TraceEvent) -> dict[str, Any]:
    """Serialize a single event."""
    return {"record": EVENT_RECORD, **event.model_dump(mode="json")}


def dumps_run(run: AgentRun) -> str:
    """Serialize one run to JSONL text."""
    lines = [json.dumps(run_to_record(run), ensure_ascii=False)]
    lines.extend(json.dumps(event_to_record(event), ensure_ascii=False) for event in run.events)
    return "\n".join(lines) + "\n"


def dump_run(run: AgentRun, path: str | Path) -> Path:
    """Write one run to ``path`` as JSONL."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(dumps_run(run), encoding="utf-8")
    return target


def dump_runs(runs: list[AgentRun], path: str | Path) -> Path:
    """Write several runs to a single JSONL file."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("".join(dumps_run(run) for run in runs), encoding="utf-8")
    return target


def loads_runs(text: str, source: str = "<string>") -> list[AgentRun]:
    """Parse JSONL text into runs.

    Raises:
        TraceFormatError: if a line is not valid JSON, a record is unknown, or
            events appear before their run header.
    """
    runs: list[AgentRun] = []
    current: dict[str, Any] | None = None
    events: list[TraceEvent] = []

    def flush() -> None:
        nonlocal current, events
        if current is None:
            return
        try:
            runs.append(AgentRun.model_validate({**current, "events": events}))
        except ValidationError as exc:
            raise TraceFormatError(
                f"{source}: invalid run {current.get('run_id')!r}: {exc}"
            ) from exc
        current, events = None, []

    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        location = f"{source}:{lineno}"
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise TraceFormatError(f"{location}: invalid JSON: {exc.msg}") from exc
        if not isinstance(record, dict):
            raise TraceFormatError(f"{location}: record must be a JSON object")

        kind = record.pop("record", None)
        if kind == RUN_RECORD:
            flush()
            current = record
        elif kind == EVENT_RECORD:
            if current is None:
                raise TraceFormatError(f"{location}: event before any run record")
            try:
                events.append(TraceEvent.model_validate(record))
            except ValidationError as exc:
                raise TraceFormatError(f"{location}: invalid event: {exc}") from exc
        else:
            raise TraceFormatError(f"{location}: unknown record type {kind!r}")

    flush()
    if not runs:
        raise TraceFormatError(f"{source}: no run records found")
    return runs


def load_runs(path: str | Path) -> list[AgentRun]:
    """Load runs from a JSONL file or every ``*.jsonl`` file in a directory."""
    target = Path(path)
    if not target.exists():
        raise TraceFormatError(f"trace path does not exist: {target}")
    if target.is_dir():
        files = sorted(target.glob("*.jsonl"))
        if not files:
            raise TraceFormatError(f"no .jsonl files found in {target}")
        runs: list[AgentRun] = []
        for file in files:
            runs.extend(loads_runs(file.read_text(encoding="utf-8"), source=str(file)))
        return runs
    return loads_runs(target.read_text(encoding="utf-8"), source=str(target))


def load_run(path: str | Path) -> AgentRun:
    """Load exactly one run from a file."""
    runs = load_runs(path)
    if len(runs) != 1:
        raise TraceFormatError(f"expected exactly one run in {path}, found {len(runs)}")
    return runs[0]
