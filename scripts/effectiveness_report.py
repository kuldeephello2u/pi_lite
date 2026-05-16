#!/usr/bin/env python3
"""Generate an Antigravity effectiveness report from Pi Lite telemetry.

This script is intentionally read-only. It reuses the dashboard summary builder and
prints either JSON or Markdown so a release or agent session can be evaluated
without opening the dashboard UI.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def load_summary(root: Path) -> dict[str, Any]:
    repo_root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(repo_root / "dashboard"))
    os.environ["PI_LITE_ROOT"] = str(root)
    from summary import build_summary  # type: ignore

    return build_summary()


def as_int(value: Any) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return int(value)
    return 0


def as_float(value: Any) -> float:
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    return 0.0


def build_effectiveness(summary: dict[str, Any]) -> dict[str, Any]:
    antigravity = summary.get("antigravity") or {}
    usage = summary.get("tool_usage") or {}
    aggregate = usage.get("aggregate") or {}
    tools = usage.get("tools") or []
    topology_cache = ((summary.get("reports") or {}).get("status") or {}).get("topology_cache") or {}
    outcomes = summary.get("outcomes") or {}
    provenance = summary.get("provenance") or {}
    warnings = summary.get("warnings") or []
    route_links = summary.get("route_link_summary") or {}

    total_tasks = as_int(antigravity.get("total_tasks"))
    tasks_using_pi_lite = as_int(antigravity.get("tasks_using_pi_lite"))
    edits = as_int(antigravity.get("tasks_followed_by_edit"))
    commits = as_int(antigravity.get("tasks_followed_by_commit"))
    abandoned = as_int(antigravity.get("tasks_abandoned_after_pi_lite"))

    completion_events = edits + commits
    completion_rate = completion_events / total_tasks if total_tasks else 0.0
    abandonment_rate = abandoned / total_tasks if total_tasks else 0.0

    tool_rows = []
    for tool in tools:
        tool_rows.append({
            "tool": tool.get("tool", "unknown"),
            "calls": as_int(tool.get("calls")),
            "avg_latency_ms": as_float(tool.get("avg_latency_ms")),
            "p95_latency_ms": as_float(tool.get("p95_latency_ms")),
            "failure_rate": as_float(tool.get("failure_rate")),
            "abandonment_rate": as_float(tool.get("abandonment_rate")),
            "edit_followups": as_int(tool.get("edit_followups")),
            "signal": tool.get("effectiveness_signal", "unknown"),
        })

    cache_hits = as_int(topology_cache.get("hits"))
    cache_misses = as_int(topology_cache.get("misses"))
    cache_total = cache_hits + cache_misses

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "root": summary.get("root"),
        "data_confidence": provenance.get("data_confidence", "unknown"),
        "tasks": {
            "observed": total_tasks,
            "using_pi_lite": tasks_using_pi_lite,
            "usage_rate": as_float(antigravity.get("pi_lite_usage_rate")),
            "avg_pi_lite_calls_per_task": as_float(antigravity.get("avg_pi_lite_calls_per_task")),
            "followed_by_edit": edits,
            "followed_by_commit": commits,
            "abandoned": abandoned,
            "completion_event_rate": round(completion_rate, 4),
            "abandonment_rate": round(abandonment_rate, 4),
        },
        "topology_cache": {
            "hits": cache_hits,
            "misses": cache_misses,
            "hit_rate": round(cache_hits / cache_total, 4) if cache_total else 0.0,
            "invalidations": as_int(topology_cache.get("invalidations")),
            "roots": as_int(topology_cache.get("roots")),
            "last_root": topology_cache.get("last_root"),
            "last_cached": topology_cache.get("last_cached"),
        },
        "route_links": {
            "client_calls": as_int(route_links.get("client_calls")),
            "server_routes": as_int(route_links.get("http_routes")),
            "route_links": as_int(route_links.get("route_links")),
            "api_schemas": len(route_links.get("api_schemas", [])),
            "route_schemas": len(route_links.get("route_schemas", [])),
            "websocket_messages": len(route_links.get("websocket_messages", [])),
            "websocket_links": as_int(route_links.get("websocket_links")),
            "file_facts": as_int(route_links.get("file_facts")),
            "methods": route_links.get("methods") or {},
            "top_client_services": route_links.get("top_client_services") or [],
            "top_server_services": route_links.get("top_server_services") or [],
            "examples": route_links.get("examples") or [],
        },
        "latency": {
            "avg_ms": as_float(aggregate.get("avg_latency_ms")),
            "p95_ms": as_float(aggregate.get("p95_latency_ms")),
            "max_ms": as_float(aggregate.get("max_latency_ms")),
            "samples": as_int(aggregate.get("latency_samples")),
        },
        "outcomes": outcomes,
        "tools": sorted(tool_rows, key=lambda item: (-item["calls"], item["tool"])),
        "warnings": warnings,
    }


def pct(value: float) -> str:
    return f"{value * 100:.1f}%"


def to_markdown(report: dict[str, Any]) -> str:
    tasks = report["tasks"]
    cache = report["topology_cache"]
    route_links = report["route_links"]
    latency = report["latency"]
    lines = [
        "# Pi Lite Antigravity Effectiveness Report",
        "",
        f"Generated: `{report['generated_at']}`",
        f"Root: `{report.get('root') or 'unknown'}`",
        f"Data confidence: **{report.get('data_confidence', 'unknown').upper()}**",
        "",
        "## Task Outcomes",
        "",
        f"- Tasks observed: **{tasks['observed']}**",
        f"- Tasks using Pi Lite: **{tasks['using_pi_lite']}** ({pct(tasks['usage_rate'])})",
        f"- Average Pi Lite calls per task: **{tasks['avg_pi_lite_calls_per_task']}**",
        f"- Followed by edit: **{tasks['followed_by_edit']}**",
        f"- Followed by commit: **{tasks['followed_by_commit']}**",
        f"- Abandoned: **{tasks['abandoned']}** ({pct(tasks['abandonment_rate'])})",
        "",
        "## Cross-Layer Route Links",
        "",
        f"- Client API calls: **{route_links['client_calls']}**",
        f"- Server routes: **{route_links['server_routes']}**",
        f"- File Facts: **{route_links['file_facts']}**",
        f"- API schemas: **{route_links['api_schemas']}**",
        f"- Route schemas: **{route_links['route_schemas']}**",
        f"- WebSocket messages: **{route_links['websocket_messages']}**",
        f"- Route links: **{route_links['route_links']}**",
        f"- WebSocket links: **{route_links['websocket_links']}**",
        f"- Methods: **{route_links.get('methods') or {}}**",
        "",
    ]

    examples = route_links.get("examples") or []
    if examples:
        lines.extend([
            "| Client | Server | Confidence |",
            "|---|---|---:|",
        ])
        for item in examples[:10]:
            lines.append(
                "| `{client}`<br>`{client_file}` | `{server}`<br>`{server_file}` | {confidence} |".format(
                    client=item.get("client", "—"),
                    client_file=item.get("client_file", "—"),
                    server=item.get("server", "—"),
                    server_file=item.get("server_file", "—"),
                    confidence=item.get("confidence", "—"),
                )
            )
        lines.append("")

    lines.extend([
        "## Topology Cache",
        "",
        f"- Hits: **{cache['hits']}**",
        f"- Misses: **{cache['misses']}**",
        f"- Hit rate: **{pct(cache['hit_rate'])}**",
        f"- Invalidations: **{cache['invalidations']}**",
        f"- Last root: `{cache.get('last_root') or 'unknown'}`",
        f"- Last cached: **{cache.get('last_cached')}**",
        "",
        "## Latency",
        "",
        f"- Average: **{latency['avg_ms']:.3f} ms**",
        f"- P95: **{latency['p95_ms']:.3f} ms**",
        f"- Max: **{latency['max_ms']:.3f} ms**",
        f"- Samples: **{latency['samples']}**",
        "",
        "## Tool Signals",
        "",
        "| Tool | Calls | Avg ms | P95 ms | Failure | Abandonment | Edits | Signal |",
        "|---|---:|---:|---:|---:|---:|---:|---|",
    ])
    for tool in report["tools"]:
        lines.append(
            "| {tool} | {calls} | {avg:.3f} | {p95:.3f} | {failure} | {abandonment} | {edits} | {signal} |".format(
                tool=tool["tool"],
                calls=tool["calls"],
                avg=tool["avg_latency_ms"],
                p95=tool["p95_latency_ms"],
                failure=pct(tool["failure_rate"]),
                abandonment=pct(tool["abandonment_rate"]),
                edits=tool["edit_followups"],
                signal=str(tool["signal"]).replace("|", "/"),
            )
        )

    if report.get("warnings"):
        lines.extend(["", "## Warnings", ""])
        for warning in report["warnings"]:
            lines.append(f"- {warning}")

    lines.extend([
        "",
        "## Interpretation",
        "",
        "A tool with usage but no outcome is not automatically bad. It means Pi Lite saw the agent call the tool, but did not yet see a matching task outcome such as `edit_completed`, `tests_run`, `commit_created`, or `task_abandoned`.",
        "Route links are deterministic structural matches between literal client API paths and server route paths. They are advisory evidence, not proof of runtime behavior.",
    ])
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate Pi Lite Antigravity effectiveness report")
    parser.add_argument("--root", required=True, help="Target repository root containing .pi_lite telemetry")
    parser.add_argument("--format", choices=["json", "markdown"], default="markdown")
    parser.add_argument("--output", help="Optional output file path")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    if not root.exists():
        raise SystemExit(f"Target root does not exist: {root}")

    summary = load_summary(root)
    report = build_effectiveness(summary)
    payload = json.dumps(report, indent=2, sort_keys=True) + "\n" if args.format == "json" else to_markdown(report)

    if args.output:
        Path(args.output).write_text(payload, encoding="utf-8")
    else:
        print(payload, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
