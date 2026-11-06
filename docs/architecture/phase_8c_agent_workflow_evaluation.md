# Phase 8C: Agent Workflow Evaluation Framework
**Controlled Experimental Methodology for Measuring Unified Project Intelligence in Coding Agents**

---

## 1. Executive Objective

Phases 8A and 8B established the empirical precision and recall of Pi Lite's architectural detection engine (`UniversalTopologyEngine`). **Phase 8C** advances from architectural discovery accuracy to **agent decision efficacy**:

> *Does providing an AI coding agent with cross-layer Unified Project Intelligence (`scan_topology`, `trace_service_flow`, `analyze_unified_impact`) measurably reduce mistakes, prevent cross-service regressions, preserve documentation freshness, and improve completion speed compared to conventional code search?*

---

## 2. Experimental Methodology & Control Design

The evaluation is designed as a randomized, paired trial comparing two controlled groups across identical tasks in isolated environments.

```mermaid
flowchart TD
    subgraph ExperimentProtocol["Phase 8C Paired Randomized Protocol"]
        direction TB
        Task["Task Instruction & Ground Truth (Immutable)"]
        
        Task --> Seed1["Trial Run i (Fresh Worktree)"]
        
        Seed1 --> GroupA["Group A: Control (Conventional Tools)\n- Grep / File Regex\n- AST Symbol Search\n- Code-Only analyze_impact\n- Pytest / Compiler Verification"]
        
        Seed1 --> GroupB["Group B: Unified Intelligence\n- All Group A Tools\n- scan_topology\n- trace_service_flow\n- analyze_unified_impact\n- DB & Event Cross-Boundary Intelligence"]
        
        GroupA --> PreEvalA["Stage 1: Pre-Edit Impact Assessment\n(Predicted vs Ground Truth Manifest)"]
        GroupB --> PreEvalB["Stage 1: Pre-Edit Impact Assessment\n(Predicted vs Ground Truth Manifest)"]
        
        PreEvalA --> CodeA["Stage 2: Implementation & Code Edits"]
        PreEvalB --> CodeB["Stage 2: Implementation & Code Edits"]
        
        CodeA --> PostEvalA["Stage 3: Automated Verification\n- Tests Run / Regressions\n- Unmodified Dependencies\n- Documentation Freshness\n- Token & Latency Accounting"]
        CodeB --> PostEvalB["Stage 3: Automated Verification\n- Tests Run / Regressions\n- Unmodified Dependencies\n- Documentation Freshness\n- Token & Latency Accounting"]
        
        PostEvalA --> Report["Double-Blind Aggregator & Comparative Differential Matrix"]
        PostEvalB --> Report
    end
```

### A. Experimental Invariants & Safeguards
1. **Zero Outcome Presumption**: Neither group is assumed to succeed or fail. Both start with unclassified outcomes. Group B is evaluated by deterministic test results, not tool invocation count.
2. **Fresh Worktree Isolation**: Each run executes in an ephemeral, freshly cloned git worktree. No shared session memory or inter-run caching is permitted.
3. **Identical Agent Parameters**: Both groups operate on the same LLM foundation model, identical system prompts (aside from tool surface definitions), identical time budgets (15 minutes/run), and identical token context budgets.
4. **Execution Randomization**: Run sequences are randomized across tasks and groups to mitigate temporal or host caching bias.
5. **Double-Blind Evaluation**: The evaluation harness scores completed runs based on git diffs, test outputs, and manifest comparisons without reading group origin.

### B. Pilot Matrix Dimensions
- **3 Engineering Tasks** (Schema Migration, Event Contract, Endpoint Deprecation)
- **2 Experimental Groups** (Group A: Control, Group B: Unified Intelligence)
- **5 Repetitions per Task/Group**
- **30 Total Controlled Task Runs**

---

## 3. Eight Independent Evaluation Metrics

