# Pi Lite Graph Accuracy & Ground-Truth Evaluation Report

**Generated**: 2026-11-05 21:50:44 UTC
**Scanner Engine**: `UniversalTopologyEngine` (Phase 8A Evaluation)

## 1. Multi-Archetype Accuracy Matrix

| Archetype | Tier | Service F1 | API Route F1 | DB Macro F1 | Event Fanout F1 | Mandatory Doc Recall |
|---|---|:---:|:---:|:---:|:---:|:---:|
| `monolith` | `calibration` | **100.0% (1/1)** | **100.0% (6/6)** | **100.0% (8/8)** | **N/A (0/0)** | **100.0% (1/1)** |
| `microservices` | `calibration` | **100.0% (3/3)** | **100.0% (4/4)** | **100.0% (6/6)** | **100.0% (3/3)** | **100.0% (2/2)** |
| `modular_monorepo` | `regression` | **100.0% (2/2)** | **100.0% (4/4)** | **100.0% (4/4)** | **100.0% (1/1)** | **100.0% (1/1)** |
| `polyglot_platform` | `holdout` | **100.0% (3/3)** | **100.0% (4/4)** | **100.0% (4/4)** | **100.0% (2/2)** | **100.0% (3/3)** |

## 2. Latency Breakdown & MCP Overhead Decomposition

| Archetype | Profile | Engine Latency | Path Translation | Serialization | Correlation Hooks | Total MCP Latency |
|---|---|:---:|:---:|:---:|:---:|:---:|
| `monolith` | Operational | 15.39 ms | 0.22 ms | 0.5 ms | 0.0 ms | **16.12 ms** |
| `monolith` | Steady-State | 12.4 ms | 0.26 ms | 0.58 ms | 0.01 ms | **13.25 ms** |
| `microservices` | Operational | 12.8 ms | 0.15 ms | 0.39 ms | 0.0 ms | **13.34 ms** |
| `microservices` | Steady-State | 12.2 ms | 0.14 ms | 0.36 ms | 0.01 ms | **12.71 ms** |
| `modular_monorepo` | Operational | 10.15 ms | 0.17 ms | 0.38 ms | 0.0 ms | **10.71 ms** |
| `modular_monorepo` | Steady-State | 11.96 ms | 0.18 ms | 0.44 ms | 0.01 ms | **12.6 ms** |
| `polyglot_platform` | Operational | 13.93 ms | 0.1 ms | 0.25 ms | 0.0 ms | **14.29 ms** |
| `polyglot_platform` | Steady-State | 13.38 ms | 0.09 ms | 0.27 ms | 0.01 ms | **13.75 ms** |

## 3. Coverage & Limitations Disclosures

| Archetype | Total Files | Analyzed Files | Unsupported Files | Partial Files | Unsupported Languages |
|---|:---:|:---:|:---:|:---:|---|
| `monolith` | 8 | 7 | 1 | 0 | `md` |
| `microservices` | 14 | 12 | 2 | 0 | `md` |
| `modular_monorepo` | 14 | 13 | 1 | 0 | `md` |
| `polyglot_platform` | 15 | 10 | 5 | 0 | `md`, `toml`, `txt` |