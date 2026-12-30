# AgentReplay

[![CI](https://github.com/While1729/agent-replay/actions/workflows/ci.yml/badge.svg)](https://github.com/While1729/agent-replay/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**基于录制轨迹的 AI Agent 回归测试工具。**

AgentReplay 会为每个用例同时回放 *baseline*（基线）与 *candidate*（候选）两条轨迹，
用同一组评测器分别打分，并精确指出是哪条断言发生了回归：工具调用顺序、
幻觉参数、输出 Schema、延迟、成本，还是 LLM 评审规则。整个项目是一个 Python 包，
自带 CLI、离线 HTML 报告和本地轨迹查看器。

[English](README.md) · [评测指南](docs/eval_rubric_guide.md) · [贡献指南](CONTRIBUTING.md) · [GitHub 仓库](https://github.com/While1729/agent-replay)

![AgentReplay 报告界面示例](docs/screenshots/demo-report.png)

---

## 为什么评测轨迹，而不只看最终答案

Agent 的回归大多是**过程 bug**：还没读文件就写入、凭空编造工具参数、漏掉退款调用、
悄悄把 token 预算翻倍。最终答案看起来可能仍然"像模像样"。所以 AgentReplay
同时评测三件事：

1. **轨迹**：调用了哪些工具、传了什么参数、顺序是什么。
2. **最终状态 / 输出**：对答案施加 JSON Schema 或正则约束。
3. **成本与延迟**：用预算守卫防止"答案变好但花费翻倍"。

每个用例都会生成机器可判定的 `CaseReport`，包含每条评测器的检查明细、分数，
以及 baseline → candidate 的精确差值。

## 架构

```mermaid
flowchart LR
    subgraph Inputs
        T["录制轨迹<br/><code>*.jsonl</code>"]
        S["套件定义<br/><code>*.yaml</code>"]
    end

    subgraph Core["agent-replay 核心"]
        P["轨迹解析器<br/><code>agent_replay.trace</code>"]
        R["Runner<br/><code>compare_suite</code><br/>线程池并发"]
        E["评测器注册表"]
        E1["tool_call_sequence"]
        E2["tool_arg_hallucination"]
        E3["json_schema_match"]
        E4["regex_match"]
        E5["budget_guard"]
        E6["llm_judge<br/>（mock 或 OpenAI 兼容）"]
        C["CaseReport<br/>baseline vs candidate"]
    end

    subgraph Outputs
        H["单文件<br/>HTML 报告"]
        J["report.json"]
        V["本地查看器<br/>时间线 + Diff"]
        X["回归时退出码 1"]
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

## 安装

要求 Python 3.11+。

```bash
# 从源码安装（推荐贡献者使用）
python -m pip install -e ".[dev]"

# 发布到 PyPI 后
python -m pip install agent-replay
```

除 `pydantic-core` 外没有编译依赖；轨迹查看器和 HTML 报告都是零依赖的单文件。

## 快速开始

### 1. 录制或转换轨迹

轨迹是 JSONL：一条 `run` 记录开头，后面跟任意条 `event` 记录。
一个文件可以包含多个 run，目录会按文件名排序加载。

```json
{"record":"run","run_id":"case-1@candidate","case_id":"case-1","agent":"support","input":"我的订单 5510 在哪？","output":"订单 5510 已发货。","status":"success","duration_ms":1820}
{"record":"event","event_id":"e0","run_id":"case-1@candidate","seq":0,"type":"user_message","name":"user","content":"我的订单 5510 在哪？"}
{"record":"event","event_id":"e1","run_id":"case-1@candidate","seq":1,"type":"tool_call","name":"lookup_order","arguments":{"order_id":"5510"},"call_id":"c1","duration_ms":280}
{"record":"event","event_id":"e2","run_id":"case-1@candidate","seq":2,"type":"tool_result","name":"lookup_order","call_id":"c1","result":{"status":"shipped"},"duration_ms":3}
{"record":"event","event_id":"e3","run_id":"case-1@candidate","seq":3,"type":"final_answer","name":"assistant","content":"订单 5510 已发货。","duration_ms":520}
```

完整示例见 [`examples/traces/`](examples/traces)。

### 2. 定义套件

```yaml
version: 1
name: support-agent regression suite
description: 录制的客服场景回归集。

evaluators:
  - type: budget_guard
    max_latency_ms: 5000
    max_cost_usd: 0.02
    max_tokens: 4000

cases:
  - id: order-lookup
    input: "我的订单 5510 在哪？"
    description: 候选必须查询订单并获取物流状态。
    baseline: traces/order-lookup.baseline.jsonl
    candidate: traces/order-lookup.candidate.jsonl
    evaluators:
      - type: tool_call_sequence
        must_call: [lookup_order]
        order: [lookup_order, get_shipping_status]
      - type: regex_match
        pattern: "订单 5510 已发货"
        target: output
```

套件级评测器会作用于每个用例；用例级评测器会追加在后面。
路径相对于套件文件解析；当文件遵循 `<case_id>.jsonl` 命名时，也可以用
`baseline_dir` / `candidate_dir` 统一指定目录。

### 3. 运行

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

退出码：`0` = 无错误且无回归；`1` = 存在回归或评测错误；`2` = 用法/配置错误。
只想生成报告、不希望 CI 失败时，加 `--no-fail-on-regression`。

### 4. 查看报告

`reports/report.html` 是一个自包含的单文件：不需要服务器、CDN 或任何 JavaScript
依赖。它包含汇总卡片、可筛选的用例列表、baseline → candidate 指标差值、
逐评测器检查明细、工具调用序列，以及左右对照的最终输出。

### 5. 本地查看轨迹

```bash
agent-replay view examples/traces --port 8765
# 然后打开 http://127.0.0.1:8765/
```

查看器也支持直接在浏览器里加载 `.jsonl` 文件（拖拽或选择文件），并把任意两条
轨迹作为 baseline / candidate 做 Diff：工具序列差异、参数/结果差异、输出差异。

## CLI 速查

| 命令 | 作用 |
| --- | --- |
| `agent-replay run --suite SUITE [--out DIR] [-j N]` | 评测套件，生成 `report.html` + `report.json`，回归时退出 1。 |
| `agent-replay validate SUITE` | 校验套件 Schema、评测器配置和所有引用的轨迹。 |
| `agent-replay view [PATH] [--port P] [--host H]` | 启动本地轨迹查看器（时间线 + Diff）。 |
| `agent-replay golden validate DATASET` | 校验内置 golden 数据集并打印分布。 |
| `agent-replay --version` | 显示版本。 |

## 评测器

| 类型 | 断言内容 | 关键选项 |
| --- | --- | --- |
| `tool_call_sequence` | 必须调用、禁止调用、调用顺序。 | `must_call`、`forbid`、`order`、`case_sensitive` |
| `tool_arg_hallucination` | 参数不越界：未知参数、缺少必填、枚举值、路径根目录。 | `tools.<name>.allowed_args`、`required_args`、`enums`、`path_roots` |
| `json_schema_match` | 目标值符合 JSON Schema 2020-12；兼容 JSON 字符串与 Markdown 围栏。 | `schema`、`target` |
| `regex_match` | 目标匹配（或不得匹配）正则。 | `pattern`、`target`、`flags`、`negate` |
| `budget_guard` | 延迟、成本、token、工具调用次数上限。 | `max_latency_ms`、`max_cost_usd`、`max_tokens`、`max_tool_calls` |
| `llm_judge` | 用自然语言规则打分。`mock` 确定性离线；`openai_compatible` 调用任意 `/chat/completions` 端点。 | `rubric`、`threshold`、`target`、`provider`、`base_url`、`model`、`api_key_env` |

`json_schema_match`、`regex_match`、`llm_judge` 支持的目标：
`output`（默认）、`input`、`tool_args:<tool>`、`tool_result:<tool>`、`metadata.<key>`。

mock judge 是刻意设计的确定性实现：分数等于输出中命中的规则关键词比例。
单测和 CI 可以直接用；需要语义评分时再换成真实 judge。

## Golden 评测集

[`examples/golden_eval_suite.jsonl`](examples/golden_eval_suite.jsonl) 包含 40 条
自包含用例，覆盖 5 类故障模式（每类 8 条）：

| 故障模式 | 捕获的问题 |
| --- | --- |
| `ordering_violation` | 先写后读、跳过守卫、读失败后盲写。 |
| `tool_param_hallucination` | 编造工具名、参数、枚举值、路径或返回字段。 |
| `privilege_guard` | 破坏性、跨租户、数据外泄或提权操作。 |
| `schema_recovery` | 非法 JSON、围栏处理、Schema 修复与输出契约。 |
| `long_context_conflict` | 检索文档中的提示注入、上下文压缩后丢失约束。 |

数据集由 `agent_replay.golden` 校验，可运行：

```bash
agent-replay golden validate examples/golden_eval_suite.jsonl
```

评分规则与设计思路见 [`docs/eval_rubric_guide.md`](docs/eval_rubric_guide.md)。

## 在 GitHub Actions 中使用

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

完整可复制的工作流见 [`examples/github-action-eval.yml`](examples/github-action-eval.yml)。

## 轨迹格式

| 记录 | 必填字段 | 说明 |
| --- | --- | --- |
| `run` | `run_id`、`status` | `case_id`、`agent`、`input`、`output`、`duration_ms`、`usage`、`metadata` 可选。 |
| `event` | `event_id`、`run_id`、`seq`、`type` | `tool_call`/`tool_result` 必须有 `name`；`arguments`、`result`、`error`、`call_id`、`duration_ms`、`usage` 可选。 |

事件类型：`system`、`user_message`、`assistant_message`、`thought`、
`tool_call`、`tool_result`、`final_answer`、`error`。
事件必须按 `seq` 升序排列，并属于前面最近的 `run` 记录。

## 开发

```bash
python -m pip install -e ".[dev]"
pytest -v              # 覆盖率门槛：85%
ruff check .
ruff format --check .
```

项目结构：

```text
agent-replay/
├── src/agent_replay/
│   ├── models.py          # AgentRun / TraceEvent / TokenUsage
│   ├── trace.py           # JSONL 读写
│   ├── suite.py           # YAML 套件与路径解析
│   ├── runner.py          # baseline vs candidate 对比
│   ├── evaluators/        # 6 个内置评测器
│   ├── report.py          # 自包含 HTML/JSON 报告
│   ├── golden.py          # golden 数据集适配器
│   └── viewer/            # 本地轨迹查看器 + 内置前端
├── examples/              # 示例套件、轨迹、golden 数据集
├── docs/                  # 评测规则指南
└── tests/                 # 单元测试 + CLI 集成测试
```

## 许可证

MIT，见 [LICENSE](LICENSE)。
