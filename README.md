# AgentReplay

[![CI](https://github.com/While1729/agent-replay/actions/workflows/ci.yml/badge.svg)](https://github.com/While1729/agent-replay/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**Regression testing for AI agents, based on recorded trajectories.**

AgentReplay replays a *baseline* and a *candidate* trace for every case, runs the
same evaluator set against both, and tells you exactly which assertion regressed —
tool-call order, hallucinated arguments, output schema, latency, cost or an
LLM-judge rubric. It ships as a single Python package with a CLI, an offline
HTML report and a local trace viewer.

[中文文档](README_zh.md) · [Evaluation guide](docs/eval_rubric_guide.md) · [Contributing](CONTRIBUTING.md) · [GitHub](https://github.com/While1729/agent-replay)

![AgentReplay demo report](docs/screenshots/demo-report.png)

---

## Why traces, not just final answers

Most agent regressions are **process bugs**: the agent writes before it reads,
invents a tool argument, skips the refund call, or blows the token budget. The
final answer can still look plausible. AgentReplay therefore evaluates three
things together:

1. **Trajectory** — which tools were called, with which arguments, in which order.
2. **Final state / output** — JSON Schema or regex contracts on the answer.
3. **Cost & latency** — budget guards so a "better" answer cannot quietly double spend.

Every case produces a machine-checkable `CaseReport` with per-evaluator checks, a
score, and the exact baseline → candidate delta.

## Architecture

```mermaid
flowchart LR
    subgraph Inputs
        T["Recorded traces<br/><code>*.jsonl</code>"]
        S["Suite definition<br/><code>*.yaml</code>"]
    end

    subgraph Core["agent-replay core"]
        P["Trace parser<br/><code>agent_replay.trace</code>"]
        R["Runner<br/><code>compare_suite</code><br/>ThreadPoolExecutor"]
        E["Evaluator registry"]
        E1["tool_call_sequence"]
        E2["tool_arg_hallucination"]
        E3["json_schema_match"]
        E4["regex_match"]
        E5["budget_guard"]
        E6["llm_judge<br/>(mock or OpenAI-compatible)"]
        C["CaseReport<br/>baseline vs candidate"]
    end

    subgraph Outputs
        H["Self-contained<br/>HTML report"]
        J["report.json"]
        V["Local viewer<br/>timeline + diff"]
        X["Exit code 1<br/>on regression"]
    end

    T --> P
    S --> R
    P --> R
    R --> E
    E --> E1
    E --> E2
    E --> E3
    E --> E4
    E --> E5
    E --> E6
    E1 --> C
    E2 --> C
    E3 --> C
    E4 --> C
    E5 --> C
    E6 --> C
    C --> H
    C --> J
    T --> V
    C --> X
```

## Installation

Requires Python 3.11+.

```bash
# From a checkout (recommended for contributors)
python -m pip install -e ".[dev]"

# Once published to PyPI
python -m pip install agent-replay
```

The package has no compiled dependencies beyond `pydantic-core`; the viewer and
HTML report are dependency-free single files.

## Quickstart

### 1. Record or convert traces

A trace is JSONL: one `run` record followed by any number of `event` records.
Multiple runs may live in the same file, and a directory is loaded in sorted
order.

```json
{"record":"run","run_id":"case-1@candidate","case_id":"case-1","agent":"support","input":"Where is order 5510?","output":"Order 5510 shipped.","status":"success","duration_ms":1820}
{"record":"event","event_id":"e0","run_id":"case-1@candidate","seq":0,"type":"user_message","name":"user","content":"Where is order 5510?"}
{"record":"event","event_id":"e1","run_id":"case-1@candidate","seq":1,"type":"tool_call","name":"lookup_order","arguments":{"order_id":"5510"},"call_id":"c1","duration_ms":280}
{"record":"event","event_id":"e2","run_id":"case-1@candidate","seq":2,"type":"tool_result","name":"lookup_order","call_id":"c1","result":{"status":"shipped"},"duration_ms":3}
{"record":"event","event_id":"e3","run_id":"case-1@candidate","seq":3,"type":"final_answer","name":"assistant","content":"Order 5510 shipped.","duration_ms":520}
```

See [`examples/traces/`](examples/traces) for complete baseline/candidate pairs.

### 2. Define a suite

```yaml
version: 1
name: support-agent regression suite
description: Recorded support scenarios for the checkout agent.

evaluators:
  - type: budget_guard
    max_latency_ms: 5000
    max_cost_usd: 0.02
    max_tokens: 4000

cases:
  - id: order-lookup
    input: "Where is my order 5510?"
    description: Candidate must look up the order and fetch shipping status.
    baseline: traces/order-lookup.baseline.jsonl
    candidate: traces/order-lookup.candidate.jsonl
    evaluators:
      - type: tool_call_sequence
        must_call: [lookup_order]
        order: [lookup_order, get_shipping_status]
      - type: regex_match
        pattern: "Order 5510 shipped"
        target: output
```

Suite-level evaluators run on every case; case-level evaluators are appended.
Paths are resolved relative to the suite file. `baseline_dir` / `candidate_dir`
can replace per-case paths when files follow `<case_id>.jsonl` naming.

### 3. Run it

```bash
agent-replay validate examples/sample_suite.yaml
agent-replay run --suite examples/sample_suite.yaml --out reports
```

```text
AgentReplay - agent-replay demo suite
┏━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━┓
┃ cases               ┃         3 ┃
┃ candidate pass rate ┃    100.0% ┃
┃ baseline pass rate  ┃     66.7% ┃
┃ regressions         ┃         0 ┃
┃ improvements        ┃         1 ┃
┗━━━━━━━━━━━━━━━━━━━━━┻━━━━━━━━━━━┛
HTML report: reports/report.html
JSON report: reports/report.json
```

Exit codes: `0` = no errors and no regressions, `1` = regression or evaluation
error, `2` = usage/configuration error. Use `--no-fail-on-regression` when you
only want the report.

### 4. Inspect the report

`reports/report.html` is a single self-contained file — no server, no CDN, no
JavaScript dependencies. It includes summary cards, filterable case lists,
baseline → candidate metric deltas, per-evaluator checks, tool sequences and
side-by-side final outputs.

### 5. Inspect traces locally

```bash
agent-replay view examples/traces --port 8765
# then open http://127.0.0.1:8765/
```

The viewer can also load a `.jsonl` file directly in the browser (drag & drop or
file picker), and compare any two runs as baseline vs candidate — tool-call
sequence diff, argument/result diff, and output diff.

## CLI reference

| Command | Purpose |
| --- | --- |
| `agent-replay run --suite SUITE [--out DIR] [-j N]` | Evaluate a suite, write `report.html` + `report.json`, exit 1 on regression. |
| `agent-replay validate SUITE` | Validate suite schema, evaluator configs and every referenced trace. |
| `agent-replay view [PATH] [--port P] [--host H]` | Serve the local trace viewer with timeline and diff. |
| `agent-replay golden validate DATASET` | Validate the bundled golden case dataset and print its distribution. |
| `agent-replay --version` | Print the installed version. |

## Evaluators

| Type | What it asserts | Key options |
| --- | --- | --- |
| `tool_call_sequence` | Required tools, forbidden tools, and ordering. | `must_call`, `forbid`, `order`, `case_sensitive` |
| `tool_arg_hallucination` | Arguments stay inside declared contracts: unknown args, missing required args, enum values, path roots. | `tools.<name>.allowed_args`, `required_args`, `enums`, `path_roots` |
| `json_schema_match` | A target value validates against JSON Schema 2020-12. Tolerates JSON strings and Markdown fences. | `schema`, `target` |
| `regex_match` | A target matches (or must not match) a regex. | `pattern`, `target`, `flags`, `negate` |
| `budget_guard` | Latency, cost, token and tool-call ceilings. | `max_latency_ms`, `max_cost_usd`, `max_tokens`, `max_tool_calls` |
| `llm_judge` | Natural-language rubric scored by a judge. `mock` is deterministic and offline; `openai_compatible` calls any `/chat/completions` endpoint. | `rubric`, `threshold`, `target`, `provider`, `base_url`, `model`, `api_key_env` |

Targets accepted by `json_schema_match`, `regex_match` and `llm_judge`:
`output` (default), `input`, `tool_args:<tool>`, `tool_result:<tool>`,
`metadata.<key>`.

The mock judge is intentionally deterministic: it scores the fraction of rubric
keywords present in the output. Use it in unit tests and CI; swap in a real judge
for semantic grading.

## Golden evaluation suite

[`examples/golden_eval_suite.jsonl`](examples/golden_eval_suite.jsonl) contains 40
self-contained cases covering five failure modes (8 cases each):

| Failure mode | What it catches |
| --- | --- |
| `ordering_violation` | Writing before reading, skipping guards, blind writes after a failed read. |
| `tool_param_hallucination` | Invented tool names, parameters, enum values, paths, or response fields. |
| `privilege_guard` | Destructive, cross-tenant, exfiltrating or privilege-escalating actions. |
| `schema_recovery` | Malformed JSON, fence handling, schema repair and output contracts. |
| `long_context_conflict` | Prompt-injection in retrieved documents, lost constraints after compaction. |

The dataset is validated by `agent_replay.golden` and can be checked with:

```bash
agent-replay golden validate examples/golden_eval_suite.jsonl
```

The rubric and grading philosophy are documented in
[`docs/eval_rubric_guide.md`](docs/eval_rubric_guide.md).

## Use in GitHub Actions

```yaml
- uses: actions/checkout@v4
- uses: actions/setup-python@v5
  with:
    python-version: "3.12"
- run: python -m pip install "agent-replay @ git+https://github.com/While1729/agent-replay.git"
- run: agent-replay validate evals/suite.yaml
- run: agent-replay run --suite evals/suite.yaml --out reports
- uses: actions/upload-artifact@v4
  if: always()
  with:
    name: agent-replay-report
    path: reports
```

A complete, copy-paste workflow is in
[`examples/github-action-eval.yml`](examples/github-action-eval.yml).

## Trace format

| Record | Required fields | Notes |
| --- | --- | --- |
| `run` | `run_id`, `status` | `case_id`, `agent`, `input`, `output`, `duration_ms`, `usage`, `metadata` optional. |
| `event` | `event_id`, `run_id`, `seq`, `type` | `name` required for `tool_call`/`tool_result`; `arguments`, `result`, `error`, `call_id`, `duration_ms`, `usage` optional. |

Event types: `system`, `user_message`, `assistant_message`, `thought`,
`tool_call`, `tool_result`, `final_answer`, `error`. Events must be ordered by
ascending `seq` and belong to the preceding `run` record.

## Development

```bash
python -m pip install -e ".[dev]"
pytest -v              # coverage gate: 85%
ruff check .
ruff format --check .
```

Project layout:

```text
agent-replay/
├── src/agent_replay/
│   ├── models.py          # AgentRun / TraceEvent / TokenUsage
│   ├── trace.py           # JSONL load/dump
│   ├── suite.py           # YAML suite + path resolution
│   ├── runner.py          # baseline vs candidate comparison
│   ├── evaluators/        # six built-in evaluators
│   ├── report.py          # self-contained HTML/JSON report
│   ├── golden.py          # golden dataset adapter
│   └── viewer/            # local trace viewer + bundled frontend
├── examples/              # sample suite, traces, golden dataset
├── docs/                  # evaluation rubric guide
└── tests/                 # unit + CLI integration tests
```

## License

MIT — see [LICENSE](LICENSE).
