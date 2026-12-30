"""Suite configuration: dataset cases plus the evaluators applied to them."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator


class SuiteError(ValueError):
    """Raised when a suite file is missing, malformed or references bad paths."""


class EvaluatorSpec(BaseModel):
    """One evaluator declaration.

    Unknown keys are allowed because each evaluator defines its own options::

        - type: budget_guard
          max_latency_ms: 8000
          max_cost_usd: 0.05
    """

    model_config = ConfigDict(extra="allow")

    type: str = Field(min_length=1)
    id: str | None = None

    def options(self) -> dict[str, Any]:
        """Evaluator-specific options (everything except ``type`` and ``id``)."""
        return dict(self.model_extra or {})


class CaseSpec(BaseModel):
    """A single dataset case with a recorded baseline and candidate trace."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    input: str | None = None
    description: str | None = None
    baseline: str | None = None
    candidate: str | None = None
    evaluators: list[EvaluatorSpec] = Field(default_factory=list)


class Suite(BaseModel):
    """A replay suite."""

    model_config = ConfigDict(extra="forbid")

    version: int = 1
    name: str = "agent-replay suite"
    description: str | None = None
    baseline_dir: str | None = None
    candidate_dir: str | None = None
    evaluators: list[EvaluatorSpec] = Field(default_factory=list)
    cases: list[CaseSpec] = Field(min_length=1)

    @model_validator(mode="after")
    def _validate(self) -> Self:
        if self.version != 1:
            raise ValueError(f"unsupported suite version {self.version}; expected 1")
        ids = [case.id for case in self.cases]
        duplicates = {case_id for case_id in ids if ids.count(case_id) > 1}
        if duplicates:
            raise ValueError(f"duplicate case ids: {', '.join(sorted(duplicates))}")
        if not self.evaluators and all(not case.evaluators for case in self.cases):
            raise ValueError("suite defines no evaluators (suite-level or per-case)")
        return self


class ResolvedCase(BaseModel):
    """A case whose trace paths have been resolved against the suite location."""

    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)

    case: CaseSpec
    baseline_path: Path
    candidate_path: Path


def load_suite(path: str | Path) -> Suite:
    """Load and validate a YAML suite definition."""
    suite_path = Path(path)
    if not suite_path.exists():
        raise SuiteError(f"suite file does not exist: {suite_path}")
    try:
        raw = yaml.safe_load(suite_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise SuiteError(f"invalid YAML in {suite_path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise SuiteError(f"{suite_path}: suite root must be a mapping")
    try:
        return Suite.model_validate(raw)
    except ValidationError as exc:
        raise SuiteError(f"{suite_path}: invalid suite:\n{exc}") from exc


def resolve_cases(
    suite: Suite, suite_path: str | Path, *, check_paths: bool = True
) -> list[ResolvedCase]:
    """Resolve every case's trace paths relative to the suite file."""
    source = Path(suite_path)
    base_dir = source.parent
    resolved: list[ResolvedCase] = []
    for case in suite.cases:
        baseline = case.baseline
        candidate = case.candidate
        if baseline is None and suite.baseline_dir is not None:
            baseline = f"{suite.baseline_dir.rstrip('/')}/{case.id}.jsonl"
        if candidate is None and suite.candidate_dir is not None:
            candidate = f"{suite.candidate_dir.rstrip('/')}/{case.id}.jsonl"
        if baseline is None:
            raise SuiteError(
                f"{source}: case {case.id!r} has no baseline trace"
                " (set case.baseline or suite.baseline_dir)"
            )
        if candidate is None:
            raise SuiteError(
                f"{source}: case {case.id!r} has no candidate trace"
                " (set case.candidate or suite.candidate_dir)"
            )
        baseline_path = Path(baseline)
        candidate_path = Path(candidate)
        if not baseline_path.is_absolute():
            baseline_path = base_dir / baseline_path
        if not candidate_path.is_absolute():
            candidate_path = base_dir / candidate_path
        baseline_path = baseline_path.resolve()
        candidate_path = candidate_path.resolve()
        if check_paths:
            for label, trace_path in (("baseline", baseline_path), ("candidate", candidate_path)):
                if not trace_path.exists():
                    raise SuiteError(
                        f"{source}: case {case.id!r} {label} trace does not exist: {trace_path}"
                    )
        resolved.append(
            ResolvedCase(
                case=case,
                baseline_path=baseline_path,
                candidate_path=candidate_path,
            )
        )
    return resolved
