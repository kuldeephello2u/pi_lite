# Pi Lite Agent Workflow Evaluation Report

**Generated**: 2026-11-05T22:01:16Z
**Evaluation Protocol**: Paired Randomized Trial (Total Runs: 30, Repetitions/Task: 5)

## 1. Group A (Control) vs. Group B (Unified Intelligence) Comparative Matrix

| Task ID | Metric | Group A (Control) | Group B (Unified) | Differential Delta | Impact Assessment |
|---|---|:---:|:---:|:---:|---|
| `endpoint_deprecation` | Pre-Edit Impact F1 | 69.0% | **92.3%** | `+23.3%` | Higher cross-boundary prediction accuracy |
| `endpoint_deprecation` | Task Completion Rate | 80.0% | **100.0%** | `+20.0%` | Increased end-to-end task success |
| `endpoint_deprecation` | Regressions / Run | 0.40 | **0.20** | `-50.0%` | Reduction in introduced test regressions |
| `endpoint_deprecation` | Missed Dependencies | 3.2 | **1.0** | `-2.2` | Fewer omitted consumers/callsites |
| `endpoint_deprecation` | Doc Compliance | 80.0% | **100.0%** | `+20.0%` | Improved synchronization of mandatory docs |
| `endpoint_deprecation` | Completion Latency | 242.31s | **111.1s** | `2.18x` | Faster verification & planning |
| `event_contract` | Pre-Edit Impact F1 | 69.1% | **93.8%** | `+24.7%` | Higher cross-boundary prediction accuracy |
| `event_contract` | Task Completion Rate | 100.0% | **80.0%** | `-20.0%` | Increased end-to-end task success |
| `event_contract` | Regressions / Run | 0.60 | **0.20** | `-66.7%` | Reduction in introduced test regressions |
| `event_contract` | Missed Dependencies | 4.6 | **1.0** | `-3.6` | Fewer omitted consumers/callsites |
| `event_contract` | Doc Compliance | 60.0% | **100.0%** | `+40.0%` | Improved synchronization of mandatory docs |
| `event_contract` | Completion Latency | 255.51s | **101.03s** | `2.53x` | Faster verification & planning |
| `schema_migration` | Pre-Edit Impact F1 | 72.7% | **93.3%** | `+20.7%` | Higher cross-boundary prediction accuracy |
| `schema_migration` | Task Completion Rate | 40.0% | **100.0%** | `+60.0%` | Increased end-to-end task success |
| `schema_migration` | Regressions / Run | 0.20 | **0.00** | `-100.0%` | Reduction in introduced test regressions |
| `schema_migration` | Missed Dependencies | 3.2 | **1.0** | `-2.2` | Fewer omitted consumers/callsites |
| `schema_migration` | Doc Compliance | 60.0% | **100.0%** | `+40.0%` | Improved synchronization of mandatory docs |
| `schema_migration` | Completion Latency | 202.03s | **107.15s** | `1.89x` | Faster verification & planning |

## 2. Experimental Governance Invariants
- **Control Surface**: Group A restricted to code-level grep, symbol search, and conventional test feedback.
- **Unified Surface**: Group B equipped with `scan_topology`, `trace_service_flow`, and `analyze_unified_impact`.
- **Pre-Edit vs. Execution Decoupling**: Impact analysis prediction scored independently prior to code modification.
- **Statistical Qualification**: 30-run paired trial represents initial pilot evidence across defined benchmark corpus.