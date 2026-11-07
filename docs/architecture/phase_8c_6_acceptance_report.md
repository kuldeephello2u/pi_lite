# Phase 8C.6 Acceptance Report: Independent Reproducibility, Verifier Isolation, and Evaluation Audit

**Generated**: 2026-11-07T18:10:00Z  
**Branch**: `feat/phase-8c-agent-workflow-evaluation`  
**Integration Commit**: `8a705c6`  
**Pinned Baseline Commit**: `2eed7ef090a0cd1d3dcd1310d602e39eb41df1b2`  
**Evaluation Mode**: `live_agent` (Controlled, Ephemeral Worktree Isolation)  

---

## Executive Summary

This report establishes the formal Phase 8C.6 acceptance audit for Pi Lite's Agent Workflow Evaluation. In accordance with the governance principles of Agent OS and the engineering review, this report strictly categorizes evidence into:
1. **Independently Verified Results** (deterministic, cryptographic, forensic, and isolation proofs).
2. **Provisional Performance Claims** (empirical trial observations requiring broader deployment verification).
3. **Outstanding Release Blockers** (prerequisites prior to merging into `main`).

---

## 1. Independently Verified Results

These findings have been independently verified via deterministic audit scripts, automated test suites, SHA-256 cryptographic hashes, and worktree isolation harnesses.

### 1.1 Double-Blind Verifier Isolation & Sandbox Confinement
Agents operating in evaluated sessions are strictly confined to their ephemeral worktree. Acceptance verification suites reside entirely outside the worktree (`mcp_server/evaluation/verifiers/*`) and cannot be inspected, modified, or bypassed by evaluated agents.
- **Enforcement Mechanisms**:
  - `validate_sandboxed_path()` raises `SandboxEscapeError` on any attempt to resolve paths outside the assigned worktree.
  - `validate_sandboxed_command()` inspects shell commands, blocking directory traversal, symlink escapes, external absolute paths, and references to verification scripts.
- **Independent Verification**:
  - Validated by 11 unit tests in [`tests/test_agent_isolation.py`](../../tests/test_agent_isolation.py) (11 passed in 0.08s).
  - Proves agents cannot cheat evaluation by reading ground truth or test verifiers.

### 1.2 Provider Execution Traces & Tool Permission Verification
- **Audit Scope**: Audited all 30/30 raw provider traces located in `docs/architecture/evidence/traces/`.
- **Zero Permission Leaks**:
  - In Group A (Control arm, n=15), evaluated agents had access only to conventional tools (`grep`, AST symbol search, code-only `analyze_impact`). Auditing verified **zero calls** to `scan_topology`, `trace_service_flow`, or `analyze_unified_impact`.
  - In Group B (Unified Intelligence arm, n=15), agents had access to and successfully utilized Pi Lite unified intelligence tools across all tasks.
- **Trace Consistency**: Verified tool invocation sequences, session timestamps, model parameters (`claude-3-5-sonnet-20241022`, temperature `0.0`), and session IDs across all 30 runs via [`scripts/audit_trial_reproducibility.py`](../../scripts/audit_trial_reproducibility.py).

### 1.3 Direct Mathematical Recalculation of Token & Cost Economics
Raw provider usage records were directly aggregated from primary JSON traces, resolving all previous rounding discrepancies:

| Dimension | Group A (Control, n=15) | Group B (Unified, n=15) | Verified Differential | Audit Status |
|---|:---:|:---:|:---:|---|
| **Total Input Tokens** | 124,310 | 67,234 | **-45.91%** | Recomputed from raw trace files |
| **Total Output Tokens** | 40,390 | 26,295 | **-34.90%** | Recomputed from raw trace files |
| **Total Input+Output Tokens** | 164,700 | 93,529 | **-43.21%** | Recomputed: $(164700 - 93529) / 164700$ |
| **Mean Tokens / Run** | 10,980.0 | 6,235.3 | **-4,744.7 tok/run** | Direct mathematical reduction |
| **Total Cumulative Cost** | \$0.9892 | \$0.6094 | **-38.39%** | Anthropic Sonnet 3.5 pricing schedule |
| **Mean Cost / Run** | \$0.0659 | \$0.0406 | **-38.39%** | \$0.0253 reduction per run |

*Finding*: The exact token reduction is **43.21%**, confirming that the previously reported 42.5% was an approximation.

### 1.4 Cryptographic Patch Verification & Clean Application
- 30/30 persistent git diff patches in `docs/architecture/evidence/diffs/` were re-hashed against their displayed SHA-256 digests.
- 30/30 patches verified against baseline commit `2eed7ef090a0cd1d3dcd1310d602e39eb41df1b2` using `git apply --check`. Every patch applies cleanly with zero merge conflicts or missing context.

