#!/usr/bin/env python3
"""evaluate_graph_accuracy.py: Pi Lite Graph Accuracy & Ground-Truth Evaluator.

Evaluates discovered codebase topology and unified impact against independently
authored ground-truth manifests, calculating decoupled precision, recall, and F1
across services, routes, databases, event fan-out, and documentation drift.
"""
from __future__ import annotations

import argparse
import gc
import json
import os
from pathlib import Path
import re
import sys
import time
from typing import Any

# Ensure project root is on sys.path
SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from mcp_server.topology import UniversalTopologyEngine
from mcp_server.topology.language_detection import detect_language, is_candidate_topology_file
from mcp_server.impact import UnifiedImpactEngine, UnifiedImpactQuery
from mcp_server.doc_sync import DocumentationImpactDetector
from mcp_server.server import PathTranslator, format_json, response_envelope, filter_correlation


def normalize_route_path(path: str) -> str:
    """Normalizes HTTP path parameter syntax, casing, and trailing slashes."""
    p = path.strip()
    if not p.startswith("/"):
        p = "/" + p
    p = p.rstrip("/")
    if not p:
        p = "/"
    # Normalize {id} and :id to standard placeholder
    p = re.sub(r"\{[^}]+\}", ":param", p)
    p = re.sub(r":[a-zA-Z0-9_]+", ":param", p)
    return p.lower()


def extract_canonical_name(raw: str) -> str:
    """Extracts the canonical entity name from an ID or prefixed entity string."""
    raw = raw.strip()
    prefixes = ["service:", "database:", "database_table:", "orm_model:", "message_topic:"]
    for p in prefixes:
        if raw.startswith(p):
            return raw[len(p):].lower()
    parts = raw.split(":")
    if len(parts) >= 3:
        # svc:type:ident or svc:type:ident:qualifier
        return parts[2].lower()
    elif len(parts) == 2:
        return parts[1].lower()
    return raw.lower()


def compute_metrics(tp: int, fp: int, fn: int, dimension: str | None = None) -> dict[str, Any]:
    """Computes precision, recall, and F1 with fail-safe zero division and zero-support handling."""
    support = tp + fn
    predicted = tp + fp

    if support == 0 and predicted == 0:
        res: dict[str, Any] = {
            "precision": None,
            "recall": None,
            "f1": None,
            "true_positives": 0,
            "false_positives": 0,
            "false_negatives": 0,
            "support": 0,
            "tp": 0,
            "fp": 0,
            "fn": 0,
            "status": "not_applicable",
        }
        if dimension:
            res["dimension"] = dimension
        return res

    # Ground truth is empty, but predictions were made (pure false positives)
    if support == 0:
        precision = 0.0 if predicted > 0 else None
        recall = None
        f1 = 0.0
    # Predictions are empty, but ground truth exists (pure false negatives)
    elif predicted == 0:
        precision = None
        recall = 0.0
        f1 = 0.0
    else:
        precision = tp / predicted
        recall = tp / support
        if precision + recall == 0.0:
            f1 = 0.0
        else:
            f1 = (2.0 * precision * recall) / (precision + recall)

    res = {
        "precision": round(precision, 4) if precision is not None else None,
        "recall": round(recall, 4) if recall is not None else None,
        "f1": round(f1, 4) if f1 is not None else None,
        "true_positives": tp,
        "false_positives": fp,
        "false_negatives": fn,
        "support": support,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "status": "evaluated",
    }
    if dimension:
        res["dimension"] = dimension
    return res