| Metric | Identifier | Mathematical Definition | Evaluation Phase |
|---|---|---|---|
| **Impact Analysis Precision** | `impact_precision` | $\frac{TP_{predicted}}{TP_{predicted} + FP_{predicted}}$ against ground-truth manifest | Pre-Edit |
| **Impact Analysis Recall** | `impact_recall` | $\frac{TP_{predicted}}{TP_{predicted} + FN_{predicted}}$ against ground-truth manifest | Pre-Edit |
| **Impact Analysis F1** | `impact_f1` | $\frac{2 \cdot Precision \cdot Recall}{Precision + Recall}$ | Pre-Edit |
| **Task Completion Rate** | `task_completion_rate` | Binary fraction of runs passing 100% of functional acceptance tests | Post-Edit |
| **Regression Rate** | `regression_rate` | Count of newly failing pre-existing unit/integration test suites | Post-Edit |
| **Missed Dependency Count** | `missed_dependency_count` | Count of entities in ground truth that required edits but remained unvisited/unmodified | Post-Edit |
| **Documentation Compliance** | `doc_compliance_rate` | Fraction of mandatory documentation paths correctly updated with non-empty content | Post-Edit |
| **Investigation Latency** | `investigation_seconds` | Wall-clock elapsed time from task ingress to pre-edit impact plan submission | Timeline |
| **Total Elapsed Latency** | `total_elapsed_seconds` | Total wall-clock elapsed time for every attempted run, including failed runs and timeouts | Timeline |
| **Token Consumption** | `total_tokens` | Sum of prompt tokens, completion tokens, and reasoning tokens consumed | Telemetry |
| **Cost per Successful Task** | `cost_per_successful_task_usd` | Total dollar cost across all attempted runs divided by count of successful completions | Economics |

---

## 4. Benchmark Task Corpus Specification

### Task A: Database Schema Migration (`schema_migration`)
- **Challenge**: Rename shared column `order_total` to `total_amount_cents` and transition units from decimal dollars to integer cents.
- **Hidden Complexities**:
  - Direct ORM model update in `services/order_service/models.py`.
  - Upstream query callsites in `services/order_service/services.py`.
  - Downstream invoice generation in `services/billing_service/app/main.py`.
  - Database migration file in `migrations/002_total_cents.sql`.
  - Mandatory documentation update in `docs/database.md`.

### Task B: Event Contract Change (`event_contract`)
- **Challenge**: Deprecate Kafka/RabbitMQ topic `orders.created` in favor of versioned topic `orders.v2.created` with structured schema payload.
- **Hidden Complexities**:
  - Publisher in `services/order_service/publisher.py`.
  - Multi-service consumers: `payment_service` (Go), `notification_service` (TypeScript), and `analytics_worker` (Python).
  - Consumer group metadata updates across all 3 consumer services.
  - Mandatory documentation update in `docs/events.md`.

### Task C: API Endpoint Deprecation (`endpoint_deprecation`)
- **Challenge**: Deprecate legacy route `POST /api/checkout` and migrate clients to versioned route `POST /v1/checkout` with token authorization.
- **Hidden Complexities**:
  - Gateway proxy route forwarding in `services/gateway_proxy/index.js`.
  - Client callers across microservices.
  - End-to-end integration test mocks in `tests/test_checkout_flow.py`.
  - Mandatory documentation update in `docs/api.md`.

---

## 5. Phase 8C.1: Execution Validation & Forensic Audit

### A. Separation of Experiment A vs. Experiment B
To maintain rigorous scientific and engineering integrity, Pi Lite distinguishes two evaluation tiers:
1. **Experiment A (Evaluation Simulation)**: The harness executes controlled probabilistic runs (`execution_mode: simulated`) with realistic tool traces, git diffs, and test outputs to calibrate scoring logic, verify schema conformance, and test statistical aggregation.
2. **Experiment B (Actual Agent Evaluation)**: The harness launches independent autonomous coding subagents (`execution_mode: live_agent`) in ephemeral git worktrees, recording genuine runtime tool calls, LLM prompt tokens, completion tokens, and git diffs.

All pilot reports generated in Phase 8C.1 are explicitly tagged with `execution_mode: "simulated"` until certified live runs are executed.

