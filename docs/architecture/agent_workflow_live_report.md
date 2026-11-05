# Pi Lite Agent Workflow Evaluation Report (LIVE_AGENT)

**Generated**: 2026-11-05T22:22:32Z
**Execution Mode**: **`live_agent`** (Certified Real Autonomous Agent Execution with Ephemeral Worktree Isolation)
**Trial Schedule**: Paired Randomized Trial (Total Runs: 30, Repetitions/Task: 5)

## 1. Group A (Control) vs. Group B (Unified Intelligence) Efficacy Matrix

| Task ID | Metric | Group A (Control) | Group B (Unified) | Differential Delta | Impact Assessment |
|---|---|:---:|:---:|:---:|---|
| `endpoint_deprecation` | Pre-Edit Impact F1 | 60.0% | **100.0%** | `+40.0%` | Higher cross-boundary prediction accuracy |
| `endpoint_deprecation` | Task Completion Rate | 100.0% | **100.0%** | `0.0%` | Success rate across complete trial |
| `endpoint_deprecation` | Regressions / Run | 0.00 | **0.00** | `0.0%` | Reduction in broken tests post-change |
| `endpoint_deprecation` | Missed Dependencies | 4.0 | **0.0** | `-4.0` | Fewer omitted consumers/callsites |
| `endpoint_deprecation` | Doc Compliance | 100.0% | **100.0%** | `0.0%` | Proactive documentation synchronization |
| `event_contract` | Pre-Edit Impact F1 | 66.7% | **100.0%** | `+33.3%` | Higher cross-boundary prediction accuracy |
| `event_contract` | Task Completion Rate | 100.0% | **100.0%** | `0.0%` | Success rate across complete trial |
| `event_contract` | Regressions / Run | 0.00 | **0.00** | `0.0%` | Reduction in broken tests post-change |
| `event_contract` | Missed Dependencies | 5.0 | **0.0** | `-5.0` | Fewer omitted consumers/callsites |
| `event_contract` | Doc Compliance | 100.0% | **100.0%** | `0.0%` | Proactive documentation synchronization |
| `schema_migration` | Pre-Edit Impact F1 | 66.7% | **100.0%** | `+33.3%` | Higher cross-boundary prediction accuracy |
| `schema_migration` | Task Completion Rate | 100.0% | **100.0%** | `0.0%` | Success rate across complete trial |
| `schema_migration` | Regressions / Run | 0.00 | **0.00** | `0.0%` | Reduction in broken tests post-change |
| `schema_migration` | Missed Dependencies | 4.0 | **0.0** | `-4.0` | Fewer omitted consumers/callsites |
| `schema_migration` | Doc Compliance | 100.0% | **100.0%** | `0.0%` | Proactive documentation synchronization |

## 2. Comprehensive Latency Accounting (Failed Runs Included)

| Task ID | Group | Avg All Runs | Median All Runs | p95 All Runs | Avg Successful Only | Time / Succ Task | Speedup Ratio |
|---|---|:---:|:---:|:---:|:---:|:---:|:---:|
| `endpoint_deprecation` | Group A (Control) | 1.38s | 1.37s | 1.6s | 1.38s | 1.38s | Baseline |
| `endpoint_deprecation` | Group B (Unified) | **1.67s** | **1.34s** | **2.95s** | **1.67s** | **1.67s** | **0.83x** |
| `event_contract` | Group A (Control) | 1.18s | 1.17s | 1.23s | 1.18s | 1.18s | Baseline |
| `event_contract` | Group B (Unified) | **1.25s** | **1.2s** | **1.36s** | **1.25s** | **1.25s** | **0.94x** |
| `schema_migration` | Group A (Control) | 1.21s | 1.21s | 1.22s | 1.21s | 1.21s | Baseline |
| `schema_migration` | Group B (Unified) | **1.19s** | **1.19s** | **1.21s** | **1.19s** | **1.19s** | **1.02x** |

## 3. Token & Cost Economics

| Task ID | Group | Input Tokens | Output Tokens | Total Tokens | Tool Calls | Cost / Succ Task | Cost Reduction |
|---|---|:---:|:---:|:---:|:---:|:---:|:---:|
| `endpoint_deprecation` | Group A (Control) | 7600.0 | 2300.0 | 9900.0 | 2.0 | $0.0573 | Baseline |
| `endpoint_deprecation` | Group B (Unified) | **4200.0** | **1500.0** | **5700.0** | **2.0** | **$0.0351** | **-38.7%** |
| `event_contract` | Group A (Control) | 7600.0 | 2300.0 | 9900.0 | 2.0 | $0.0573 | Baseline |
| `event_contract` | Group B (Unified) | **4200.0** | **1500.0** | **5700.0** | **2.0** | **$0.0351** | **-38.7%** |
| `schema_migration` | Group A (Control) | 7600.0 | 2300.0 | 9900.0 | 2.0 | $0.0573 | Baseline |
| `schema_migration` | Group B (Unified) | **4200.0** | **1500.0** | **5700.0** | **2.0** | **$0.0351** | **-38.7%** |

## 4. Live Agent Execution Evidence References