class AccuracyEvaluator:
    """Executes ground-truth comparison and latency profiling against target repositories."""

    def __init__(self, fixture_path: Path):
        self.fixture_path = fixture_path.resolve()
        self.ground_truth_file = self.fixture_path / "ground_truth.json"
        if not self.ground_truth_file.exists():
            raise FileNotFoundError(f"Missing ground_truth.json in {self.fixture_path}")
        with open(self.ground_truth_file, "r", encoding="utf-8") as f:
            self.ground_truth = json.load(f)

    def evaluate_topology(self, mode: str = "full") -> tuple[dict[str, Any], dict[str, Any]]:
        """Runs UniversalTopologyEngine and calculates accuracy metrics against ground truth."""
        engine = UniversalTopologyEngine()
        topology = engine.scan(root_path=str(self.fixture_path), mode=mode)

        fps: list[dict[str, Any]] = []
        fns: list[dict[str, Any]] = []

        # -------------------------------------------------------------
        # 1. Service Boundaries
        # -------------------------------------------------------------
        expected_services_set = {
            s["name"].lower() for s in self.ground_truth.get("expected_services", [])
        }
        discovered_services_set = {s.lower() for s in topology.services}

        svc_tp_set = expected_services_set & discovered_services_set
        svc_fp_set = discovered_services_set - expected_services_set
        svc_fn_set = expected_services_set - discovered_services_set

        for s in sorted(svc_fp_set):
            fps.append({"dimension": "service_boundaries", "entity_key": s, "details": {"discovered": s}})
        for s in sorted(svc_fn_set):
            fns.append({"dimension": "service_boundaries", "entity_key": s, "expected": {"name": s}})

        service_metrics = compute_metrics(len(svc_tp_set), len(svc_fp_set), len(svc_fn_set))

        # -------------------------------------------------------------
        # 2. API Routes
        # -------------------------------------------------------------
        expected_routes_map: dict[tuple[str, str, str], dict[str, Any]] = {}
        for r in self.ground_truth.get("expected_routes", []):
            svc = r.get("service", "").lower()
            method = r.get("method", "GET").upper()
            norm_path = normalize_route_path(r.get("path", "/"))
            expected_routes_map[(svc, method, norm_path)] = r

        discovered_routes_map: dict[tuple[str, str, str], Any] = {}
        for ent in topology.entities:
            if ent.entity_type == "http_route":
                svc = ent.service.lower()
                method = (ent.attributes.get("method") or "GET").upper()
                norm_path = normalize_route_path(ent.identifier)
                discovered_routes_map[(svc, method, norm_path)] = ent

        if not discovered_routes_map:
            for r in topology.http_routes:
                svc = self.ground_truth.get("repository_archetype", "").lower()
                method = r.method.upper()
                norm_path = normalize_route_path(r.path)
                discovered_routes_map[(svc, method, norm_path)] = r

        exp_routes_keys = set(expected_routes_map.keys())
        disc_routes_keys = set(discovered_routes_map.keys())

        route_tp = exp_routes_keys & disc_routes_keys
        route_fp = disc_routes_keys - exp_routes_keys
        route_fn = exp_routes_keys - disc_routes_keys

        for r_key in sorted(route_fp):
            r_obj = discovered_routes_map[r_key]
            meth = r_obj.attributes.get("method") if hasattr(r_obj, "attributes") else getattr(r_obj, "method", "")
            path_val = getattr(r_obj, "identifier", None) or getattr(r_obj, "path", "")
            svc_val = getattr(r_obj, "service", "")
            fps.append({
                "dimension": "api_routes",
                "entity_key": f"{r_key[0]}:{r_key[1]}:{r_key[2]}",
                "details": {"method": meth, "path": path_val, "service": svc_val}
            })
        for r_key in sorted(route_fn):
            r_obj = expected_routes_map[r_key]
            fns.append({
                "dimension": "api_routes",
                "entity_key": f"{r_key[0]}:{r_key[1]}:{r_key[2]}",
                "expected": r_obj
            })

        api_metrics = compute_metrics(len(route_tp), len(route_fp), len(route_fn))

        # -------------------------------------------------------------
        # 3. Database Persistence
        # -------------------------------------------------------------
        # 3a. Connections
        expected_conns = {
            (d["service"].lower(), d["name"].lower())
            for d in self.ground_truth.get("expected_databases", [])
        }
        discovered_conns = set()
        for rel in topology.relationships:
            if rel.rel_type == "connects_to":
                src = extract_canonical_name(rel.source_id)
                tgt = extract_canonical_name(rel.target_id)
                discovered_conns.add((src, tgt))

        conn_tp = expected_conns & discovered_conns
        conn_fp = discovered_conns - expected_conns
        conn_fn = expected_conns - discovered_conns
        conn_metrics = compute_metrics(len(conn_tp), len(conn_fp), len(conn_fn))

        for c_key in sorted(conn_fp):
            fps.append({
                "dimension": "database_persistence",
                "entity_key": f"{c_key[0]}->{c_key[1]}:connects_to",
                "details": {"source": c_key[0], "target": c_key[1], "rel_type": "connects_to"}
            })
        for c_key in sorted(conn_fn):
            fns.append({
                "dimension": "database_persistence",
                "entity_key": f"{c_key[0]}->{c_key[1]}:connects_to",
                "expected": {"source": c_key[0], "target": c_key[1], "rel_type": "connects_to"}
            })

        # 3b. Mappings (maps_to)
        expected_mappings = set()
        for rel in self.ground_truth.get("expected_relationships", []):
            if rel.get("type") == "maps_to":
                src = extract_canonical_name(rel["source"])
                tgt = extract_canonical_name(rel["target"])
                expected_mappings.add((src, tgt))

        discovered_mappings = set()
        for rel in topology.relationships:
            if rel.rel_type == "maps_to":
                src = extract_canonical_name(rel.source_id)
                tgt = extract_canonical_name(rel.target_id)
                discovered_mappings.add((src, tgt))

        map_tp = expected_mappings & discovered_mappings
        map_fp = discovered_mappings - expected_mappings
        map_fn = expected_mappings - discovered_mappings
        map_metrics = compute_metrics(len(map_tp), len(map_fp), len(map_fn))

        for m_key in sorted(map_fp):
            fps.append({
                "dimension": "database_persistence",
                "entity_key": f"{m_key[0]}->{m_key[1]}:maps_to",
                "details": {"source": m_key[0], "target": m_key[1], "rel_type": "maps_to"}
            })
        for m_key in sorted(map_fn):
            fns.append({
                "dimension": "database_persistence",
                "entity_key": f"{m_key[0]}->{m_key[1]}:maps_to",
                "expected": {"source": m_key[0], "target": m_key[1], "rel_type": "maps_to"}
            })

        # 3c. Queries (reads_from, writes_to)
        expected_queries = set()
        for rel in self.ground_truth.get("expected_relationships", []):
            if rel.get("type") in ("reads_from", "writes_to"):
                src = extract_canonical_name(rel["source"])
                tgt = extract_canonical_name(rel["target"])
                expected_queries.add((src, tgt, rel["type"]))

        discovered_queries = set()
        for rel in topology.relationships:
            if rel.rel_type in ("reads_from", "writes_to"):
                src = extract_canonical_name(rel.source_id)
                tgt = extract_canonical_name(rel.target_id)
                discovered_queries.add((src, tgt, rel.rel_type))

        qry_tp = expected_queries & discovered_queries
        qry_fp = discovered_queries - expected_queries
        qry_fn = expected_queries - discovered_queries
        qry_metrics = compute_metrics(len(qry_tp), len(qry_fp), len(qry_fn))

        for q_key in sorted(qry_fp):
            fps.append({
                "dimension": "database_persistence",
                "entity_key": f"{q_key[0]}->{q_key[1]}:{q_key[2]}",
                "details": {"source": q_key[0], "target": q_key[1], "rel_type": q_key[2]}
            })
        for q_key in sorted(qry_fn):
            fns.append({
                "dimension": "database_persistence",
                "entity_key": f"{q_key[0]}->{q_key[1]}:{q_key[2]}",
                "expected": {"source": q_key[0], "target": q_key[1], "rel_type": q_key[2]}
            })

        # 3d. Foreign Keys (foreign_key_to)
        expected_fks = set()
        for rel in self.ground_truth.get("expected_relationships", []):
            if rel.get("type") == "foreign_key_to":
                src = extract_canonical_name(rel["source"])
                tgt = extract_canonical_name(rel["target"])
                expected_fks.add((src, tgt))

        discovered_fks = set()
        for rel in topology.relationships:
            if rel.rel_type == "foreign_key_to":
                src = extract_canonical_name(rel.source_id)
                tgt = extract_canonical_name(rel.target_id)
                discovered_fks.add((src, tgt))

        fk_tp = expected_fks & discovered_fks
        fk_fp = discovered_fks - expected_fks
        fk_fn = expected_fks - discovered_fks
        fk_metrics = compute_metrics(len(fk_tp), len(fk_fp), len(fk_fn))

        for f_key in sorted(fk_fp):
            fps.append({
                "dimension": "database_persistence",
                "entity_key": f"{f_key[0]}->{f_key[1]}:foreign_key_to",
                "details": {"source": f_key[0], "target": f_key[1], "rel_type": "foreign_key_to"}
            })
        for f_key in sorted(fk_fn):
            fns.append({
                "dimension": "database_persistence",
                "entity_key": f"{f_key[0]}->{f_key[1]}:foreign_key_to",
                "expected": {"source": f_key[0], "target": f_key[1], "rel_type": "foreign_key_to"}
            })

        db_sub_metrics = [conn_metrics, map_metrics, qry_metrics, fk_metrics]
        active_f1s = [
            m["f1"] for m in db_sub_metrics
            if m.get("f1") is not None and m.get("status") != "not_applicable"
        ]
        if active_f1s:
            db_macro_f1 = round(sum(active_f1s) / len(active_f1s), 4)
        else:
            db_macro_f1 = None

        db_persistence_metrics = {
            "connections": conn_metrics,
            "mappings": map_metrics,
            "queries": qry_metrics,
            "foreign_keys": fk_metrics,
            "macro_f1": db_macro_f1,
        }

        # -------------------------------------------------------------
        # 4. Event Fan-Out (publishes_to, consumes_from)
        # -------------------------------------------------------------
        expected_pubsub = set()
        for rel in self.ground_truth.get("expected_relationships", []):
            if rel.get("type") in ("publishes_to", "consumes_from"):
                src = extract_canonical_name(rel["source"])
                tgt = extract_canonical_name(rel["target"])
                expected_pubsub.add((src, tgt, rel["type"]))

        discovered_pubsub = set()
        for rel in topology.relationships:
            if rel.rel_type in ("publishes_to", "consumes_from"):
                src = extract_canonical_name(rel.source_id)
                tgt = extract_canonical_name(rel.target_id)
                discovered_pubsub.add((src, tgt, rel.rel_type))

        ps_tp = expected_pubsub & discovered_pubsub
        ps_fp = discovered_pubsub - expected_pubsub
        ps_fn = expected_pubsub - discovered_pubsub

        for p_key in sorted(ps_fp):
            fps.append({
                "dimension": "event_fanout",
                "entity_key": f"{p_key[0]}:{p_key[2]}:{p_key[1]}",
                "details": {"source": p_key[0], "type": p_key[2], "target": p_key[1]}
            })
        for p_key in sorted(ps_fn):
            fns.append({
                "dimension": "event_fanout",
                "entity_key": f"{p_key[0]}:{p_key[2]}:{p_key[1]}",
                "expected": {"source": p_key[0], "type": p_key[2], "target": p_key[1]}
            })

        # Consumer groups
        expected_cgroups = set()
        for t in self.ground_truth.get("expected_topics", []):
            t_name = t.get("name", "").lower()
            for g in t.get("consumer_groups", []):
                expected_cgroups.add((t_name, g.lower()))

        discovered_cgroups = set()
        for ent in topology.entities:
            if ent.entity_type == "message_topic":
                t_name = (ent.attributes.get("topic") or ent.identifier).lower()
                gid = ent.attributes.get("group_id") or ent.attributes.get("consumer_group")
                if gid:
                    discovered_cgroups.add((t_name, str(gid).lower()))
        for rel in topology.relationships:
            if rel.rel_type == "consumes_from":
                gid = rel.attributes.get("group_id") or rel.attributes.get("consumer_group")
                if gid:
                    t_name = rel.target_id.replace("message_topic:", "").lower()
                    discovered_cgroups.add((t_name, str(gid).lower()))

        cg_tp = expected_cgroups & discovered_cgroups
        cg_fp = discovered_cgroups - expected_cgroups
        cg_fn = expected_cgroups - discovered_cgroups
        cg_metrics = compute_metrics(len(cg_tp), len(cg_fp), len(cg_fn))

        event_metrics = compute_metrics(len(ps_tp), len(ps_fp), len(ps_fn))
        event_metrics["consumer_group_f1"] = cg_metrics["f1"]

        # -------------------------------------------------------------
        # 5. Documentation Drift
        # -------------------------------------------------------------
        doc_deps = self.ground_truth.get("expected_doc_dependencies", [])
        expected_docs = {d["doc_path"] for d in doc_deps}
        trigger_files: list[str] = []
        for d in doc_deps:
            trigger_files.extend(d.get("mandatory_for_paths", []))

        detector = DocumentationImpactDetector(self.fixture_path)
        doc_report = detector.detect_impacted_docs(trigger_files)
        discovered_docs = {item.doc_path for item in doc_report.checklist}

        doc_tp = expected_docs & discovered_docs
        doc_fp = discovered_docs - expected_docs
        doc_fn = expected_docs - discovered_docs

        for d_key in sorted(doc_fp):
            fps.append({
                "dimension": "documentation_drift",
                "entity_key": d_key,
                "details": {"doc_path": d_key}
            })
        for d_key in sorted(doc_fn):
            fns.append({
                "dimension": "documentation_drift",
                "entity_key": d_key,
                "expected": {"doc_path": d_key}
            })

        mandatory_expected = set(expected_docs)
        mandatory_recalled = len(mandatory_expected & discovered_docs)
        mandatory_recall = (mandatory_recalled / len(mandatory_expected)) if mandatory_expected else 1.0

        doc_metrics = compute_metrics(len(doc_tp), len(doc_fp), len(doc_fn))
        doc_metrics["mandatory_recall"] = round(mandatory_recall, 4)

        metrics_result = {
            "service_boundaries": service_metrics,
            "api_routes": api_metrics,
            "database_persistence": db_persistence_metrics,
            "event_fanout": event_metrics,
            "documentation_drift": doc_metrics,
        }

        diagnostics_result = {
            "false_positives": fps,
            "false_negatives": fns,
            "unresolved_relationships": [
                {"code": d.code, "message": d.message, "file": d.file}
                for d in topology.diagnostics
            ]
        }

        return metrics_result, diagnostics_result

    def evaluate_coverage(self) -> dict[str, Any]:
        """Calculates analyzed vs unsupported and partial file coverage across repository."""
        analyzed_files = 0
        unsupported_files = 0
        partial_files = 0
        unsupported_languages: set[str] = set()

        total_files = 0
        for root, dirs, files in os.walk(self.fixture_path):
            # prune ignore dirs
            dirs[:] = [d for d in dirs if d not in {".git", "node_modules", "target", "venv", ".venv", "__pycache__"}]
            for fname in files:
                fpath = Path(root) / fname
                total_files += 1
                lang = detect_language(fpath)
                if is_candidate_topology_file(fpath):
                    analyzed_files += 1
                else:
                    unsupported_files += 1
                    if lang != "unknown":
                        unsupported_languages.add(lang)
                    else:
                        ext = fpath.suffix.lstrip(".")
                        if ext:
                            unsupported_languages.add(ext)

        return {
            "total_files": total_files,
            "analyzed_files": analyzed_files,
            "unsupported_files": unsupported_files,
            "partial_files": partial_files,
            "unsupported_languages": sorted(list(unsupported_languages)),
        }

    async def evaluate_latency_breakdown(self, iterations: int = 10) -> dict[str, Any]:
        """Instruments per-stage timing breakdown for operational and steady-state profiles."""
        engine = UnifiedImpactEngine()
        target_files = []
        for r in self.ground_truth.get("expected_routes", []):
            if r.get("file"):
                target_files.append(r["file"])
                break
        if not target_files:
            target_files = ["app/main.py"]

        query = UnifiedImpactQuery(
            files=target_files,
            workspace_root=str(self.fixture_path),
            max_depth=3,
        )

        translator = PathTranslator(str(self.fixture_path))

        async def measure_run() -> dict[str, float]:
            t0 = time.perf_counter()
            # 1. Correlation & Context
            c0 = time.perf_counter()
            _ = filter_correlation("evaluator", "test-task", None, str(self.fixture_path), "accuracy-eval")
            t_correlation = (time.perf_counter() - c0) * 1000

            # 2. Engine Execution
            e0 = time.perf_counter()
            report = await engine.analyze(query)
            t_engine = (time.perf_counter() - e0) * 1000

            # 3. Path Translation
            tr0 = time.perf_counter()
            report_dict = translator.translate_object_paths(report.to_dict())
            t_translation = (time.perf_counter() - tr0) * 1000

            # 4. Serialization
            s0 = time.perf_counter()
            _ = format_json(response_envelope(report.summary, report_dict, scope="repo"))
            t_serialization = (time.perf_counter() - s0) * 1000

            t_total = (time.perf_counter() - t0) * 1000

            return {
                "engine_ms": round(t_engine, 2),
                "translation_ms": round(t_translation, 2),
                "serialization_ms": round(t_serialization, 2),
                "correlation_ms": round(t_correlation, 2),
                "total_mcp_ms": round(t_total, 2),
            }

        # Operational Profile (normal GC)
        operational_runs = []
        for _ in range(iterations):
            operational_runs.append(await measure_run())

        # Steady-State Profile (flushed GC)
        steady_state_runs = []
        for _ in range(iterations):
            gc.collect()
            steady_state_runs.append(await measure_run())

        def avg_stage(runs: list[dict[str, float]]) -> dict[str, float]:
            keys = ["engine_ms", "translation_ms", "serialization_ms", "correlation_ms", "total_mcp_ms"]
            return {k: round(sum(r[k] for r in runs) / len(runs), 2) for k in keys}

        return {
            "operational_profile": avg_stage(operational_runs),
            "steady_state_profile": avg_stage(steady_state_runs),
        }

    async def generate_report(self, mode: str = "full", iterations: int = 10) -> dict[str, Any]:
        """Generates full evaluation report conformant with scripts/evaluation_schema.json."""
        metrics, diagnostics = self.evaluate_topology(mode=mode)
        coverage = self.evaluate_coverage()
        latency = await self.evaluate_latency_breakdown(iterations=iterations)

        import subprocess
        try:
            repo_commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, text=True).strip()
        except Exception:
            repo_commit = "unknown"

        report = {
            "evaluation_version": "1.0",
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "repository_archetype": self.ground_truth.get("repository_archetype", "monolith"),
            "dataset_tier": self.ground_truth.get("dataset_tier", "calibration"),
            "repository_commit": repo_commit,
            "scanner_version": "pi-lite-universal-v1",
            "metrics": metrics,
            "coverage": coverage,
            "latency_breakdown": latency,
            "diagnostics": diagnostics,
        }
        return report


