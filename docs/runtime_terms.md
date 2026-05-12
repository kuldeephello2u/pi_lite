# 📖 Pi Lite Runtime Glossary

This document defines the canonical engineering terminology for the Pi Lite substrate. It serves as a naming authority to prevent metaphor creep and ensure conceptual stability.

## Canonical Naming Authority

| Canonical Engineering Term | Forbidden / Deprecated Metaphor | Rationale |
| :--- | :--- | :--- |
| **Truth** | Belief, Epistemic, Chaos | The system maintains deterministic probability weights, not intent or xray states. |
| **Substrate** | Isolated, Kernel, Civilization | Identifies the foundational runtime process. |
| **Invariant** | Invariantsal, Core Law, Doctrine | Hard constraints enforced by code logic. |
| **Audit** | IntegrityMonitoring, Sentinel, Watcher | Background integrity checks (Semantic FSCK). |
| **Policy** | Doctrine, Strategy, Ideology | Configurable rules governing system behavior. |
| **Workspace** | Civilization, Project Root, Cluster | The unit of operational isolation. |
| **Canonical** | Invariantsal, Isolated, Absolute | The authoritative version of a symbol or state. |
| **Reconstruction** | Recovery, Replay, Reinterpretation | The deterministic restoration of state from logs (WAL). |

## Detailed Definitions

### Core Layers
- **Substrate**: The foundational Rust runtime kernel (`pi_server`). Responsible for truth-maintenance, WAL, and topology.
- **Bridge**: The Python MCP adapter that translates Substrate RPCs into IDE-compatible JSON-RPC tools.
- **Supervisor**: The workspace-scoped process orchestrator (`pi_lite_start.sh`). Manages lifecycle and isolation.

### Truth Maintenance
- **Truth**: A generation-bound, invariant-validated runtime representation of the indexed workspace state. Truth is observational (derived from evidence), not ontological (inherent). It may be *partial*, *expanding*, *finalized*, *degraded*, or *replay-derived*.
- **Deterministic Reconstruction**: The principle that **restarts must not change reality**. Replaying the same `WAL` + `Snapshot` must result in an identical `TruthState` (including inertia and confidence), eliminating authority inflation or heuristic drift during recovery.
- **Invariant**: A hard constraint that must hold across all generations (e.g., "A snapshot cannot be mutated after finalization").
- **Audit**: A background process that verifies invariants and validates truth convergence. 
- **Inertia**: The resistance of a truth state to change, scaling with stability over time. 
- **Convergence**: The state where symbol truths and topological relations stabilize across mutations.

### Operational Metrics & Surface
- **Pressure**: Resource or latency congestion. (Operator Surface: **Snapshot Pressure**).
- **Instability**: High rate of change or oscillation. (Operator Surface: **Graph Churn**).
- **Degradation**: A state of reduced capability. (Operator Surface: **Degraded Duration**).
- **Isolation**: Enforcement of process, PID, and socket boundaries between concurrent workspaces.

| Internal Symbol | Operator Surface |
| :--- | :--- |
| `invalidation_radius` | **Graph Churn** |
| `authority_debt` | **Degraded Duration** |
| `retention_pressure` | **Snapshot Pressure** |
| `truth_volatility` | **Inconsistency Risk** |

---
*Note: This glossary is now the naming authority for all PRs and architectural updates.*
