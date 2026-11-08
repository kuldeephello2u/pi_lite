#!/usr/bin/env python3
"""scripts/verify_six_fixture_canonical_differential.py: Six-Fixture Canonical Differential Verifier.

Reruns the exact six-fixture canonical compatibility comparison across:
1. Rust (Axum & Actix-web route extraction)
2. Go (net/http & Gin route extraction)
3. Node.js Express (Express route & router extraction with event listener exclusion)
4. Polyglot Platform (Express gateway, Python FastAPI billing, Rust Axum ledger, RabbitMQ, PostgreSQL)
5. JS/TS Modular Monorepo (Express API server, frontend web app, component packages, SQLite)
6. Mixed Microservices (Docker Compose microservices: auth, order, inventory, per-service DBs)

Verifies actual canonical graph contents (entities, methods, paths, and relationships),
ensuring zero false positives and zero false negatives.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from mcp_server.topology import UniversalTopologyEngine
from scripts.evaluate_graph_accuracy import AccuracyEvaluator, normalize_route_path, extract_canonical_name


TOPOLOGY_FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures" / "topology"
ARCHETYPE_FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures" / "topology_evaluation"


EXPECTED_SINGLE_FILE_FIXTURES = {
    "rust_axum_actix": {
        "file": TOPOLOGY_FIXTURES_DIR / "rust_service.rs",
        "language": "rust",
        "expected_routes": [
            ("GET", "/custom"),
            ("GET", "/health"),
            ("POST", "/orders"),
            ("POST", "/submit"),
            ("GET", "/users"),
        ],
    },
    "go_http_gin": {
        "file": TOPOLOGY_FIXTURES_DIR / "go_service.go",
        "language": "go",
        "expected_routes": [
            ("GET", "/api/ping"),
            ("POST", "/api/submit"),
            ("ANY", "/health"),
            ("ANY", "/metrics"),
        ],
    },
    "nodejs_express": {
        "file": TOPOLOGY_FIXTURES_DIR / "express_app.js",
        "language": "javascript",
        "expected_routes": [
            ("GET", "/api/v1/health"),
            ("DELETE", "/api/v1/items/:param"),
            ("PUT", "/api/v1/orders/:param"),
            ("POST", "/api/v1/users"),
        ],
    },
}

ARCHETYPE_FIXTURES = [
    {
        "id": "polyglot_platform",
        "name": "Polyglot Services Platform (Express + FastAPI + Rust Axum)",
        "path": ARCHETYPE_FIXTURES_DIR / "archetype_d_polyglot_platform",
    },
    {
        "id": "modular_monorepo",
        "name": "JS/TS Modular Monorepo",
        "path": ARCHETYPE_FIXTURES_DIR / "archetype_c_monorepo",
    },
    {
        "id": "microservices",
        "name": "Mixed Microservices (Docker Compose)",
        "path": ARCHETYPE_FIXTURES_DIR / "archetype_b_microservices",
    },
]


def verify_single_file_fixture(name: str, config: dict[str, Any]) -> dict[str, Any]:
    engine = UniversalTopologyEngine()
    fixture_file = config["file"]
    snap = engine.scan(root_path=str(fixture_file.parent), mode="full")

    # Filter entities for this file
    discovered_routes = set()
    for ent in snap.entities:
        if ent.file == fixture_file.name and ent.entity_type == "http_route":
            meth = ent.attributes.get("method", "ANY").upper()
            raw_path = ent.attributes.get("path", ent.identifier)
            norm_path = normalize_route_path(raw_path)
            discovered_routes.add((meth, norm_path))

    expected_routes = set()
    for meth, raw_path in config["expected_routes"]:
        expected_routes.add((meth.upper(), normalize_route_path(raw_path)))

    tp = expected_routes & discovered_routes
    fp = discovered_routes - expected_routes
    fn = expected_routes - discovered_routes

    is_exact_match = (len(fp) == 0 and len(fn) == 0 and len(tp) == len(expected_routes))

    return {
        "fixture_name": name,
        "source_file": str(fixture_file.relative_to(REPO_ROOT)),
        "language": config["language"],
        "expected_count": len(expected_routes),
        "discovered_count": len(discovered_routes),
        "true_positives": sorted(list(tp)),
        "false_positives": sorted(list(fp)),
        "false_negatives": sorted(list(fn)),
        "exact_match": is_exact_match,
        "f1_score": 1.0 if is_exact_match else 0.0,
    }


async def verify_archetype_fixture(config: dict[str, Any]) -> dict[str, Any]:
    f_path = config["path"]
    evaluator = AccuracyEvaluator(f_path)
    report = await evaluator.generate_report(mode="full", iterations=1)

    metrics = report.get("metrics", {})
    services_m = metrics.get("service_boundaries", {})
    routes_m = metrics.get("api_routes", {})
    db_m = metrics.get("database_persistence", {})
    events_m = metrics.get("event_fanout", {})

    all_dimensions_valid = (
        services_m.get("f1") == 1.0
        and routes_m.get("f1") == 1.0
        and db_m.get("macro_f1") == 1.0
        and (events_m.get("f1") in (1.0, None))
    )

    return {
        "fixture_name": config["id"],
        "display_name": config["name"],
        "source_dir": str(f_path.relative_to(REPO_ROOT)),
        "services_f1": services_m.get("f1"),
        "routes_f1": routes_m.get("f1"),
        "db_macro_f1": db_m.get("macro_f1"),
        "event_fanout_f1": events_m.get("f1"),
        "diagnostics_fps": len(report.get("diagnostics", {}).get("false_positives", [])),
        "diagnostics_fns": len(report.get("diagnostics", {}).get("false_negatives", [])),
        "exact_match": all_dimensions_valid,
    }


async def main():
    print("=" * 80)
    print("PI LITE SIX-FIXTURE CANONICAL DIFFERENTIAL VERIFIER")
    print("Repository Root:", REPO_ROOT)
    print("=" * 80)

    results: dict[str, Any] = {
        "single_file_language_fixtures": {},
        "multi_service_archetype_fixtures": {},
        "all_passed": True,
    }

    print("\n--- 1. Single-File Language Fixtures (Rust, Go, Express) ---")
    for name, cfg in EXPECTED_SINGLE_FILE_FIXTURES.items():
        res = verify_single_file_fixture(name, cfg)
        results["single_file_language_fixtures"][name] = res
        status_str = "PASS" if res["exact_match"] else "FAIL"
        if not res["exact_match"]:
            results["all_passed"] = False
        print(f"[{status_str}] {name:<20} | Discovered: {res['discovered_count']}/{res['expected_count']} | F1: {res['f1_score']:.2f}")
        for meth, path_val in res["true_positives"]:
            print(f"       + {meth:<6} {path_val}")
        if res["false_positives"]:
            print(f"       ! Unexpected (FP): {res['false_positives']}")
        if res["false_negatives"]:
            print(f"       ! Missing    (FN): {res['false_negatives']}")

    print("\n--- 2. Multi-Service Archetype Fixtures (Polyglot, Monorepo, Microservices) ---")
    for cfg in ARCHETYPE_FIXTURES:
        res = await verify_archetype_fixture(cfg)
        results["multi_service_archetype_fixtures"][cfg["id"]] = res
        status_str = "PASS" if res["exact_match"] else "FAIL"
        if not res["exact_match"]:
            results["all_passed"] = False
        print(f"[{status_str}] {res['display_name']}")
        print(f"       Services F1:     {res['services_f1']}")
        print(f"       Routes F1:       {res['routes_f1']}")
        print(f"       DB Macro F1:     {res['db_macro_f1']}")
        print(f"       Event Fanout F1: {res['event_fanout_f1']}")
        print(f"       Graph False Positives: {res['diagnostics_fps']}")
        print(f"       Graph False Negatives: {res['diagnostics_fns']}")

    print("\n" + "=" * 80)
    final_status = "ALL 6 FIXTURES PASSED CANONICAL DIFFERENTIAL" if results["all_passed"] else "FIXTURE DIFFERENTIAL FAILED"
    print(f"STATUS: {final_status}")
    print("=" * 80)

    out_file = REPO_ROOT / "docs" / "architecture" / "evidence" / "six_fixture_canonical_differential_report.json"
    out_file.parent.mkdir(parents=True, exist_ok=True)
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)
    print(f"Saved report to: {out_file}\n")


if __name__ == "__main__":
    asyncio.run(main())

