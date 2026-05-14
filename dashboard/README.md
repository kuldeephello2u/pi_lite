# Pi Lite Telemetry Dashboard

Lightweight, local-first dashboard for monitoring Pi Lite operational health and MCP tool telemetry.

This dashboard is read-only telemetry. It does not affect MCP responses, graph semantics, IDE behavior, or agent decisions.

## Features

- **System Status**: Real-time node/edge counts, RSS usage, and snapshot metrics.
- **MCP Tool Telemetry**: Usage, latency, retries, failures, and abandonment signals.
- **Cache Performance**: Hit/miss rates and eviction tracking for the deterministic impact cache.
- **Security Topology**: Live reporting of security flows and boundary observations.
- **Provenance**: Source paths and confidence labels for telemetry inputs.

## Requirements

- Python 3.x
- Pi Lite substrate running to generate logs and reports

## Usage

Start the dashboard server:

```bash
python dashboard/server.py
```

Open in your browser: [http://127.0.0.1:8765](http://127.0.0.1:8765)

## Telemetry Rules

Dashboard colors are diagnostic only:

- **RED**: multiple high-risk telemetry indicators.
- **YELLOW**: single indicator such as latency above 250ms, failure rate above 10%, or abandonment above 25%.
- **GREEN**: stable usage telemetry.

Outcome events are telemetry labels only. They must not automatically change graph semantics, risk scoring, MCP behavior, IDE behavior, or agent behavior.
