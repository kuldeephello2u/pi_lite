# Pi Lite v0.1.3 Release Notes

Theme: higher structural accuracy for full-stack agent workflows without sacrificing Rust-owned performance.

## Summary

v0.1.3 improves Pi Lite's usefulness on real multi-surface applications such as `option-chain-app` by making frontend/backend relationships visible and deterministic.

This release keeps the v0.1.x architecture boundary intact:

```text
Rust substrate -> production analysis and topology ownership
Python bridge  -> MCP/dashboard wrapper only
Dashboard      -> read-only observability
Antigravity    -> planning, editing, validation, and outcome reporting
```

## Highlights

### FastAPI and WebSocket accuracy

The Rust topology engine now resolves FastAPI router prefixes and classifies WebSocket routes explicitly.

Example:

```python
router = APIRouter(prefix="/api/live")

@router.get("/chain")
def chain():
    pass

@router.websocket("/stream")
async def stream(ws):
    pass
```

Pi Lite now reports:

```text
GET /api/live/chain
WEBSOCKET /api/live/stream
```

### Flutter/Dart structural visibility

Pi Lite now indexes `.dart` files in the Rust indexing pipeline using a conservative structural adapter.

It extracts:

- Dart classes
- mixins, enums, and extensions
- function and method-like declarations
- call names
- import IR nodes

The adapter is intentionally conservative. It provides structural visibility for agent planning, not full Dart type semantics.

### Cross-layer route linking

The Rust topology engine now detects literal client API calls from Dart/Flutter, JavaScript, TypeScript, and React-style files, then links them to backend routes when method and path match deterministically.

Example:

```dart
await http.get(Uri.parse('/api/live/chain'));
```

links to:

```python
@router.get('/chain')
```

when the router prefix resolves to `/api/live`.

Route links include:

- client file
- client service
- client method/path
- server file
- server service
- server method/path
- confidence

### Dashboard and report visibility

The telemetry dashboard and `scripts/effectiveness_report.py` now expose cross-layer route link summaries, including examples and WebSocket link counts.

## Validation Focus

Before tagging v0.1.3, run:

```bash
bash scripts/smoke_release.sh
python scripts/check_architecture_invariants.py
cargo check --manifest-path rust_core/Cargo.toml --workspace
cargo test --manifest-path rust_core/Cargo.toml --workspace
python -m py_compile mcp_server/server.py dashboard/summary.py dashboard/server.py scripts/effectiveness_report.py scripts/benchmark_topology_rpc.py
cd vscode_extension && npm ci && npm run compile
```

Against `option-chain-app`, verify:

- FastAPI prefixed routes are resolved.
- `WEBSOCKET` routes are detected.
- `.dart` files are indexed.
- `client_calls` and `route_links` appear in topology output.
- `/api/summary.route_link_summary` is populated.
- dashboard Route Links panel renders.
- effectiveness report includes `## Cross-Layer Route Links`.

## Performance Expectation

The release is designed to preserve warm-cache topology performance. In validation sessions against `option-chain-app`, warm topology queries remained well below the original 1.5s topology budget.

## Constraints Preserved

- No Python production topology fallback.
- No public MCP tool renames.
- No save-blocking or enforcement logic.
- No autonomous editing authority.
- No dashboard-owned analysis.
- Rust remains the production source of structural truth.

## Advisory Interpretation

Route links are deterministic structural matches between literal client API paths and server route paths. They are useful evidence for agent planning and impact review, but they do not prove runtime behavior, authentication correctness, or business-domain correctness.
