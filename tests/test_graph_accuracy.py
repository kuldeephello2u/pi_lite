"""tests/test_graph_accuracy.py: Unit and integration tests for Pi Lite Graph Accuracy Evaluator.
"""
from __future__ import annotations

import json
from pathlib import Path
import pytest
import jsonschema

from scripts.evaluate_graph_accuracy import (
    compute_metrics,
    normalize_route_path,
    extract_canonical_name,
    AccuracyEvaluator,
)

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "topology_evaluation"
SCHEMA_FILE = Path(__file__).resolve().parents[1] / "scripts" / "evaluation_schema.json"


def test_compute_metrics_standard():
    res = compute_metrics(tp=8, fp=2, fn=0)
    assert res["precision"] == 0.8
    assert res["recall"] == 1.0
    assert res["f1"] == 0.8889
    assert res["true_positives"] == 8
    assert res["false_positives"] == 2
    assert res["false_negatives"] == 0


def test_compute_metrics_zero_result_case():
    # When neither expected nor discovered, precision, recall, and F1 should be 1.0
    res = compute_metrics(tp=0, fp=0, fn=0)
    assert res["precision"] == 1.0
    assert res["recall"] == 1.0
    assert res["f1"] == 1.0


def test_compute_metrics_false_positives_only():
    res = compute_metrics(tp=0, fp=5, fn=0)
    assert res["precision"] == 0.0
    assert res["recall"] == 0.0
    assert res["f1"] == 0.0


def test_compute_metrics_false_negatives_only():
    res = compute_metrics(tp=0, fp=0, fn=5)
    assert res["precision"] == 0.0
    assert res["recall"] == 0.0
    assert res["f1"] == 0.0


def test_compute_metrics_total_miss():
    res = compute_metrics(tp=0, fp=3, fn=2)
    assert res["precision"] == 0.0
    assert res["recall"] == 0.0
    assert res["f1"] == 0.0


def test_normalize_route_path_variations():
    assert normalize_route_path("/orders/{id}") == "/orders/:param"
    assert normalize_route_path("/orders/:id/") == "/orders/:param"
    assert normalize_route_path("orders/{order_id}") == "/orders/:param"
    assert normalize_route_path("/HEALTH") == "/health"
    assert normalize_route_path("/") == "/"
    assert normalize_route_path("") == "/"


def test_extract_canonical_name():
    assert extract_canonical_name("order_service:topic:orders.created:publish") == "orders.created"
    assert extract_canonical_name("service:order_service") == "order_service"
    assert extract_canonical_name("database:orders_db") == "orders_db"
    assert extract_canonical_name("database_table:orders") == "orders"
    assert extract_canonical_name("orm_model:Order") == "order"
    assert extract_canonical_name("orders") == "orders"


@pytest.mark.asyncio
async def test_archetype_a_monolith_report_schema_and_diagnostics():
    fixture_path = FIXTURES_DIR / "archetype_a_monolith"
    evaluator = AccuracyEvaluator(fixture_path)
    report = await evaluator.generate_report(mode="full", iterations=2)

    with open(SCHEMA_FILE, "r", encoding="utf-8") as f:
        schema = json.load(f)

    # Validate against JSON schema
    jsonschema.validate(instance=report, schema=schema)

    # Verify coverage accounting
    cov = report["coverage"]
    assert cov["total_files"] == cov["analyzed_files"] + cov["unsupported_files"] + cov["partial_files"]
    assert "md" in cov["unsupported_languages"]

    # Verify diagnostics traceability
    diag = report["diagnostics"]
    assert isinstance(diag["false_positives"], list)
    assert isinstance(diag["false_negatives"], list)
    for fn in diag["false_negatives"]:
        assert "dimension" in fn
        assert "entity_key" in fn
        assert "expected" in fn


@pytest.mark.asyncio
async def test_archetype_b_microservices_report_schema_and_metrics():
    fixture_path = FIXTURES_DIR / "archetype_b_microservices"
    evaluator = AccuracyEvaluator(fixture_path)
    report = await evaluator.generate_report(mode="full", iterations=2)

    with open(SCHEMA_FILE, "r", encoding="utf-8") as f:
        schema = json.load(f)

    jsonschema.validate(instance=report, schema=schema)

    metrics = report["metrics"]
    # All 4 API routes should be discovered with 100% precision and recall
    assert metrics["api_routes"]["f1"] == 1.0
    assert metrics["api_routes"]["true_positives"] == 4

    # Service boundaries should find all 3 services
    assert metrics["service_boundaries"]["recall"] == 1.0
    assert metrics["service_boundaries"]["true_positives"] == 3


@pytest.mark.asyncio
async def test_archetype_c_monorepo_regression_evaluation():
    fixture_path = FIXTURES_DIR / "archetype_c_monorepo"
    evaluator = AccuracyEvaluator(fixture_path)
    report = await evaluator.generate_report(mode="full", iterations=2)

    with open(SCHEMA_FILE, "r", encoding="utf-8") as f:
        schema = json.load(f)

    jsonschema.validate(instance=report, schema=schema)
    assert report["dataset_tier"] == "regression"

    metrics = report["metrics"]
    assert metrics["service_boundaries"]["f1"] == 1.0
    assert metrics["api_routes"]["f1"] == 1.0
    assert metrics["database_persistence"]["macro_f1"] == 1.0
    assert metrics["event_fanout"]["f1"] == 1.0
    assert metrics["documentation_drift"]["mandatory_recall"] == 1.0


@pytest.mark.asyncio
async def test_archetype_d_polyglot_platform_holdout_evaluation():
    fixture_path = FIXTURES_DIR / "archetype_d_polyglot_platform"
    evaluator = AccuracyEvaluator(fixture_path)
    report = await evaluator.generate_report(mode="full", iterations=2)

    with open(SCHEMA_FILE, "r", encoding="utf-8") as f:
        schema = json.load(f)

    jsonschema.validate(instance=report, schema=schema)
    assert report["dataset_tier"] == "holdout"
    assert report["repository_archetype"] == "polyglot_platform"

    metrics = report["metrics"]
    assert metrics["service_boundaries"]["f1"] == 1.0
    assert metrics["api_routes"]["f1"] == 1.0
    assert metrics["database_persistence"]["macro_f1"] == 1.0
    assert metrics["event_fanout"]["f1"] == 1.0
    assert metrics["documentation_drift"]["mandatory_recall"] == 1.0
