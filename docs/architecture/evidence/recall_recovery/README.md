# Pi Lite Targeted Recall Recovery — Benchmark Evidence & Accepted Baseline

This directory archives the durable empirical evidence and benchmark harness used to certify and accept Pi Lite's Targeted Recall Recovery (`0236245`).

## 1. Accepted Pilot Baseline (Listing Engine)

Comparative evaluation between Phase 9A baseline (`af49c56`) and Targeted Recall Recovery (`0236245`) across the 3 frozen domain scenarios in the Listing Engine repository (`646` Python files):

| Measure | Phase 9A Baseline | Accepted Recovery Baseline | Delta / Status |
|---|:---:|:---:|---|
| **Macro Recall** | 42.0% | **89.6%** | **+47.6%** (Arithmetic mean) |
| **Micro Recall** | 45.8% (11/24) | **87.5% (21/24)** | **+41.7%** (Aggregate file-level) |
| **Relevant Tests Discovered** | 7/12 (58.3%) | **10/12 (83.3%)** | **+3 tests recovered** |
| **False Authoritative Claims** | 9 | **0** | **Eliminated** via module import linkage |
| **Stale Facts Reported** | 0 | **0** | **Zero** |
| **Q1 Warm Latency (p50)** | 747.3 ms | **2,571.2 ms** | Context: 27.9 KB (~6.9k tokens) |
| **Q2 Warm Latency (p50)** | 43.2 ms | **160.8 ms** | Cold latency dropped 98.9% (15.6s → 175 ms) |
| **Q3 Warm Latency (p50)** | 577.2 ms | **1,408.3 ms** | Cold latency dropped 91.5% (15.4s → 1.3s) |

## 2. Benchmark Artifacts

- **Harness**: [`benchmark_phase9a_vs_recovery.py`](./benchmark_phase9a_vs_recovery.py)
  - Evaluates 1 cold iteration + 5 warm iterations per scenario.
  - Compares candidate discovery, resolution evidence, and context output.
- **Evaluation Payload**: [`benchmark_results.json`](./benchmark_results.json)
  - Full per-scenario true positives, false positives, false negatives, warnings, and latency percentiles.

## 3. Next Optimization Targets

Future performance optimization passes should target warm-query latency and context footprint without reducing recall, weakening confidence classification, or reintroducing silent search cutoffs.