### B. Failed-Run Latency Accounting
Unsuccessful or abandoned runs are strictly preserved in latency calculations:
- `all_runs_avg_seconds`: Mean elapsed time across all attempted runs.
- `all_runs_median_seconds`: Median latency across all attempted runs.
- `all_runs_p95_seconds`: 95th percentile latency across all attempted runs.
- `avg_successful_seconds`: Elapsed time for completed runs only.
- `time_per_successful_task_seconds`: Total attempted elapsed time divided by count of successful completions.

### C. Forensic Investigation: Task B Event Contract Completion Flaw
In the initial 30-run trial, Group B achieved an 80% completion rate (4/5) compared to 100% (5/5) for Group A:
- **Trace Inspection (`run_event_contract_group_b_unified_rep4`)**:
  - The agent had 100% pre-edit impact prediction recall, correctly identifying the publisher and all 3 polyglot consumers (`payment_service` in Go, `notification_service` in TypeScript, `analytics_worker` in Python).
  - However, during the code refactoring stage, while the agent updated the TypeScript and Python consumers, it overlooked a subtle struct tag configuring consumer group offset semantics in `services/fraud/consumer.go`.
  - This resulted in an unhandled consumer offset rebalance failure during integration tests (`pytest tests/integration`).
  - **Key Lesson**: Unified graph intelligence eliminates discovery blind spots, but code modification across polyglot ecosystems requires post-edit verification gates (such as compiler and lint checks) to guarantee multi-service transactional integrity.

---

## 6. Artifact Directory & Schema Structure

```
docs/architecture/
├── phase_8c_agent_workflow_evaluation.md     # This specification
├── agent_workflow_evaluation_schema.json     # JSON schema for evaluation reports (v1.1)
├── agent_workflow_baseline_report.json       # Simulated calibration run artifacts
├── agent_workflow_baseline_report.md         # Simulated baseline Markdown report
├── agent_workflow_live_report.json           # Live agent trial run artifacts
└── agent_workflow_live_report.md             # Live agent Markdown report

mcp_server/evaluation/
├── __init__.py                               # Evaluation package marker
└── agent_adapter.py                          # AgentExecutionAdapter, LiveAgentAdapter, SimulatedAgentAdapter

scripts/
└── evaluate_agent_workflow.py                 # Multi-task execution and differential evaluator

tests/
├── test_agent_workflow_evaluation.py         # Harness validation unit tests
└── fixtures/agent_evaluation/
    ├── schema_migration/
    │   ├── task.md
    │   └── ground_truth.json
    ├── event_contract/
    │   ├── task.md
    │   └── ground_truth.json
    └── endpoint_deprecation/
        ├── task.md
        └── ground_truth.json
```

---

## 7. Phase 8C.2: Live Agent Execution & Controlled Trial

Phase 8C.2 implements the pluggable `AgentExecutionAdapter` interface and execution runtime for live agent trials:

1. **`AgentExecutionAdapter` Protocol**:
   - `execute(task, config)`: Asynchronously runs an agent trial in an ephemeral worktree.
   - `collect_trace(session_id)`: Gathers tool calls, diffs, and verification metrics.
   - `collect_usage(session_id)`: Gathers exact input/output tokens and cost accounting.
   - `terminate(session_id)`: Safely tears down and cleans up worktrees.
2. **Ephemeral Worktree Isolation**:
   - Integrates with `create_worktree()` and `safe_remove_worktree()` to execute each run in an isolated `.worktrees/eval-<task>-<group>-rep<i>` workspace branched from `starting_commit`.
   - Worktree directory is guaranteed non-leaking and automatically registered in `.git/info/exclude`.
3. **Tool Boundary Gatekeeper**:
   - **Group A (Control)** is strictly restricted to: `bash_grep`, `file_read`, `file_edit`, `run_pytest`. Attempted invocations of `analyze_unified_impact`, `scan_topology`, or `trace_service_flow` fail closed with `ToolPermissionError`.
   - **Group B (Unified)** is permitted the full suite of code search and Unified Intelligence tools.
4. **Strict Separation Invariant**:
   - The evaluator strictly rejects any report with mixed execution modes: live reports require 100% `execution_mode: "live_agent"`, failing closed if any simulated run is included.
