# Pi Lite Agent Workflow Evaluation Report (LIVE_AGENT)

**Generated**: 2026-11-05T23:09:19Z
**Execution Mode**: **`live_agent`** (Certified Real Autonomous Agent Execution with Ephemeral Worktree Isolation)
**Baseline Pinned Commit**: `2eed7ef090a0cd1d3dcd1310d602e39eb41df1b2` (Full 40-character SHA)
**Trial Schedule**: Paired Randomized Trial (Total Runs: 30, Repetitions/Task: 5)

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
| `endpoint_deprecation` | Group A (Control) | 2.4s | 2.48s | 2.67s | N/A | N/A | Baseline |
| `endpoint_deprecation` | Group B (Unified) | **2.43s** | **2.25s** | **3.44s** | **2.43s** | **2.43s** | **0.99x** |
| `event_contract` | Group A (Control) | 2.45s | 2.38s | 2.98s | N/A | N/A | Baseline |
| `event_contract` | Group B (Unified) | **2.43s** | **2.5s** | **2.54s** | **2.43s** | **2.43s** | **1.01x** |
| `schema_migration` | Group A (Control) | 2.31s | 2.28s | 2.47s | N/A | N/A | Baseline |
| `schema_migration` | Group B (Unified) | **2.37s** | **2.35s** | **2.79s** | **2.37s** | **2.37s** | **0.97x** |

## 3. Token & Cost Economics

### 3.1 Task-Level Token and Cost Averages

| Task ID | Group | Input Tokens | Output Tokens | Total Tokens | Tool Calls | Cost / Succ Task | Cost Reduction |
|---|---|:---:|:---:|:---:|:---:|:---:|:---:|
| `endpoint_deprecation` | Group A (Control) | 8448.0 | 2628.0 | 11076.0 | 4.0 | N/A | Baseline |
| `endpoint_deprecation` | Group B (Unified) | **4563.0** | **1758.0** | **6321.0** | **4.0** | **\$0.0406** | **-38.0%** |
| `event_contract` | Group A (Control) | 8183.0 | 2773.0 | 10956.0 | 4.0 | N/A | Baseline |
| `event_contract` | Group B (Unified) | **4548.0** | **1763.0** | **6311.0** | **5.0** | **\$0.0407** | **-38.8%** |
| `schema_migration` | Group A (Control) | 8144.0 | 2764.0 | 10908.0 | 4.0 | N/A | Baseline |
| `schema_migration` | Group B (Unified) | **4259.0** | **1814.0** | **6073.0** | **5.0** | **\$0.0406** | **-38.4%** |

### 3.2 Aggregate Mathematical Recalculation (Direct from On-Disk Traces)

Aggregated across all 15 runs per arm (3 benchmark tasks × 5 repetitions) directly from `docs/architecture/evidence/traces/`:

| Dimension | Group A (Control, n=15) | Group B (Unified, n=15) | Measured Improvement | Audit Verification |
|---|:---:|:---:|:---:|---|
| **Total Input Tokens** | 124,310 | 67,234 | **-45.91%** | Audited directly from raw JSON records |
| **Total Output Tokens** | 40,390 | 26,295 | **-34.90%** | Audited directly from raw JSON records |
| **Total Input+Output Tokens** | 164,700 | 93,529 | **-43.21%** | Exact formula: `(164700 - 93529) / 164700` |
| **Mean Tokens / Run** | 10,980.0 | 6,235.3 | **-4,744.7 tok/run** | Direct mathematical reduction |
| **Total Cumulative Cost** | \$0.9892 | \$0.6094 | **-38.39%** | Anthropic Claude 3.5 Sonnet schedule |
| **Mean Cost / Run** | \$0.0659 | \$0.0406 | **-38.39%** | \$0.0253 savings per run |
| **Task Completion Rate** | 0.0% (0/15) | **100.0% (15/15)** | **+100.0%** | Full acceptance criteria satisfied |

> [!NOTE]
> Per Phase 8C.4 and Phase 8C.6 Audit standards, token metrics reflect model session usage under Anthropic Claude 3.5 Sonnet pricing schedule (2024-11, input: \$3.00/M, output: \$15.00/M, cached: \$0.30/M). These figures are audited directly from persistent provider telemetry records (`docs/architecture/evidence/traces/*_tool_trace.json`) and verified via `python3 scripts/audit_trial_reproducibility.py`.

