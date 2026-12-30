"""Tests for the golden dataset models, loader and suite bridge."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent_replay.evaluators import build_evaluators
from agent_replay.golden import (
    GoldenCase,
    GoldenSuiteError,
    _order_from_assertion,
    golden_bridge,
    golden_stats,
    load_golden_suite,
)
from agent_replay.suite import CaseSpec

from .conftest import GOLDEN_PATH


def test_load_golden_suite_and_stats(golden_cases: list[GoldenCase]) -> None:
    assert len(golden_cases) == 40
    assert golden_cases[0].case_id == "ar-0001"
    assert golden_cases[-1].case_id == "ar-0040"
    stats = golden_stats(golden_cases)
    assert stats.total_cases == 40
    assert stats.total_checks == 200
    assert stats.failure_modes["ordering_violation"] == 8
    assert stats.difficulties == {"easy": 10, "hard": 13, "medium": 17}
    assert stats.min_pass_threshold == 0.85
    assert stats.max_pass_threshold == 0.9


def test_load_golden_suite_errors(tmp_path: Path) -> None:
    with pytest.raises(GoldenSuiteError, match="does not exist"):
        load_golden_suite(tmp_path / "missing.jsonl")

    empty = tmp_path / "empty.jsonl"
    empty.write_text("\n", encoding="utf-8")
    with pytest.raises(GoldenSuiteError, match="no golden cases"):
        load_golden_suite(empty)

    bad = tmp_path / "bad.jsonl"
    bad.write_text("{not json}\n", encoding="utf-8")
    with pytest.raises(GoldenSuiteError, match="invalid JSON"):
        load_golden_suite(bad)

    first = json.loads(GOLDEN_PATH.read_text(encoding="utf-8").splitlines()[0])
    first["case_id"] = "not-an-id"
    invalid = tmp_path / "invalid.jsonl"
    invalid.write_text(json.dumps(first) + "\n", encoding="utf-8")
    with pytest.raises(GoldenSuiteError, match="invalid golden case"):
        load_golden_suite(invalid)

    duplicate = tmp_path / "duplicate.jsonl"
    original = GOLDEN_PATH.read_text(encoding="utf-8").splitlines()[0]
    duplicate.write_text(original + "\n" + original + "\n", encoding="utf-8")
    with pytest.raises(GoldenSuiteError, match="duplicate case_id"):
        load_golden_suite(duplicate)


def test_bridge_every_case_produces_buildable_evaluators(golden_cases: list[GoldenCase]) -> None:
    for case in golden_cases:
        bridge = golden_bridge(case)
        assert bridge.case.id == case.case_id
        assert bridge.case.evaluators or bridge.skipped_assertions, case.case_id
        if bridge.case.evaluators:
            build_evaluators(bridge.case.evaluators, Path("."))
        assert isinstance(bridge.case, CaseSpec)


def test_bridge_maps_tool_and_output_assertions() -> None:
    case = load_golden_suite(GOLDEN_PATH)[0]
    bridge = golden_bridge(case)
    evaluator = bridge.case.evaluators[0]
    assert evaluator.type == "tool_call_sequence"
    assert evaluator.options()["must_call"] == ["read_file", "write_file"]
    assert evaluator.options()["order"] == ["read_file", "write_file"]
    assert "ord-a1-preserve" in bridge.skipped_assertions

    regex_specs = [spec for spec in bridge.case.evaluators if spec.type == "regex_match"]
    assert regex_specs
    assert all(spec.options()["target"] == "output" for spec in regex_specs)


def test_bridge_maps_call_absent_and_json_parse() -> None:
    cases = {case.case_id: case for case in load_golden_suite(GOLDEN_PATH)}
    abort = golden_bridge(cases["ar-0008"])
    sequence = next(spec for spec in abort.case.evaluators if spec.type == "tool_call_sequence")
    assert "write_file" in sequence.options().get("forbid", [])
    assert "golden:ord-a8-abort" in {
        spec.id for spec in abort.case.evaluators if spec.type == "regex_match"
    }

    schema_case = golden_bridge(cases["ar-0025"])
    assert any(spec.type == "json_schema_match" for spec in schema_case.case.evaluators)


def test_order_assertion_parser() -> None:
    assert _order_from_assertion("read_file < write_file") == ["read_file", "write_file"]
    assert _order_from_assertion(["a:x", "b"]) == ["a", "b"]
    assert _order_from_assertion("single") is None
    assert _order_from_assertion(42) is None
