# Validation Walkthrough: v0.1.4 Phase D.1 — Client/Server Role Disambiguation

I have successfully validated the commit `b01d849f2b2c834a219c5ddd63961feb41ef2256` for the `pi_lite` project.

## Summary of Results

| Layer | Status | Observation |
|---|---|---|
| **Rust Core** | ✅ PASS | 14 tests passed (including new `client_files_do_not_emit_server_routes`). |
| **Architectural Invariants** | ✅ PASS | No Python topology fallbacks. |
| **Ghost Route Elimination** | ✅ PASS | Frontend files (Dart/TS) now show `http_routes: 0`. |
| **Link Integrity** | ✅ PASS | `route_links` dropped from 90 to 45 (eliminating ghost matches). |
| **Performance** | ✅ IMPROVED | Latency dropped by ~35% (Cold: 880ms, Warm: 590ms). |

## Detailed Observations

### 1. Role Disambiguation
The scanner now correctly distinguishes between file types. In `option-chain-app`:
- **Frontend Files**: `frontend/lib/services/admin_service.dart` now has **0 http_routes** (down from ~30) but still preserves **30 client_calls**.
- **Backend Files**: `backend/auth/admin_routes.py` still correctly reports **18 http_routes**.
- **Global Impact**: Total `http_routes` count dropped from **1125** to **1074**.

### 2. Route Link Accuracy
Previously, each client call matched both the real server route and a "ghost" server route in the frontend file.
- **Baseline (Phase D)**: 45 calls -> 90 links.
- **Current (Phase D.1)**: 45 calls -> **45 links**.
Each link now represents a high-fidelity cross-process boundary.

### 3. Latency Metrics
The refactor has significantly optimized the scan path:
- **Cold Latency**: ~879 ms (Previous: ~1318 ms)
- **Warm Latency**: ~593 ms (Previous: ~994 ms)

## Validation Metrics

- **HEAD SHA**: `b01d849f2b2c834a219c5ddd63961feb41ef2256`
- **http_routes**: 1125 -> 1074
- **client_calls**: 45 (Stable)
- **route_links**: 90 -> 45
- **Frontend files with ghost routes**: 0

## Readiness
The commit is highly stable and provides much cleaner signal-to-noise ratio in the topology dashboard.