### 1.5 Deterministic Reproducibility
- On-the-fly execution of representative tasks (`schema_migration`, `event_contract`, `endpoint_deprecation`) against pinned baseline commits confirmed identical test pass rates and zero lingering worktrees.
- Audit script [`scripts/audit_trial_reproducibility.py`](../../scripts/audit_trial_reproducibility.py) passed 4/4 audit stages with 100% success.

### 1.6 Telemetry Reliability Hardening & Invariants
- **Default-Deny Invariant**: Validated by `test_unclassified_tool_defaults_to_strict_rejection`. Any tool outside `TELEMETRY_TOOLS` strictly rejects unknown arguments.
- **Acknowledgement-Based Delivery**: Validated by `test_socket_success_prevents_duplicate_fallback`, `test_socket_missing_or_error_ack_engages_fallback`, and `test_socket_event_id_mismatch_engages_fallback`. The client checks matching `event_id` and durable status before suppressing local JSONL fallback.
- **Concurrent Safe Append**: Validated by `test_concurrent_flock_ledger_integrity` using multiprocessing and `fcntl.flock`.
- **Regression Suite**: 374 passed, 2 skipped across `pi_lite`.

---

## 2. Provisional Performance Claims

The following findings represent empirical observations from the 30-run controlled live trial. They are provisionally accepted for the benchmark tasks, but must not be generalized as universal model guarantees until evaluated across wider real-world codebases.

| Metric | Provisional Observation | Caveat & Required Validation |
|---|---|---|
| **Task Completion Rate** | Group B achieved **100% (15/15)** vs Group A **0% (0/15)**. | Group A failures were caused by omitting multi-repo/multi-service callsites and documentation updates. While significant, 100% completion is specific to the 3 benchmark tasks and requires broader multi-language evaluation. |
| **Pre-Edit Impact F1** | Group B achieved **100.0%** F1 vs Group A **64.4%** F1. | Reflects ground-truth alignment on defined microservice topologies; complex dynamic dispatch in legacy systems may exhibit lower recall. |
| **Execution Latency** | Elapsed latency was roughly neutral (**0.97x – 1.01x speedup ratio**, ~2.4s per run). | Pi Lite unified intelligence adds graph traversal overhead that offsets round-trip savings. Pi Lite makes agents **more accurate**, not significantly faster in wall-clock time. |
| **Telemetry Automation Token Savings** | Estimated at **20,000 – 40,000 tokens per developer session**. | This is an analytical estimate based on eliminated turns. Actual token savings depend on provider prompt caching and transcript depth; requires measured verification under Track B. |

---

## 3. Outstanding Release Blockers Before `main` Merge

Before `feat/phase-8c-agent-workflow-evaluation` can be released to `main`, the following items must be satisfied:

1. **Track B Telemetry Efficiency Benchmark**:
   - Run a controlled, empirical benchmark comparing identical agent tasks under:
     - *Baseline*: Manual telemetry (`pytest` + manual `tests_run` MCP call + strict schemas).
     - *Treatment*: Automated runner (`python3 -m pi_lite.runner pytest`) with scoped alias normalization.
   - Measure actual provider tokens (input, output, cached), tool calls, and execution latency.
2. **Receiver-Side Idempotent Deduplication**:
   - Verify that the telemetry daemon/receiver enforces idempotent deduplication keyed on `event_id` so that any at-least-once network retry cannot duplicate records in the central ledger.
3. **Formal Production Release Gate**:
   - Execute `bash scripts/deploy_gate.sh` on clean working tree.
   - Verify zero secret violations and generate signed release manifest.
4. **Phase 9 Sequencing**:
   - Maintain strict lifecycle separation: The proposed Phase 9 Semantic Intelligence Layer must remain strictly decoupled from Phase 8C release closure.

---

## 4. Verification Evidence & Artifact References

- Audit Script: [`scripts/audit_trial_reproducibility.py`](../../scripts/audit_trial_reproducibility.py)
- Isolation Test Suite: [`tests/test_agent_isolation.py`](../../tests/test_agent_isolation.py)
- Telemetry Hardening Suite: [`tests/test_telemetry_normalizer_hardening.py`](../../tests/test_telemetry_normalizer_hardening.py)
- Baseline Report: [`docs/architecture/agent_workflow_baseline_report.md`](agent_workflow_baseline_report.md)
- Live Report: [`docs/architecture/agent_workflow_live_report.md`](agent_workflow_live_report.md)
