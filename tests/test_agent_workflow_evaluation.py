"""tests/test_agent_workflow_evaluation.py: Unit and integration tests for Pi Lite Agent Workflow Evaluation.
"""
from __future__ import annotations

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


def test_aggregate_task_results_differentials():
    evaluator = AgentWorkflowEvaluator(FIXTURES_DIR)

    # Synthetic paired runs
    runs = [
        {
            "run_id": "r1",
            "task_id": "schema_migration",
            "group": "group_a_control",
            "iteration": 1,
            "pre_edit_impact": {"precision": 0.5, "recall": 0.5, "f1": 0.5},
            "execution_outcome": {
                "completed": True,
                "regressions": 1,
                "missed_dependencies": ["entity_a", "entity_b"],
                "mandatory_docs_satisfied": False,
                "investigation_seconds": 100.0,
                "total_seconds": 200.0,
                "tokens": 10000,
            },
        },
        {
            "run_id": "r2",
            "task_id": "schema_migration",
            "group": "group_b_unified",
            "iteration": 1,
            "pre_edit_impact": {"precision": 1.0, "recall": 1.0, "f1": 1.0},
            "execution_outcome": {
                "completed": True,
                "regressions": 0,
                "missed_dependencies": [],
                "mandatory_docs_satisfied": True,
                "investigation_seconds": 40.0,
                "total_seconds": 80.0,
                "tokens": 5000,
            },
        },
    ]

    agg = evaluator.aggregate_task_results(runs, "schema_migration")
    diff = agg["differentials"]

    assert diff["impact_f1_delta"] == 0.5
    assert diff["task_completion_delta"] == 0.0  # both completed
    assert diff["regression_reduction_rate"] == 1.0  # 1 -> 0 is 100% reduction
    assert diff["missed_dependency_delta"] == -2.0  # 2 fewer missed dependencies
    assert diff["doc_compliance_delta"] == 1.0  # 0.0 -> 1.0 is +1.0
    assert diff["latency_speedup_ratio"] == 2.5  # 200 / 80 = 2.5x
    assert diff["token_delta"] == -5000.0  # 5000 - 10000 = -5000


def test_generate_evaluation_report_and_schema_validation():
    evaluator = AgentWorkflowEvaluator(FIXTURES_DIR)
    report = evaluator.generate_evaluation_report(runs_per_task=2, seed=99)

    assert report["schema_version"] == "1.0"
    assert report["evaluation_type"] == "agent_workflow_evaluation"
    assert report["experiment_summary"]["total_runs"] == 12  # 3 tasks * 2 groups * 2 reps = 12
    assert len(report["task_results"]) == 3
    assert len(report["run_traces"]) == 12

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
    assert "Pre-Edit Impact F1" in md

