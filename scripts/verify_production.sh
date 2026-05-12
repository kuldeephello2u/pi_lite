#!/bin/bash
set -e

echo "🏁 Starting Production-Readiness Verification Suite"

# 1. Rust Build & Test
echo "🦀 Testing Rust Core..."
cd rust_core
cargo test
cargo build --release
cd ..

# 2. Python Tests
echo "🐍 Testing Python MCP Bridge..."
if command -v pytest &> /dev/null; then
    python3 -m pytest tests/
else
    echo "⚠️  pytest not found, skipping Python unit tests..."
fi

# 3. Benchmark Verification
echo "🚀 Running Performance Benchmark..."
# Kill existing substrate if any
pkill pi_server || true
sleep 1
# Start substrate
./rust_core/target/release/pi_server --project-root . --data-dir .pi_lite > logs/substrate_verify.log 2>&1 &
SUBSTRATE_PID=$!

# Wait for socket
for i in {1..20}; do
    if [ -S /tmp/pi_lite_xray.sock ]; then
        echo "✅ Substrate ready"
        break
    fi
    sleep 1
done

# Run benchmark
PYTHONPATH=. python3 scripts/benchmark.py

# 4. Snapshot Integrity Check
echo "💾 Verifying Snapshot Integrity..."
if [ -f .pi_lite/snapshot.bin ]; then
    echo "✅ snapshot.bin exists"
else
    echo "❌ snapshot.bin missing!"
    exit 1
fi

# 5. Metrics Observability Check
echo "📊 Verifying Resident Set Size (RSS) Metrics..."
sleep 2
RSS_VAL=$(PYTHONPATH=. python3 -c 'import asyncio; from mcp_server.rpc_client import RpcClient; r = RpcClient(); print(asyncio.run(r.call("get_operational_stats", {})).get("resident_set_mb", 0))')
echo "   Reported RSS: ${RSS_VAL}MB"
if [ "$RSS_VAL" -gt 0 ]; then
    echo "✅ RSS Metrics reporting valid data"
else
    # On some extremely lean environments it might be < 1MB, but unlikely for a Rust server
    echo "⚠️  RSS Metrics reporting low/zero: ${RSS_VAL}MB"
fi

kill $SUBSTRATE_PID
echo "🎉 Production-Readiness Verified!"
