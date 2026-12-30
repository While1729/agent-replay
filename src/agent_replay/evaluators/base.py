"""Evaluator primitives: results, checks and the base class."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field

from agent_replay.models import AgentRun
from agent_replay.suite import EvaluatorSpec


class EvaluatorConfigError(ValueError):
    """Raised when an evaluator declaration is invalid."""


class CheckResult(BaseModel):
    """A single pass/fail assertion inside an evaluator."""

    model_config = ConfigDict(extra="forbid")

    name: str
    passed: bool
    message: str = ""
    details: dict[str, Any] = Field(default_factory=dict)


class EvalResult(BaseModel):
    """Aggregated outcome of one evaluator against one run."""

    model_config = ConfigDict(extra="forbid")

    evaluator: str
    evaluator_id: str
    passed: bool
    score: float = Field(ge=0.0, le=1.0)
    message: str = ""
    checks: list[CheckResult] = Field(default_factory=list)

    @classmethod
    def from_checks(
        cls,
        evaluator: str,
        evaluator_id: str,
        checks: list[CheckResult],
        message: str = "",
    ) -> EvalResult:
        """Build a result whose score is the fraction of passing checks."""
        passed = all(check.passed for check in checks)
        score = (sum(1 for check in checks if check.passed) / len(checks)) if checks else 1.0
        if not message:
            failures = [check for check in checks if not check.passed]
            message = failures[0].message if failures else "all checks passed"
        return cls(
            evaluator=evaluator,
            evaluator_id=evaluator_id,
            passed=passed,
            score=round(score, 4),
            message=message,
            checks=checks,
        )


class Evaluator(ABC):
    """Base class for all evaluators."""

    type: ClassVar[str] = ""

    def __init__(self, spec: EvaluatorSpec, base_dir: Path) -> None:
        self.spec = spec
        self.base_dir = base_dir
        self.options = spec.options()

    @property
    def evaluator_id(self) -> str:
        """Stable identifier used in reports and diffing."""
        return self.spec.id or self.type

    def option(self, key: str, default: Any = None) -> Any:
        """Return an evaluator option."""
        return self.options.get(key, default)

    def require_option(self, key: str) -> Any:
        """Return a required option or raise a configuration error."""
        if key not in self.options:
            raise EvaluatorConfigError(f"{self.type}: missing required option {key!r}")
        return self.options[key]

    @abstractmethod
    def evaluate(self, run: AgentRun) -> EvalResult:
        """Evaluate one run and return the aggregated result."""
