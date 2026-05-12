# Query Budgeting

All X-ray queries are subject to strict operational bounds to ensure low-latency and predictable resource usage.

## Default Bounds
- **Max Depth**: 5 levels for dependency tracing.
- **Max Nodes**: 500 nodes per query response.
- **Timeout**: 1000ms per request.

## Budget Headers
Clients can specify `budget_ms` in JSON-RPC requests to adjust the temporal bound.
