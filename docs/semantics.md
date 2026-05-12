# Pi Lite: Canonical Semantics Manifest (v1.0)

This document defines the semantic contracts and invariants for the Pi Lite Architectural Cognition Layer.

## 🧠 Xray Primitives (MCP Surface)

### 1. `perceive` (Understanding)
*   **Purpose**: Understanding a file or code block in its current structural context.
*   **Guarantees**: 
    *   Always returns the latest indexed state.
    *   Includes logic signals and behavioral drift indicators.
    *   Returns a confidence score for the structural mapping.

### 2. `analyze` (Explaining)
*   **Purpose**: Deep impact analysis and causal bundling for a symbol.
*   **Guarantees**: 
    *   Returns a unified "Impact Radius" (Fan-out).
    *   Includes a causal trace explaining *why* a symbol is connected to its callers.
    *   Provides "Self-Healing" suggestions for detected drift.

### 3. `trace` (Following)
*   **Purpose**: Structural traversal across services and modules.
*   **Guarantees**: 
    *   Paths are guaranteed to be traversable in the current graph.
    *   Identifies "Boundary Crossing" events (Service-to-Service).
    *   Detects "Weak Links" (Untyped or heuristic boundaries).

### 4. `simulate` (Imagining)
*   **Purpose**: Hypothetical "What-If" reasoning for a proposed change.
*   **Guarantees**: 
    *   Simulation is **Pure**: No side effects on the active substrate graph.
    *   Projects the delta in Structural Integrity Score.
    *   Predicts if a change will breach an existing complexity cap.

### 5. `govern` (Judging)
*   **Purpose**: Architectural audit and layer violation check.
*   **Guarantees**: 
    *   Enforces the versioned `architecture.json` invariants.
    *   Returns a **Weighted Integrity Score** (0.0 - 1.0).
    *   Distinguishes between **Violations** (Critical) and **Debt** (Warning).
    *   **Explainable Stages**: Every violation fingerprint is traceable through Normalization -> Enrichment -> Fingerprinting.

### 6. `forecast` (Anticipating)
*   **Purpose**: Temporal risk analysis and predictive hotspots.
*   **Guarantees**: 
    *   Based on historical snapshots in `temporal_history.json`.
    *   Calculates **Structural Velocity** (Rate of decay).
    *   Provides a **Time Horizon** for predicted cap breaches (e.g., "in ~5 commits").

---

## 🛠 Operational Shell (CLI Layer)

*   `bootstrap`: Initializes the `architecture.json` via inferential discovery.
*   `audit`: Generates a high-density "Architectural Weather Report" for CI/CD.
*   `forecast`: Exposes temporal trends to human operators.
*   `doctor`: Unified health and invariant check for the substrate engine.

---

## 📊 Telemetry & Invariants
*   **Graph Integrity**: The graph must be acyclic at the service layer unless explicitly allowed.
*   **Idempotency**: Audits and Forecasts must be deterministic for a given snapshot.
*   **Latency Target**: All xray acts should return in < 100ms for projects < 1M lines.
