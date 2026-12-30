"""Tests for baseline vs candidate comparison and the concurrent runner."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent_replay.evaluators import build_evaluators
from agent_replay.models import RunStatus
from agent_replay.runner import (
    CaseStatus,
    ComparisonReport,
    RunEvaluation,
    _build_summary,
    _evaluator_specs,
    _run_resolved_case,
    _truncate,
    compare_runs,
    compare_suite,
    evaluate_run,
    run_suite_file,
)
from agent_replay.suite import CaseSpec, EvaluatorSpec, Suite, SuiteError, load_suite

from .conftest import make_event, make_run


def _regex_evaluator(pattern: str = "good"):
    return build_evaluators([EvaluatorSpec(type="regex_match", pattern=pattern)], Path("."))[0]


def _run(run_id: str, output: str, status: RunStatus = RunStatus.success):
    return make_run(
        run_id,
        events=[make_event(run_id, 0, "final_answer", name="assistant", content=output)],
        output=output,
        status=status,
    )


def test_evaluate_run_metrics_and_score() -> None:
    run = make_run(
        "r",
        events=[
            make_event(
                "r",
                0,
                "tool_call",
                name="x",
                duration_ms=10,
                usage={"prompt_tokens": 2, "completion_tokens": 3, "cost_usd": 0.5},
            )
        ],
        output="good",
        duration_ms=20,
    )
    evaluation = evaluate_run(run, [_regex_evaluator()], "candidate")
    assert evaluation.passed is True
    assert evaluation.score == 1.0
    assert evaluation.metrics.latency_ms == 20
    assert evaluation.metrics.tokens == 5
    assert evaluation.metrics.tool_calls == 1
    assert evaluation.metrics.cost_usd == 0.5
    assert evaluation.output == "good"
    assert evaluation.variant == "candidate"


def test_evaluate_run_without_evaluators_and_failed_status() -> None:
    evaluation = evaluate_run(_run("r", "good"), [], "baseline")
    assert evaluation.passed is True
    assert evaluation.score == 0.0

    failed = evaluate_run(_run("r", "good", RunStatus.failed), [_regex_evaluator()], "candidate")
    assert failed.passed is False


def test_compare_runs_classifies_all_statuses() -> None:
    evaluator = _regex_evaluator()
    passing = _run("base", "good")
    failing = _run("cand", "bad")

    regression = compare_runs(passing, failing, [evaluator], case_id="c")
    assert regression.status is CaseStatus.regression
    assert regression.regressed_evaluators == ["regex_match"]
    assert regression.improved_evaluators == []

    improvement = compare_runs(failing, passing, [evaluator], case_id="c")
    assert improvement.status is CaseStatus.improvement
    assert improvement.improved_evaluators == ["regex_match"]

    unchanged_pass = compare_runs(passing, _run("cand", "good"), [evaluator], case_id="c")
    assert unchanged_pass.status is CaseStatus.unchanged_pass

    unchanged_fail = compare_runs(failing, _run("cand", "bad"), [evaluator], case_id="c")
    assert unchanged_fail.status is CaseStatus.unchanged_fail
    assert unchanged_fail.case_id == "c"
    assert unchanged_fail.input is None


def test_compare_runs_uses_run_metadata_when_case_fields_missing() -> None:
    evaluator = _regex_evaluator()
    baseline = _run("base", "good")
    candidate = _run("cand", "good")
    candidate.case_id = "from-run"
    candidate.input = "question"
    report = compare_runs(baseline, candidate, [evaluator])
    assert report.case_id == "from-run"
    assert report.input == "question"


def test_build_summary_handles_errors_and_empty_input() -> None:
    assert _build_summary([]).total_cases == 0
    assert _build_summary([]).candidate_pass_rate == 0.0

    evaluator = _regex_evaluator()
    case = compare_runs(_run("b", "good"), _run("c", "good"), [evaluator], case_id="ok")
    error = compare_runs(_run("b", "bad"), _run("c", "bad"), [evaluator], case_id="err")
    error.status = CaseStatus.error
    error.baseline = None
    error.candidate = None
    summary = _build_summary([case, error])
    assert summary.total_cases == 2
    assert summary.errors == 1
    assert summary.passed == 1
    assert summary.candidate_pass_rate == 1.0


def test_truncate_and_evaluator_specs() -> None:
    assert _truncate(None) is None
    assert _truncate("short") == "short"
    long = "x" * 5000
    truncated = _truncate(long)
    assert truncated is not None
    assert truncated.endswith("chars total]")
    assert len(truncated) < len(long)

    suite = Suite(
        cases=[CaseSpec(id="a")],
        evaluators=[EvaluatorSpec(type="budget_guard", max_tokens=1)],
    )
    case_spec = EvaluatorSpec(type="regex_match", pattern="x")
    assert len(_evaluator_specs(suite, [case_spec])) == 2


def test_run_resolved_case_reports_trace_errors(tmp_path: Path) -> None:
    case = CaseSpec(id="broken")
    suite = Suite(cases=[case], evaluators=[EvaluatorSpec(type="budget_guard", max_tokens=1)])
    resolved = type(
        "Resolved",
        (),
        {
            "case": case,
            "baseline_path": tmp_path / "missing-base.jsonl",
            "candidate_path": tmp_path / "missing-cand.jsonl",
        },
    )()
    report = _run_resolved_case(resolved, suite, tmp_path)  # type: ignore[arg-type]
    assert report.status is CaseStatus.error
    assert "TraceFormatError" in (report.error or "")
    assert report.baseline is None


def test_compare_suite_concurrent_and_sequential(sample_suite_path: Path) -> None:
    suite = load_suite(sample_suite_path)
    sequential = compare_suite(suite, sample_suite_path, max_workers=1)
    concurrent = compare_suite(suite, sample_suite_path, max_workers=4)
    assert sequential.worker_count == 1
    assert concurrent.worker_count == 3
    assert len(concurrent.cases) == 3
    assert concurrent.summary.candidate_pass_rate == 1.0
    assert concurrent.summary.regressions == 0
    assert concurrent.has_regressions is False
    assert concurrent.has_errors is False
    assert "budget_guard" in concurrent.evaluator_ids
    assert isinstance(concurrent, ComparisonReport)
    assert isinstance(concurrent.cases[0].candidate, RunEvaluation)


def test_run_suite_file(sample_suite_path: Path) -> None:
    report = run_suite_file(sample_suite_path, max_workers=2)
    assert report.suite_name == "agent-replay demo suite"
    assert report.suite_path.endswith("sample_suite.yaml")
    assert report.summary.total_cases == 3


def test_run_suite_file_missing_trace(tmp_path: Path) -> None:
    suite_path = tmp_path / "suite.yaml"
    suite_path.write_text(
        """
version: 1
name: broken
evaluators:
  - type: budget_guard
    max_tokens: 1
cases:
  - id: x
    baseline: missing.jsonl
    candidate: missing.jsonl
""",
        encoding="utf-8",
    )
    with pytest.raises(SuiteError, match="does not exist"):
        run_suite_file(suite_path)
