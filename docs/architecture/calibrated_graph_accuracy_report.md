# Pi Lite Graph Accuracy & Ground-Truth Evaluation Report

**Generated**: 2026-11-05 21:40:44 UTC
**Scanner Engine**: `UniversalTopologyEngine` (Phase 8A Evaluation)

## 1. Multi-Archetype Accuracy Matrix

| Archetype | Tier | Service F1 | API Route F1 | DB Macro F1 | Event Fanout F1 | Mandatory Doc Recall |
|---|---|:---:|:---:|:---:|:---:|:---:|
| `monolith` | `calibration` | **100.0%** | **100.0%** | **100.0%** | **100.0%** | **100.0%** |
| `microservices` | `calibration` | **100.0%** | **100.0%** | **100.0%** | **100.0%** | **100.0%** |
| `modular_monorepo` | `regression` | **100.0%** | **100.0%** | **100.0%** | **100.0%** | **100.0%** |
| `polyglot_platform` | `holdout` | **100.0%** | **100.0%** | **100.0%** | **100.0%** | **100.0%** |

## 2. Latency Breakdown & MCP Overhead Decomposition

| Archetype | Profile | Engine Latency | Path Translation | Serialization | Correlation Hooks | Total MCP Latency |
|---|---|:---:|:---:|:---:|:---:|:---:|
| `monolith` | Operational | 15.25 ms | 0.22 ms | 0.5 ms | 0.0 ms | **15.98 ms** |
| `monolith` | Steady-State | 10.84 ms | 0.22 ms | 0.52 ms | 0.01 ms | **11.6 ms** |
| `microservices` | Operational | 11.12 ms | 0.14 ms | 0.33 ms | 0.0 ms | **11.59 ms** |
| `microservices` | Steady-State | 11.39 ms | 0.14 ms | 0.36 ms | 0.01 ms | **11.89 ms** |
| `modular_monorepo` | Operational | 10.45 ms | 0.16 ms | 0.39 ms | 0.0 ms | **11.0 ms** |
| `modular_monorepo` | Steady-State | 10.85 ms | 0.17 ms | 0.42 ms | 0.01 ms | **11.45 ms** |
| `polyglot_platform` | Operational | 12.01 ms | 0.09 ms | 0.25 ms | 0.0 ms | **12.35 ms** |
| `polyglot_platform` | Steady-State | 12.4 ms | 0.1 ms | 0.25 ms | 0.01 ms | **12.77 ms** |

## 3. Coverage & Limitations Disclosures

| Archetype | Total Files | Analyzed Files | Unsupported Files | Partial Files | Unsupported Languages |
|---|:---:|:---:|:---:|:---:|---|
| `monolith` | 8 | 7 | 1 | 0 | `md` |
| `microservices` | 14 | 12 | 2 | 0 | `md` |
| `modular_monorepo` | 14 | 13 | 1 | 0 | `md` |
| `polyglot_platform` | 15 | 10 | 5 | 0 | `md`, `toml`, `txt` |