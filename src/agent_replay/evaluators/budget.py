"""Latency / cost / token budget assertions."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agent_replay.evaluators.base import (
    CheckResult,
    EvalResult,
    Evaluator,
    EvaluatorConfigError,
)
from agent_replay.models import AgentRun
from agent_replay.suite import EvaluatorSpec


class BudgetGuard(Evaluator):
    """Fail when a run exceeds configured latency, cost or token budgets.

    Options:
        max_latency_ms: wall-clock latency ceiling
        max_cost_usd: USD cost ceiling
        max_tokens: total prompt + completion token ceiling
        max_tool_calls: tool-call count ceiling
    """

    type = "budget_guard"

    def __init__(self, spec: EvaluatorSpec, base_dir: Path) -> None:
        super().__init__(spec, base_dir)
        self.max_latency_ms = self._limit("max_latency_ms")
        self.max_cost_usd = self._limit("max_cost_usd")
        self.max_tokens = self._limit("max_tokens")
        self.max_tool_calls = self._limit("max_tool_calls")
        if all(
            limit is None
            for limit in (
                self.max_latency_ms,
                self.max_cost_usd,
                self.max_tokens,
                self.max_tool_calls,
            )
        ):
            raise EvaluatorConfigError(
                "budget_guard: configure at least one of max_latency_ms, max_cost_usd, "
                "max_tokens or max_tool_calls"
            )

    def _limit(self, key: str) -> float | None:
        raw: Any = self.option(key)
        if raw is None:
            return None
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise EvaluatorConfigError(f"budget_guard: {key!r} must be a number")
        if raw < 0:
            raise EvaluatorConfigError(f"budget_guard: {key!r} must be non-negative")
        return float(raw)

    def evaluate(self, run: AgentRun) -> EvalResult:
        usage = run.total_usage
        measurements: list[tuple[str, float, float | None, str]] = [
            ("latency_ms", run.total_latency_ms, self.max_latency_ms, "ms"),
            ("cost_usd", run.total_cost_usd, self.max_cost_usd, "USD"),
            ("tokens", float(usage.total_tokens), self.max_tokens, "tokens"),
            ("tool_calls", float(len(run.tool_calls)), self.max_tool_calls, "calls"),
        ]
        checks: list[CheckResult] = []
        for metric, actual, limit, unit in measurements:
            if limit is None:
                continue
            passed = actual <= limit
            checks.append(
                CheckResult(
                    name=f"max_{metric}",
                    passed=passed,
                    message=(
                        f"{metric} {actual:g}{unit} exceeds budget {limit:g}{unit}"
                        if not passed
                        else f"{metric} {actual:g}{unit} within budget {limit:g}{unit}"
                    ),
                    details={"actual": actual, "limit": limit, "run_id": run.run_id},
                )
            )
        return EvalResult.from_checks(self.type, self.evaluator_id, checks)
