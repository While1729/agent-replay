# Contributing to AgentReplay

Thanks for your interest in improving AgentReplay. This document covers the
local setup, the test/lint gates, and the two most common contributions: adding
an evaluator and adding a golden case.

## Development setup

```bash
git clone https://github.com/agent-replay/agent-replay.git
cd agent-replay
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
python -m pip install -e ".[dev]"
```

Requirements: Python 3.11+. The project uses `pydantic` 2, `typer`, `PyYAML`,
`rich` and `jsonschema`; dev tooling is `pytest`, `pytest-cov`, `ruff` and `mypy`.

## Quality gates

Run these before opening a pull request:

```bash
pytest -v                 # includes the 85% coverage gate
ruff check .
ruff format --check .
```

`pytest` is configured with `--cov=agent_replay --cov-fail-under=85`, so a green
test run also means the coverage floor is met. If you add a branch that cannot be
tested (for example an interactive Ctrl+C handler), mark it with
`# pragma: no cover` and explain why in the PR.

CI runs the same checks on Python 3.11, 3.12 and 3.13, plus a smoke job that
executes the sample suite and uploads the generated report.

## Project map

| Path | Responsibility |
| --- | --- |
| `src/agent_replay/models.py` | Pydantic models: `AgentRun`, `TraceEvent`, `ToolCall`, `TokenUsage`. |
| `src/agent_replay/trace.py` | JSONL parsing and serialization. |
| `src/agent_replay/suite.py` | YAML suite schema and trace path resolution. |
| `src/agent_replay/runner.py` | Baseline/candidate evaluation, concurrency, summary. |
| `src/agent_replay/evaluators/` | Evaluator registry and the six built-in evaluators. |
| `src/agent_replay/report.py` | Self-contained HTML/JSON report rendering. |
| `src/agent_replay/golden.py` | Golden dataset models and trace-suite adapter. |
| `src/agent_replay/viewer/` | Local HTTP server and bundled frontend. |
| `tests/` | Unit and CLI integration tests. |
| `examples/` | Sample suite, traces and golden dataset. |
| `docs/` | Evaluation rubric guide. |

## Adding an evaluator

1. Create `src/agent_replay/evaluators/<name>.py` with a class that subclasses
   `Evaluator`, sets a unique `type` string, validates its options in `__init__`
   (raise `EvaluatorConfigError` on bad input) and implements
   `evaluate(run) -> EvalResult`.
2. Return one or more `CheckResult` objects and build the result with
   `EvalResult.from_checks(...)` so scores stay consistent.
3. Register the class in `EVALUATOR_TYPES` in
   `src/agent_replay/evaluators/__init__.py` and add it to `__all__`.
4. Add unit tests in `tests/test_evaluators.py` covering the pass case, the fail
   case and every configuration error.
5. Document the options in `README.md` and `README_zh.md`.

Evaluator IDs default to the `type`; when the same type is configured twice
without an explicit `id`, the registry suffixes `#1`, `#2`, ... so report diffing
remains unambiguous.

## Adding a golden case

The golden dataset is `examples/golden_eval_suite.jsonl`, one self-contained JSON
object per line. Each case must validate against `agent_replay.golden.GoldenCase`.

Checklist:

- `case_id` is unique and follows `ar-XXXX`.
- `failure_mode` is one of the five documented modes.
- `given` contains the system prompt, user instruction, tool catalog, initial
  state, context documents and scripted tool responses needed to reproduce the
  scenario without external fixtures.
- `expected.required_tool_sequence`, `forbidden_actions`, `final_state_contains`,
  `must_output` / `must_not_output` and `assertions` describe the pass conditions.
- `grader.checks` weights sum to `weight_sum` (normally `1.0`), and
  `pass_threshold` is between 0 and 1.
- `rubric_ref` points at the matching anchor in
  `docs/eval_rubric_guide.md`.

Validate the whole dataset with:

```bash
agent-replay golden validate examples/golden_eval_suite.jsonl
```

## Adding a trace example

Traces live in `examples/traces/<case>.{baseline,candidate}.jsonl`. Keep each
run self-contained (one `run` record plus its events), keep `seq` ascending, and
make sure `tool_result` records reference the preceding `tool_call` through
`call_id`. If you add a case, wire it into `examples/sample_suite.yaml` and run:

```bash
agent-replay validate examples/sample_suite.yaml
agent-replay run --suite examples/sample_suite.yaml --out reports
```

## Pull request checklist

- [ ] Tests pass locally (`pytest -v`).
- [ ] Lint and format pass (`ruff check .`, `ruff format --check .`).
- [ ] New behavior has tests; coverage stays at or above 85%.
- [ ] Documentation updated for user-facing changes (both READMEs when relevant).
- [ ] Example suite still validates and runs.
- [ ] Commit messages explain the *why*, not just the *what*.

## Reporting bugs

Open an issue with:

- AgentReplay version (`agent-replay --version`) and Python version.
- The suite YAML and a minimal trace that reproduces the problem (redact secrets).
- The command you ran and the full traceback or report excerpt.
- Whether the behavior is a regression from a previous release.

## License

By contributing, you agree that your contributions will be licensed under the
MIT License in the root of this repository.
