"""Structural matching: JSON Schema and regular expressions."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from agent_replay.evaluators.base import (
    CheckResult,
    EvalResult,
    Evaluator,
    EvaluatorConfigError,
)
from agent_replay.evaluators.targets import TargetError, as_text, parse_json_value, resolve_target
from agent_replay.models import AgentRun
from agent_replay.suite import EvaluatorSpec

_REGEX_FLAGS = {
    "IGNORECASE": re.IGNORECASE,
    "I": re.IGNORECASE,
    "MULTILINE": re.MULTILINE,
    "M": re.MULTILINE,
    "DOTALL": re.DOTALL,
    "S": re.DOTALL,
}


class JSONSchemaMatch(Evaluator):
    """Validate a run value against a JSON Schema (draft 2020-12).

    The target value may already be structured (e.g. a tool result) or be a JSON
    string, optionally wrapped in a Markdown code fence.
    """

    type = "json_schema_match"

    def __init__(self, spec: EvaluatorSpec, base_dir: Path) -> None:
        super().__init__(spec, base_dir)
        schema = self.require_option("schema")
        if not isinstance(schema, dict):
            raise EvaluatorConfigError("json_schema_match: 'schema' must be a mapping")
        try:
            Draft202012Validator.check_schema(schema)
        except SchemaError as exc:
            raise EvaluatorConfigError(
                f"json_schema_match: invalid JSON Schema: {exc.message}"
            ) from exc
        self.schema: dict[str, Any] = schema
        self.target = str(self.option("target", "output"))
        self._validator = Draft202012Validator(schema)

    def evaluate(self, run: AgentRun) -> EvalResult:
        try:
            value = resolve_target(run, self.target)
        except TargetError as exc:
            return self._fail(str(exc))
        if value is None:
            return self._fail(f"target {self.target!r} is empty")
        try:
            structured = parse_json_value(value)
        except json.JSONDecodeError as exc:
            return self._fail(f"target {self.target!r} is not valid JSON: {exc.msg}")
        errors = sorted(self._validator.iter_errors(structured), key=lambda error: list(error.path))
        checks = [
            CheckResult(
                name="json_schema",
                passed=not errors,
                message=(
                    "value matches the JSON Schema"
                    if not errors
                    else "; ".join(
                        f"{'/'.join(str(part) for part in error.path) or '$'}: {error.message}"
                        for error in errors[:5]
                    )
                ),
                details={
                    "target": self.target,
                    "errors": [
                        {
                            "path": list(error.path),
                            "message": error.message,
                            "validator": error.validator,
                        }
                        for error in errors
                    ],
                },
            )
        ]
        return EvalResult.from_checks(self.type, self.evaluator_id, checks)

    def _fail(self, message: str) -> EvalResult:
        return EvalResult.from_checks(
            self.type,
            self.evaluator_id,
            [CheckResult(name="json_schema", passed=False, message=message)],
        )


class RegexMatch(Evaluator):
    """Assert that a run value matches (or does not match) a regex.

    Options:
        pattern: the regular expression (required)
        target: value to search (default ``output``)
        flags: list such as ``[IGNORECASE, MULTILINE]``
        negate: when true the assertion fails if the pattern *is* found
    """

    type = "regex_match"

    def __init__(self, spec: EvaluatorSpec, base_dir: Path) -> None:
        super().__init__(spec, base_dir)
        pattern = self.require_option("pattern")
        if not isinstance(pattern, str) or not pattern:
            raise EvaluatorConfigError("regex_match: 'pattern' must be a non-empty string")
        flags = 0
        raw_flags = self.option("flags", [])
        if not isinstance(raw_flags, list):
            raise EvaluatorConfigError("regex_match: 'flags' must be a list")
        for flag in raw_flags:
            key = str(flag).upper()
            if key not in _REGEX_FLAGS:
                raise EvaluatorConfigError(f"regex_match: unknown regex flag {flag!r}")
            flags |= _REGEX_FLAGS[key]
        try:
            self._regex = re.compile(pattern, flags)
        except re.error as exc:
            raise EvaluatorConfigError(f"regex_match: invalid pattern: {exc}") from exc
        self.pattern = pattern
        self.target = str(self.option("target", "output"))
        self.negate = bool(self.option("negate", False))

    def evaluate(self, run: AgentRun) -> EvalResult:
        try:
            value = resolve_target(run, self.target)
        except TargetError as exc:
            return EvalResult.from_checks(
                self.type,
                self.evaluator_id,
                [CheckResult(name="regex", passed=False, message=str(exc))],
            )
        text = as_text(value)
        match = self._regex.search(text)
        passed = match is None if self.negate else match is not None
        if self.negate:
            message = (
                f"pattern {self.pattern!r} unexpectedly matched"
                if match is not None
                else f"pattern {self.pattern!r} did not match"
            )
        else:
            message = (
                f"pattern {self.pattern!r} matched"
                if match is not None
                else f"pattern {self.pattern!r} did not match"
            )
        return EvalResult.from_checks(
            self.type,
            self.evaluator_id,
            [
                CheckResult(
                    name="regex",
                    passed=passed,
                    message=message,
                    details={
                        "pattern": self.pattern,
                        "target": self.target,
                        "matched": match.group(0)[:200] if match is not None else None,
                    },
                )
            ],
        )
