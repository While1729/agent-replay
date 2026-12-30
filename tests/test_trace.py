"""Tests for JSONL trace serialization and parsing."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent_replay.models import RunStatus
from agent_replay.trace import (
    TraceFormatError,
    dump_run,
    dump_runs,
    dumps_run,
    load_run,
    load_runs,
    loads_runs,
)

from .conftest import make_event, make_run


def test_dumps_and_loads_roundtrip() -> None:
    run = make_run(
        events=[
            make_event("r", 0, "user_message", name="user", content="hello"),
            make_event("r", 1, "tool_call", name="lookup", arguments={"id": 1}, call_id="c"),
            make_event("r", 2, "tool_result", name="lookup", call_id="c", result={"ok": True}),
            make_event("r", 3, "final_answer", name="assistant", content="done"),
        ],
        output="done",
        status=RunStatus.success,
        metadata={"model": "test"},
    )
    text = dumps_run(run)
    assert text.count("\n") == 5
    loaded = loads_runs(text)
    assert len(loaded) == 1
    assert loaded[0].run_id == "r"
    assert loaded[0].tool_calls[0].arguments == {"id": 1}
    assert loaded[0].metadata == {"model": "test"}


def test_dump_run_and_dump_runs_write_files(tmp_path: Path) -> None:
    run = make_run(events=[make_event("r", 0, "thought", content="x")])
    single = dump_run(run, tmp_path / "a" / "one.jsonl")
    assert single.exists()
    assert load_run(single).run_id == "r"

    multi = dump_runs([run, make_run("r2")], tmp_path / "many.jsonl")
    assert len(load_runs(multi)) == 2


def test_loads_multiple_runs_and_skips_blank_lines() -> None:
    text = (
        '{"record":"run","run_id":"a"}\n'
        "\n"
        '{"record":"event","event_id":"e","run_id":"a","seq":0,"type":"thought"}\n'
        '{"record":"run","run_id":"b"}\n'
    )
    runs = loads_runs(text)
    assert [run.run_id for run in runs] == ["a", "b"]


@pytest.mark.parametrize(
    "line, message",
    [
        ("{not json", "invalid JSON"),
        ("[1, 2]", "must be a JSON object"),
        ('{"record":"other"}', "unknown record type"),
        ('{"record":"event","event_id":"e","run_id":"r","seq":0,"type":"thought"}', "event before"),
    ],
)
def test_loads_reports_malformed_lines(line: str, message: str) -> None:
    with pytest.raises(TraceFormatError, match=message):
        loads_runs(line)


def test_loads_reports_invalid_run_and_event() -> None:
    with pytest.raises(TraceFormatError, match="invalid run"):
        loads_runs('{"record":"run","run_id":"r","status":"bogus"}')
    with pytest.raises(TraceFormatError, match="invalid event"):
        loads_runs(
            '{"record":"run","run_id":"r"}\n'
            '{"record":"event","event_id":"e","run_id":"r","seq":0,"type":"tool_call"}'
        )


def test_loads_rejects_empty_document() -> None:
    with pytest.raises(TraceFormatError, match="no run records"):
        loads_runs("\n  \n")


def test_load_runs_missing_path_and_empty_directory(tmp_path: Path) -> None:
    with pytest.raises(TraceFormatError, match="does not exist"):
        load_runs(tmp_path / "missing.jsonl")
    with pytest.raises(TraceFormatError, match=r"no \.jsonl files"):
        load_runs(tmp_path)


def test_load_runs_directory_in_sorted_order(tmp_path: Path) -> None:
    dump_run(make_run("b"), tmp_path / "b.jsonl")
    dump_run(make_run("a"), tmp_path / "a.jsonl")
    runs = load_runs(tmp_path)
    assert [run.run_id for run in runs] == ["a", "b"]


def test_load_run_requires_exactly_one_run(tmp_path: Path) -> None:
    path = dump_runs([make_run("a"), make_run("b")], tmp_path / "two.jsonl")
    with pytest.raises(TraceFormatError, match="expected exactly one run"):
        load_run(path)
