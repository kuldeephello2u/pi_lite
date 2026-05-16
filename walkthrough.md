# Validation Walkthrough: v0.1.4 Phase C — Config and Constant URL Resolution

I have successfully validated the commit `b0fa1b19f5cc6ab1458069e88a171f64d85515c8` for the `pi_lite` project.

## Summary of Results

| Layer | Status | Observation |
|---|---|---|
| **Rust Core** | ✅ PASS | 14 tests passed (+2 new tests for constant resolution). |
| **Architectural Invariants** | ✅ PASS | No Python topology fallbacks. |
| **Dart Constant Resolution** | ✅ PASS | `"$prefix/path"` and `prefix + "/path"` resolved in same-file contexts. |
| **TS Template Strings** | ✅ PASS | Recursive template strings ( `${ADMIN}/logs` where `ADMIN` is `${BASE}/admin`) resolved. |
| **Dynamic Matching** | ✅ PASS | `/api/admin/users/$userId` correctly matches `/api/admin/users/{user_id}` (confidence 87). |

## Detailed Observations

### 1. Constant Resolution
Verified that the Rust substrate now recursively resolves constants within the same file for both Dart and TypeScript:
- **Dart Example**:
  ```dart
  const adminPrefix = "/api/admin";
  final statsUrl = adminPrefix + "/stats"; // Resolved to /api/admin/stats
  ```
- **TS Example**:
  ```typescript
  const BASE = "/api/v1";
  const ADMIN = `${BASE}/admin`;
  const logsPath = `${ADMIN}/logs`; // Resolved to /api/v1/admin/logs
  ```

### 2. Dynamic Route Matching
The `route_match_confidence` logic successfully handles variable interpolation in client paths:
- **Client**: `/api/admin/users/$userId`
- **Server**: `/api/admin/users/{user_id}`
- **Match**: Detected with **87% confidence**.

### 3. Latency & Performance
- **Files Scanned**: 645
- **Cold Latency**: ~1202 ms
- **Warm Latency**: ~1004 ms (includes metadata check for 645 files).
- **Cache**: Substrate cache correctly invalidates and re-indexes on file changes.

## Validation Metrics

- **HEAD SHA**: `b0fa1b19f5cc6ab1458069e88a171f64d85515c8`
- **Client Calls**: 45 (Baseline) -> 48 (with test files)
- **Route Links**: 90 (Baseline) -> 94 (with test files)

## Readiness
The commit is stable. All additive fields (`api_schemas`, `route_schemas`, `websocket_messages`) are preserved and functional.