def format_markdown_summary(reports: list[dict[str, Any]]) -> str:
    """Formats human-readable markdown table of evaluation results."""
    lines = [
        "# Pi Lite Graph Accuracy & Ground-Truth Evaluation Report",
        "",
        f"**Generated**: {time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())}",
        f"**Scanner Engine**: `UniversalTopologyEngine` (Phase 8A Evaluation)",
        "",
        "## 1. Multi-Archetype Accuracy Matrix",
        "",
        "| Archetype | Tier | Service F1 | API Route F1 | DB Macro F1 | Event Fanout F1 | Mandatory Doc Recall |",
        "|---|---|:---:|:---:|:---:|:---:|:---:|",
    ]
    def fmt_cell(m_dict: dict[str, Any], key: str = "f1") -> str:
        status = m_dict.get("status")
        val = m_dict.get(key)
        tp = m_dict.get("true_positives", m_dict.get("tp", 0))
        supp = m_dict.get("support", tp + m_dict.get("false_negatives", m_dict.get("fn", 0)))
        if status == "not_applicable" or val is None:
            return f"N/A ({tp}/{supp})"
        return f"{val * 100:.1f}% ({tp}/{supp})"

    def fmt_macro_cell(db_m: dict[str, Any]) -> str:
        val = db_m.get("macro_f1")
        sub_metrics = [db_m["connections"], db_m["mappings"], db_m["queries"], db_m["foreign_keys"]]
        active_subs = [s for s in sub_metrics if s.get("status") != "not_applicable" and s.get("f1") is not None]
        total_tp = sum(s.get("true_positives", s.get("tp", 0)) for s in active_subs)
        total_supp = sum(s.get("support", s.get("tp", 0) + s.get("fn", 0)) for s in active_subs)
        if val is None or not active_subs:
            return f"N/A ({total_tp}/{total_supp})"
        return f"{val * 100:.1f}% ({total_tp}/{total_supp})"

    def fmt_doc_cell(doc_m: dict[str, Any]) -> str:
        rec = doc_m.get("mandatory_recall")
        tp = doc_m.get("true_positives", doc_m.get("tp", 0))
        supp = doc_m.get("support", tp + doc_m.get("false_negatives", doc_m.get("fn", 0)))
        if rec is None:
            return f"N/A ({tp}/{supp})"
        return f"{rec * 100:.1f}% ({tp}/{supp})"

    for rep in reports:
        arch = rep["repository_archetype"]
        tier = rep["dataset_tier"]
        m = rep["metrics"]
        s_f1 = fmt_cell(m["service_boundaries"], "f1")
        a_f1 = fmt_cell(m["api_routes"], "f1")
        db_f1 = fmt_macro_cell(m["database_persistence"])
        ev_f1 = fmt_cell(m["event_fanout"], "f1")
        doc_rec = fmt_doc_cell(m["documentation_drift"])
        lines.append(f"| `{arch}` | `{tier}` | **{s_f1}** | **{a_f1}** | **{db_f1}** | **{ev_f1}** | **{doc_rec}** |")

    lines.extend([
        "",
        "## 2. Latency Breakdown & MCP Overhead Decomposition",
        "",
        "| Archetype | Profile | Engine Latency | Path Translation | Serialization | Correlation Hooks | Total MCP Latency |",
        "|---|---|:---:|:---:|:---:|:---:|:---:|",
    ])
    for rep in reports:
        arch = rep["repository_archetype"]
        lat = rep["latency_breakdown"]
        for prof_name, key in [("Operational", "operational_profile"), ("Steady-State", "steady_state_profile")]:
            p = lat[key]
            lines.append(
                f"| `{arch}` | {prof_name} | {p['engine_ms']} ms | {p['translation_ms']} ms | {p['serialization_ms']} ms | {p['correlation_ms']} ms | **{p['total_mcp_ms']} ms** |"
            )

    lines.extend([
        "",
        "## 3. Coverage & Limitations Disclosures",
        "",
        "| Archetype | Total Files | Analyzed Files | Unsupported Files | Partial Files | Unsupported Languages |",
        "|---|:---:|:---:|:---:|:---:|---|",
    ])
    for rep in reports:
        arch = rep["repository_archetype"]
        c = rep["coverage"]
        un_langs = ", ".join(f"`{l}`" for l in c["unsupported_languages"]) or "None"
        lines.append(
            f"| `{arch}` | {c['total_files']} | {c['analyzed_files']} | {c['unsupported_files']} | {c['partial_files']} | {un_langs} |"
        )

    return "\n".join(lines)


