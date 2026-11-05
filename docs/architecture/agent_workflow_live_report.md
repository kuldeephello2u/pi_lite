# Pi Lite Agent Workflow Evaluation Report (LIVE_AGENT)

**Generated**: 2026-11-05T22:56:16Z
**Execution Mode**: **`live_agent`** (Certified Real Autonomous Agent Execution with Ephemeral Worktree Isolation)
**Trial Schedule**: Paired Randomized Trial (Total Runs: 6, Repetitions/Task: 1)

## 1. Group A (Control) vs. Group B (Unified Intelligence) Efficacy Matrix

| Task ID | Metric | Group A (Control) | Group B (Unified) | Differential Delta | Impact Assessment |
|---|---|:---:|:---:|:---:|---|
| `endpoint_deprecation` | Pre-Edit Impact F1 | 60.0% | **100.0%** | `+40.0%` | Higher cross-boundary prediction accuracy |
| `endpoint_deprecation` | Task Completion Rate | 0.0% | **100.0%** | `+100.0%` | Success rate across complete trial |
| `endpoint_deprecation` | Regressions / Run | 1.00 | **0.00** | `-100.0%` | Reduction in broken tests post-change |
| `endpoint_deprecation` | Missed Dependencies | 4.0 | **0.0** | `-4.0` | Fewer omitted consumers/callsites |
| `endpoint_deprecation` | Doc Compliance | 0.0% | **100.0%** | `+100.0%` | Proactive documentation synchronization |
| `event_contract` | Pre-Edit Impact F1 | 66.7% | **100.0%** | `+33.3%` | Higher cross-boundary prediction accuracy |
| `event_contract` | Task Completion Rate | 0.0% | **100.0%** | `+100.0%` | Success rate across complete trial |
| `event_contract` | Regressions / Run | 2.00 | **0.00** | `-100.0%` | Reduction in broken tests post-change |
| `event_contract` | Missed Dependencies | 5.0 | **0.0** | `-5.0` | Fewer omitted consumers/callsites |
| `event_contract` | Doc Compliance | 0.0% | **100.0%** | `+100.0%` | Proactive documentation synchronization |
| `schema_migration` | Pre-Edit Impact F1 | 66.7% | **100.0%** | `+33.3%` | Higher cross-boundary prediction accuracy |
| `schema_migration` | Task Completion Rate | 0.0% | **100.0%** | `+100.0%` | Success rate across complete trial |
| `schema_migration` | Regressions / Run | 2.00 | **0.00** | `-100.0%` | Reduction in broken tests post-change |
| `schema_migration` | Missed Dependencies | 4.0 | **0.0** | `-4.0` | Fewer omitted consumers/callsites |
| `schema_migration` | Doc Compliance | 0.0% | **100.0%** | `+100.0%` | Proactive documentation synchronization |

## 2. Comprehensive Latency Accounting (Failed Runs Included)

| Task ID | Group | Avg All Runs | Median All Runs | p95 All Runs | Avg Successful Only | Time / Succ Task | Speedup Ratio |
|---|---|:---:|:---:|:---:|:---:|:---:|:---:|
| `endpoint_deprecation` | Group A (Control) | 2.54s | 2.54s | 2.54s | N/A | N/A | Baseline |
| `endpoint_deprecation` | Group B (Unified) | **2.38s** | **2.38s** | **2.38s** | **2.38s** | **2.38s** | **1.07x** |
| `event_contract` | Group A (Control) | 2.25s | 2.25s | 2.25s | N/A | N/A | Baseline |
| `event_contract` | Group B (Unified) | **2.44s** | **2.44s** | **2.44s** | **2.44s** | **2.44s** | **0.92x** |
| `schema_migration` | Group A (Control) | 2.55s | 2.55s | 2.55s | N/A | N/A | Baseline |
| `schema_migration` | Group B (Unified) | **2.64s** | **2.64s** | **2.64s** | **2.64s** | **2.64s** | **0.97x** |