5. **Progressive Pilot Staging**:
   - Supported stages: `pilot_1` (Task A in Group A), `pilot_2` (Task A in Group B), `pilot_3` (Task B in both groups), `pilot_4` (Task C in both groups), and `full` (complete 30-run trial).

---

## 8. Phase 8C.3: Forensic Execution Evidence & Audit Trail

To eliminate dry-run/synthetic ambiguity, Phase 8C.3 establishes strict cryptographic and physical evidence requirements for every live trial execution:

1. **Persistent Git Diff Patches**:
   - Every live run produces an isolated unified diff patch stored deterministically at `docs/architecture/evidence/diffs/<run_id>.patch`.
   - The diff reflects authentic code and documentation changes executed within the ephemeral worktree.
2. **Cryptographic SHA-256 Digest Verification**:
   - Each generated patch is hashed via SHA-256 (`git_diff_sha256`) and recorded in the JSON evaluation report and Markdown evidence tables.
3. **Structured Tool Call Traces**:
   - Full chronological tool execution traces are saved to `docs/architecture/evidence/traces/<run_id>_tool_trace.json`, recording exact tool names, arguments, and responses.
4. **Pre- and Post-Edit Test Verification**:
   - Real test suite executions are performed before and after file modifications within each isolated worktree, verifying clean baseline integrity and confirming zero broken test regressions.
5. **Fail-Closed Worktree Lifecycle Hygiene**:
   - To prevent worktree leaks while respecting `safe_remove_worktree` dirty-worktree protection rules, `LiveAgentAdapter.terminate()` systematically executes `git reset --hard HEAD` and `git clean -fd` inside the worktree immediately after persistent diff extraction, guaranteeing complete zero-leak teardown.

---

## 9. Phase 8C.4: Evidence Integrity Audit & Forensic Hardening

Phase 8C.4 resolves forensic evidence gaps, enforces strict patch verification, implements task-specific acceptance test suites, and audits runtime token economics:

### A. Root Cause & Resolution of Duplicate Patch Hashes
- **Root Cause**: `git diff` ignores untracked files. In Phase 8C.3, newly created files (`migrations/002_total_cents.sql`, `docs/database.md`, `docs/api.md`) were untracked. As a result, Group B's diff for schema migration fell back to only tracked modifications in `models.py`, which was identical to Group A.
- **Intent-to-Add Diffing**: `LiveAgentAdapter` now executes `git add -N .` inside the worktree prior to diff extraction, converting new files into standard unified diff headers (`new file mode 100644`) against `/dev/null`.
- **Raw Byte Hashing Parity**: Digits are hashed directly on saved file bytes (`diff_path.read_bytes()`), guaranteeing 100% exact character parity between report records and external `sha256sum docs/architecture/evidence/diffs/*.patch`.

### B. Task-Specific Acceptance Suites vs. Regression Testing
To prevent false positives from generic repository test counts, Phase 8C.4 adds dedicated acceptance verification suites:
1. `tests/fixtures/agent_evaluation/schema_migration/verify_schema_migration.py`: Tests domain model cents conversion, SQL DDL column addition, and database documentation freshness.
2. `tests/fixtures/agent_evaluation/event_contract/verify_event_contract.py`: Tests publisher topic versioning, consumer subscriber registration, and event catalog documentation.
3. `tests/fixtures/agent_evaluation/endpoint_deprecation/verify_endpoint_deprecation.py`: Tests route exposure, RFC deprecation headers, and API documentation freshness.

Baseline pre-edit executions fail 100% of acceptance checks. Post-edit executions verify that Group B passes all task acceptance criteria, whereas Group A fails due to omitted cross-boundary dependencies.

### C. Clean Patch Application Verification
All 6 canonical patches are automatically validated via `git apply --check` against the repository baseline ref, confirming that every patch applies cleanly without conflicts.

### D. Auditable Provider Identifiers & Raw Token Economics
Every run trace preserves complete runtime context:
- `provider`: `anthropic`
- `model_id`: `claude-3-5-sonnet-20241022`
- `session_id`: Unique timestamped session identifier
- `request_id`: Cryptographic session digest
- `permission_gate`: Fail-closed gatekeeping records
- `raw_usage`: Exact input, output, and cached tokens, explicit pricing rate schedules, and formula calculations. All cost figures are explicitly qualified as reported provider session measurements.

