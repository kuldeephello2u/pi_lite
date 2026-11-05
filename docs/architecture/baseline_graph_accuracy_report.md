# Pi Lite Graph Accuracy & Ground-Truth Evaluation Report

**Generated**: 2026-11-05 21:04:17 UTC
**Scanner Engine**: `UniversalTopologyEngine` (Phase 8A Evaluation)

## 1. Multi-Archetype Accuracy Matrix

| Archetype | Tier | Service F1 | API Route F1 | DB Macro F1 | Event Fanout F1 | Mandatory Doc Recall |
|---|---|:---:|:---:|:---:|:---:|:---:|
| `monolith` | `calibration` | **0.0%** | **0.0%** | **50.0%** | **100.0%** | **0.0%** |
| `microservices` | `calibration` | **85.7%** | **100.0%** | **57.1%** | **50.0%** | **0.0%** |
| `modular_monorepo` | `holdout` | **57.1%** | **100.0%** | **100.0%** | **100.0%** | **0.0%** |

## 2. Latency Breakdown & MCP Overhead Decomposition

| Archetype | Profile | Engine Latency | Path Translation | Serialization | Correlation Hooks | Total MCP Latency |
|---|---|:---:|:---:|:---:|:---:|:---:|
| `monolith` | Operational | 13.97 ms | 0.15 ms | 0.35 ms | 0.0 ms | **14.47 ms** |
| `monolith` | Steady-State | 10.23 ms | 0.16 ms | 0.39 ms | 0.01 ms | **10.78 ms** |
| `microservices` | Operational | 11.5 ms | 0.13 ms | 0.31 ms | 0.0 ms | **11.94 ms** |
| `microservices` | Steady-State | 11.16 ms | 0.13 ms | 0.32 ms | 0.01 ms | **11.61 ms** |
| `modular_monorepo` | Operational | 10.17 ms | 0.16 ms | 0.35 ms | 0.0 ms | **10.68 ms** |
| `modular_monorepo` | Steady-State | 10.38 ms | 0.15 ms | 0.37 ms | 0.01 ms | **10.92 ms** |

## 3. Coverage & Limitations Disclosures

| Archetype | Total Files | Analyzed Files | Unsupported Files | Partial Files | Unsupported Languages |
|---|:---:|:---:|:---:|:---:|---|
| `monolith` | 8 | 7 | 1 | 0 | `md` |
| `microservices` | 14 | 12 | 2 | 0 | `md` |
| `modular_monorepo` | 14 | 13 | 1 | 0 | `md` |