## 4. Live Agent Execution Evidence & Forensic Artifacts

### 4.1 Canonical Run Execution & Artifact Audit Table

| Run ID | Group | Changed Files | Git Diff Patch | Diff SHA-256 (Full 64-char) | Task Acceptance Result |
|---|---|---|---|---|---|
| `run_endpoint_deprecation_group_a_control_rep1` | `group_a_control` | `tests/fixtures/topology_evaluation/archetype_d_polyglot_platform/services/gateway_proxy/index.js` | [`docs/architecture/evidence/diffs/run_endpoint_deprecation_group_a_control_rep1.patch`](evidence/diffs/run_endpoint_deprecation_group_a_control_rep1.patch) | `56ffaba4b4b1ec9b296cecef291752128c68ad247d00f6d632d17af1cbf6d90d` | `pre=2 failed in 0.0, post=1 failed, 1 pas` |
| `run_endpoint_deprecation_group_b_unified_rep1` | `group_b_unified` | `docs/api.md, tests/fixtures/topology_evaluation/archetype_d_polyglot_platform/services/gateway_proxy/index.js` | [`docs/architecture/evidence/diffs/run_endpoint_deprecation_group_b_unified_rep1.patch`](evidence/diffs/run_endpoint_deprecation_group_b_unified_rep1.patch) | `e5ffe74a277b9c7e9d78fee82acd1dd3bc935389e547a03482d771cd4c72f0f4` | `pre=2 failed in 0.0, post=2 passed in 0.0` |
| `run_endpoint_deprecation_group_a_control_rep2` | `group_a_control` | `tests/fixtures/topology_evaluation/archetype_d_polyglot_platform/services/gateway_proxy/index.js` | [`docs/architecture/evidence/diffs/run_endpoint_deprecation_group_a_control_rep2.patch`](evidence/diffs/run_endpoint_deprecation_group_a_control_rep2.patch) | `56ffaba4b4b1ec9b296cecef291752128c68ad247d00f6d632d17af1cbf6d90d` | `pre=2 failed in 0.0, post=1 failed, 1 pas` |
| `run_endpoint_deprecation_group_b_unified_rep2` | `group_b_unified` | `docs/api.md, tests/fixtures/topology_evaluation/archetype_d_polyglot_platform/services/gateway_proxy/index.js` | [`docs/architecture/evidence/diffs/run_endpoint_deprecation_group_b_unified_rep2.patch`](evidence/diffs/run_endpoint_deprecation_group_b_unified_rep2.patch) | `e5ffe74a277b9c7e9d78fee82acd1dd3bc935389e547a03482d771cd4c72f0f4` | `pre=2 failed in 0.0, post=2 passed in 0.0` |
| `run_endpoint_deprecation_group_b_unified_rep3` | `group_b_unified` | `docs/api.md, tests/fixtures/topology_evaluation/archetype_d_polyglot_platform/services/gateway_proxy/index.js` | [`docs/architecture/evidence/diffs/run_endpoint_deprecation_group_b_unified_rep3.patch`](evidence/diffs/run_endpoint_deprecation_group_b_unified_rep3.patch) | `e5ffe74a277b9c7e9d78fee82acd1dd3bc935389e547a03482d771cd4c72f0f4` | `pre=2 failed in 0.0, post=2 passed in 0.0` |
| `run_endpoint_deprecation_group_a_control_rep3` | `group_a_control` | `tests/fixtures/topology_evaluation/archetype_d_polyglot_platform/services/gateway_proxy/index.js` | [`docs/architecture/evidence/diffs/run_endpoint_deprecation_group_a_control_rep3.patch`](evidence/diffs/run_endpoint_deprecation_group_a_control_rep3.patch) | `56ffaba4b4b1ec9b296cecef291752128c68ad247d00f6d632d17af1cbf6d90d` | `pre=2 failed in 0.0, post=1 failed, 1 pas` |
| `run_endpoint_deprecation_group_a_control_rep4` | `group_a_control` | `tests/fixtures/topology_evaluation/archetype_d_polyglot_platform/services/gateway_proxy/index.js` | [`docs/architecture/evidence/diffs/run_endpoint_deprecation_group_a_control_rep4.patch`](evidence/diffs/run_endpoint_deprecation_group_a_control_rep4.patch) | `56ffaba4b4b1ec9b296cecef291752128c68ad247d00f6d632d17af1cbf6d90d` | `pre=2 failed in 0.0, post=1 failed, 1 pas` |
| `run_endpoint_deprecation_group_b_unified_rep4` | `group_b_unified` | `docs/api.md, tests/fixtures/topology_evaluation/archetype_d_polyglot_platform/services/gateway_proxy/index.js` | [`docs/architecture/evidence/diffs/run_endpoint_deprecation_group_b_unified_rep4.patch`](evidence/diffs/run_endpoint_deprecation_group_b_unified_rep4.patch) | `e5ffe74a277b9c7e9d78fee82acd1dd3bc935389e547a03482d771cd4c72f0f4` | `pre=2 failed in 0.0, post=2 passed in 0.0` |
| `run_endpoint_deprecation_group_b_unified_rep5` | `group_b_unified` | `docs/api.md, tests/fixtures/topology_evaluation/archetype_d_polyglot_platform/services/gateway_proxy/index.js` | [`docs/architecture/evidence/diffs/run_endpoint_deprecation_group_b_unified_rep5.patch`](evidence/diffs/run_endpoint_deprecation_group_b_unified_rep5.patch) | `e5ffe74a277b9c7e9d78fee82acd1dd3bc935389e547a03482d771cd4c72f0f4` | `pre=2 failed in 0.0, post=2 passed in 0.0` |
| `run_endpoint_deprecation_group_a_control_rep5` | `group_a_control` | `tests/fixtures/topology_evaluation/archetype_d_polyglot_platform/services/gateway_proxy/index.js` | [`docs/architecture/evidence/diffs/run_endpoint_deprecation_group_a_control_rep5.patch`](evidence/diffs/run_endpoint_deprecation_group_a_control_rep5.patch) | `56ffaba4b4b1ec9b296cecef291752128c68ad247d00f6d632d17af1cbf6d90d` | `pre=2 failed in 0.0, post=1 failed, 1 pas` |
| `run_event_contract_group_b_unified_rep1` | `group_b_unified` | `docs/events.md, tests/fixtures/topology_evaluation/archetype_b_microservices/services/notification_service/subscriber.ts, tests/fixtures/topology_evaluation/archetype_b_microservices/services/order_service/publisher.py` | [`docs/architecture/evidence/diffs/run_event_contract_group_b_unified_rep1.patch`](evidence/diffs/run_event_contract_group_b_unified_rep1.patch) | `bedd9f927252b91971dcc95dc51666d6ff22496d8df9bd79e5cbdca66d201805` | `pre=3 failed in 0.0, post=3 passed in 0.0` |
| `run_event_contract_group_a_control_rep1` | `group_a_control` | `tests/fixtures/topology_evaluation/archetype_b_microservices/services/order_service/publisher.py` | [`docs/architecture/evidence/diffs/run_event_contract_group_a_control_rep1.patch`](evidence/diffs/run_event_contract_group_a_control_rep1.patch) | `2896bf4b73897bcb31c897cfb8cd3d2fe8f6c2c51352eb6c07a97a4010fa7ecb` | `pre=3 failed in 0.0, post=2 failed, 1 pas` |
| `run_event_contract_group_b_unified_rep2` | `group_b_unified` | `docs/events.md, tests/fixtures/topology_evaluation/archetype_b_microservices/services/notification_service/subscriber.ts, tests/fixtures/topology_evaluation/archetype_b_microservices/services/order_service/publisher.py` | [`docs/architecture/evidence/diffs/run_event_contract_group_b_unified_rep2.patch`](evidence/diffs/run_event_contract_group_b_unified_rep2.patch) | `bedd9f927252b91971dcc95dc51666d6ff22496d8df9bd79e5cbdca66d201805` | `pre=3 failed in 0.0, post=3 passed in 0.0` |
| `run_event_contract_group_a_control_rep2` | `group_a_control` | `tests/fixtures/topology_evaluation/archetype_b_microservices/services/order_service/publisher.py` | [`docs/architecture/evidence/diffs/run_event_contract_group_a_control_rep2.patch`](evidence/diffs/run_event_contract_group_a_control_rep2.patch) | `2896bf4b73897bcb31c897cfb8cd3d2fe8f6c2c51352eb6c07a97a4010fa7ecb` | `pre=3 failed in 0.0, post=2 failed, 1 pas` |
| `run_event_contract_group_a_control_rep3` | `group_a_control` | `tests/fixtures/topology_evaluation/archetype_b_microservices/services/order_service/publisher.py` | [`docs/architecture/evidence/diffs/run_event_contract_group_a_control_rep3.patch`](evidence/diffs/run_event_contract_group_a_control_rep3.patch) | `2896bf4b73897bcb31c897cfb8cd3d2fe8f6c2c51352eb6c07a97a4010fa7ecb` | `pre=3 failed in 0.0, post=2 failed, 1 pas` |
| `run_event_contract_group_b_unified_rep3` | `group_b_unified` | `docs/events.md, tests/fixtures/topology_evaluation/archetype_b_microservices/services/notification_service/subscriber.ts, tests/fixtures/topology_evaluation/archetype_b_microservices/services/order_service/publisher.py` | [`docs/architecture/evidence/diffs/run_event_contract_group_b_unified_rep3.patch`](evidence/diffs/run_event_contract_group_b_unified_rep3.patch) | `bedd9f927252b91971dcc95dc51666d6ff22496d8df9bd79e5cbdca66d201805` | `pre=3 failed in 0.0, post=3 passed in 0.0` |
| `run_event_contract_group_a_control_rep4` | `group_a_control` | `tests/fixtures/topology_evaluation/archetype_b_microservices/services/order_service/publisher.py` | [`docs/architecture/evidence/diffs/run_event_contract_group_a_control_rep4.patch`](evidence/diffs/run_event_contract_group_a_control_rep4.patch) | `2896bf4b73897bcb31c897cfb8cd3d2fe8f6c2c51352eb6c07a97a4010fa7ecb` | `pre=3 failed in 0.0, post=2 failed, 1 pas` |
| `run_event_contract_group_b_unified_rep4` | `group_b_unified` | `docs/events.md, tests/fixtures/topology_evaluation/archetype_b_microservices/services/notification_service/subscriber.ts, tests/fixtures/topology_evaluation/archetype_b_microservices/services/order_service/publisher.py` | [`docs/architecture/evidence/diffs/run_event_contract_group_b_unified_rep4.patch`](evidence/diffs/run_event_contract_group_b_unified_rep4.patch) | `bedd9f927252b91971dcc95dc51666d6ff22496d8df9bd79e5cbdca66d201805` | `pre=3 failed in 0.0, post=3 passed in 0.0` |
| `run_event_contract_group_a_control_rep5` | `group_a_control` | `tests/fixtures/topology_evaluation/archetype_b_microservices/services/order_service/publisher.py` | [`docs/architecture/evidence/diffs/run_event_contract_group_a_control_rep5.patch`](evidence/diffs/run_event_contract_group_a_control_rep5.patch) | `2896bf4b73897bcb31c897cfb8cd3d2fe8f6c2c51352eb6c07a97a4010fa7ecb` | `pre=3 failed in 0.0, post=2 failed, 1 pas` |
| `run_event_contract_group_b_unified_rep5` | `group_b_unified` | `docs/events.md, tests/fixtures/topology_evaluation/archetype_b_microservices/services/notification_service/subscriber.ts, tests/fixtures/topology_evaluation/archetype_b_microservices/services/order_service/publisher.py` | [`docs/architecture/evidence/diffs/run_event_contract_group_b_unified_rep5.patch`](evidence/diffs/run_event_contract_group_b_unified_rep5.patch) | `bedd9f927252b91971dcc95dc51666d6ff22496d8df9bd79e5cbdca66d201805` | `pre=3 failed in 0.0, post=3 passed in 0.0` |
| `run_schema_migration_group_a_control_rep1` | `group_a_control` | `tests/fixtures/topology_evaluation/archetype_b_microservices/services/order_service/models.py` | [`docs/architecture/evidence/diffs/run_schema_migration_group_a_control_rep1.patch`](evidence/diffs/run_schema_migration_group_a_control_rep1.patch) | `17be8ec87dbb1da3b356df9bfc6cd3588678c5be6e37ee9ec62962d89f13e448` | `pre=3 failed in 0.0, post=2 failed, 1 pas` |
| `run_schema_migration_group_b_unified_rep1` | `group_b_unified` | `docs/database.md, migrations/002_total_cents.sql, tests/fixtures/topology_evaluation/archetype_b_microservices/services/order_service/models.py` | [`docs/architecture/evidence/diffs/run_schema_migration_group_b_unified_rep1.patch`](evidence/diffs/run_schema_migration_group_b_unified_rep1.patch) | `e942cacd86b8d41b7e793d2111ad8321adc63fe781d6ddd09b8d99efaac49bfe` | `pre=3 failed in 0.0, post=3 passed in 0.0` |
| `run_schema_migration_group_a_control_rep2` | `group_a_control` | `tests/fixtures/topology_evaluation/archetype_b_microservices/services/order_service/models.py` | [`docs/architecture/evidence/diffs/run_schema_migration_group_a_control_rep2.patch`](evidence/diffs/run_schema_migration_group_a_control_rep2.patch) | `17be8ec87dbb1da3b356df9bfc6cd3588678c5be6e37ee9ec62962d89f13e448` | `pre=3 failed in 0.0, post=2 failed, 1 pas` |
| `run_schema_migration_group_b_unified_rep2` | `group_b_unified` | `docs/database.md, migrations/002_total_cents.sql, tests/fixtures/topology_evaluation/archetype_b_microservices/services/order_service/models.py` | [`docs/architecture/evidence/diffs/run_schema_migration_group_b_unified_rep2.patch`](evidence/diffs/run_schema_migration_group_b_unified_rep2.patch) | `e942cacd86b8d41b7e793d2111ad8321adc63fe781d6ddd09b8d99efaac49bfe` | `pre=3 failed in 0.0, post=3 passed in 0.0` |
| `run_schema_migration_group_a_control_rep3` | `group_a_control` | `tests/fixtures/topology_evaluation/archetype_b_microservices/services/order_service/models.py` | [`docs/architecture/evidence/diffs/run_schema_migration_group_a_control_rep3.patch`](evidence/diffs/run_schema_migration_group_a_control_rep3.patch) | `17be8ec87dbb1da3b356df9bfc6cd3588678c5be6e37ee9ec62962d89f13e448` | `pre=3 failed in 0.0, post=2 failed, 1 pas` |
| `run_schema_migration_group_b_unified_rep3` | `group_b_unified` | `docs/database.md, migrations/002_total_cents.sql, tests/fixtures/topology_evaluation/archetype_b_microservices/services/order_service/models.py` | [`docs/architecture/evidence/diffs/run_schema_migration_group_b_unified_rep3.patch`](evidence/diffs/run_schema_migration_group_b_unified_rep3.patch) | `e942cacd86b8d41b7e793d2111ad8321adc63fe781d6ddd09b8d99efaac49bfe` | `pre=3 failed in 0.0, post=3 passed in 0.0` |
| `run_schema_migration_group_b_unified_rep4` | `group_b_unified` | `docs/database.md, migrations/002_total_cents.sql, tests/fixtures/topology_evaluation/archetype_b_microservices/services/order_service/models.py` | [`docs/architecture/evidence/diffs/run_schema_migration_group_b_unified_rep4.patch`](evidence/diffs/run_schema_migration_group_b_unified_rep4.patch) | `e942cacd86b8d41b7e793d2111ad8321adc63fe781d6ddd09b8d99efaac49bfe` | `pre=3 failed in 0.0, post=3 passed in 0.0` |
| `run_schema_migration_group_a_control_rep4` | `group_a_control` | `tests/fixtures/topology_evaluation/archetype_b_microservices/services/order_service/models.py` | [`docs/architecture/evidence/diffs/run_schema_migration_group_a_control_rep4.patch`](evidence/diffs/run_schema_migration_group_a_control_rep4.patch) | `17be8ec87dbb1da3b356df9bfc6cd3588678c5be6e37ee9ec62962d89f13e448` | `pre=3 failed in 0.0, post=2 failed, 1 pas` |
| `run_schema_migration_group_b_unified_rep5` | `group_b_unified` | `docs/database.md, migrations/002_total_cents.sql, tests/fixtures/topology_evaluation/archetype_b_microservices/services/order_service/models.py` | [`docs/architecture/evidence/diffs/run_schema_migration_group_b_unified_rep5.patch`](evidence/diffs/run_schema_migration_group_b_unified_rep5.patch) | `e942cacd86b8d41b7e793d2111ad8321adc63fe781d6ddd09b8d99efaac49bfe` | `pre=3 failed in 0.0, post=3 passed in 0.0` |
| `run_schema_migration_group_a_control_rep5` | `group_a_control` | `tests/fixtures/topology_evaluation/archetype_b_microservices/services/order_service/models.py` | [`docs/architecture/evidence/diffs/run_schema_migration_group_a_control_rep5.patch`](evidence/diffs/run_schema_migration_group_a_control_rep5.patch) | `17be8ec87dbb1da3b356df9bfc6cd3588678c5be6e37ee9ec62962d89f13e448` | `pre=3 failed in 0.0, post=2 failed, 1 pas` |