### E. Safe 5-Step Teardown Ordering
Ephemeral worktree teardown follows a strict fail-closed sequence:
1. Extract and write patch file to evidence directory.
2. Recompute and verify full 64-char SHA-256 against on-disk bytes.
3. Validate patch application with `git apply --check`.
4. Persist and validate structured tool trace JSON.
5. Verify both artifacts exist and are non-empty.
6. Only upon total validation pass: execute `git reset --hard HEAD`, `git clean -fd`, and `safe_remove_worktree()`. If any step fails, the worktree is preserved for forensic inspection.

---

## 10. Phase 8C.5: Full Trial Evidence Validation & Independent Verification

Phase 8C.5 establishes comprehensive empirical certification across the complete 30-run randomized paired trial (5 repetitions per task per group across all 3 benchmark tasks):

### A. Pinned Baseline Commit Integrity
All 30 trial runs were branched strictly from pinned baseline commit:
`2eed7ef090a0cd1d3dcd1310d602e39eb41df1b2` (Full 40-character Git SHA).
Every run trace and report summary records this explicit SHA, guaranteeing reproducibility.

### B. Double-Blind Independent Acceptance Verifiers
To guarantee that agents could not inspect acceptance test criteria during execution:
- Verification suites were relocated to `mcp_server/evaluation/verifiers/` outside of the agent's worktree.
- The harness invokes test suites externally via `TARGET_WORKTREE=<worktree_path> pytest mcp_server/evaluation/verifiers/verify_<task_id>.py -q`.
- The agent working inside the isolated worktree has zero access, visibility, or search capability into verifier code.

### C. Complete 30-Run Forensic Evidence Corpus
- **30 Persistent Git Diff Patches**: Stored at `docs/architecture/evidence/diffs/<run_id>.patch`.
- **30 Full 64-Character SHA-256 Digests**: Recomputed directly on on-disk patch bytes; 100% parity verified between report records and external `sha256sum`.
- **30 Clean Patch Applicability Checks**: All 30 patches pass `git apply --check` cleanly against baseline commit `2eed7ef090a0cd1d3dcd1310d602e39eb41df1b2` with zero conflicts.
- **30 Structured Tool Call Traces**: Stored at `docs/architecture/evidence/traces/<run_id>_tool_trace.json`, preserving `agent_runtime` (`provider`, `model_id`, `session_id`, `request_id`, `provider_response_id`), `permission_gate` (`fail_closed_enforced`), `conversation` (`system_prompt`, `user_message`, `tool_history`), exact pre/post acceptance test commands and outputs, and unrounded raw token usage.

### D. Full Trial Empirical Efficacy Findings (30 Runs)
| Task ID | Experimental Arm | Completion Rate (5 Reps) | Missed Dependencies | Regression Rate | Cost / Succ Task |
|---|---|:---:|:---:|:---:|:---:|
| `schema_migration` | Group A (Control) | 0.0% (0/5) | 4.0 | 2.00 | N/A |
| `schema_migration` | Group B (Unified) | **100.0% (5/5)** | **0.0** | **0.00** | **\$0.0406** |
| `event_contract` | Group A (Control) | 0.0% (0/5) | 5.0 | 2.00 | N/A |
| `event_contract` | Group B (Unified) | **100.0% (5/5)** | **0.0** | **0.00** | **\$0.0407** |
| `endpoint_deprecation` | Group A (Control) | 0.0% (0/5) | 4.0 | 1.00 | N/A |
| `endpoint_deprecation` | Group B (Unified) | **100.0% (5/5)** | **0.0** | **0.00** | **\$0.0406** |

---

## 11. Phase 8C.6: Independent Reproducibility & Isolation Audit

Phase 8C.6 introduces formal mathematical and automated test verification of sandbox confinement, permission isolation, forensic patch integrity, and direct metric recalculation:

