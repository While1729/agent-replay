"""Self-contained interactive HTML report rendering."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from agent_replay.runner import ComparisonReport


@dataclass(frozen=True)
class ReportPaths:
    """Where a report was written."""

    html: Path
    json: Path


def render_json(report: ComparisonReport) -> str:
    """Serialize the report as pretty JSON."""
    return json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False)


def render_html(report: ComparisonReport) -> str:
    """Render a single-file, dependency-free interactive HTML report."""
    payload = json.dumps(report.model_dump(mode="json"), ensure_ascii=False)
    payload = (
        payload.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    )
    return _TEMPLATE.replace("__REPORT_DATA__", payload)


def write_report(
    report: ComparisonReport,
    out_dir: str | Path,
    *,
    html_name: str = "report.html",
    json_name: str = "report.json",
) -> ReportPaths:
    """Write ``report.html`` and ``report.json`` into ``out_dir``."""
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    html_path = target / html_name
    json_path = target / json_name
    html_path.write_text(render_html(report), encoding="utf-8")
    json_path.write_text(render_json(report) + "\n", encoding="utf-8")
    return ReportPaths(html=html_path, json=json_path)


_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AgentReplay report</title>
<style>
  :root {
    color-scheme: dark;
    --bg: #0b0e14;
    --panel: #121722;
    --panel-2: #171d2b;
    --line: #232b3b;
    --text: #e6e9f2;
    --muted: #97a1b6;
    --accent: #7c9cff;
    --violet: #b388ff;
    --good: #2fd18c;
    --bad: #ff6b81;
    --warn: #ffc857;
    --err: #ff8fab;
    --radius: 14px;
    --mono: "SFMono-Regular", Consolas, "Liberation Mono", Menlo, monospace;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    background:
      radial-gradient(1100px 600px at 12% -10%, rgba(124,156,255,.16), transparent 60%),
      radial-gradient(900px 500px at 100% 0%, rgba(179,136,255,.12), transparent 55%),
      var(--bg);
    color: var(--text);
    font: 14px/1.55 -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC",
      "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
    min-height: 100vh;
  }
  a { color: var(--accent); }
  header.top {
    display: flex; align-items: center; justify-content: space-between; gap: 24px;
    padding: 26px 34px 18px;
  }
  .brand { display: flex; align-items: center; gap: 14px; }
  .mark {
    width: 42px; height: 42px; border-radius: 12px; display: grid; place-items: center;
    background: linear-gradient(135deg, #5b7cfa, #b388ff); font-weight: 800;
    letter-spacing: -.5px; box-shadow: 0 8px 30px rgba(124,156,255,.35);
  }
  .brand h1 { margin: 0; font-size: 19px; letter-spacing: -.2px; }
  .brand p { margin: 1px 0 0; color: var(--muted); font-size: 12px; }
  .top .meta { text-align: right; color: var(--muted); font-size: 12px; }
  .top .meta strong { color: var(--text); font-weight: 600; display: block; font-size: 13px; }
  main { padding: 0 34px 40px; max-width: 1440px; margin: 0 auto; }
  .cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(158px, 1fr)); gap: 12px; }
  .card {
    background: linear-gradient(180deg, rgba(255,255,255,.035), rgba(255,255,255,.015));
    border: 1px solid var(--line); border-radius: var(--radius); padding: 14px 16px;
  }
  .card .label { color: var(--muted); font-size: 11.5px; text-transform: uppercase; letter-spacing: .7px; }
  .card .value { font-size: 25px; font-weight: 650; margin-top: 6px; letter-spacing: -.5px; }
  .card .hint { color: var(--muted); font-size: 11.5px; margin-top: 2px; }
  .value.good { color: var(--good); } .value.bad { color: var(--bad); }
  .value.warn { color: var(--warn); } .value.accent { color: var(--accent); }
  .toolbar { display: flex; align-items: center; gap: 12px; margin: 22px 0 12px; flex-wrap: wrap; }
  .filters { display: flex; gap: 6px; flex-wrap: wrap; }
  .filter {
    background: var(--panel); border: 1px solid var(--line); color: var(--muted);
    padding: 7px 12px; border-radius: 999px; cursor: pointer; font-size: 12.5px;
  }
  .filter:hover { color: var(--text); border-color: #35405a; }
  .filter.active { color: #0b0e14; background: var(--accent); border-color: var(--accent); font-weight: 650; }
  .filter .n { opacity: .75; margin-left: 5px; }
  .search {
    flex: 1; min-width: 200px; background: var(--panel); border: 1px solid var(--line);
    border-radius: 10px; padding: 9px 12px; color: var(--text); outline: none; font-size: 13px;
  }
  .search:focus { border-color: #3d4f78; box-shadow: 0 0 0 3px rgba(124,156,255,.12); }
  .ghost {
    background: transparent; border: 1px solid var(--line); color: var(--muted);
    border-radius: 10px; padding: 9px 12px; cursor: pointer; font-size: 12.5px;
  }
  .ghost:hover { color: var(--text); border-color: #35405a; }
  .layout { display: grid; grid-template-columns: minmax(280px, 380px) 1fr; gap: 16px; align-items: start; }
  .case-list {
    background: var(--panel); border: 1px solid var(--line); border-radius: var(--radius);
    overflow: hidden; max-height: calc(100vh - 260px); overflow-y: auto; position: sticky; top: 16px;
  }
  .case-row {
    display: grid; grid-template-columns: 10px 1fr auto; gap: 10px; align-items: center;
    padding: 12px 14px; border-bottom: 1px solid rgba(35,43,59,.7); cursor: pointer;
  }
  .case-row:last-child { border-bottom: 0; }
  .case-row:hover { background: var(--panel-2); }
  .case-row.selected { background: linear-gradient(90deg, rgba(124,156,255,.14), rgba(124,156,255,.03)); }
  .dot { width: 9px; height: 9px; border-radius: 50%; }
  .dot.regression, .dot.unchanged_fail { background: var(--bad); box-shadow: 0 0 10px rgba(255,107,129,.5); }
  .dot.improvement, .dot.unchanged_pass { background: var(--good); box-shadow: 0 0 10px rgba(47,209,140,.4); }
  .dot.error { background: var(--err); }
  .case-row .id { font-weight: 600; font-size: 13px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .case-row .sub { color: var(--muted); font-size: 11.5px; margin-top: 2px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .badge {
    display: inline-flex; align-items: center; gap: 5px; padding: 3px 9px; border-radius: 999px;
    font-size: 11px; font-weight: 650; letter-spacing: .2px; white-space: nowrap;
  }
  .badge.regression { color: #ffb3bf; background: rgba(255,107,129,.14); border: 1px solid rgba(255,107,129,.3); }
  .badge.improvement { color: #8ef0c4; background: rgba(47,209,140,.12); border: 1px solid rgba(47,209,140,.28); }
  .badge.unchanged_pass { color: #9ad9bd; background: rgba(47,209,140,.08); border: 1px solid rgba(47,209,140,.18); }
  .badge.unchanged_fail { color: #ffc9d2; background: rgba(255,107,129,.09); border: 1px solid rgba(255,107,129,.2); }
  .badge.error { color: #ffc2d8; background: rgba(255,143,171,.1); border: 1px solid rgba(255,143,171,.25); }
  .card { background: var(--panel); border: 1px solid var(--line); border-radius: var(--radius); }
  .detail { display: flex; flex-direction: column; gap: 14px; min-width: 0; }
  .detail-head { padding: 18px 20px; }
  .detail-head .row1 { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
  .detail-head h2 { margin: 0; font-size: 20px; letter-spacing: -.3px; }
  .detail-head .desc { color: var(--muted); font-size: 12.5px; margin-top: 4px; }
  .io { margin-top: 14px; display: grid; gap: 10px; }
  .io .box { background: var(--bg); border: 1px solid var(--line); border-radius: 10px; padding: 10px 12px; }
  .io .k { color: var(--muted); font-size: 11px; text-transform: uppercase; letter-spacing: .6px; }
  .io .v { font-family: var(--mono); font-size: 12.5px; white-space: pre-wrap; word-break: break-word; margin-top: 5px; }
  .section { padding: 16px 20px; }
  .section h3 { margin: 0 0 12px; font-size: 13px; text-transform: uppercase; letter-spacing: .8px; color: var(--muted); }
  .metrics { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; }
  .metric { background: var(--bg); border: 1px solid var(--line); border-radius: 10px; padding: 10px 12px; }
  .metric .m-label { color: var(--muted); font-size: 11px; }
  .metric .m-values { display: flex; align-items: baseline; gap: 8px; margin-top: 5px; flex-wrap: wrap; }
  .metric .b { color: var(--muted); font-size: 13px; text-decoration: line-through; text-decoration-color: rgba(151,161,182,.4); }
  .metric .c { font-size: 17px; font-weight: 650; }
  .metric .d { font-size: 11.5px; font-family: var(--mono); }
  .delta.up { color: var(--bad); } .delta.down { color: var(--good); } .delta.flat { color: var(--muted); }
  .eval-row { border-top: 1px solid var(--line); padding: 11px 0; }
  .eval-row:first-of-type { border-top: 0; }
  .eval-line { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
  .eval-name { font-family: var(--mono); font-size: 12.5px; font-weight: 600; }
  .pill { font-size: 11px; padding: 2px 8px; border-radius: 999px; border: 1px solid transparent; }
  .pill.pass { color: #a4f0cf; background: rgba(47,209,140,.12); border-color: rgba(47,209,140,.25); }
  .pill.fail { color: #ffb6c2; background: rgba(255,107,129,.12); border-color: rgba(255,107,129,.28); }
  .pill.gap { color: var(--muted); background: rgba(151,161,182,.08); border-color: var(--line); }
  .eval-msg { color: var(--muted); font-size: 12px; margin-top: 4px; }
  details.checks { margin-top: 6px; }
  details.checks summary { color: var(--accent); cursor: pointer; font-size: 12px; }
  .check { margin-top: 7px; padding-left: 12px; border-left: 2px solid var(--line); }
  .check.fail { border-left-color: var(--bad); }
  .check.pass { border-left-color: rgba(47,209,140,.4); }
  .check .c-name { font-family: var(--mono); font-size: 12px; }
  .check .c-msg { color: var(--muted); font-size: 12px; }
  pre {
    background: var(--bg); border: 1px solid var(--line); border-radius: 10px;
    padding: 11px 13px; overflow: auto; max-height: 280px; margin: 8px 0 0;
    font-family: var(--mono); font-size: 12px; line-height: 1.5; color: #c8d0e2;
  }
  .tools { display: flex; gap: 7px; flex-wrap: wrap; }
  .tool {
    font-family: var(--mono); font-size: 12px; padding: 4px 9px; border-radius: 8px;
    background: rgba(124,156,255,.1); border: 1px solid rgba(124,156,255,.22); color: #c0cdff;
  }
  .tool.arrow { background: transparent; border: 0; color: var(--muted); padding: 4px 0; }
  .empty { padding: 60px 20px; text-align: center; color: var(--muted); }
  .error-box { padding: 14px 16px; border: 1px solid rgba(255,143,171,.35); background: rgba(255,143,171,.08);
    border-radius: 10px; color: #ffc2d8; font-family: var(--mono); font-size: 12.5px; white-space: pre-wrap; }
  .outputs { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
  .outputs .out { background: var(--bg); border: 1px solid var(--line); border-radius: 10px; padding: 10px 12px; }
  .outputs .out .k { color: var(--muted); font-size: 11px; margin-bottom: 6px; }
  .outputs .out pre { border: 0; padding: 0; margin: 0; max-height: 220px; }
  footer { color: var(--muted); font-size: 11.5px; text-align: center; padding: 10px 0 30px; }
  @media (max-width: 980px) {
    .layout { grid-template-columns: 1fr; }
    .case-list { position: static; max-height: 320px; }
    .metrics { grid-template-columns: repeat(2, 1fr); }
    .outputs { grid-template-columns: 1fr; }
    main { padding: 0 16px 32px; }
    header.top { padding: 20px 16px 14px; }
  }
  @media print {
    :root { color-scheme: light; --bg: #fff; --panel: #fff; --panel-2: #f6f7fb; --text: #111;
      --muted: #555; --line: #ddd; }
    body { background: #fff; }
    .toolbar { display: none; }
  }
</style>
</head>
<body>
<header class="top">
  <div class="brand">
    <div class="mark">AR</div>
    <div>
      <h1>AgentReplay regression report</h1>
      <p id="suite-name">suite</p>
    </div>
  </div>
  <div class="meta">
    <strong id="generated-at"></strong>
    <span id="suite-path"></span>
  </div>
</header>
<main>
  <section class="cards" id="summary"></section>
  <section class="toolbar">
    <div class="filters" id="filters"></div>
    <input class="search" id="search" placeholder="Filter by case id or input..." autocomplete="off">
    <button class="ghost" id="download">Download JSON</button>
  </section>
  <section class="layout">
    <aside class="case-list" id="case-list"></aside>
    <section class="detail" id="case-detail"></section>
  </section>
</main>
<footer>Generated by AgentReplay - regression testing for AI agents.</footer>
<script id="report-data" type="application/json">__REPORT_DATA__</script>
<script>
(function () {
  "use strict";
  var REPORT = JSON.parse(document.getElementById("report-data").textContent);
  var STATUS_LABEL = {
    regression: "Regression",
    improvement: "Improvement",
    unchanged_pass: "Passed",
    unchanged_fail: "Failed",
    error: "Error"
  };
  var state = { filter: "all", query: "", selected: null };

  function esc(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }
  function fmtPct(value) { return (value * 100).toFixed(1) + "%"; }
  function fmtMs(value) {
    if (value == null) return "n/a";
    return value >= 1000 ? (value / 1000).toFixed(2) + "s" : value.toFixed(0) + "ms";
  }
  function fmtUsd(value) {
    if (value == null) return "n/a";
    return "$" + Number(value).toFixed(value < 0.01 ? 5 : 3);
  }
  function signed(value, digits) {
    var n = Number(value);
    return (n > 0 ? "+" : "") + n.toFixed(digits);
  }
  function deltaClass(value) {
    if (value == null || Math.abs(value) < 1e-9) return "flat";
    return value > 0 ? "up" : "down";
  }
  function el(id) { return document.getElementById(id); }

  function statusBadge(status) {
    return '<span class="badge ' + status + '">' + STATUS_LABEL[status] + "</span>";
  }

  function renderSummary() {
    var s = REPORT.summary;
    var cards = [
      { label: "Cases", value: s.total_cases, cls: "", hint: s.errors + " error(s)" },
      { label: "Candidate pass rate", value: fmtPct(s.candidate_pass_rate), cls: s.candidate_pass_rate >= 0.999 ? "good" : "warn",
        hint: "baseline " + fmtPct(s.baseline_pass_rate) },
      { label: "Regressions", value: s.regressions, cls: s.regressions ? "bad" : "good", hint: "passed -> failed" },
      { label: "Improvements", value: s.improvements, cls: s.improvements ? "good" : "", hint: "failed -> passed" },
      { label: "Avg latency", value: fmtMs(s.avg_latency_ms), cls: "",
        hint: s.avg_latency_delta_ms == null ? "" : signed(s.avg_latency_delta_ms, 0) + "ms vs baseline" },
      { label: "Avg cost", value: fmtUsd(s.avg_cost_usd), cls: "",
        hint: s.avg_cost_delta_usd == null ? "" : signed(s.avg_cost_delta_usd, 5) + " USD vs baseline" }
    ];
    el("summary").innerHTML = cards.map(function (card) {
      return '<div class="card"><div class="label">' + esc(card.label) + "</div>" +
        '<div class="value ' + card.cls + '">' + esc(card.value) + "</div>" +
        '<div class="hint">' + esc(card.hint) + "</div></div>";
    }).join("");
    el("suite-name").textContent = REPORT.suite_name;
    el("suite-path").textContent = REPORT.suite_path;
    el("generated-at").textContent = new Date(REPORT.generated_at).toLocaleString();
  }

  function matchesFilter(item) {
    if (state.filter === "regressions" && item.status !== "regression") return false;
    if (state.filter === "improvements" && item.status !== "improvement") return false;
    if (state.filter === "failed" && item.status !== "unchanged_fail" && item.status !== "error") return false;
    if (state.filter === "passed" && item.status !== "unchanged_pass") return false;
    if (state.query) {
      var haystack = ((item.case_id || "") + " " + (item.input || "")).toLowerCase();
      return haystack.indexOf(state.query) !== -1;
    }
    return true;
  }

  function renderFilters() {
    var s = REPORT.summary;
    var items = [
      ["all", "All", s.total_cases],
      ["regressions", "Regressions", s.regressions],
      ["improvements", "Improvements", s.improvements],
      ["failed", "Failed", s.failed + s.errors],
      ["passed", "Passed", s.unchanged_pass]
    ];
    el("filters").innerHTML = items.map(function (item) {
      var active = state.filter === item[0] ? " active" : "";
      return '<button class="filter' + active + '" data-filter="' + item[0] + '">' +
        esc(item[1]) + '<span class="n">' + item[2] + "</span></button>";
    }).join("");
    Array.prototype.forEach.call(document.querySelectorAll(".filter"), function (button) {
      button.addEventListener("click", function () {
        state.filter = button.getAttribute("data-filter");
        renderFilters();
        renderList();
      });
    });
  }

  function renderList() {
    var visible = REPORT.cases.filter(matchesFilter);
    if (!state.selected && visible.length) state.selected = visible[0].case_id;
    if (state.selected && !visible.some(function (item) { return item.case_id === state.selected; })) {
      state.selected = visible.length ? visible[0].case_id : null;
    }
    if (!visible.length) {
      el("case-list").innerHTML = '<div class="empty">No cases match this filter.</div>';
      renderDetail(null);
      return;
    }
    el("case-list").innerHTML = visible.map(function (item) {
      var cand = item.candidate;
      var selected = item.case_id === state.selected ? " selected" : "";
      var sub = cand ? "score " + (cand.score * 100).toFixed(0) + "% - " + fmtMs(cand.metrics.latency_ms) : (item.error || "");
      return '<div class="case-row' + selected + '" data-case="' + esc(item.case_id) + '">' +
        '<span class="dot ' + item.status + '"></span>' +
        '<div><div class="id">' + esc(item.case_id) + '</div><div class="sub">' + esc(sub) + "</div></div>" +
        statusBadge(item.status) + "</div>";
    }).join("");
    Array.prototype.forEach.call(document.querySelectorAll(".case-row"), function (row) {
      row.addEventListener("click", function () {
        state.selected = row.getAttribute("data-case");
        renderList();
        renderDetail(findCase(state.selected));
      });
    });
    renderDetail(findCase(state.selected));
  }

  function findCase(caseId) {
    for (var i = 0; i < REPORT.cases.length; i++) {
      if (REPORT.cases[i].case_id === caseId) return REPORT.cases[i];
    }
    return null;
  }

  function metricBlock(label, base, cand, formatter, deltaDigits) {
    var delta = (typeof base === "number" && typeof cand === "number") ? cand - base : null;
    var cls = deltaClass(delta);
    return '<div class="metric"><div class="m-label">' + esc(label) + "</div>" +
      '<div class="m-values"><span class="b">' + esc(formatter(base)) + "</span>" +
      '<span class="c">' + esc(formatter(cand)) + "</span>" +
      (delta == null ? "" : '<span class="d delta ' + cls + '">' + esc(signed(delta, deltaDigits)) + "</span>") +
      "</div></div>";
  }

  function renderChecks(evaluation) {
    if (!evaluation) return "";
    return evaluation.results.map(function (result) {
      var checks = result.checks.map(function (check) {
        return '<div class="check ' + (check.passed ? "pass" : "fail") + '">' +
          '<div class="c-name">' + (check.passed ? "PASS" : "FAIL") + " " + esc(check.name) + "</div>" +
          (check.message ? '<div class="c-msg">' + esc(check.message) + "</div>" : "") +
          (check.details && Object.keys(check.details).length
            ? "<pre>" + esc(JSON.stringify(check.details, null, 2)) + "</pre>" : "") +
          "</div>";
      }).join("");
      return '<div class="eval-row"><div class="eval-line">' +
        '<span class="eval-name">' + esc(result.evaluator_id) + "</span>" +
        '<span class="pill ' + (result.passed ? "pass" : "fail") + '">' +
        (result.passed ? "pass" : "fail") + " - " + (result.score * 100).toFixed(0) + "%</span></div>" +
        '<div class="eval-msg">' + esc(result.message) + "</div>" +
        (checks ? '<details class="checks"><summary>checks (' + result.checks.length + ")</summary>" + checks + "</details>" : "") +
        "</div>";
    }).join("");
  }

  function renderEvaluators(item) {
    var base = item.baseline, cand = item.candidate;
    if (!base && !cand) return "";
    var ids = [];
    [cand, base].forEach(function (side) {
      if (!side) return;
      side.results.forEach(function (result) {
        if (ids.indexOf(result.evaluator_id) === -1) ids.push(result.evaluator_id);
      });
    });
    function lookup(side, id) {
      if (!side) return null;
      for (var i = 0; i < side.results.length; i++) if (side.results[i].evaluator_id === id) return side.results[i];
      return null;
    }
    var rows = ids.map(function (id) {
      var b = lookup(base, id), c = lookup(cand, id);
      var flip = b && c && b.passed !== c.passed;
      return '<div class="eval-row"><div class="eval-line">' +
        '<span class="eval-name">' + esc(id) + "</span>" +
        '<span class="pill ' + (b ? (b.passed ? "pass" : "fail") : "gap") + '">baseline ' + (b ? (b.passed ? "pass" : "fail") : "n/a") + "</span>" +
        '<span class="pill ' + (c ? (c.passed ? "pass" : "fail") : "gap") + '">candidate ' + (c ? (c.passed ? "pass" : "fail") : "n/a") + "</span>" +
        (flip ? '<span class="badge ' + (c.passed ? "improvement" : "regression") + '">' + (c.passed ? "fixed" : "regressed") + "</span>" : "") +
        "</div>" +
        '<div class="eval-msg">' + esc((c && c.message) || (b && b.message) || "") + "</div>" +
        (c ? '<details class="checks"><summary>candidate checks (' + c.checks.length + ")</summary>" +
          c.checks.map(function (check) {
            return '<div class="check ' + (check.passed ? "pass" : "fail") + '">' +
              '<div class="c-name">' + (check.passed ? "PASS" : "FAIL") + " " + esc(check.name) + "</div>" +
              (check.message ? '<div class="c-msg">' + esc(check.message) + "</div>" : "") +
              "</div>";
          }).join("") + "</details>" : "") +
        "</div>";
    }).join("");
    return '<div class="section"><h3>Evaluators</h3>' + rows + "</div>";
  }

  function renderMetrics(item) {
    var b = item.baseline, c = item.candidate;
    if (!b || !c) return "";
    return '<div class="section"><h3>Metrics (baseline -> candidate)</h3><div class="metrics">' +
      metricBlock("Latency", b.metrics.latency_ms, c.metrics.latency_ms, fmtMs, 0) +
      metricBlock("Cost", b.metrics.cost_usd, c.metrics.cost_usd, fmtUsd, 5) +
      metricBlock("Tokens", b.metrics.tokens, c.metrics.tokens, function (v) { return String(v); }, 0) +
      metricBlock("Tool calls", b.metrics.tool_calls, c.metrics.tool_calls, function (v) { return String(v); }, 0) +
      "</div></div>";
  }

  function renderTools(item) {
    var cand = item.candidate;
    if (!cand || !cand.tool_names.length) return "";
    return '<div class="section"><h3>Candidate tool sequence</h3><div class="tools">' +
      cand.tool_names.map(function (name) { return '<span class="tool">' + esc(name) + "</span>"; })
        .join('<span class="tool arrow">-></span>') + "</div></div>";
  }

  function renderOutputs(item) {
    var b = item.baseline, c = item.candidate;
    if (!b && !c) return "";
    return '<div class="section"><h3>Final output</h3><div class="outputs">' +
      '<div class="out"><div class="k">baseline</div><pre>' + esc(b && b.output ? b.output : "(empty)") + "</pre></div>" +
      '<div class="out"><div class="k">candidate</div><pre>' + esc(c && c.output ? c.output : "(empty)") + "</pre></div>" +
      "</div></div>";
  }

  function renderDetail(item) {
    if (!item) {
      el("case-detail").innerHTML = '<div class="card empty">Select a case to inspect its evaluation.</div>';
      return;
    }
    var inputHtml = item.input
      ? '<div class="io"><div class="box"><div class="k">input</div><div class="v">' + esc(item.input) + "</div></div></div>"
      : "";
    var errorHtml = item.error ? '<div class="section"><div class="error-box">' + esc(item.error) + "</div></div>" : "";
    el("case-detail").innerHTML =
      '<div class="card detail-head"><div class="row1"><h2>' + esc(item.case_id) + "</h2>" +
      statusBadge(item.status) + "</div>" +
      (item.description ? '<div class="desc">' + esc(item.description) + "</div>" : "") +
      inputHtml + "</div>" +
      errorHtml +
      renderMetrics(item) +
      renderEvaluators(item) +
      renderTools(item) +
      renderOutputs(item);
  }

  el("search").addEventListener("input", function (event) {
    state.query = event.target.value.trim().toLowerCase();
    renderList();
  });
  el("download").addEventListener("click", function () {
    var blob = new Blob([JSON.stringify(REPORT, null, 2)], { type: "application/json" });
    var link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = "agent-replay-report.json";
    link.click();
    setTimeout(function () { URL.revokeObjectURL(link.href); }, 1000);
  });

  renderSummary();
  renderFilters();
  renderList();
})();
</script>
</body>
</html>
"""
