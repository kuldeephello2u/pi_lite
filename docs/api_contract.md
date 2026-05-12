# Pi Lite API Contract: Antigravity X-Ray MCP Tools

This document defines the public MCP contract for Pi Lite as a codebase X-ray engine. These tools are designed for IDE agents that need fast, accurate, low-noise context before planning or editing.

## Design Policy

1. **One Tool, One Question**
   Each tool answers a specific codebase question.

2. **Return Answers, Not Dumps**
   Prefer summaries, risk labels, compact lists, and next checks over raw ASTs or full graphs.

3. **Stable Shape**
   Keep response fields stable. Add optional fields instead of breaking existing callers.

4. **Fast Enough For Planning**
   Most tools should respond in under 200ms, with Rust-side caches used before Python-side fallbacks.

5. **Read-Only By Default**
   Core X-ray tools must not modify the workspace.

## Standard Response Envelope

All X-ray tools should return this shape:

```json
{
  "summary": "Short human-readable answer.",
  "insight": {
    "risk": "low",
    "confidence": 0.9,
    "scope": "file"
  },
  "data": {},
  "actions": ["Optional next step suggestion."],
  "meta": {
    "latency_ms": 0,
    "cached": true
  }
}
```

### Envelope Fields

- `summary`: direct answer Antigravity can use in planning.
- `insight.risk`: `low`, `medium`, or `high`.
- `insight.confidence`: number from `0.0` to `1.0`.
- `insight.scope`: `file`, `symbol`, `service`, or `system`.
- `data`: structured details for deeper reasoning.
- `actions`: suggested checks, tests, or follow-up inspections.
- `meta.latency_ms`: end-to-end tool latency.
- `meta.cached`: whether the result came from cache.

## Tool Signatures

### `get_codebase_xray`

High-level system understanding.

Input:

```json
{
  "root": ".",
  "depth": "shallow"
}
```

Output:

```json
{
  "summary": "3 services detected. Billing has the highest coupling.",
  "insight": {
    "risk": "medium",
    "confidence": 0.9,
    "scope": "system"
  },
  "data": {
    "services": ["auth", "billing", "gateway"],
    "languages": ["python", "go", "typescript"],
    "hotspots": ["billing/processor.py"],
    "entry_points": ["gateway/routes.ts"],
    "coupling_score": 0.78,
    "graph_density": 0.62
  },
  "actions": ["Inspect billing/processor.py before large refactors."],
  "meta": {
    "latency_ms": 120,
    "cached": true
  }
}
```

### `trace_connection`

Find how two files, symbols, or services connect.

Input:

```json
{
  "source": "auth/login.py",
  "target": "billing/payment.go",
  "max_depth": 5
}
```

Output:

```json
{
  "summary": "Auth reaches Billing through the gateway API.",
  "insight": {
    "risk": "medium",
    "confidence": 0.85,
    "scope": "service"
  },
  "data": {
    "path": ["auth/login.py", "gateway/api.ts", "billing/payment.go"],
    "type": "sync_call_chain",
    "hops": 3
  },
  "actions": ["Check gateway/api.ts request validation."],
  "meta": {
    "latency_ms": 90,
    "cached": false
  }
}
```

### `get_impact_preview`

Preview what may be affected by changing a file, symbol, or service.

Input:

```json
{
  "target": "billing/processor.py",
  "change_type": "modify"
}
```

Output:

```json
{
  "summary": "23 files across billing and notifications may be affected.",
  "insight": {
    "risk": "high",
    "confidence": 0.92,
    "scope": "system"
  },
  "data": {
    "affected_files": 23,
    "affected_services": ["billing", "notifications"],
    "critical_paths": ["refund_flow", "invoice_generation"],
    "blast_radius_score": 0.81
  },
  "actions": ["Run billing integration tests.", "Check refund_flow before applying the change."],
  "meta": {
    "latency_ms": 110,
    "cached": false
  }
}
```

### `query_symbol_graph`

Return definition, usage, and fan-in/fan-out for a symbol.

Input:

```json
{
  "symbol": "process_payment"
}
```

Output:

```json
{
  "summary": "process_payment is used in 12 locations across billing and gateway.",
  "insight": {
    "risk": "medium",
    "confidence": 0.88,
    "scope": "symbol"
  },
  "data": {
    "defined_in": "billing/processor.py",
    "used_in": ["gateway/api.ts", "billing/refund.py"],
    "fan_in": 12,
    "fan_out": 5
  },
  "actions": ["Review billing/refund.py before changing this symbol."],
  "meta": {
    "latency_ms": 60,
    "cached": true
  }
}
```

### `map_service_dependencies`

Return compact service topology.

Input:

```json
{}
```

Output:

```json
{
  "summary": "Billing depends on Auth and Payment Gateway.",
  "insight": {
    "risk": "low",
    "confidence": 0.95,
    "scope": "system"
  },
  "data": {
    "graph": {
      "auth": [],
      "billing": ["auth", "payment_gateway"],
      "gateway": ["auth", "billing"]
    }
  },
  "actions": ["Check billing when modifying auth service contracts."],
  "meta": {
    "latency_ms": 80,
    "cached": true
  }
}
```

### `simulate_change`

Predict likely failures for a proposed diff.

Input:

```json
{
  "file": "billing/processor.py",
  "diff": "unified diff or proposed patch"
}
```

Output:

```json
{
  "summary": "The change is likely to affect refund and invoice flows.",
  "insight": {
    "risk": "high",
    "confidence": 0.84,
    "scope": "system"
  },
  "data": {
    "failure_probability": 0.67,
    "likely_failures": ["refund_flow", "invoice_generation"],
    "suggested_checks": ["billing integration tests", "invoice snapshot tests"]
  },
  "actions": ["Run refund_flow tests after applying the change."],
  "meta": {
    "latency_ms": 140,
    "cached": false
  }
}
```

## Observability Tools

Tools that record outcomes, traces, or runtime state are allowed, but they are not part of the core X-ray contract. They should be documented as diagnostics or feedback loops, not as edit authority.

## Error Response

When a tool fails, return the standard envelope with an error payload in `data`:

```json
{
  "summary": "Could not trace the requested connection.",
  "insight": {
    "risk": "medium",
    "confidence": 0.0,
    "scope": "system"
  },
  "data": {
    "error": {
      "code": "INVALID_INPUT",
      "message": "source is required",
      "context": {
        "field": "source"
      }
    }
  },
  "actions": ["Provide both source and target."],
  "meta": {
    "latency_ms": 2,
    "cached": false
  }
}
```
