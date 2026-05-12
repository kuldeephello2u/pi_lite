# Observability & Metrics

Pi Lite provides transparent metrics for its internal state.

## Core Metrics
- **Node Count**: Total number of symbols, files, and modules indexed.
- **Edge Count**: Total number of relationships (calls, imports) mapped.
- **Indexing Latency**: Time taken to parse and index a file.
- **Query Throughput**: Number of X-ray requests handled.

## Event Ring
The substrate maintains a fixed-capacity ring buffer of recent events for real-time monitoring.
