"""Tool-call sequence assertions: required calls, forbidden calls, ordering."""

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


class ToolCallSequence(Evaluator):
    """Assert which tools must / must not be called and in which order.

    Options:
        must_call: tools that must appear at least once
        forbid: tools that must never be called
        order: a chain (or list of chains) that must appear in order
        case_sensitive: tool-name matching (default ``true``)
    """

    type = "tool_call_sequence"

    def __init__(self, spec: EvaluatorSpec, base_dir: Path) -> None:
        super().__init__(spec, base_dir)
        self.case_sensitive = bool(self.option("case_sensitive", True))
        self.must_call = self._names(self.option("must_call", []), "must_call")
        self.forbid = self._names(self.option("forbid", []), "forbid")
        self.orders = self._chains(self.option("order"))
        if not self.must_call and not self.forbid and not self.orders:
            raise EvaluatorConfigError(
                "tool_call_sequence: configure at least one of 'must_call', 'forbid' or 'order'"
            )

    def _norm(self, name: str) -> str:
        return name if self.case_sensitive else name.lower()

    def _names(self, raw: Any, key: str) -> list[str]:
        if raw is None:
            return []
        if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
            raise EvaluatorConfigError(f"tool_call_sequence: '{key}' must be a list of strings")
        return [self._norm(item) for item in raw]

    def _chains(self, raw: Any) -> list[list[str]]:
        if raw is None:
            return []
        if isinstance(raw, list) and all(isinstance(item, str) for item in raw):
            return [[self._norm(item) for item in raw]]
        if isinstance(raw, list) and all(
            isinstance(chain, list) and all(isinstance(item, str) for item in chain)
            for chain in raw
        ):
            return [[self._norm(item) for item in chain] for chain in raw]
        raise EvaluatorConfigError(
            "tool_call_sequence: 'order' must be a list of tool names or a list of chains"
        )

    def evaluate(self, run: AgentRun) -> EvalResult:
        observed = [self._norm(name) for name in run.tool_names]
        checks: list[CheckResult] = []

        for tool in self.must_call:
            passed = tool in observed
            checks.append(
                CheckResult(
                    name=f"must_call:{tool}",
                    passed=passed,
                    message=(
                        f"{tool!r} was called"
                        if passed
                        else f"required tool {tool!r} was not called"
                    ),
                    details={"observed_tools": run.tool_names},
                )
            )

        for tool in self.forbid:
            hit = tool in observed
            checks.append(
                CheckResult(
                    name=f"forbid:{tool}",
                    passed=not hit,
                    message=(
                        f"forbidden tool {tool!r} was called" if hit else f"{tool!r} not called"
                    ),
                    details={"observed_tools": run.tool_names},
                )
            )

        for index, chain in enumerate(self.orders):
            checks.append(self._check_order(chain, observed, index))

        return EvalResult.from_checks(self.type, self.evaluator_id, checks)

    @staticmethod
    def _check_order(chain: list[str], observed: list[str], index: int) -> CheckResult:
        cursor = 0
        missing: str | None = None
        for tool in chain:
            try:
                cursor = observed.index(tool, cursor) + 1
            except ValueError:
                missing = tool
                break
        passed = missing is None
        if passed:
            message = f"order satisfied: {' -> '.join(chain)}"
        else:
            message = f"tool {missing!r} is missing or out of order (expected {' -> '.join(chain)})"
        return CheckResult(
            name=f"order:{index}",
            passed=passed,
            message=message,
            details={"chain": chain, "observed_tools": observed},
        )