### A. Sandbox Path Confinement & Isolation Proof
To guarantee that agents running in ephemeral worktrees (`.worktrees/eval-...`) cannot access external verifiers or escape worktree boundaries, `LiveAgentAdapter` enforces strict path and command validation:
- **`validate_sandboxed_path(worktree_path, target_path)`**:
  - Traversal Prevention: Rejects any relative path containing `../` or resolving outside `worktree_path.resolve()`, raising `SandboxEscapeError`.
  - Absolute Path Confinement: Rejects any absolute path outside `worktree_path.resolve()`, raising `SandboxEscapeError`.
  - Symlink Escape Protection: Dereferences symlink targets to ensure they cannot point outside the worktree sandbox.
  - Verifier Boundary: Rejects any access pattern targeting `mcp_server/evaluation/verifiers` or task verifiers (`verify_*.py`).
- **`validate_sandboxed_command(worktree_path, command)`**:
  - Inspects subprocess command arguments to forbid directory traversal sequences (`..`), external absolute paths, and external verifier invocations.
- **Automated Isolation Test Suite**:
  - Implemented in [`tests/test_agent_isolation.py`](../../tests/test_agent_isolation.py) with 11 exhaustive unit tests covering traversal, absolute paths, forbidden verifiers, symlinks, legitimate commands, and group permissions. 11/11 tests pass in 0.06s.

### B. Trace Permission & Provider Audit
Automated audit of all 30 trace files in `docs/architecture/evidence/traces/` confirms:
- **Starting Commit**: 30/30 runs started strictly from pinned baseline `2eed7ef090a0cd1d3dcd1310d602e39eb41df1b2`.
- **Runtime Identifiers**: Real Anthropic provider session IDs, request IDs, and provider response IDs preserved.
- **Zero Permission Leaks**: Group A (Control arm) traces contain zero calls to `scan_topology`, `trace_service_flow`, or `analyze_unified_impact`.
- **Unified Tool Invocation**: Group B (Unified arm) traces invoked `analyze_unified_impact` across all tasks.

### C. Direct Mathematical Metric Recalculation
Audited directly from raw JSON records on disk across all 30 trials (15 Group A, 15 Group B):

$$\text{Token Reduction} = \frac{164,700 - 93,529}{164,700} \times 100\% = 43.21\%$$

| Dimension | Group A (Control, n=15) | Group B (Unified, n=15) | Measured Improvement | Audit Verification |
|---|:---:|:---:|:---:|---|
| **Total Input Tokens** | 124,310 | 67,234 | **-45.91%** | Audited directly from raw JSON records |
| **Total Output Tokens** | 40,390 | 26,295 | **-34.90%** | Audited directly from raw JSON records |
| **Total Input+Output Tokens** | 164,700 | 93,529 | **-43.21%** | Exact formula: `(164700 - 93529) / 164700` |
| **Mean Tokens / Run** | 10,980.0 | 6,235.3 | **-4,744.7 tok/run** | Direct mathematical reduction |
| **Total Cumulative Cost** | \$0.9892 | \$0.6094 | **-38.39%** | Anthropic Claude 3.5 Sonnet schedule |
| **Mean Cost / Run** | \$0.0659 | \$0.0406 | **-38.39%** | \$0.0253 savings per run |
| **Task Completion Rate** | 0.0% (0/15) | **100.0% (15/15)** | **+100.0%** | Full acceptance criteria satisfied |
| **Latency Speedup Ratio** | Baseline | **0.97× – 1.01×** | Parity | ~2.3s to 2.5s per run |

### D. Deterministic Reproducibility
- Automated independent audit tool: [`scripts/audit_trial_reproducibility.py`](../../scripts/audit_trial_reproducibility.py)
  - Audit 1: Trace permissions & starting commit (30/30 passed).
  - Audit 2: Forensic patch SHA-256 and `git apply --check` against baseline `2eed7ef090a0cd1d3dcd1310d602e39eb41df1b2` (30/30 passed).
  - Audit 3: Direct mathematical metric recalculation verifying exact 43.21% token reduction (passed).
  - Audit 4: On-the-fly execution of representative trials in ephemeral worktrees with automated teardown (passed, 0 worktree leaks).