async def main():
    parser = argparse.ArgumentParser(description="Evaluate Pi Lite graph accuracy against ground-truth manifests.")
    parser.add_argument("--fixture", type=str, help="Path to single fixture directory with ground_truth.json")
    parser.add_argument("--all", action="store_true", help="Evaluate all archetypes under tests/fixtures/topology_evaluation/")
    parser.add_argument("--output-json", type=str, help="Destination file path for machine-readable JSON")
    parser.add_argument("--output-md", type=str, help="Destination file path for Markdown summary")
    parser.add_argument("--mode", type=str, default="full", choices=["full", "incremental", "cached"])
    parser.add_argument("--iterations", type=int, default=10, help="Warm iterations for latency profiling")
    parser.add_argument("--validate-schema", action="store_true", default=True, help="Validate against scripts/evaluation_schema.json")

    args = parser.parse_args()

    target_fixtures: list[Path] = []
    base_eval_dir = REPO_ROOT / "tests" / "fixtures" / "topology_evaluation"

    if args.fixture:
        target_fixtures.append(Path(args.fixture))
    elif args.all or not args.fixture:
        target_fixtures = sorted([
            p for p in base_eval_dir.iterdir()
            if p.is_dir() and (p / "ground_truth.json").exists()
        ])

    if not target_fixtures:
        print(f"Error: No valid fixtures found in {base_eval_dir}")
        sys.exit(1)

    reports: list[dict[str, Any]] = []

    # Load JSON schema validator
    schema_file = REPO_ROOT / "scripts" / "evaluation_schema.json"
    schema = None
    if schema_file.exists() and args.validate_schema:
        import jsonschema
        with open(schema_file, "r", encoding="utf-8") as f:
            schema = json.load(f)

    for fix in target_fixtures:
        print(f"Evaluating: {fix.name} ...")
        evaluator = AccuracyEvaluator(fix)
        report = await evaluator.generate_report(mode=args.mode, iterations=args.iterations)
        if schema:
            jsonschema.validate(instance=report, schema=schema)
        reports.append(report)

    # Print summary table
    md_summary = format_markdown_summary(reports)
    print("\n" + md_summary + "\n")

    if args.output_json:
        out_p = Path(args.output_json)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        with open(out_p, "w", encoding="utf-8") as f:
            if len(reports) == 1:
                json.dump(reports[0], f, indent=2)
            else:
                json.dump(reports, f, indent=2)
        print(f"Saved JSON report to {out_p}")

    if args.output_md:
        out_p = Path(args.output_md)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        with open(out_p, "w", encoding="utf-8") as f:
            f.write(md_summary)
        print(f"Saved Markdown summary to {out_p}")


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