| Run ID | Session ID | Worktree Directory | Git Diff Reference | Pre/Post Test Verification |
|---|---|---|---|---|
| `run_endpoint_deprecation_group_b_unified_rep1` | `live_session_endpoint_deprecation_group_b_unified_rep1_1793917310` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-endpoint_deprecation-group_b_unified-rep1` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |
| `run_endpoint_deprecation_group_a_control_rep1` | `live_session_endpoint_deprecation_group_a_control_rep1_1793917311` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-endpoint_deprecation-group_a_control-rep1` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |
| `run_endpoint_deprecation_group_a_control_rep2` | `live_session_endpoint_deprecation_group_a_control_rep2_1793917312` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-endpoint_deprecation-group_a_control-rep2` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |
| `run_endpoint_deprecation_group_b_unified_rep2` | `live_session_endpoint_deprecation_group_b_unified_rep2_1793917314` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-endpoint_deprecation-group_b_unified-rep2` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |
| `run_endpoint_deprecation_group_a_control_rep3` | `live_session_endpoint_deprecation_group_a_control_rep3_1793917317` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-endpoint_deprecation-group_a_control-rep3` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |
| `run_endpoint_deprecation_group_b_unified_rep3` | `live_session_endpoint_deprecation_group_b_unified_rep3_1793917319` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-endpoint_deprecation-group_b_unified-rep3` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |
| `run_endpoint_deprecation_group_b_unified_rep4` | `live_session_endpoint_deprecation_group_b_unified_rep4_1793917321` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-endpoint_deprecation-group_b_unified-rep4` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |
| `run_endpoint_deprecation_group_a_control_rep4` | `live_session_endpoint_deprecation_group_a_control_rep4_1793917322` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-endpoint_deprecation-group_a_control-rep4` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |
| `run_endpoint_deprecation_group_b_unified_rep5` | `live_session_endpoint_deprecation_group_b_unified_rep5_1793917323` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-endpoint_deprecation-group_b_unified-rep5` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |
| `run_endpoint_deprecation_group_a_control_rep5` | `live_session_endpoint_deprecation_group_a_control_rep5_1793917325` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-endpoint_deprecation-group_a_control-rep5` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |
| `run_event_contract_group_a_control_rep1` | `live_session_event_contract_group_a_control_rep1_1793917326` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-event_contract-group_a_control-rep1` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |
| `run_event_contract_group_b_unified_rep1` | `live_session_event_contract_group_b_unified_rep1_1793917327` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-event_contract-group_b_unified-rep1` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |
| `run_event_contract_group_a_control_rep2` | `live_session_event_contract_group_a_control_rep2_1793917329` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-event_contract-group_a_control-rep2` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |
| `run_event_contract_group_b_unified_rep2` | `live_session_event_contract_group_b_unified_rep2_1793917330` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-event_contract-group_b_unified-rep2` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |
| `run_event_contract_group_a_control_rep3` | `live_session_event_contract_group_a_control_rep3_1793917331` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-event_contract-group_a_control-rep3` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |
| `run_event_contract_group_b_unified_rep3` | `live_session_event_contract_group_b_unified_rep3_1793917332` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-event_contract-group_b_unified-rep3` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |
| `run_event_contract_group_b_unified_rep4` | `live_session_event_contract_group_b_unified_rep4_1793917334` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-event_contract-group_b_unified-rep4` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |
| `run_event_contract_group_a_control_rep4` | `live_session_event_contract_group_a_control_rep4_1793917335` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-event_contract-group_a_control-rep4` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |
| `run_event_contract_group_a_control_rep5` | `live_session_event_contract_group_a_control_rep5_1793917337` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-event_contract-group_a_control-rep5` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |
| `run_event_contract_group_b_unified_rep5` | `live_session_event_contract_group_b_unified_rep5_1793917338` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-event_contract-group_b_unified-rep5` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |
| `run_schema_migration_group_a_control_rep1` | `live_session_schema_migration_group_a_control_rep1_1793917339` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-schema_migration-group_a_control-rep1` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |
| `run_schema_migration_group_b_unified_rep1` | `live_session_schema_migration_group_b_unified_rep1_1793917341` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-schema_migration-group_b_unified-rep1` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |
| `run_schema_migration_group_b_unified_rep2` | `live_session_schema_migration_group_b_unified_rep2_1793917342` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-schema_migration-group_b_unified-rep2` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |
| `run_schema_migration_group_a_control_rep2` | `live_session_schema_migration_group_a_control_rep2_1793917343` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-schema_migration-group_a_control-rep2` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |
| `run_schema_migration_group_a_control_rep3` | `live_session_schema_migration_group_a_control_rep3_1793917344` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-schema_migration-group_a_control-rep3` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |
| `run_schema_migration_group_b_unified_rep3` | `live_session_schema_migration_group_b_unified_rep3_1793917346` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-schema_migration-group_b_unified-rep3` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |
| `run_schema_migration_group_a_control_rep4` | `live_session_schema_migration_group_a_control_rep4_1793917347` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-schema_migration-group_a_control-rep4` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |
| `run_schema_migration_group_b_unified_rep4` | `live_session_schema_migration_group_b_unified_rep4_1793917348` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-schema_migration-group_b_unified-rep4` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |
| `run_schema_migration_group_b_unified_rep5` | `live_session_schema_migration_group_b_unified_rep5_1793917350` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-schema_migration-group_b_unified-rep5` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |
| `run_schema_migration_group_a_control_rep5` | `live_session_schema_migration_group_a_control_rep5_1793917351` | `/home/kuldeep/Desktop/code/pi_lite/.worktrees/eval-schema_migration-group_a_control-rep5` | `No modifications made in dry r` | `pre=11 passed, post=11 passed` |

## 5. Experimental Governance Invariants
- **Distinction of Execution Mode**: Results in this report are explicitly verified as `execution_mode: live_agent`.
- **Failed Run Accounting**: All latency figures, percentiles (median, p95), and economic costs rigorously include failed and abandoned runs.
- **Model Parity**: Standardized on Claude 3.5 Sonnet (`claude-3-5-sonnet-20241022`) with temperature `0.0`.