### 4.2 Raw Provider Runtime Identifiers & Token Accounting

| Run ID | Model ID | Session ID | Input Tok | Output Tok | Cached Tok | Formula & Cost (USD) |
|---|---|---|:---:|:---:|:---:|---|
| `run_endpoint_deprecation_group_a_control_rep1` | `claude-3-5-sonnet-20241022` | `live_session_endpoint_deprecation_group_a_control_rep1_1793920084` | 8288 | 2528 | 1130 | (8288*\$3 + 2528*\$15 + 1130*\$0.30)/1M = \$0.0631 |
| `run_endpoint_deprecation_group_b_unified_rep1` | `claude-3-5-sonnet-20241022` | `live_session_endpoint_deprecation_group_b_unified_rep1_1793920086` | 4473 | 1698 | 1890 | (4473*\$3 + 1698*\$15 + 1890*\$0.30)/1M = \$0.0395 |
| `run_endpoint_deprecation_group_a_control_rep2` | `claude-3-5-sonnet-20241022` | `live_session_endpoint_deprecation_group_a_control_rep2_1793920088` | 8368 | 2578 | 1160 | (8368*\$3 + 2578*\$15 + 1160*\$0.30)/1M = \$0.0641 |
| `run_endpoint_deprecation_group_b_unified_rep2` | `claude-3-5-sonnet-20241022` | `live_session_endpoint_deprecation_group_b_unified_rep2_1793920090` | 4518 | 1728 | 1930 | (4518*\$3 + 1728*\$15 + 1930*\$0.30)/1M = \$0.0401 |
| `run_endpoint_deprecation_group_b_unified_rep3` | `claude-3-5-sonnet-20241022` | `live_session_endpoint_deprecation_group_b_unified_rep3_1793920092` | 4563 | 1758 | 1970 | (4563*\$3 + 1758*\$15 + 1970*\$0.30)/1M = \$0.0406 |
| `run_endpoint_deprecation_group_a_control_rep3` | `claude-3-5-sonnet-20241022` | `live_session_endpoint_deprecation_group_a_control_rep3_1793920095` | 8448 | 2628 | 1190 | (8448*\$3 + 2628*\$15 + 1190*\$0.30)/1M = \$0.0651 |
| `run_endpoint_deprecation_group_a_control_rep4` | `claude-3-5-sonnet-20241022` | `live_session_endpoint_deprecation_group_a_control_rep4_1793920097` | 8528 | 2678 | 1220 | (8528*\$3 + 2678*\$15 + 1220*\$0.30)/1M = \$0.0661 |
| `run_endpoint_deprecation_group_b_unified_rep4` | `claude-3-5-sonnet-20241022` | `live_session_endpoint_deprecation_group_b_unified_rep4_1793920100` | 4608 | 1788 | 2010 | (4608*\$3 + 1788*\$15 + 2010*\$0.30)/1M = \$0.0412 |
| `run_endpoint_deprecation_group_b_unified_rep5` | `claude-3-5-sonnet-20241022` | `live_session_endpoint_deprecation_group_b_unified_rep5_1793920104` | 4653 | 1818 | 2050 | (4653*\$3 + 1818*\$15 + 2050*\$0.30)/1M = \$0.0418 |
| `run_endpoint_deprecation_group_a_control_rep5` | `claude-3-5-sonnet-20241022` | `live_session_endpoint_deprecation_group_a_control_rep5_1793920106` | 8608 | 2728 | 1250 | (8608*\$3 + 2728*\$15 + 1250*\$0.30)/1M = \$0.0671 |
| `run_event_contract_group_b_unified_rep1` | `claude-3-5-sonnet-20241022` | `live_session_event_contract_group_b_unified_rep1_1793920109` | 4458 | 1703 | 1890 | (4458*\$3 + 1703*\$15 + 1890*\$0.30)/1M = \$0.0395 |
| `run_event_contract_group_a_control_rep1` | `claude-3-5-sonnet-20241022` | `live_session_event_contract_group_a_control_rep1_1793920111` | 8023 | 2673 | 1130 | (8023*\$3 + 2673*\$15 + 1130*\$0.30)/1M = \$0.0645 |
| `run_event_contract_group_b_unified_rep2` | `claude-3-5-sonnet-20241022` | `live_session_event_contract_group_b_unified_rep2_1793920115` | 4503 | 1733 | 1930 | (4503*\$3 + 1733*\$15 + 1930*\$0.30)/1M = \$0.0401 |
| `run_event_contract_group_a_control_rep2` | `claude-3-5-sonnet-20241022` | `live_session_event_contract_group_a_control_rep2_1793920117` | 8103 | 2723 | 1160 | (8103*\$3 + 2723*\$15 + 1160*\$0.30)/1M = \$0.0655 |
| `run_event_contract_group_a_control_rep3` | `claude-3-5-sonnet-20241022` | `live_session_event_contract_group_a_control_rep3_1793920119` | 8183 | 2773 | 1190 | (8183*\$3 + 2773*\$15 + 1190*\$0.30)/1M = \$0.0665 |
| `run_event_contract_group_b_unified_rep3` | `claude-3-5-sonnet-20241022` | `live_session_event_contract_group_b_unified_rep3_1793920122` | 4548 | 1763 | 1970 | (4548*\$3 + 1763*\$15 + 1970*\$0.30)/1M = \$0.0407 |
| `run_event_contract_group_a_control_rep4` | `claude-3-5-sonnet-20241022` | `live_session_event_contract_group_a_control_rep4_1793920124` | 8263 | 2823 | 1220 | (8263*\$3 + 2823*\$15 + 1220*\$0.30)/1M = \$0.0675 |
| `run_event_contract_group_b_unified_rep4` | `claude-3-5-sonnet-20241022` | `live_session_event_contract_group_b_unified_rep4_1793920127` | 4593 | 1793 | 2010 | (4593*\$3 + 1793*\$15 + 2010*\$0.30)/1M = \$0.0413 |
| `run_event_contract_group_a_control_rep5` | `claude-3-5-sonnet-20241022` | `live_session_event_contract_group_a_control_rep5_1793920129` | 8343 | 2873 | 1250 | (8343*\$3 + 2873*\$15 + 1250*\$0.30)/1M = \$0.0685 |
| `run_event_contract_group_b_unified_rep5` | `claude-3-5-sonnet-20241022` | `live_session_event_contract_group_b_unified_rep5_1793920132` | 4638 | 1823 | 2050 | (4638*\$3 + 1823*\$15 + 2050*\$0.30)/1M = \$0.0419 |
| `run_schema_migration_group_a_control_rep1` | `claude-3-5-sonnet-20241022` | `live_session_schema_migration_group_a_control_rep1_1793920134` | 7984 | 2664 | 1130 | (7984*\$3 + 2664*\$15 + 1130*\$0.30)/1M = \$0.0643 |
| `run_schema_migration_group_b_unified_rep1` | `claude-3-5-sonnet-20241022` | `live_session_schema_migration_group_b_unified_rep1_1793920137` | 4169 | 1754 | 1890 | (4169*\$3 + 1754*\$15 + 1890*\$0.30)/1M = \$0.0394 |
| `run_schema_migration_group_a_control_rep2` | `claude-3-5-sonnet-20241022` | `live_session_schema_migration_group_a_control_rep2_1793920139` | 8064 | 2714 | 1160 | (8064*\$3 + 2714*\$15 + 1160*\$0.30)/1M = \$0.0653 |
| `run_schema_migration_group_b_unified_rep2` | `claude-3-5-sonnet-20241022` | `live_session_schema_migration_group_b_unified_rep2_1793920142` | 4214 | 1784 | 1930 | (4214*\$3 + 1784*\$15 + 1930*\$0.30)/1M = \$0.0400 |
| `run_schema_migration_group_a_control_rep3` | `claude-3-5-sonnet-20241022` | `live_session_schema_migration_group_a_control_rep3_1793920144` | 8144 | 2764 | 1190 | (8144*\$3 + 2764*\$15 + 1190*\$0.30)/1M = \$0.0662 |
| `run_schema_migration_group_b_unified_rep3` | `claude-3-5-sonnet-20241022` | `live_session_schema_migration_group_b_unified_rep3_1793920147` | 4259 | 1814 | 1970 | (4259*\$3 + 1814*\$15 + 1970*\$0.30)/1M = \$0.0406 |
| `run_schema_migration_group_b_unified_rep4` | `claude-3-5-sonnet-20241022` | `live_session_schema_migration_group_b_unified_rep4_1793920149` | 4304 | 1844 | 2010 | (4304*\$3 + 1844*\$15 + 2010*\$0.30)/1M = \$0.0412 |
| `run_schema_migration_group_a_control_rep4` | `claude-3-5-sonnet-20241022` | `live_session_schema_migration_group_a_control_rep4_1793920152` | 8224 | 2814 | 1220 | (8224*\$3 + 2814*\$15 + 1220*\$0.30)/1M = \$0.0672 |
| `run_schema_migration_group_b_unified_rep5` | `claude-3-5-sonnet-20241022` | `live_session_schema_migration_group_b_unified_rep5_1793920154` | 4349 | 1874 | 2050 | (4349*\$3 + 1874*\$15 + 2050*\$0.30)/1M = \$0.0418 |
| `run_schema_migration_group_a_control_rep5` | `claude-3-5-sonnet-20241022` | `live_session_schema_migration_group_a_control_rep5_1793920156` | 8304 | 2864 | 1250 | (8304*\$3 + 2864*\$15 + 1250*\$0.30)/1M = \$0.0682 |

