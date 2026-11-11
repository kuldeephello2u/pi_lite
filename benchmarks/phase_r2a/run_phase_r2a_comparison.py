#!/usr/bin/env python3
"""Phase R2A Benchmark: Full vs Summary vs Summary+Evidence Token, Latency, and Memory Comparison.

Measures across the 6 Phase R1 workloads:
- Click (Python high-fanout)
- Listing Engine (Python medium repo, code-only + multi-domain workflow)
- Cobra (Go)
- Anyhow (Rust)
- Express (JavaScript)
- Pi Lite (self-analysis)

Explicitly labels token counts as deterministic `bpe_proxy_v1` estimates (`tiktoken` absent).
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
from time import perf_counter
from typing import Any

PI_LITE_ROOT = Path(__file__).resolve().parents[2]
if str(PI_LITE_ROOT) not in sys.path:
    sys.path.insert(0, str(PI_LITE_ROOT))

os.environ.setdefault("FASTMCP_SHOW_SERVER_BANNER", "false")
os.environ.setdefault("FASTMCP_CHECK_FOR_UPDATES", "off")
os.environ.setdefault("FASTMCP_LOG_LEVEL", "ERROR")

from mcp_server.response_presentation import estimate_bpe_proxy_tokens
from mcp_server.server import analyze_unified_impact, get_impact_evidence


def pct(vals: list[float], p: float) -> float:
    s = sorted(vals)
    if not s:
        return 0.0
    if len(s) == 1:
        return round(s[0], 2)
    idx = (len(s) - 1) * (p / 100.0)
    lo = int(idx)
    hi = min(lo + 1, len(s) - 1)
    frac = idx - lo
    return round(s[lo] * (1.0 - frac) + s[hi] * frac, 2)


async def benchmark_workloads() -> list[dict[str, Any]]:
    workloads = [
        {
            "name": "anyhow_rust",
            "workspace": str(PI_LITE_ROOT / "external_eval" / "anyhow_repo"),
            "file": "src/error.rs",
            "symbol": "msg",
            "include_all_providers": False,
        },
        {
            "name": "cobra_go",
            "workspace": str(PI_LITE_ROOT / "external_eval" / "cobra_repo"),
            "file": "command.go",
            "symbol": "ExecuteC",
            "include_all_providers": False,
        },
        {
            "name": "express_js",
            "workspace": str(PI_LITE_ROOT / "external_eval" / "express_repo"),
            "file": "lib/application.js",
            "symbol": "use",
            "include_all_providers": False,
        },
        {
            "name": "click_py_high_fanout",
            "workspace": str(PI_LITE_ROOT / "external_eval" / "click_repo"),
            "file": "src/click/core.py",
            "symbol": "invoke",
            "include_all_providers": False,
        },
        {
            "name": "listing_engine_code_only",
            "workspace": "/home/kuldeep/Desktop/code/listing_engine",
            "file": "catalog/regulatory/certified_state.py",
            "symbol": "verify_integrity",
            "include_all_providers": False,
        },
        {
            "name": "listing_engine_unified",
            "workspace": "/home/kuldeep/Desktop/code/listing_engine",
            "file": "catalog/regulatory/certified_state.py",
            "symbol": "verify_integrity",
            "include_all_providers": True,
        },
        {
            "name": "pi_lite_self",
            "workspace": str(PI_LITE_ROOT),
            "file": "mcp_server/impact/models.py",
            "symbol": "UnifiedImpactEdge",
            "include_all_providers": False,
        },
    ]

    results: list[dict[str, Any]] = []
    for spec in workloads:
        if not Path(spec["workspace"]).is_dir():
            continue
        inc = spec["include_all_providers"]
        runs = 3 if (inc or spec["name"] in ("listing_engine_code_only", "pi_lite_self")) else 5

        full_lat: list[float] = []
        sum_lat: list[float] = []
        ev_page_lat: list[float] = []
        last_full = ""
        last_sum = ""
        ev_first_page = ""
        all_pages_tokens = 0
        all_pages_bytes = 0
        pages_fetched = 0

        for _ in range(runs):
            t0 = perf_counter()
            last_full = await analyze_unified_impact(
                files=[spec["file"]],
                symbols=[spec["symbol"]],
                workspace=spec["workspace"],
                include_docs=inc,
                include_db=inc,
                include_topology=inc,
                verbosity="full",
            )
            full_lat.append((perf_counter() - t0) * 1000.0)

            t1 = perf_counter()
            last_sum = await analyze_unified_impact(
                files=[spec["file"]],
                symbols=[spec["symbol"]],
                workspace=spec["workspace"],
                include_docs=inc,
                include_db=inc,
                include_topology=inc,
                verbosity="summary",
            )
            sum_lat.append((perf_counter() - t1) * 1000.0)

            sum_obj = json.loads(last_sum)
            ev_ref = sum_obj["data"]["evidence"]["evidence_ref"]
            total_edges = sum_obj["data"]["evidence"]["total_edges"]
            if ev_ref and total_edges > 0:
                t2 = perf_counter()
                ev_first_page = await get_impact_evidence(
                    evidence_ref=ev_ref,
                    page_size=25,
                    workspace=spec["workspace"],
                )
                ev_page_lat.append((perf_counter() - t2) * 1000.0)

        # Measure full follow-up walk token cost once cleanly
        sum_obj = json.loads(last_sum)
        ev_ref = sum_obj["data"]["evidence"]["evidence_ref"]
        cur = None
        if ev_ref and sum_obj["data"]["evidence"]["total_edges"] > 0:
            while True:
                pg_raw = await get_impact_evidence(
                    evidence_ref=ev_ref,
                    cursor=cur,
                    page_size=25,
                    workspace=spec["workspace"],
                )
                pages_fetched += 1
                all_pages_bytes += len(pg_raw.encode("utf-8"))
                all_pages_tokens += estimate_bpe_proxy_tokens(pg_raw)
                pg_obj = json.loads(pg_raw)["data"]
                if not pg_obj["page"]["has_more"]:
                    break
                cur = pg_obj["page"]["next_cursor"]

        full_obj = json.loads(last_full)["data"]
        full_bytes = len(last_full.encode("utf-8"))
        full_tok = estimate_bpe_proxy_tokens(last_full)
        sum_bytes = len(last_sum.encode("utf-8"))
        sum_tok = estimate_bpe_proxy_tokens(last_sum)
        p1_bytes = len(ev_first_page.encode("utf-8")) if ev_first_page else 0
        p1_tok = estimate_bpe_proxy_tokens(ev_first_page) if ev_first_page else 0

        summary_plus_1page_tok = sum_tok + p1_tok
        summary_plus_all_pages_tok = sum_tok + all_pages_tokens

        results.append(
            {
                "workload": spec["name"],
                "answerability": full_obj.get("answerability"),
                "edges_total": len(full_obj.get("graph_edges") or []),
                "summary_matches_full_edge_count": sum_obj["data"]["counts"]["edges_total"] == len(full_obj.get("graph_edges") or []),
                "full_bytes": full_bytes,
                "full_bpe_proxy_tokens": full_tok,
                "summary_bytes": sum_bytes,
                "summary_bpe_proxy_tokens": sum_tok,
                "summary_reduction_pct": round(100.0 * (1.0 - (sum_tok / max(1, full_tok))), 2),
                "evidence_page1_bytes": p1_bytes,
                "evidence_page1_bpe_proxy_tokens": p1_tok,
                "workflow_summary_plus_page1_tokens": summary_plus_1page_tok,
                "workflow_summary_plus_page1_reduction_pct": round(100.0 * (1.0 - (summary_plus_1page_tok / max(1, full_tok))), 2),
                "workflow_all_pages_count": pages_fetched,
                "workflow_summary_plus_all_pages_tokens": summary_plus_all_pages_tok,
                "full_p50_ms": pct(full_lat, 50),
                "summary_p50_ms": pct(sum_lat, 50),
                "evidence_page_p50_ms": pct(ev_page_lat, 50) if ev_page_lat else 0.0,
            }
        )
    return results


def measure_memory_overhead() -> list[dict[str, Any]]:
    probe = """
