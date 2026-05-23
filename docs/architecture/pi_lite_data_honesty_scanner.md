# RFC: Passive "Data Honesty & Semantic Risk Scanner" for Pi Lite

This RFC proposes a passive analysis extension to **Pi Lite** to automate the detection, semantic classification, and graph impact tracing of mock, dummy, fake, or sample data fallbacks within production application paths.

---

## 1. Context & Motivation

Pi Lite currently excels at **structural and topological observability** (resolving API routes, files, imports, classes, functions, and database schemas). However, it lacks deep awareness of **business/data semantics**. 

Specifically, Pi Lite cannot natively differentiate between:
- Realistic-looking market pricing formulas and fake default fallbacks (e.g. `25000.0` spot price fallback).
- Production-grade broker ticks and simulated test records.
- Intended error-state progression and mock data replay states.

As a result, identifying mock-data leakage into production paths is currently a multi-step manual process:
1. Running literal `grep`/search scripts for strings like `mock`, `dummy`, `fake`, `TEST_SYM`, `random.uniform()`.
2. Manual architectural classification (separating unit tests/dev seeds from production execution paths).
3. Manual tracing of data flows to verify if a fallback propagates up to UI widgets.

---

## 2. Proposed Architecture: Data Honesty Scanner

We propose a passive background analyzer module in the Pi Lite indexing core that acts as a **Semantic Data Honesty Scanner**:

```mermaid
graph TD
    subgraph Pi Lite Observability Substrate
        FE[File Engine] -->|Parses AST| PL[Parser Layer]
        PL -->|Extracts Patterns| HS[Data Honesty Scanner]
        HS -->|Applies Classifier| CL[Semantic Classifier]
    end
    subgraph Analysis & Classification
        CL -->|Ruleset Match| R1["Production Risk (Loud Alert)"]
        CL -->|Ruleset Match| R2["Test Only (Safe)"]
        CL -->|Ruleset Match| R3["Dev Seed / Config (Isolated)"]
    end
    subgraph Graph Impact Tracing
        R1 -->|Query Graph| GT[Pi Lite Call Graph]
        GT -->|Resolves| EP[Affected API Endpoints / Widgets]
    end
```

### Key Capabilities

1. **AST Pattern Matching**: Scan for semantic signatures of simulation, fake defaults, and mock schemas.
2. **Path Context Classification**: Determine if the matched pattern is isolated in safe spaces (like unit tests or developer seed scripts) or active on production execution loops.
3. **Flow Impact Tracing**: Map the suspicious symbol's call graph upwards to identify which API routes, WebSocket broadcasts, or frontend widgets consume it.

---

## 3. Semantic Ruleset & Classification Matrix

Suspicious patterns are scanned and classified using a strict static analysis ruleset:

| Match Pattern | Examples | Purpose | Production Risk |
| :--- | :--- | :--- | :--- |
| **Simulated Names** | `TEST_SYM`, `MOCK_*`, `DUMMY_*` | Detect test instruments or objects. | **HIGH** (If found outside `/tests` or `/scripts`) |
| **Generative Loops** | `random.uniform()`, `random.randn()` | Real-time fake-price tick generation. | **CRITICAL** (If tied to endpoint services) |
| **Stale DB Constants** | `22000.0`, `22050.0`, `25000.0` | Default prices when fetch returns empty. | **HIGH** (Obscures true system offline state) |
| **Fallback Classes** | `MockUpstoxFeed`, `MockDbManager` | Emulated network or persistence services. | **HIGH** (Active if config flags are missed) |

### The Classification Engine

When a match is found, Pi Lite uses the file import tree and folder topology to classify the match:

```toml
[honesty_scanner.classification]
# Test environments are completely safe
"**/tests/**" = "TEST_ONLY"
"**/test_*.py" = "TEST_ONLY"

# Scripting utilities are safe but logged
"**/scripts/**" = "DEV_SEED"

# Core application layers are actively audited
"**/backend/services/**" = "PRODUCTION_RISK"
"**/backend/planes/**" = "PRODUCTION_RISK"
"**/frontend/lib/widgets/**" = "PRODUCTION_RISK"
"**/frontend/lib/providers/**" = "PRODUCTION_RISK"
```

---

## 4. Flow Tracing & Impact Matching

Once a symbol is flagged as a `PRODUCTION_RISK`, the Pi Lite engine executes a call-graph query to trace its downstream propagation. 

### Operational Workflow

```
[Suspicious Code] → [Flagged Symbol] → [Call Chain] → [Exposed Boundary]
```

#### Tracing a Backend Default Fallback
- **Discovered Code:** Hardcoded default prices in `SnapshotService`.
- **Pi Lite Call Chain Resolver:**
  1. `snapshot_service.py` is called by `backend/api/live/chain.py`.
  2. `chain.py` registers the endpoint `/api/chain/snapshot`.
  3. **Impact Result:** Flagged as exposing potential stale/fake ticks directly to public REST/WebSocket clients.

#### Tracing a Frontend Dummy Method
- **Discovered Code:** `_generateDummyData()` in `TradingViewSpotChartWeb`.
- **Pi Lite Call Chain Resolver:**
  1. Method is declared in `tradingview_spot_chart_web.dart`.
  2. Widget is loaded by `chart_screen.dart` and `spot_chart_pane.dart`.
  3. **Impact Result:** Flagged as displaying fake bars directly to traders on the active Spot Chart UI.

---

## 5. Proposed Integration with MCP

Pi Lite will expose this capability through a new MCP tool definition:

```json
{
  "name": "pi-lite_scan_honesty",
  "description": "Scans the codebase for semantic mock, dummy, or fake data patterns, classifies their risk, and maps their downstream impact path to routes and widgets.",
  "parameters": {
    "type": "object",
    "properties": {
      "path": {
        "type": "string",
        "description": "Optional sub-path to focus the scan."
      }
    }
  }
}
```

### Example Return Payload
```json
{
  "findings": [
    {
      "pattern": "_generateDummyData",
      "file": "frontend/lib/widgets/tradingview_spot_chart_web.dart",
      "line": 1036,
      "classification": "PRODUCTION_RISK",
      "impact_path": {
        "symbol": "_generateDummyData",
        "referenced_by": ["_loadChartData"],
        "consumers": ["TradingViewSpotChartWeb"],
        "exposed_routes": []
      }
    }
  ]
}
```

---

## 6. Implementation Timeline for Pi Lite Core

1. **Phase 1: Regex & Pattern Registry (Rust core)**
   - Add compilation patterns for mock/dummy/fake signatures in the Rust AST extractor.
2. **Phase 2: Context Router (Python MCP Bridge)**
   - Categorize matches into `TEST_ONLY`, `DEV_SEED`, and `PRODUCTION_RISK` using path heuristics.
3. **Phase 3: Impact Analyzer Integration**
   - Connect the output of the scanner to Pi Lite's existing dependency call-graph solver to automatically produce the downstream impact tree.
