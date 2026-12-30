"""Tests for YAML suite loading and path resolution."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent_replay.suite import (
    CaseSpec,
    EvaluatorSpec,
    ResolvedCase,
    Suite,
    SuiteError,
    load_suite,
    resolve_cases,
)
from agent_replay.trace import dump_run

from .conftest import make_run


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def test_evaluator_spec_options_excludes_type_and_id() -> None:
    spec = EvaluatorSpec(type="budget_guard", id="b", max_latency_ms=10, extra="x")
    assert spec.options() == {"max_latency_ms": 10, "extra": "x"}


def test_suite_validates_version_duplicates_and_evaluators() -> None:
    with pytest.raises(Exception, match="unsupported suite version 2"):
        Suite(version=2, cases=[CaseSpec(id="a")])
    with pytest.raises(Exception, match="duplicate case ids"):
        Suite(cases=[CaseSpec(id="a"), CaseSpec(id="a")], evaluators=[EvaluatorSpec(type="x")])
    with pytest.raises(Exception, match="defines no evaluators"):
        Suite(cases=[CaseSpec(id="a")])


def test_load_suite_valid(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "suite.yaml",
        """
version: 1
name: demo
evaluators:
  - type: budget_guard
    max_tokens: 10
cases:
  - id: one
    baseline: one.base.jsonl
    candidate: one.cand.jsonl
""",
    )
    suite = load_suite(path)
    assert suite.name == "demo"
    assert suite.cases[0].id == "one"


def test_load_suite_errors(tmp_path: Path) -> None:
    with pytest.raises(SuiteError, match="does not exist"):
        load_suite(tmp_path / "missing.yaml")
    with pytest.raises(SuiteError, match="invalid YAML"):
        load_suite(_write(tmp_path / "bad.yaml", "a: ["))
    with pytest.raises(SuiteError, match="root must be a mapping"):
        load_suite(_write(tmp_path / "list.yaml", "- a\n- b\n"))
    with pytest.raises(SuiteError, match="invalid suite"):
        load_suite(_write(tmp_path / "schema.yaml", "version: 1\ncases: []\n"))


def _trace(path: Path, run_id: str) -> Path:
    return dump_run(make_run(run_id, events=[]), path)


def test_resolve_cases_explicit_and_directory_modes(tmp_path: Path) -> None:
    _trace(tmp_path / "one.base.jsonl", "one-base")
    _trace(tmp_path / "one.cand.jsonl", "one-cand")
    suite = Suite(
        cases=[
            CaseSpec(
                id="one",
                baseline="one.base.jsonl",
                candidate="one.cand.jsonl",
            )
        ],
        evaluators=[EvaluatorSpec(type="budget_guard", max_tokens=1)],
    )
    resolved = resolve_cases(suite, tmp_path / "suite.yaml")
    assert resolved[0].baseline_path == (tmp_path / "one.base.jsonl").resolve()
    assert resolved[0].candidate_path == (tmp_path / "one.cand.jsonl").resolve()

    suite_dir = Suite(
        baseline_dir="base",
        candidate_dir="cand",
        cases=[CaseSpec(id="two")],
        evaluators=[EvaluatorSpec(type="budget_guard", max_tokens=1)],
    )
    (tmp_path / "base").mkdir()
    (tmp_path / "cand").mkdir()
    _trace(tmp_path / "base" / "two.jsonl", "b")
    _trace(tmp_path / "cand" / "two.jsonl", "c")
    resolved = resolve_cases(suite_dir, tmp_path / "suite.yaml")
    assert resolved[0].baseline_path.name == "two.jsonl"
    assert resolved[0].candidate_path.parent.name == "cand"


def test_resolve_cases_reports_missing_paths(tmp_path: Path) -> None:
    suite = Suite(
        cases=[CaseSpec(id="x")],
        evaluators=[EvaluatorSpec(type="budget_guard", max_tokens=1)],
    )
    with pytest.raises(SuiteError, match="has no baseline trace"):
        resolve_cases(suite, tmp_path / "suite.yaml")
    suite = Suite(
        cases=[CaseSpec(id="x", baseline="x.jsonl")],
        evaluators=[EvaluatorSpec(type="budget_guard", max_tokens=1)],
    )
    with pytest.raises(SuiteError, match="has no candidate trace"):
        resolve_cases(suite, tmp_path / "suite.yaml")


def test_resolve_cases_missing_file_and_check_paths_toggle(tmp_path: Path) -> None:
    suite = Suite(
        cases=[CaseSpec(id="x", baseline="missing.jsonl", candidate="missing.jsonl")],
        evaluators=[EvaluatorSpec(type="budget_guard", max_tokens=1)],
    )
    with pytest.raises(SuiteError, match="does not exist"):
        resolve_cases(suite, tmp_path / "suite.yaml")
    resolved = resolve_cases(suite, tmp_path / "suite.yaml", check_paths=False)
    assert isinstance(resolved[0], ResolvedCase)
    assert resolved[0].baseline_path.name == "missing.jsonl"