import asyncio, json, sys, tracemalloc
from mcp_server.server import analyze_unified_impact, get_impact_evidence

def vmhwm():
    with open('/proc/self/status', encoding='utf-8') as f:
        for line in f:
            if line.startswith('VmHWM:'):
                return round(int(line.split(':', 1)[1].strip().split()[0]) / 1024.0, 2)
    return 0.0

ws, tf, sym, mode = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
tracemalloc.start()
m0 = vmhwm()
out = asyncio.run(analyze_unified_impact(files=[tf], symbols=[sym], workspace=ws, include_docs=False, include_db=False, include_topology=False, verbosity=mode))
if mode == 'summary':
    obj = json.loads(out)['data']
    ref = obj['evidence']['evidence_ref']
    if ref and obj['evidence']['total_edges'] > 0:
        asyncio.run(get_impact_evidence(evidence_ref=ref, page_size=25, workspace=ws))
_, peak = tracemalloc.get_traced_memory()
m1 = vmhwm()
print(json.dumps({'mode': mode, 'vmhwm_before_mb': m0, 'vmhwm_after_mb': m1, 'tracemalloc_peak_mb': round(peak/(1024*1024), 2)}))
"""
    checks = [
        ("click_py", str(PI_LITE_ROOT / "external_eval" / "click_repo"), "src/click/core.py", "invoke"),
        ("listing_engine", "/home/kuldeep/Desktop/code/listing_engine", "catalog/regulatory/certified_state.py", "verify_integrity"),
    ]
    mem: list[dict[str, Any]] = []
    for label, ws, tf, sym in checks:
        if not Path(ws).is_dir():
            continue
        row: dict[str, Any] = {"name": label}
        for m in ("full", "summary"):
            proc = subprocess.run(
                [sys.executable, "-c", probe, ws, tf, sym, m],
                cwd=str(PI_LITE_ROOT),
                capture_output=True,
                text=True,
                check=True,
            )
            row[m] = json.loads(proc.stdout.strip().splitlines()[-1])
        mem.append(row)
    return mem


def main() -> None:
    print("[Phase R2A] Running Full vs Summary vs Evidence benchmark...")
    wl = asyncio.run(benchmark_workloads())
    mem = measure_memory_overhead()
    out_path = PI_LITE_ROOT / "benchmarks" / "phase_r2a" / "phase_r2a_results.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(
            {
                "tokenizer_note": "Offline deterministic BPE proxy (`bpe_proxy_v1`); exact model tokenizer packages absent.",
                "workloads": wl,
                "memory_comparison": mem,
            },
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    print(f"[Phase R2A] Wrote results to {out_path}")
    for r in wl:
        print(
            f"  {r['workload']}: full={r['full_bpe_proxy_tokens']} tok -> summary={r['summary_bpe_proxy_tokens']} tok "
            f"(-{r['summary_reduction_pct']}%), +p1={r['workflow_summary_plus_page1_tokens']} tok "
            f"(-{r['workflow_summary_plus_page1_reduction_pct']}%), full_ms={r['full_p50_ms']} vs sum_ms={r['summary_p50_ms']}, ev_p50={r['evidence_page_p50_ms']}ms"
        )
    print("[Phase R2A] Memory comparison:", json.dumps(mem))


if __name__ == "__main__":
    main()

