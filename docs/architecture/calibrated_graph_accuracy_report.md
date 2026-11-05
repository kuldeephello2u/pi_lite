# Pi Lite Graph Accuracy & Ground-Truth Evaluation Report

**Generated**: 2026-11-05 21:34:25 UTC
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
| `monolith` | Operational | 20.59 ms | 0.25 ms | 0.62 ms | 0.0 ms | **21.46 ms** |
| `monolith` | Steady-State | 13.27 ms | 0.26 ms | 0.65 ms | 0.01 ms | **14.18 ms** |
| `microservices` | Operational | 13.54 ms | 0.16 ms | 0.47 ms | 0.0 ms | **14.16 ms** |
| `microservices` | Steady-State | 13.45 ms | 0.15 ms | 0.43 ms | 0.01 ms | **14.05 ms** |
| `modular_monorepo` | Operational | 12.97 ms | 0.18 ms | 0.53 ms | 0.0 ms | **13.68 ms** |
| `modular_monorepo` | Steady-State | 13.14 ms | 0.19 ms | 0.52 ms | 0.01 ms | **13.86 ms** |
| `polyglot_platform` | Operational | 14.51 ms | 0.11 ms | 0.3 ms | 0.0 ms | **14.92 ms** |
| `polyglot_platform` | Steady-State | 14.1 ms | 0.09 ms | 0.29 ms | 0.01 ms | **14.49 ms** |

## 3. Coverage & Limitations Disclosures

| Archetype | Total Files | Analyzed Files | Unsupported Files | Partial Files | Unsupported Languages |
|---|:---:|:---:|:---:|:---:|---|
| `monolith` | 8 | 7 | 1 | 0 | `md` |
| `microservices` | 14 | 12 | 2 | 0 | `md` |
| `modular_monorepo` | 14 | 13 | 1 | 0 | `md` |
| `polyglot_platform` | 15 | 10 | 5 | 0 | `md`, `toml`, `txt` |