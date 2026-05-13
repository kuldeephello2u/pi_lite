# Pi Lite Agent Observability Dashboard

Lightweight, local-first dashboard for monitoring Pi Lite's operational health and MCP tool effectiveness.

## Features

- **System Status**: Real-time node/edge counts, RSS usage, and snapshot metrics.
- **Tool Effectiveness**: Behavioral analysis of MCP tool usage (retries, failures, abandonment).
- **Cache Performance**: Hit/miss rates and eviction tracking for the deterministic impact cache.
- **Security Topology**: Live tracking of security flows and boundary violations.

## Requirements

- Python 3.x
- Pi Lite substrate running (to generate logs/reports)

## Usage

Start the dashboard server:

```bash
python dashboard/server.py
```

Open in your browser: [http://127.0.0.1:8765](http://127.0.0.1:8765)

## Effectiveness Rules

A tool signal changes based on:
- **RED**: Multiple high-risk indicators.
- **YELLOW**: Single indicator (e.g., Latency > 250ms, Failure > 10%, Abandonment > 25%).
- **GREEN**: Stable and effective usage.
