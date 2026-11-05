# Pi Lite Agent Workflow Evaluation Report (SIMULATED)

**Generated**: 2026-11-05T22:22:41Z
**Execution Mode**: `simulated` (Distinguished from live agent executions)
**Trial Schedule**: Paired Randomized Trial (Total Runs: 30, Repetitions/Task: 5)

## 1. Group A (Control) vs. Group B (Unified Intelligence) Efficacy Matrix

| Task ID | Metric | Group A (Control) | Group B (Unified) | Differential Delta | Impact Assessment |
|---|---|:---:|:---:|:---:|---|
| `endpoint_deprecation` | Pre-Edit Impact F1 | 67.6% | **92.3%** | `+24.7%` | Higher cross-boundary prediction accuracy |
| `endpoint_deprecation` | Task Completion Rate | 100.0% | **100.0%** | `0.0%` | Success rate across complete trial |
| `endpoint_deprecation` | Regressions / Run | 0.20 | **0.00** | `-100.0%` | Reduction in broken tests post-change |
| `endpoint_deprecation` | Missed Dependencies | 3.4 | **1.0** | `-2.4` | Fewer omitted consumers/callsites |
| `endpoint_deprecation` | Doc Compliance | 40.0% | **100.0%** | `+60.0%` | Proactive documentation synchronization |
| `event_contract` | Pre-Edit Impact F1 | 67.5% | **94.7%** | `+27.3%` | Higher cross-boundary prediction accuracy |
| `event_contract` | Task Completion Rate | 100.0% | **80.0%** | `-20.0%` | Success rate across complete trial |
| `event_contract` | Regressions / Run | 0.20 | **0.20** | `0.0%` | Reduction in broken tests post-change |
| `event_contract` | Missed Dependencies | 4.8 | **1.0** | `-3.8` | Fewer omitted consumers/callsites |
| `event_contract` | Doc Compliance | 40.0% | **100.0%** | `+60.0%` | Proactive documentation synchronization |
| `schema_migration` | Pre-Edit Impact F1 | 67.6% | **92.2%** | `+24.5%` | Higher cross-boundary prediction accuracy |
| `schema_migration` | Task Completion Rate | 40.0% | **100.0%** | `+60.0%` | Success rate across complete trial |
| `schema_migration` | Regressions / Run | 0.60 | **0.00** | `-100.0%` | Reduction in broken tests post-change |
| `schema_migration` | Missed Dependencies | 2.6 | **1.0** | `-1.6` | Fewer omitted consumers/callsites |
| `schema_migration` | Doc Compliance | 20.0% | **100.0%** | `+80.0%` | Proactive documentation synchronization |

## 2. Comprehensive Latency Accounting (Failed Runs Included)

| Task ID | Group | Avg All Runs | Median All Runs | p95 All Runs | Avg Successful Only | Time / Succ Task | Speedup Ratio |
|---|---|:---:|:---:|:---:|:---:|:---:|:---:|
| `endpoint_deprecation` | Group A (Control) | 227.3s | 226.76s | 242.34s | 227.3s | 227.3s | Baseline |
| `endpoint_deprecation` | Group B (Unified) | **105.41s** | **108.11s** | **116.08s** | **105.41s** | **105.41s** | **2.16x** |
| `event_contract` | Group A (Control) | 240.05s | 232.55s | 287.06s | 240.05s | 240.05s | Baseline |
| `event_contract` | Group B (Unified) | **109.87s** | **101.0s** | **145.7s** | **100.91s** | **137.34s** | **2.18x** |
| `schema_migration` | Group A (Control) | 231.58s | 222.97s | 260.91s | 240.47s | 578.94s | Baseline |
| `schema_migration` | Group B (Unified) | **97.66s** | **94.67s** | **113.95s** | **97.66s** | **97.66s** | **2.37x** |

## 3. Token & Cost Economics

| Task ID | Group | Input Tokens | Output Tokens | Total Tokens | Tool Calls | Cost / Succ Task | Cost Reduction |
|---|---|:---:|:---:|:---:|:---:|:---:|:---:|
| `endpoint_deprecation` | Group A (Control) | 7742.0 | 2644.8 | 10386.8 | 3.0 | $0.0629 | Baseline |
| `endpoint_deprecation` | Group B (Unified) | **3925.4** | **1713.2** | **5638.6** | **4.0** | **$0.0375** | **-40.4%** |
| `event_contract` | Group A (Control) | 7496.2 | 2596.2 | 10092.4 | 3.0 | $0.0614 | Baseline |
| `event_contract` | Group B (Unified) | **4457.0** | **1607.8** | **6064.8** | **4.0** | **$0.0469** | **-23.6%** |
| `schema_migration` | Group A (Control) | 8272.4 | 2908.2 | 11180.6 | 3.0 | $0.1711 | Baseline |
| `schema_migration` | Group B (Unified) | **4579.0** | **1446.4** | **6025.4** | **4.0** | **$0.0354** | **-79.3%** |

## 4. Diagnostic Case Study: Event-Contract Simulated Failure

- **Observed Scenario**: Simulated Group B run 4 demonstrated missed consumer group configuration.
- **Diagnostic Value**: Validates the harness's ability to detect uncommitted struct tag bindings in multi-language repositories without survivor bias.

## 5. Experimental Governance Invariants
- **Distinction of Execution Mode**: Results in this report are explicitly verified as `execution_mode: simulated`.
- **Failed Run Accounting**: All latency figures, percentiles (median, p95), and economic costs rigorously include failed and abandoned runs.
- **Model Parity**: Standardized on Claude 3.5 Sonnet (`claude-3-5-sonnet-20241022`) with temperature `0.0`.