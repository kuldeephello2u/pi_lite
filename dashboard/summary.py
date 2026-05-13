#!/usr/bin/env python3
from __future__ import annotations

import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path.cwd()
BASE = ROOT / ".pi_lite"

LOGS = [
    BASE / "logs" / "current" / "mcp_tools.jsonl",
    BASE / "logs" / "mcp_tools.jsonl",
    BASE / "reports" / "mcp_tools.jsonl",
]

REPORTS = {
    "status": [BASE / "reports" / "latest_status.json"],
    "benchmark": [
        BASE / "reports" / "latest_benchmark.json",
        BASE / "reports" / "benchmark_latest.json",
    ],
    "verification": [
        BASE / "reports" / "verification_report.json",
        BASE / "reports" / "latest_verification.json",
    ],
}


def read_json(path: Path):
    if not path.exists():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(value, dict):
            value["_path"] = str(path)
        return value
    except Exception as exc:
        return {"_path": str(path), "error": str(exc)}


def first_json(paths):
    for path in paths:
        value = read_json(path)
        if value is not None:
            return value
    return None


def read_jsonl(path: Path):
    rows = []
    if not path.exists():
        return rows

    for line_no, line in enumerate(path.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            if isinstance(row, dict):
                row["_line"] = line_no
                rows.append(row)
        except json.JSONDecodeError:
            rows.append({"_line": line_no, "parse_error": True})

    return rows


def percentile(values, pct):
    if not values:
        return 0.0
    values = sorted(values)
    idx = round((pct / 100) * (len(values) - 1))
    return float(values[idx])


def effectiveness(calls, failures, retries, avg_latency, abandoned, used, edits):
    if calls == 0:
        return "no data"
    if failures / calls > 0.10:
        return "needs attention: high failure rate"
    if retries / calls > 0.25:
        return "needs attention: high retry loop"
    if abandoned / calls > 0.25:
        return "needs attention: abandoned often"
    if avg_latency > 250:
        return "needs attention: slow"
    if used or edits:
        return "useful signal observed"
    return "usage only; outcome signal missing"


def summarize_tools(rows):
    calls = Counter()
    failures = Counter()
    retries = Counter()
    abandoned = Counter()
    used = Counter()
    edits = Counter()
    latencies = defaultdict(list)

    previous = None

    for row in rows:
        tool = str(row.get("tool") or row.get("name") or "unknown")
        calls[tool] += 1

        if row.get("success") is False or row.get("error"):
            failures[tool] += 1

        if isinstance(row.get("latency_ms"), (int, float)):
            latencies[tool].append(float(row["latency_ms"]))

        if previous == tool:
            retries[tool] += 1
        previous = tool

        if row.get("abandoned"):
            abandoned[tool] += 1
        if row.get("used_by_agent") or row.get("used_in_final_answer"):
            used[tool] += 1
        if row.get("followed_by_edit"):
            edits[tool] += 1

    result = []

    for tool in sorted(calls):
        vals = latencies[tool]
        avg = statistics.mean(vals) if vals else 0.0
        count = calls[tool]

        result.append({
            "tool": tool,
            "calls": count,
            "failures": failures[tool],
            "failure_rate": round(failures[tool] / count, 4),
            "retry_rate": round(retries[tool] / count, 4),
            "avg_latency_ms": round(avg, 3),
            "p95_latency_ms": round(percentile(vals, 95), 3),
            "abandoned": abandoned[tool],
            "used_followups": used[tool],
            "edit_followups": edits[tool],
            "effectiveness_signal": effectiveness(
                count,
                failures[tool],
                retries[tool],
                avg,
                abandoned[tool],
                used[tool],
                edits[tool],
            ),
        })

    return {
        "total_calls": sum(calls.values()),
        "tools": result,
    }


def build_summary():
    rows = []
    sources = []

    for path in LOGS:
        data = read_jsonl(path)
        if data:
            rows.extend(data)
            sources.append(str(path))

    reports = {name: first_json(paths) for name, paths in REPORTS.items()}
    tools = summarize_tools(rows)

    warnings = []

    if not sources:
        warnings.append("No MCP tool logs found. Pi Lite usage logging may not be enabled.")

    if tools["total_calls"] == 0:
        warnings.append("No tool-call activity recorded.")

    for tool in tools["tools"]:
        if tool["effectiveness_signal"].startswith("needs attention"):
            warnings.append(f"{tool['tool']}: {tool['effectiveness_signal']}")

    return {
        "root": str(ROOT),
        "sources": sources,
        "reports": reports,
        "tool_usage": tools,
        "recent": rows[-100:],
        "warnings": warnings,
    }


if __name__ == "__main__":
    import sys
    print(json.dumps(build_summary(), indent=2, sort_keys=True))
