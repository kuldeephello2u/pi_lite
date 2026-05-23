# Guidance: Lightweight Live HTTP Smoke Testing & Avoiding Event Loop Collisions

## The Problem with In-Process Async Test Runners

In modern, high-performance async backends (such as those using FastAPI, Uvicorn, and async database connection pools like `asyncpg`), running in-process tests with tools like `TestClient` or spawning temporary in-process test runners often causes severe event loop collisions.

This occurs because:
1. **Asyncpg Connection Pools**: `asyncpg` binds its connection sockets and pools tightly to the running asyncio event loop.
2. **Loop Contention**: Spawning a separate in-process `TestClient` or `pytest` runner attempts to initialize, run, and close its own loop. When both loops try to query the same connection pool or run in the same OS process thread, the loops collide, causing:
   - `RuntimeError: Timeout context manager should be used inside a task`
   - `RuntimeError: Event loop is closed`
   - Stalled database queries and broken connection pool sockets.

---

## Standardized Solution: Lightweight Loopback Live HTTP Smoke Tests

Instead of spawning heavy, in-process test runners that conflict with active async loops, Pi-Lite recommends and standardizes **Lightweight Live HTTP Smoke Testing** using native loopback queries (such as `curl`).

### How It Works
1. **Start the Live Server**: Run the FastAPI production or development monolith on a dedicated loopback port (e.g., `http://127.0.0.1:8000`).
2. **Execute Lightweight Queries**: Query the live endpoints using non-disruptive, out-of-process CLI HTTP clients (`curl`) or lightweight, non-async test scripts.
3. **Verify Responses**: Validate HTTP response status codes and lightweight payload assertions directly against the active, running server.

### Example: Live Smoke Test Script
Instead of:
```python
# AVOID: Spawning TestClient that collides with the running async database loop
from fastapi.testclient import TestClient
from backend.main import app

def test_api():
    client = TestClient(app)
    response = client.get("/api/chain")
    assert response.status_code == 200
```

Use a lightweight curl-based smoke runner:
```bash
#!/usr/bin/env bash
# RECOMMENDED: Out-of-process lightweight HTTP smoke test

PORT=${PORT:-8000}
URL="http://127.0.0.1:$PORT/api/chain"

echo "Checking live option chain endpoint: $URL"
STATUS=$(curl -s -o /dev/null -w "%{http_code}" "$URL")

if [ "$STATUS" -eq 200 ]; then
  echo "✅ Live HTTP smoke test passed! Status 200 received."
  exit 0
else
  echo "❌ Live HTTP smoke test failed! Status: $STATUS"
  exit 1
fi
```

### Key Benefits
* **Zero Event Loop Collision**: Out-of-process requests go through the standard network/socket interface, completely isolating the test client's loop from the server's loop.
* **True Integration Testing**: Tests the actual deployment stack (Uvicorn, FastAPI, connection pooling, and network bindings) under realistic operating conditions.
* **Fast and Fail-Safe**: Avoids heavy framework startup/shutdown cycles, delivering instant feedback on route availability.
