"""Baseline vs candidate regression runner."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from agent_replay.evaluators import build_evaluators
from agent_replay.evaluators.base import EvalResult, Evaluator
from agent_replay.models import AgentRun, RunStatus
from agent_replay.suite import (
    EvaluatorSpec,
    ResolvedCase,
    Suite,
    load_suite,
    resolve_cases,
)
from agent_replay.trace import load_run


class CaseStatus(StrEnum):
    """How a case changed from baseline to candidate."""

    regression = "regression"
    improvement = "improvement"
    unchanged_pass = "unchanged_pass"
    unchanged_fail = "unchanged_fail"
    error = "error"


class RunMetrics(BaseModel):
    """Cheap, reportable metrics for one run."""

    model_config = ConfigDict(extra="forbid")

    latency_ms: float
    cost_usd: float
    tokens: int
    tool_calls: int
    status: RunStatus


class RunEvaluation(BaseModel):
    """One side (baseline or candidate) of a case."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    agent: str
    variant: Literal["baseline", "candidate"]
    metrics: RunMetrics
    results: list[EvalResult]
    passed: bool
    score: float = Field(ge=0.0, le=1.0)
    tool_names: list[str]
    output: str | None = None


class CaseReport(BaseModel):
    """Comparison outcome for a single dataset case."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    description: str | None = None
    input: str | None = None
    status: CaseStatus
    baseline: RunEvaluation | None = None
    candidate: RunEvaluation | None = None
    regressed_evaluators: list[str] = Field(default_factory=list)
    improved_evaluators: list[str] = Field(default_factory=list)
    error: str | None = None


class Summary(BaseModel):
    """Aggregate counters and deltas for the whole suite."""

    model_config = ConfigDict(extra="forbid")

    total_cases: int
    passed: int
    failed: int
    regressions: int
    improvements: int
    unchanged_pass: int
    unchanged_fail: int
    errors: int
    baseline_pass_rate: float
    candidate_pass_rate: float
    avg_latency_ms: float | None = None
    avg_latency_delta_ms: float | None = None
    avg_cost_usd: float | None = None
    avg_cost_delta_usd: float | None = None


class ComparisonReport(BaseModel):
    """Full regression report, ready to serialize as JSON or HTML."""

    model_config = ConfigDict(extra="forbid")

    suite_name: str
    suite_path: str
    generated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    worker_count: int = 1
    evaluator_ids: list[str] = Field(default_factory=list)
    summary: Summary
    cases: list[CaseReport]

    @property
    def has_regressions(self) -> bool:
        """True when at least one case regressed."""
        return self.summary.regressions > 0

    @property
    def has_errors(self) -> bool:
        """True when at least one case could not be evaluated."""
        return self.summary.errors > 0


def evaluate_run(
    run: AgentRun,
    evaluators: list[Evaluator],
    variant: Literal["baseline", "candidate"],
) -> RunEvaluation:
    """Evaluate a single run with the given evaluator instances."""
    results = [evaluator.evaluate(run) for evaluator in evaluators]
    passed = run.status is RunStatus.success and all(result.passed for result in results)
    score = sum(result.score for result in results) / len(results) if results else 0.0
    usage = run.total_usage
    return RunEvaluation(
        run_id=run.run_id,
        agent=run.agent,
        variant=variant,
        metrics=RunMetrics(
            latency_ms=round(run.total_latency_ms, 2),
            cost_usd=round(run.total_cost_usd, 6),
            tokens=usage.total_tokens,
            tool_calls=len(run.tool_calls),
            status=run.status,
        ),
        results=results,
        passed=passed,
        score=round(score, 4),
        tool_names=run.tool_names,
        output=_truncate(run.final_output),
    )


def compare_runs(
    baseline: AgentRun,
    candidate: AgentRun,
    evaluators: list[Evaluator],
    *,
    case_id: str | None = None,
    description: str | None = None,
    input_text: str | None = None,
) -> CaseReport:
    """Evaluate and classify one baseline/candidate pair."""
    baseline_eval = evaluate_run(baseline, evaluators, "baseline")
    candidate_eval = evaluate_run(candidate, evaluators, "candidate")
    base_map = {result.evaluator_id: result.passed for result in baseline_eval.results}
    cand_map = {result.evaluator_id: result.passed for result in candidate_eval.results}
    regressed = [key for key, passed in base_map.items() if passed and cand_map.get(key) is False]
    improved = [key for key, passed in base_map.items() if not passed and cand_map.get(key) is True]
    return CaseReport(
        case_id=case_id or candidate.case_id or candidate.run_id,
        description=description,
        input=input_text if input_text is not None else candidate.input,
        status=_classify(baseline_eval.passed, candidate_eval.passed),
        baseline=baseline_eval,
        candidate=candidate_eval,
        regressed_evaluators=regressed,
        improved_evaluators=improved,
    )


def _classify(baseline_passed: bool, candidate_passed: bool) -> CaseStatus:
    if baseline_passed and not candidate_passed:
        return CaseStatus.regression
    if not baseline_passed and candidate_passed:
        return CaseStatus.improvement
    return CaseStatus.unchanged_pass if candidate_passed else CaseStatus.unchanged_fail


def _truncate(value: str | None, limit: int = 4000) -> str | None:
    if value is None or len(value) <= limit:
        return value
    return value[:limit] + f"\n... [truncated, {len(value)} chars total]"


def _evaluator_specs(suite: Suite, case_specs: list[EvaluatorSpec]) -> list[EvaluatorSpec]:
    return [*suite.evaluators, *case_specs]


def _run_resolved_case(resolved: ResolvedCase, suite: Suite, base_dir: Path) -> CaseReport:
    case = resolved.case
    evaluators = build_evaluators(_evaluator_specs(suite, case.evaluators), base_dir)
    try:
        baseline = load_run(resolved.baseline_path)
        candidate = load_run(resolved.candidate_path)
    except Exception as exc:
        return CaseReport(
            case_id=case.id,
            description=case.description,
            input=case.input,
            status=CaseStatus.error,
            error=f"{type(exc).__name__}: {exc}",
        )
    try:
        return compare_runs(
            baseline,
            candidate,
            evaluators,
            case_id=case.id,
            description=case.description,
            input_text=case.input,
        )
    except Exception as exc:
        return CaseReport(
            case_id=case.id,
            description=case.description,
            input=case.input,
            status=CaseStatus.error,
            error=f"{type(exc).__name__}: {exc}",
        )


def _build_summary(cases: list[CaseReport]) -> Summary:
    evaluated = [case for case in cases if case.status is not CaseStatus.error]
    baseline_passed = sum(1 for case in evaluated if case.baseline and case.baseline.passed)
    candidate_passed = sum(1 for case in evaluated if case.candidate and case.candidate.passed)
    latencies = [
        (case.baseline.metrics.latency_ms, case.candidate.metrics.latency_ms)
        for case in evaluated
        if case.baseline and case.candidate
    ]
    costs = [
        (case.baseline.metrics.cost_usd, case.candidate.metrics.cost_usd)
        for case in evaluated
        if case.baseline and case.candidate
    ]
    total = len(evaluated)
    return Summary(
        total_cases=len(cases),
        passed=candidate_passed,
        failed=total - candidate_passed,
        regressions=sum(1 for case in cases if case.status is CaseStatus.regression),
        improvements=sum(1 for case in cases if case.status is CaseStatus.improvement),
        unchanged_pass=sum(1 for case in cases if case.status is CaseStatus.unchanged_pass),
        unchanged_fail=sum(1 for case in cases if case.status is CaseStatus.unchanged_fail),
        errors=len(cases) - total,
        baseline_pass_rate=round(baseline_passed / total, 4) if total else 0.0,
        candidate_pass_rate=round(candidate_passed / total, 4) if total else 0.0,
        avg_latency_ms=round(sum(candidate for _, candidate in latencies) / len(latencies), 2)
        if latencies
        else None,
        avg_latency_delta_ms=round(
            sum(candidate - baseline for baseline, candidate in latencies) / len(latencies), 2
        )
        if latencies
        else None,
        avg_cost_usd=round(sum(candidate for _, candidate in costs) / len(costs), 6)
        if costs
        else None,
        avg_cost_delta_usd=round(
            sum(candidate - baseline for baseline, candidate in costs) / len(costs), 6
        )
        if costs
        else None,
    )


def compare_suite(
    suite: Suite,
    suite_path: str | Path,
    *,
    max_workers: int = 4,
) -> ComparisonReport:
    """Run every case in a suite concurrently and build a comparison report."""
    source = Path(suite_path)
    resolved_cases = resolve_cases(suite, source)
    base_dir = source.parent
    worker_count = max(1, min(max_workers, len(resolved_cases)))
    if worker_count == 1:
        cases = [_run_resolved_case(resolved, suite, base_dir) for resolved in resolved_cases]
    else:
        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            cases = list(
                executor.map(
                    lambda resolved: _run_resolved_case(resolved, suite, base_dir),
                    resolved_cases,
                )
            )
    evaluator_ids: list[str] = []
    for case in cases:
        for evaluation in (case.baseline, case.candidate):
            if evaluation is None:
                continue
            for result in evaluation.results:
                if result.evaluator_id not in evaluator_ids:
                    evaluator_ids.append(result.evaluator_id)
    return ComparisonReport(
        suite_name=suite.name,
        suite_path=str(source.resolve()),
        worker_count=worker_count,
        evaluator_ids=evaluator_ids,
        summary=_build_summary(cases),
        cases=cases,
    )


def run_suite_file(suite_path: str | Path, *, max_workers: int = 4) -> ComparisonReport:
    """Convenience wrapper: load a suite file and compare it."""
    suite = load_suite(suite_path)
    return compare_suite(suite, suite_path, max_workers=max_workers)
