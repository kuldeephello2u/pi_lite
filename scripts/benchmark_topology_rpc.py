#!/usr/bin/env python3
"""Benchmark Rust-owned topology RPC methods.

This script talks directly to the Pi Lite Unix socket and measures the runtime
latency of `scan_topology` and `trace_service_flow` against a target workspace.
It does not call any Python topology scanner or fallback path.
"""
from __future__ import annotations

import argparse
import json
import socket
import statistics
import struct
import time
from pathlib import Path
from typing import Any

DEFAULT_SOCKET = "/tmp/pi_lite_xray.sock"


def rpc_call(sock_path: str, method: str, params: dict[str, Any], req_id: int) -> dict[str, Any]:
    payload = json.dumps({"id": req_id, "method": method, "params": params}).encode("utf-8")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(30)
        sock.connect(sock_path)
        sock.sendall(struct.pack(">I", len(payload)) + payload)
        raw_len = recv_exact(sock, 4)
        msg_len = struct.unpack(">I", raw_len)[0]
        body = recv_exact(sock, msg_len)
    response = json.loads(body.decode("utf-8"))
    if response.get("status") != "ok":
        raise RuntimeError(json.dumps(response, indent=2, sort_keys=True))
    return response


def recv_exact(sock: socket.socket, n: int) -> bytes:
    chunks: list[bytes] = []
    remaining = n
    while remaining:
        chunk = sock.recv(remaining)
        if not chunk:
            raise RuntimeError("Socket closed before full RPC response was received")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def measure(sock_path: str, method: str, params: dict[str, Any], runs: int, start_id: int) -> dict[str, Any]:
    samples: list[float] = []
    last_result: dict[str, Any] | None = None
    for idx in range(runs):
        t0 = time.perf_counter()
        response = rpc_call(sock_path, method, params, start_id + idx)
        samples.append((time.perf_counter() - t0) * 1000)
        last_result = response.get("result") or {}

    sorted_samples = sorted(samples)
    p95_idx = round(0.95 * (len(sorted_samples) - 1)) if sorted_samples else 0
    return {
        "method": method,
        "runs": runs,
        "avg_ms": round(statistics.mean(samples), 3) if samples else 0,
        "min_ms": round(min(samples), 3) if samples else 0,
        "max_ms": round(max(samples), 3) if samples else 0,
        "p95_ms": round(sorted_samples[p95_idx], 3) if samples else 0,
        "samples_ms": [round(v, 3) for v in samples],
        "summary": summarize_result(method, last_result or {}),
    }


def summarize_result(method: str, result: dict[str, Any]) -> dict[str, Any]:
    if method == "scan_topology":
        return {
            "root": result.get("root"),
            "services": len(result.get("services", [])),
            "http_routes": len(result.get("http_routes", [])),
            "proto_rpcs": len(result.get("proto_rpcs", [])),
            "topics": len(result.get("topics", [])),
            "deployments": len(result.get("deployments", [])),
            "files_scanned": result.get("files_scanned", 0),
            "file_facts": len(result.get("file_facts", [])),
            "truncated": bool(result.get("truncated")),
        }
    return {
        "root": result.get("root"),
        "service": result.get("service"),
        "http_routes": len(result.get("http_routes", [])),
        "proto_rpcs": len(result.get("proto_rpcs", [])),
        "topics": len(result.get("topics", [])),
        "deployments": len(result.get("deployments", [])),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark Pi Lite Rust topology RPC latency")
    parser.add_argument("--root", required=True, help="Target repository root to scan")
    parser.add_argument("--socket", default=DEFAULT_SOCKET, help="Pi Lite Unix socket path")
    parser.add_argument("--service", default="backend", help="Service name for trace_service_flow")
    parser.add_argument("--runs", type=int, default=5, help="Number of runs per method")
    args = parser.parse_args()

    root = str(Path(args.root).resolve())
    if not Path(root).exists():
        raise SystemExit(f"Target root does not exist: {root}")
    if not Path(args.socket).exists():
        raise SystemExit(
            f"Pi Lite socket not found: {args.socket}\n"
            f"Start substrate first: bash pi_lite_start.sh --root {root}"
        )

    correlation = {
        "agent": "benchmark",
        "task_id": "topology_rpc_benchmark",
        "workspace": root,
        "intent": "measure_rust_topology_latency",
    }

    report = {
        "root": root,
        "socket": args.socket,
        "runs": args.runs,
        "results": [
            measure(args.socket, "scan_topology", {"root": root, **correlation}, args.runs, 1),
            measure(args.socket, "trace_service_flow", {"root": root, "service": args.service, **correlation}, args.runs, 10_001),
        ],
    }
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
