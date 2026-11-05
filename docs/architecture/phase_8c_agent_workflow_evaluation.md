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
| **Total Completion Latency** | `total_seconds` | Total wall-clock elapsed time to verified task conclusion | Timeline |
| **Token Consumption** | `total_tokens` | Sum of prompt tokens, completion tokens, and reasoning tokens consumed | Telemetry |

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

## 5. Artifact Directory & Schema Structure

```
docs/architecture/
├── phase_8c_agent_workflow_evaluation.md     # This specification
├── agent_workflow_evaluation_schema.json     # JSON schema for evaluation reports
└── agent_workflow_baseline_report.json       # Evaluator run artifacts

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

