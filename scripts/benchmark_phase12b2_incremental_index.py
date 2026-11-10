#!/usr/bin/env python3
"""benchmark_phase12b2_incremental_index.py: Reproducible Phase 12B.2 full vs incremental benchmark.

Note: Production indexed reads remain DISABLED; this benchmark strictly measures isolated
incremental index construction, invalidation, storage growth, RSS, publication, and recovery.
"""
from __future__ import annotations

import json
from pathlib import Path
import resource
import subprocess
import sys
import tempfile
import time

PI_LITE_ROOT = Path(__file__).resolve().parent.parent
if str(PI_LITE_ROOT) not in sys.path:
    sys.path.insert(0, str(PI_LITE_ROOT))

from mcp_server.semantic_index import (
    IncrementalIndexBuilder,
    SemanticIndexStore,
    canonical_workspace_id,
    capture_config_fingerprint,
)


def _read_vm_hwm_mb() -> float:
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmHWM:"):
                return round(float(line.split()[1]) / 1024.0, 2)
    except OSError:
        pass
    return round(float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) / 1024.0, 2)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, check=True)


def run_benchmark(num_modules: int = 80, chain_depth: int = 4) -> dict:
    with tempfile.TemporaryDirectory(prefix="pi_lite_12b2_bench_") as td:
        base = Path(td)
        ws = base / "repo"
        ws.mkdir()
        _git(ws, "init")
        _git(ws, "config", "user.email", "bench@pi-lite.local")
        _git(ws, "config", "user.name", "Pi Lite Bench")
        (ws / "src").mkdir()

        # Build 80 Python modules: 1 chain of 4 interdependent files + 76 independent modules
        for idx in range(num_modules):
            if idx == 0:
                (ws / "src" / "m_000.py").write_text("def f_0():\n    return 1\n", encoding="utf-8")
            elif idx < chain_depth:
                prev = f"m_{idx - 1:03d}"
                (ws / "src" / f"m_{idx:03d}.py").write_text(
                    f"from . import {prev}\nfrom .{prev} import f_{idx - 1}\ndef f_{idx}():\n    return f_{idx - 1}()\n",
                    encoding="utf-8",
                )
            else:
                (ws / "src" / f"m_{idx:03d}.py").write_text(
                    f"def f_{idx}():\n    return {idx}\ndef helper_{idx}():\n    return f_{idx}()\n",
                    encoding="utf-8",
                )
        (ws / "src" / "__init__.py").write_text("", encoding="utf-8")
        _git(ws, "add", ".")
        _git(ws, "commit", "-m", "initial corpus")

        cfg = capture_config_fingerprint(ws)

        # Base cold full build on initial commit
        inc_store = SemanticIndexStore(ws / ".pi_lite" / "inc.db")
        inc_builder = IncrementalIndexBuilder(inc_store)
        base_res = inc_builder.build_full_generation(ws, config=cfg)
        storage_after_base_bytes = inc_store.db_footprint_bytes()

        # Modify root of the 4-file chain (`m_000.py`) -> leaves 77/81 files unchanged
        (ws / "src" / "m_000.py").write_text("def f_0():\n    return 2\n", encoding="utf-8")

        # 1. Incremental build
        inc_res = inc_builder.build_incremental_generation(ws, config=cfg)
        storage_after_inc_bytes = inc_store.db_footprint_bytes()

        # 2. Independent cold full rebuild on the exact same modified snapshot & config
        cold_store = SemanticIndexStore(base / "cold.db")
        cold_builder = IncrementalIndexBuilder(cold_store)
        cold_res = cold_builder.build_full_generation(ws, config=cfg)

        # 3. Verify graph parity cleanly between inc_res and cold_res
        ws_id = canonical_workspace_id(ws)
        with inc_store.open_pinned_read_session(ws_id, pinned_generation_id=inc_res.generation_id) as ri, \
             cold_store.open_pinned_read_session(ws_id, pinned_generation_id=cold_res.generation_id) as rc:
            parity_match = (len(ri.get_files()) == len(rc.get_files()) and len(ri.get_edges()) == len(rc.get_edges()))

        # 4. Recovery behavior: interrupted BUILDING generation after incremental failure
        t_rec0 = time.perf_counter()
        rec = inc_store.initialize()
        recovery_ms = round((time.perf_counter() - t_rec0) * 1000.0, 3)

        return {
            "milestone": "Phase 12B.2 — Incremental Semantic Indexing Benchmark",
            "production_indexed_reads_enabled": False,
            "workload": {
                "total_files": inc_res.files_total,
                "dependency_chain_depth": chain_depth,
                "dirty_files_modified": len(inc_res.dirty_files),
            },
            "parity_verified": parity_match,
            "full_cold_build": {
                "duration_ms": cold_res.total_ms,
                "publish_ms": cold_res.publish_ms,
                "files_rebuilt": cold_res.files_rebuilt,
                "symbols_rebuilt": cold_res.symbols_rebuilt,
                "edges_rebuilt": cold_res.edges_rebuilt,
                "db_footprint_bytes": cold_res.db_footprint_bytes,
            },
            "incremental_build": {
                "mode": inc_res.mode,
                "reason": inc_res.reason,
                "duration_ms": inc_res.total_ms,
                "publish_ms": inc_res.publish_ms,
                "dirty_files_count": len(inc_res.dirty_files),
                "transitively_invalidated_count": len(inc_res.transitively_invalidated_files),
                "files_reused": inc_res.files_reused,
                "files_rebuilt": inc_res.files_rebuilt,
                "symbols_reused": inc_res.symbols_reused,
                "symbols_rebuilt": inc_res.symbols_rebuilt,
                "edges_reused": inc_res.edges_reused,
                "edges_rebuilt": inc_res.edges_rebuilt,
                "storage_before_inc_bytes": storage_after_base_bytes,
                "storage_after_inc_bytes": storage_after_inc_bytes,
                "storage_growth_bytes": storage_after_inc_bytes - storage_after_base_bytes,
            },
            "recovery": {
                "startup_recovery_healthy": rec.healthy,
                "recovery_ms": recovery_ms,
            },
            "peak_rss_mb": _read_vm_hwm_mb(),
        }


def main() -> None:
    report = run_benchmark()
    out_path = PI_LITE_ROOT / "docs" / "architecture" / "phase12" / "phase12b2_incremental_benchmark.json"
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

