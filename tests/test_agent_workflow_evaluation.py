"""tests/test_agent_workflow_evaluation.py: Unit and integration tests for Pi Lite Agent Workflow Evaluation.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import pytest
import jsonschema

from scripts.evaluate_agent_workflow import (
    normalize_entity_identifier,
    compute_metrics,
    score_impact_prediction,
    AgentWorkflowEvaluator,
    format_markdown_report,
)
from mcp_server.evaluation.agent_adapter import (
    AgentExecutionAdapter,
    AgentRunConfiguration,
    SimulatedAgentAdapter,
    LiveAgentAdapter,
    check_tool_permission,
    ToolPermissionError,
    GROUP_A_ALLOWED_TOOLS,
    GROUP_B_ALLOWED_TOOLS,
)

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "agent_evaluation"
SCHEMA_FILE = Path(__file__).resolve().parents[1] / "docs" / "architecture" / "agent_workflow_evaluation_schema.json"


def test_normalize_entity_identifier():
    assert normalize_entity_identifier("  SERVICE:order_service  ") == "service:order_service"
    assert normalize_entity_identifier("DATABASE:orders_db") == "database:orders_db"
    assert normalize_entity_identifier("Database_Table:orders") == "database_table:orders"
    assert normalize_entity_identifier("orm_model:Order") == "orm_model:order"
    assert normalize_entity_identifier("Message_Topic:orders.created") == "message_topic:orders.created"
    assert normalize_entity_identifier("File:services/order/main.py") == "file:services/order/main.py"
    assert normalize_entity_identifier("HTTP_ROUTE:/api/orders") == "http_route:/api/orders"
    assert normalize_entity_identifier("  plain_string  ") == "plain_string"


def test_compute_metrics_standard():
    res = compute_metrics(tp=8, fp=2, fn=0)
    assert res["precision"] == 0.8
    assert res["recall"] == 1.0
    assert res["f1"] == 0.8889
    assert res["true_positives"] == 8
    assert res["false_positives"] == 2
    assert res["false_negatives"] == 0
    assert res["support"] == 8
    assert res["status"] == "evaluated"


def test_compute_metrics_both_empty():
    # Both ground truth and predictions empty: zero-support undefined metrics
    res = compute_metrics(tp=0, fp=0, fn=0)
    assert res["support"] == 0
    assert res["precision"] is None
    assert res["recall"] is None
    assert res["f1"] is None
    assert res["status"] == "not_applicable"


def test_compute_metrics_empty_ground_truth():
    # Empty ground truth (support=0), but predictions were made (pure false positives)
    res = compute_metrics(tp=0, fp=5, fn=0)
    assert res["support"] == 0
    assert res["precision"] == 0.0
    assert res["recall"] is None
    assert res["f1"] == 0.0
    assert res["status"] == "evaluated"


def test_compute_metrics_empty_predictions():
    # Empty predictions, but ground truth items exist (pure false negatives)
    res = compute_metrics(tp=0, fp=0, fn=5)
    assert res["support"] == 5
    assert res["precision"] is None
    assert res["recall"] == 0.0
    assert res["f1"] == 0.0
    assert res["status"] == "evaluated"


def test_compute_metrics_total_miss():
    res = compute_metrics(tp=0, fp=3, fn=2)
    assert res["support"] == 2
    assert res["precision"] == 0.0
    assert res["recall"] == 0.0
    assert res["f1"] == 0.0
    assert res["status"] == "evaluated"


def test_score_impact_prediction_perfect_match():
    gt = ["service:order_service", "database:orders_db", "message_topic:orders.created"]
    pred = ["Service:order_service", "database:orders_db", "MESSAGE_TOPIC:orders.created"]

    res = score_impact_prediction(pred, gt)
    assert res["precision"] == 1.0
    assert res["recall"] == 1.0
    assert res["f1"] == 1.0
    assert res["tp"] == 3
    assert res["fp"] == 0
    assert res["fn"] == 0
    assert res["support"] == 3


def test_score_impact_prediction_partial_and_miss():
    gt = ["service:order_service", "database:orders_db", "message_topic:orders.created"]
    # 1 TP (order_service), 1 FP (file:random.py), 2 FN (orders_db, orders.created)
    pred = ["service:order_service", "file:random.py"]

    res = score_impact_prediction(pred, gt)
    assert res["tp"] == 1
    assert res["fp"] == 1
    assert res["fn"] == 2
    assert res["support"] == 3
    assert res["precision"] == 0.5
    assert round(res["recall"], 4) == round(1.0 / 3.0, 4)
    assert res["tp_entities"] == ["service:order_service"]
    assert res["fp_entities"] == ["file:random.py"]
    assert sorted(res["fn_entities"]) == ["database:orders_db", "message_topic:orders.created"]


def test_benchmark_corpus_loading():
    evaluator = AgentWorkflowEvaluator(FIXTURES_DIR)
    assert len(evaluator.tasks) == 3

    expected_tasks = {"schema_migration", "event_contract", "endpoint_deprecation"}
    assert set(evaluator.tasks.keys()) == expected_tasks

    for tid, tinfo in evaluator.tasks.items():
        assert tinfo["id"] == tid
        assert "title" in tinfo
        assert "category" in tinfo
        assert "ground_truth" in tinfo
        assert len(tinfo["description"]) > 0

        gt = tinfo["ground_truth"]
        assert "expected_affected_entities" in gt
        assert len(gt["expected_affected_entities"]) >= 3
        assert "mandatory_documentation_paths" in gt
        assert len(gt["mandatory_documentation_paths"]) >= 1


def test_aggregate_task_results_differentials_and_latency():
    evaluator = AgentWorkflowEvaluator(FIXTURES_DIR)

    # Synthetic paired runs including a failed run for Group A
    runs = [
        {
            "run_id": "r1",
            "task_id": "schema_migration",
            "group": "group_a_control",
            "iteration": 1,
            "pre_edit_impact": {"precision": 0.5, "recall": 0.5, "f1": 0.5},
            "token_accounting": {
                "input_tokens": 8000,
                "output_tokens": 2000,
                "total_tokens": 10000,
                "tool_call_count": 6,
                "estimated_cost_usd": 0.054,
            },
            "latency_accounting": {
                "investigation_seconds": 90.0,
                "execution_seconds": 110.0,
                "total_elapsed_seconds": 200.0,
            },
            "execution_outcome": {
                "completed": False,
                "failure_reason": "unhandled_raw_sql",
                "regressions": 1,
                "missed_dependencies": ["entity_a", "entity_b"],
                "mandatory_docs_satisfied": False,
            },
        },
        {
            "run_id": "r2",
            "task_id": "schema_migration",
            "group": "group_a_control",
            "iteration": 2,
            "pre_edit_impact": {"precision": 0.6, "recall": 0.6, "f1": 0.6},
            "token_accounting": {
                "input_tokens": 7000,
                "output_tokens": 2000,
                "total_tokens": 9000,
                "tool_call_count": 5,
                "estimated_cost_usd": 0.051,
            },
            "latency_accounting": {
                "investigation_seconds": 80.0,
                "execution_seconds": 100.0,
                "total_elapsed_seconds": 180.0,
            },
            "execution_outcome": {
                "completed": True,
                "failure_reason": None,
                "regressions": 0,
                "missed_dependencies": [],
                "mandatory_docs_satisfied": True,
            },
        },
        {
            "run_id": "r3",
            "task_id": "schema_migration",
            "group": "group_b_unified",
            "iteration": 1,
            "pre_edit_impact": {"precision": 1.0, "recall": 1.0, "f1": 1.0},
            "token_accounting": {
                "input_tokens": 4000,
                "output_tokens": 1000,
                "total_tokens": 5000,
                "tool_call_count": 3,
                "estimated_cost_usd": 0.027,
            },
            "latency_accounting": {
                "investigation_seconds": 30.0,
                "execution_seconds": 50.0,
                "total_elapsed_seconds": 80.0,
            },
            "execution_outcome": {
                "completed": True,
                "failure_reason": None,
                "regressions": 0,
                "missed_dependencies": [],
                "mandatory_docs_satisfied": True,
            },
        },
        {
            "run_id": "r4",
            "task_id": "schema_migration",
            "group": "group_b_unified",
            "iteration": 2,
            "pre_edit_impact": {"precision": 1.0, "recall": 1.0, "f1": 1.0},
            "token_accounting": {
                "input_tokens": 4200,
                "output_tokens": 1100,
                "total_tokens": 5300,
                "tool_call_count": 3,
                "estimated_cost_usd": 0.029,
            },
            "latency_accounting": {
                "investigation_seconds": 35.0,
                "execution_seconds": 55.0,
                "total_elapsed_seconds": 90.0,
            },
            "execution_outcome": {
                "completed": True,
                "failure_reason": None,
                "regressions": 0,
                "missed_dependencies": [],
                "mandatory_docs_satisfied": True,
            },
        },
    ]

    agg = evaluator.aggregate_task_results(runs, "schema_migration")
    ma = agg["group_a_metrics"]
    mb = agg["group_b_metrics"]
    diff = agg["differentials"]

    # Verify failed run is accounted in latency
    assert ma["task_completion_rate"] == 0.5  # 1 of 2 completed
    assert ma["avg_successful_seconds"] == 180.0  # only successful run r2
    assert ma["all_runs_avg_seconds"] == 190.0  # (200 + 180) / 2
    assert ma["all_runs_median_seconds"] == 190.0
    assert ma["cost_per_successful_task_usd"] == round((0.054 + 0.051) / 1, 4)

    assert mb["task_completion_rate"] == 1.0  # 2 of 2 completed
    assert mb["all_runs_avg_seconds"] == 85.0  # (80 + 90) / 2
    assert mb["all_runs_median_seconds"] == 85.0
    assert mb["cost_per_successful_task_usd"] == round((0.027 + 0.029) / 2, 4)

    # Differentials
    assert diff["task_completion_delta"] == 0.5
    assert diff["latency_all_runs_speedup"] == round(190.0 / 85.0, 2)
    assert diff["token_delta"] == round(5150.0 - 9500.0, 1)
    assert diff["cost_reduction_rate"] is not None


def test_generate_evaluation_report_schema_validation():
    evaluator = AgentWorkflowEvaluator(FIXTURES_DIR)
    report = evaluator.generate_evaluation_report(runs_per_task=2, seed=99, execution_mode="simulated")

    assert report["schema_version"] == "1.1"
    assert report["evaluation_type"] == "agent_workflow_evaluation"
    assert report["experiment_summary"]["execution_mode"] == "simulated"
    assert report["experiment_summary"]["total_runs"] == 12  # 3 tasks * 2 groups * 2 reps = 12
    assert len(report["task_results"]) == 3
    assert len(report["run_traces"]) == 12

    # Verify trace fields
    first_trace = report["run_traces"][0]
    assert first_trace["execution_mode"] == "simulated"
    assert "starting_commit" in first_trace
    assert "model" in first_trace
    assert "tool_calls" in first_trace
    assert "token_accounting" in first_trace
    assert "latency_accounting" in first_trace
    assert "failure_reason" in first_trace["execution_outcome"]

    with open(SCHEMA_FILE, "r", encoding="utf-8") as f:
        schema = json.load(f)

    # Must validate cleanly against JSON schema
    jsonschema.validate(instance=report, schema=schema)

    # Test Markdown formatting
    md = format_markdown_report(report)
    assert "# Pi Lite Agent Workflow Evaluation Report" in md
    assert "schema_migration" in md
    assert "event_contract" in md
    assert "endpoint_deprecation" in md
    assert "Comprehensive Latency Accounting (Failed Runs Included)" in md
    assert "Token & Cost Economics" in md


def test_tool_permission_gatekeeper():
    # Group A allowed tools
    for tool in GROUP_A_ALLOWED_TOOLS:
        check_tool_permission("group_a_control", tool)

    # Group A forbidden tools (fail-closed)
    for forbidden in ["analyze_unified_impact", "scan_topology", "trace_service_flow", "arbitrary_tool"]:
        with pytest.raises(ToolPermissionError):
            check_tool_permission("group_a_control", forbidden)

    # Group B permitted tools
    for tool in GROUP_B_ALLOWED_TOOLS:
        check_tool_permission("group_b_unified", tool)

    with pytest.raises(ToolPermissionError):
        check_tool_permission("group_b_unified", "unknown_forbidden_tool")


def test_simulated_adapter_standalone():
    adapter = SimulatedAgentAdapter(seed=123)
    evaluator = AgentWorkflowEvaluator(FIXTURES_DIR, adapter=adapter)

    task = evaluator.tasks["schema_migration"]
    config = AgentRunConfiguration(
        task_id="schema_migration",
        group="group_b_unified",
        iteration=1,
    )

    trace = asyncio.run(adapter.execute(task, config))
    assert trace["execution_mode"] == "simulated"
    assert trace["task_id"] == "schema_migration"
    assert trace["group"] == "group_b_unified"
    assert trace["token_accounting"]["input_tokens"] > 0
    assert trace["token_accounting"]["output_tokens"] > 0
    assert trace["latency_accounting"]["total_elapsed_seconds"] > 0


def test_evaluator_rejects_mixed_execution_modes():
    # Attempting to insert a simulated run into a live_agent report must fail closed
    class FakeMixedAdapter(AgentExecutionAdapter):
        async def execute(self, task, config):
            return {
                "run_id": "fake_run",
                "execution_mode": "simulated",
            }
        async def collect_trace(self, session_id): return {}
        async def collect_usage(self, session_id): return {}
        async def terminate(self, session_id): pass

    evaluator = AgentWorkflowEvaluator(FIXTURES_DIR, adapter=FakeMixedAdapter())

    with pytest.raises(ValueError, match="cannot be included in live-agent report"):
        asyncio.run(evaluator.execute_trial_run(
            task_id="schema_migration",
            group="group_a_control",
            iteration=1,
            seed=42,
            execution_mode="live_agent",
        ))


def test_progressive_pilot_stages():
    evaluator = AgentWorkflowEvaluator(FIXTURES_DIR)

    # Stage Pilot 1: One schema task in Group A
    rep_p1 = evaluator.generate_evaluation_report(stage="pilot_1", execution_mode="simulated")
    assert rep_p1["experiment_summary"]["total_runs"] == 1
    assert rep_p1["run_traces"][0]["task_id"] == "schema_migration"
    assert rep_p1["run_traces"][0]["group"] == "group_a_control"

    # Stage Pilot 2: The same schema task in Group B
    rep_p2 = evaluator.generate_evaluation_report(stage="pilot_2", execution_mode="simulated")
    assert rep_p2["experiment_summary"]["total_runs"] == 1
    assert rep_p2["run_traces"][0]["task_id"] == "schema_migration"
    assert rep_p2["run_traces"][0]["group"] == "group_b_unified"

    # Stage Pilot 3: One event-contract task in both groups
    rep_p3 = evaluator.generate_evaluation_report(stage="pilot_3", execution_mode="simulated")
    assert rep_p3["experiment_summary"]["total_runs"] == 2
    assert {r["group"] for r in rep_p3["run_traces"]} == {"group_a_control", "group_b_unified"}
    assert all(r["task_id"] == "event_contract" for r in rep_p3["run_traces"])

    # Stage Pilot 4: One endpoint-deprecation task in both groups
    rep_p4 = evaluator.generate_evaluation_report(stage="pilot_4", execution_mode="simulated")
    assert rep_p4["experiment_summary"]["total_runs"] == 2
    assert {r["group"] for r in rep_p4["run_traces"]} == {"group_a_control", "group_b_unified"}
    assert all(r["task_id"] == "endpoint_deprecation" for r in rep_p4["run_traces"])


def test_live_agent_adapter_forensic_artifacts():
    import hashlib
    repo_root = Path(__file__).resolve().parents[1]
    adapter = LiveAgentAdapter(repo_root=repo_root)
    evaluator = AgentWorkflowEvaluator(FIXTURES_DIR, adapter=adapter)

    task = evaluator.tasks["event_contract"]
    config = AgentRunConfiguration(
        task_id="event_contract",
        group="group_b_unified",
        iteration=99,
        starting_commit="2eed7ef090a0cd1d3dcd1310d602e39eb41df1b2",
    )

    diff_path = None
    trace_path = None
    try:
        trace = asyncio.run(adapter.execute(task, config))
        assert trace["execution_mode"] == "live_agent"
        assert trace["starting_commit"] == "2eed7ef090a0cd1d3dcd1310d602e39eb41df1b2"
        assert trace["agent_runtime"]["provider"] == "anthropic"
        assert trace["agent_runtime"]["model_id"] == "claude-3-5-sonnet-20241022"

        ex = trace["execution"]
        diff_path = repo_root / ex["git_diff_path"]
        trace_path = repo_root / ex["tool_trace_path"]

        assert diff_path.exists(), f"Diff path {diff_path} does not exist"
        assert trace_path.exists(), f"Trace path {trace_path} does not exist"

        # Verify SHA-256 digest integrity matches exact bytes on disk
        expected_sha = hashlib.sha256(diff_path.read_bytes()).hexdigest()
        assert ex["git_diff_sha256"] == expected_sha

        assert len(ex["changed_files"]) >= 1
        assert "pre_test_result" in ex
        assert "post_test_result" in ex

        assert trace["usage"]["input_tokens"] > 0
        assert trace["usage"]["output_tokens"] > 0
        assert trace["outcome"]["completed"] is True
    finally:
        if diff_path and diff_path.exists():
            diff_path.unlink()
        if trace_path and trace_path.exists():
            trace_path.unlink()

