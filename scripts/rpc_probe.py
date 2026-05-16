#!/usr/bin/env python3
"""Canonical Pi Lite Unix-socket JSON-RPC probe.

Always sends an `id` field so diagnostic scripts follow the same JSON-RPC
shape as the MCP bridge.
"""
from __future__ import annotations

import argparse
import json
import socket
import struct
import sys
from typing import Any


def parse_params(value: str | None) -> dict[str, Any]:
    if not value:
        return {}
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"Invalid --params JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise SystemExit("--params must decode to a JSON object")
    return parsed


def call_rpc(socket_path: str, method: str, params: dict[str, Any], req_id: str, timeout: float) -> dict[str, Any]:
    payload = json.dumps({
        "jsonrpc": "2.0",
        "id": req_id,
        "method": method,
        "params": params,
    }).encode("utf-8")

    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        sock.connect(socket_path)
        sock.sendall(struct.pack(">I", len(payload)) + payload)
        raw_len = sock.recv(4)
        if len(raw_len) != 4:
            raise RuntimeError("RPC response missing length prefix")
        length = int.from_bytes(raw_len, "big")
        chunks: list[bytes] = []
        remaining = length
        while remaining > 0:
            chunk = sock.recv(remaining)
            if not chunk:
                raise RuntimeError("RPC response ended before full payload was received")
            chunks.append(chunk)
            remaining -= len(chunk)
    response = json.loads(b"".join(chunks))
    if not isinstance(response, dict):
        raise RuntimeError("RPC response was not a JSON object")
    return response


def main() -> int:
    parser = argparse.ArgumentParser(description="Probe the Pi Lite Rust substrate over Unix socket JSON-RPC")
    parser.add_argument("--socket", default="/tmp/pi_lite_xray.sock", help="Unix socket path")
    parser.add_argument("--method", default="status", help="RPC method to call")
    parser.add_argument("--params", default="{}", help="JSON object params")
    parser.add_argument("--id", default="probe-1", help="JSON-RPC id")
    parser.add_argument("--timeout", type=float, default=5.0, help="socket timeout seconds")
    args = parser.parse_args()

    try:
        response = call_rpc(args.socket, args.method, parse_params(args.params), args.id, args.timeout)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc), "socket": args.socket, "method": args.method}, indent=2), file=sys.stderr)
        return 1

    print(json.dumps(response, indent=2, sort_keys=True))
    status = str(response.get("status", "ok")).lower()
    if status == "error" or "error" in response:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
