# Service Topology Baseline

Pi Lite now has a verified service-topology semantics baseline for option-chain-app.

Capabilities:
- FastAPI route detection
- WebSocket endpoint detection
- Redis ingress detection
- ZMQ bind/connect flow detection
- background worker detection
- deterministic topology output ordering
- project-root isolated topology scanning

Verified option-chain-app examples:
- FastAPI routes: about 130
- WebSocket endpoint: /ws/chain
- Redis publish channel: market_data
- ZMQ PUB bind endpoint: tcp://*:{self.port}
- Background workers: asyncio tasks, FastAPI background tasks, and loop workers

Latest reported clean scan:
- websocket endpoints: 1
- worker count: about 15
- deterministic scan output: verified across two runs

Baseline caveats:
- Redis detection is regex-based and may still produce false positives for generic variables named r.
- ZMQ endpoint extraction supports literals and simple dynamic endpoints, not full runtime construction.
- This is topology inference, not runtime observability.

Recommended local tag:
v0.4.3-service-topology-baseline
