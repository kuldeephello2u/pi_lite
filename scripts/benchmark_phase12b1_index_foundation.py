#!/usr/bin/env python3
"""benchmark_phase12b1_index_foundation.py: Reproducible Phase 12B.1 storage foundation telemetry.

Measures without claiming production query speedups (production indexed reads remain disabled):
1. Index creation & staging time
2. Generation publication latency
3. Pinned-read latency (median / p95 over 25 reads)
4. Storage footprint on disk (.db + -wal + -shm)
5. Peak RSS (Linux getrusage)
6. Startup / quarantine recovery latency
"""
from __future__ import annotations

import json
from pathlib import Path
import resource
import statistics
import sys
import tempfile
import time

PI_LITE_ROOT = Path(__file__).resolve().parent.parent
if str(PI_LITE_ROOT) not in sys.path:
    sys.path.insert(0, str(PI_LITE_ROOT))

from mcp_server.impact.models import ConfidenceTier, UnifiedImpactEdge
from mcp_server.semantic_index import (
    IndexedDependencyRecord,
    IndexedFileRecord,
    IndexedSymbolRecord,
    SemanticIndexStore,
)


def _read_proc_rss_mb() -> tuple[float, float]:
    """Read exact process VmHWM and VmRSS from /proc/self/status (Linux), avoiding inherited ru_maxrss inflation."""
    vm_hwm_kb = None
    vm_rss_kb = None
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmHWM:"):
                vm_hwm_kb = float(line.split()[1])
            elif line.startswith("VmRSS:"):
                vm_rss_kb = float(line.split()[1])
    except OSError:
        pass
    fallback_kb = float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    return (
        (vm_hwm_kb if vm_hwm_kb is not None else fallback_kb) / 1024.0,
        (vm_rss_kb if vm_rss_kb is not None else fallback_kb) / 1024.0,
    )


def run_benchmark(
    num_files: int = 100,
    symbols_per_file: int = 5,
    edges_count: int = 1000,
    read_iterations: int = 25,
) -> dict:
    with tempfile.TemporaryDirectory(prefix="pi_lite_12b1_bench_") as tmpdir:
        base = Path(tmpdir)
        db_path = base / ".pi_lite" / "semantic_index_v1.db"
        store = SemanticIndexStore(db_path)

        t_init0 = time.perf_counter()
        store.initialize()
        init_ms = (time.perf_counter() - t_init0) * 1000.0

        ws_id = "bench_workspace"
        gen_id = "gen_bench_1"

        t_stage0 = time.perf_counter()
        session = store.open_build_session(
            generation_id=gen_id,
            workspace_id=ws_id,
            source_snapshot_hash="bench_src_sha",
            config_fingerprint="bench_cfg_sha",
        )
        for fi in range(num_files):
            rel = f"src/mod_{fi:03d}.py"
            session.stage_file(IndexedFileRecord(rel, f"sha_{fi}", "python"))
            for si in range(symbols_per_file):
                uid = f"symbol:fn_{si}@{rel}"
                session.stage_symbol(
                    IndexedSymbolRecord(
                        symbol_uid=uid,
                        rel_path=rel,
                        name=f"fn_{si}",
                        kind="function",
                        line_start=si * 10 + 1,
                        is_exported=(si == 0),
                    )
                )
            if fi > 0:
                session.stage_dependency(
                    IndexedDependencyRecord(rel, f"src/mod_{fi - 1:03d}.py", "MODULE_IMPORT")
                )

        for ei in range(edges_count):
            src_file = f"src/mod_{ei % num_files:03d}.py"
            tgt_file = f"src/mod_{(ei + 1) % num_files:03d}.py"
            edge = UnifiedImpactEdge.create_direct_call(
                source=f"symbol:fn_{ei % symbols_per_file}@{src_file}",
                target=f"symbol:fn_0@{tgt_file}",
                confidence=1.0,
                evidence="Benchmark edge",
                line_number=(ei % 200) + 1,
            )
            session.stage_edge(edge)
        stage_ms = (time.perf_counter() - t_stage0) * 1000.0

        t_pub0 = time.perf_counter()
        session.validate()
        session.publish()
        pub_ms = (time.perf_counter() - t_pub0) * 1000.0
        session.close()

        read_latencies_ms: list[float] = []
        target_lookup = "symbol:fn_0@src/mod_001.py"
        for _ in range(read_iterations):
            t_r0 = time.perf_counter()
            with store.open_pinned_read_session(ws_id) as reader:
                _ = reader.get_edges(target_uid=target_lookup)
                _ = reader.get_symbols(rel_path="src/mod_001.py")
            read_latencies_ms.append((time.perf_counter() - t_r0) * 1000.0)

        footprint_bytes = store.db_footprint_bytes()

        # Interrupted BUILDING recovery measurement
        b2 = store.open_build_session(
            generation_id="gen_interrupted_bench",
            workspace_id=ws_id,
            source_snapshot_hash="bench_src_2",
            config_fingerprint="bench_cfg_sha",
        )
        b2.stage_file(IndexedFileRecord("src/mod_000.py", "sha_0_b", "python"))
        b2.checkpoint_building()
        if b2._conn is not None:
            b2._conn.close()
            b2._conn = None
        b2._closed = True
        if b2._writer_lock is not None:
            b2._writer_lock.release()
            b2._writer_lock = None

        t_rec0 = time.perf_counter()
        rec_rep = store.initialize()
        building_recovery_ms = (time.perf_counter() - t_rec0) * 1000.0

        # Corruption quarantine + recovery measurement
        with open(db_path, "r+b") as f:
            f.write(b"CORRUPT_HEADER_BENCHMARK_TEST")
        t_q0 = time.perf_counter()
        q_rep = store.initialize(quarantine_and_reset_on_corruption=True)
        quarantine_recovery_ms = (time.perf_counter() - t_q0) * 1000.0

        peak_rss_mb, current_rss_mb = _read_proc_rss_mb()

        sorted_reads = sorted(read_latencies_ms)
        p95_idx = min(len(sorted_reads) - 1, int(0.95 * len(sorted_reads)))

        return {
            "milestone": "Phase 12B.1 — Semantic Index Foundation Benchmark",
            "production_indexed_reads_enabled": False,
            "workload": {
                "files": num_files,
                "symbols": num_files * symbols_per_file,
                "edges": edges_count,
                "read_iterations": read_iterations,
            },
            "measurements": {
                "store_initialize_ms": round(init_ms, 3),
                "index_staging_ms": round(stage_ms, 3),
                "validate_and_publish_ms": round(pub_ms, 3),
                "total_creation_ms": round(stage_ms + pub_ms, 3),
                "pinned_read_p50_ms": round(statistics.median(sorted_reads), 3),
                "pinned_read_p95_ms": round(sorted_reads[p95_idx], 3),
                "storage_footprint_bytes": footprint_bytes,
                "storage_footprint_kb": round(footprint_bytes / 1024.0, 2),
                "building_recovery_ms": round(building_recovery_ms, 3),
                "recovered_building_count": len(rec_rep.recovered_building_generations),
                "quarantine_recovery_ms": round(quarantine_recovery_ms, 3),
                "quarantine_fallback_to_cold": q_rep.fallback_to_cold,
                "peak_rss_mb": round(peak_rss_mb, 2),
                "current_rss_mb": round(current_rss_mb, 2),
            },
        }


def main() -> None:
    report = run_benchmark()
    out_path = PI_LITE_ROOT / "docs" / "architecture" / "phase12" / "phase12b1_foundation_benchmark.json"
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