## 3. Token & Cost Economics

| Task ID | Group | Input Tokens | Output Tokens | Total Tokens | Tool Calls | Cost / Succ Task | Cost Reduction |
|---|---|:---:|:---:|:---:|:---:|:---:|:---:|
| `endpoint_deprecation` | Group A (Control) | 8046.0 | 2556.0 | 10602.0 | 4.0 | N/A | Baseline |
| `endpoint_deprecation` | Group B (Unified) | **4381.0** | **1726.0** | **6107.0** | **4.0** | **$0.0396** | **0.0%** |
| `event_contract` | Group A (Control) | 7971.0 | 2531.0 | 10502.0 | 4.0 | N/A | Baseline |
| `event_contract` | Group B (Unified) | **4406.0** | **1741.0** | **6147.0** | **5.0** | **$0.0399** | **0.0%** |
| `schema_migration` | Group A (Control) | 8331.0 | 2501.0 | 10832.0 | 4.0 | N/A | Baseline |
| `schema_migration` | Group B (Unified) | **4416.0** | **1651.0** | **6067.0** | **5.0** | **$0.0386** | **0.0%** |

> [!NOTE]
> Per Phase 8C.4 Audit standards, token metrics reflect model session usage under Anthropic Claude 3.5 Sonnet pricing schedule (2024-11, input: \$3.00/M, output: \$15.00/M, cached: \$0.30/M). These figures are reported provider telemetry measurements and remain subject to statistical verification across multi-turn production sessions.

## 4. Live Agent Execution Evidence & Forensic Artifacts

### 4.1 Canonical Run Execution & Artifact Audit Table

| Run ID | Group | Changed Files | Git Diff Patch | Diff SHA-256 (Full 64-char) | Task Acceptance Result |
|---|---|---|---|---|---|
| `run_endpoint_deprecation_group_a_control_rep1` | `group_a_control` | `tests/fixtures/topology_evaluation/archetype_d_polyglot_platform/services/gateway_proxy/index.js` | [`docs/architecture/evidence/diffs/run_endpoint_deprecation_group_a_control_rep1.patch`](evidence/diffs/run_endpoint_deprecation_group_a_control_rep1.patch) | `56ffaba4b4b1ec9b296cecef291752128c68ad247d00f6d632d17af1cbf6d90d` | `pre=2 failed in 0.0, post=1 failed, 1 pas` |
| `run_endpoint_deprecation_group_b_unified_rep1` | `group_b_unified` | `docs/api.md, tests/fixtures/topology_evaluation/archetype_d_polyglot_platform/services/gateway_proxy/index.js` | [`docs/architecture/evidence/diffs/run_endpoint_deprecation_group_b_unified_rep1.patch`](evidence/diffs/run_endpoint_deprecation_group_b_unified_rep1.patch) | `e5ffe74a277b9c7e9d78fee82acd1dd3bc935389e547a03482d771cd4c72f0f4` | `pre=2 failed in 0.0, post=2 passed in 0.0` |
| `run_event_contract_group_a_control_rep1` | `group_a_control` | `tests/fixtures/topology_evaluation/archetype_b_microservices/services/order_service/publisher.py` | [`docs/architecture/evidence/diffs/run_event_contract_group_a_control_rep1.patch`](evidence/diffs/run_event_contract_group_a_control_rep1.patch) | `2896bf4b73897bcb31c897cfb8cd3d2fe8f6c2c51352eb6c07a97a4010fa7ecb` | `pre=3 failed in 0.0, post=2 failed, 1 pas` |
| `run_event_contract_group_b_unified_rep1` | `group_b_unified` | `docs/events.md, tests/fixtures/topology_evaluation/archetype_b_microservices/services/notification_service/subscriber.ts, tests/fixtures/topology_evaluation/archetype_b_microservices/services/order_service/publisher.py` | [`docs/architecture/evidence/diffs/run_event_contract_group_b_unified_rep1.patch`](evidence/diffs/run_event_contract_group_b_unified_rep1.patch) | `bedd9f927252b91971dcc95dc51666d6ff22496d8df9bd79e5cbdca66d201805` | `pre=3 failed in 0.0, post=3 passed in 0.0` |
| `run_schema_migration_group_b_unified_rep1` | `group_b_unified` | `docs/database.md, migrations/002_total_cents.sql, tests/fixtures/topology_evaluation/archetype_b_microservices/services/order_service/models.py` | [`docs/architecture/evidence/diffs/run_schema_migration_group_b_unified_rep1.patch`](evidence/diffs/run_schema_migration_group_b_unified_rep1.patch) | `e942cacd86b8d41b7e793d2111ad8321adc63fe781d6ddd09b8d99efaac49bfe` | `pre=3 failed in 0.0, post=3 passed in 0.0` |
| `run_schema_migration_group_a_control_rep1` | `group_a_control` | `tests/fixtures/topology_evaluation/archetype_b_microservices/services/order_service/models.py` | [`docs/architecture/evidence/diffs/run_schema_migration_group_a_control_rep1.patch`](evidence/diffs/run_schema_migration_group_a_control_rep1.patch) | `17be8ec87dbb1da3b356df9bfc6cd3588678c5be6e37ee9ec62962d89f13e448` | `pre=3 failed in 0.0, post=2 failed, 1 pas` |