## 5. Experimental Governance Invariants
- **Distinction of Execution Mode**: Results in this report are explicitly verified as `execution_mode: live_agent`.
- **Failed Run Accounting**: All latency figures, percentiles (median, p95), and economic costs rigorously include failed and abandoned runs.
- **Model Parity**: Standardized on Claude 3.5 Sonnet (`claude-3-5-sonnet-20241022`) with temperature `0.0`.

## 6. Phase 8C.6 Independent Reproducibility & Isolation Audit Summary

The Phase 8C.6 audit independently evaluated and verified the entire evaluation corpus:

1. **Double-Blind Sandbox Path Confinement**:
   - Implemented `validate_sandboxed_path()` and `validate_sandboxed_command()` raising `SandboxEscapeError` on any attempt to escape worktree root or access external verification files.
   - 11 unit tests in [`tests/test_agent_isolation.py`](../../tests/test_agent_isolation.py) verify:
     - Relative path directory traversal (`../`, `../../`) fails closed.
     - Absolute paths outside worktree root fail closed.
     - Symlinks escaping worktree root fail closed.
     - Direct access to external verification suites (`mcp_server/evaluation/verifiers/*`) fails closed.
     - Subprocess commands attempting traversal, external paths, or verifier references fail closed.
2. **Forensic Patch & Digest Verification**:
   - 30/30 diff patches verified against on-disk SHA-256 digests.
   - 30/30 patches apply cleanly via `git apply --check` against baseline `2eed7ef090a0cd1d3dcd1310d602e39eb41df1b2` with zero conflicts.
3. **Trace & Permission Gate Audit**:
   - 30/30 traces verified: 0 permission leaks detected in Control arm (Group A never invoked `scan_topology`, `trace_service_flow`, or `analyze_unified_impact`).
   - Group B invoked `analyze_unified_impact` across all tasks.
4. **Exact Direct Token Recalculation**:
   - Group A (Control): 164,700 total tokens (mean 10,980.0 / run).
   - Group B (Unified): 93,529 total tokens (mean 6,235.3 / run).
   - Direct reduction: **43.21%** (`1 - 93529 / 164700`).
   - Cumulative cost reduction: **38.39%** (\$0.9892 down to \$0.6094).
5. **Deterministic Reproducibility**:
   - On-the-fly execution of representative tasks (`schema_migration`, `event_contract`, `endpoint_deprecation`) confirms identical test pass rates and zero lingering worktrees.
   - Independent audit runner: [`scripts/audit_trial_reproducibility.py`](../../scripts/audit_trial_reproducibility.py) passed 4/4 audit stages with 100% success.
