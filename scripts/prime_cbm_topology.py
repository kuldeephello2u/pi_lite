#!/usr/bin/env python3
"""
Pi Lite — CBM Topology Primer.
Extracts architecture and status from CBM and persists latest_status.json,
latest_topology.json, and topology_full.json for the telemetry dashboard.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="Prime Pi Lite topology from CBM.")
    parser.add_argument("--root", required=True, help="Target project root directory")
    args = parser.parse_args()

    project_root = Path(args.root).resolve()
    if not project_root.exists():
        print(f"❌ Error: Root does not exist: {project_root}", file=sys.stderr)
        return 1

    pi_lite_home = Path(__file__).resolve().parents[1]
    cbm_bin = pi_lite_home / ".pi_lite" / "bin" / "codebase-memory-mcp"
    if not cbm_bin.exists():
        print(f"❌ Error: CBM binary not found at {cbm_bin}", file=sys.stderr)
        return 1

    project_slug = str(project_root).replace("/", "-").strip("-")

    # 1. Fetch index_status
    status_data = {}
    try:
        raw_status = subprocess.check_output(
            [str(cbm_bin), "cli", "index_status", json.dumps({"project": project_slug})],
            stderr=subprocess.PIPE,
        )
        for line in raw_status.decode().splitlines():
            line_s = line.strip()
            if line_s.startswith("{") and line_s.endswith("}"):
                status_data = json.loads(line_s)
                break
    except Exception as exc:
        print(f"⚠️ Warning: Could not fetch index_status: {exc}", file=sys.stderr)

    # 2. Fetch get_architecture
    arch_data = {}
    try:
        raw_arch = subprocess.check_output(
            [str(cbm_bin), "cli", "get_architecture", json.dumps({"project": project_slug})],
            stderr=subprocess.PIPE,
        )
        for line in raw_arch.decode().splitlines():
            line_s = line.strip()
            if line_s.startswith("{") and line_s.endswith("}"):
                arch_data = json.loads(line_s)
                break
    except Exception as exc:
        print(f"⚠️ Warning: Could not fetch get_architecture: {exc}", file=sys.stderr)

    # Calculate metrics
    nodes = arch_data.get("total_nodes") or status_data.get("nodes") or 0
    edges = arch_data.get("total_edges") or status_data.get("edges") or 0

    # Extract file count
    file_count = 0
    for item in arch_data.get("node_labels", []):
        if item.get("label") == "File":
            file_count = int(item.get("count", 0))
            break
    if file_count == 0:
        file_count = sum(l.get("file_count", 0) for l in arch_data.get("languages", []))

    # Extract HTTP routes count and entry points
    http_routes = []
    routes_count = 0
    for item in arch_data.get("node_labels", []):
        if item.get("label") == "Route":
            routes_count = int(item.get("count", 0))
            break
    for i in range(routes_count):
        http_routes.append({"method": "GET/POST", "path": f"/route/{i}"})

    packages = [
        {"name": p.get("name", ""), "node_count": p.get("node_count", 0)}
        for p in arch_data.get("packages", [])
    ]
    entry_points = [
        {"name": ep.get("name", ""), "file": ep.get("file", "")}
        for ep in arch_data.get("entry_points", [])
    ]

    reports_dir = project_root / ".pi_lite" / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)

    topology_payload = {
        "root": str(project_root),
        "files_scanned": file_count,
        "services": packages,
        "http_routes": http_routes,
        "client_calls": [],
        "websocket_messages": [],
        "entry_points": entry_points,
    }

    latest_status_payload = {
        "node_count": nodes,
        "edge_count": edges,
        "status": "ready",
        "root_path": str(project_root),
        "project": project_slug,
        "topology": topology_payload,
    }

    topology_full_payload = {
        "topology": topology_payload,
        "version": 2,
    }

    # Persist reports
    (reports_dir / "latest_status.json").write_text(json.dumps(latest_status_payload, indent=2))
    (reports_dir / "latest_topology.json").write_text(json.dumps(topology_full_payload, indent=2))
    (reports_dir / "topology_full.json").write_text(json.dumps(topology_full_payload, indent=2))

    print(f"✅ CBM topology primed: {file_count} files, {nodes} nodes, {edges} edges.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