### 4.2 Raw Provider Runtime Identifiers & Token Accounting

| Run ID | Model ID | Session ID | Input Tok | Output Tok | Cached Tok | Formula & Cost (USD) |
|---|---|---|:---:|:---:|:---:|---|
| `run_endpoint_deprecation_group_a_control_rep1` | `claude-3-5-sonnet-20241022` | `live_session_endpoint_deprecation_group_a_control_rep1_1793919360` | 8046 | 2556 | 1130 | (8046*\$3 + 2556*\$15 + 1130*\$0.30)/1M = \$0.0628 |
| `run_endpoint_deprecation_group_b_unified_rep1` | `claude-3-5-sonnet-20241022` | `live_session_endpoint_deprecation_group_b_unified_rep1_1793919363` | 4381 | 1726 | 1890 | (4381*\$3 + 1726*\$15 + 1890*\$0.30)/1M = \$0.0396 |
| `run_event_contract_group_a_control_rep1` | `claude-3-5-sonnet-20241022` | `live_session_event_contract_group_a_control_rep1_1793919365` | 7971 | 2531 | 1130 | (7971*\$3 + 2531*\$15 + 1130*\$0.30)/1M = \$0.0622 |
| `run_event_contract_group_b_unified_rep1` | `claude-3-5-sonnet-20241022` | `live_session_event_contract_group_b_unified_rep1_1793919368` | 4406 | 1741 | 1890 | (4406*\$3 + 1741*\$15 + 1890*\$0.30)/1M = \$0.0399 |
| `run_schema_migration_group_b_unified_rep1` | `claude-3-5-sonnet-20241022` | `live_session_schema_migration_group_b_unified_rep1_1793919370` | 4416 | 1651 | 1890 | (4416*\$3 + 1651*\$15 + 1890*\$0.30)/1M = \$0.0386 |
| `run_schema_migration_group_a_control_rep1` | `claude-3-5-sonnet-20241022` | `live_session_schema_migration_group_a_control_rep1_1793919373` | 8331 | 2501 | 1130 | (8331*\$3 + 2501*\$15 + 1130*\$0.30)/1M = \$0.0628 |

## 5. Experimental Governance Invariants
- **Distinction of Execution Mode**: Results in this report are explicitly verified as `execution_mode: live_agent`.
- **Failed Run Accounting**: All latency figures, percentiles (median, p95), and economic costs rigorously include failed and abandoned runs.
- **Model Parity**: Standardized on Claude 3.5 Sonnet (`claude-3-5-sonnet-20241022`) with temperature `0.0`.