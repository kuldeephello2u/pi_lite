"""Regression suite for C++ Codebase X-Ray semantic precision remediation."""
from __future__ import annotations

from pathlib import Path
import pytest

from benchmarks.phase_r2b2a.run_phase_r2b2a_benchmark import compare_reports
from benchmarks.phase_r2b2b2.evaluate_cpp_accuracy import evaluate_accuracy_corpus
from mcp_server.semantic_index import ReconstructionStatus
from mcp_server.semantic_index.whole_graph import (
    WholeGraphIndexBuilder,
    WholeGraphIndexStore,
    WholeGraphQueryEngine,
)

PI_LITE_ROOT = Path(__file__).resolve().parent.parent
HELDOUT_CORPUS_DIR = PI_LITE_ROOT / "tests" / "fixtures" / "fix_cpp_xray" / "heldout_cpp17_corpus"


def _write_ws_files(root: Path, files: dict[str, str]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return root


def _build_and_query_both_modes(
    tmp_path: Path,
    name: str,
    files: dict[str, str],
    target_file: str,
    target_symbol: str,
):
    ws = _write_ws_files(tmp_path / f"ws_{name}", files)
    db_path = tmp_path / f"{name}.db"
    store = WholeGraphIndexStore(db_path, enable_cpp_projections=True)
    WholeGraphIndexBuilder(store).build_full(ws, "cpp")
    engine = WholeGraphQueryEngine(store)

    leg = engine.query(ws, [target_file], [target_symbol], query_mode="legacy", fast_freshness=True)
    sel = engine.query(ws, [target_file], [target_symbol], query_mode="selective_projected", fast_freshness=True)
    assert leg.status == ReconstructionStatus.RECONSTRUCTED.value
    assert sel.status == ReconstructionStatus.RECONSTRUCTED.value
    assert leg.report is not None and sel.report is not None
    assert sel.reconstructed_from == "WHOLE_GRAPH_RELATIONAL"
    assert not sel.fallback_executed
    cmp_res = compare_reports(leg, sel)
    assert cmp_res["exact_parity"] is True
    assert cmp_res["diffs"] == []
    return leg.report, sel.report


def test_cpp_static_method_and_namespace_isolation(tmp_path: Path) -> None:
    files = {
        "include/widget.hpp": """#pragma once
namespace telemetry {
class Widget {
public:
  static int default_budget();
};
}
""",
        "src/widget.cpp": """#include "widget.hpp"
namespace telemetry {
int Widget::default_budget() { return 64; }
}
int read_telemetry_budget() {
  return telemetry::Widget::default_budget();
}
""",
        "src/fake_decoy.cpp": """namespace decoy {
class Widget {
public:
  static int default_budget() { return 1; }
};
}
class FakeWidget {
public:
  static int default_budget() { return 2; }
};
int read_decoy_budgets() {
  return decoy::Widget::default_budget() + FakeWidget::default_budget();
}
""",
    }
    report, _ = _build_and_query_both_modes(
        tmp_path, "static_iso", files, "include/widget.hpp", "default_budget"
    )
    assert report.impacted_code["direct_callers"] == ["src/widget.cpp::read_telemetry_budget"]
    assert all("read_decoy_budgets" not in e["source"] for e in report.graph_edges)


def test_cpp_binary_unary_and_expression_boundaries(tmp_path: Path) -> None:
    files = {
        "include/io.hpp": """#pragma once
namespace storage::io {
int transmit_chunk(int size);
}
namespace api {
int emit_event(int code);
}
""",
        "src/io.cpp": """#include "io.hpp"
namespace storage::io {
int transmit_chunk(int size) { return size + 1; }
}
namespace api {
int emit_event(int code) { return code * 2; }
}
int combined_dispatch(int prefix_val, int encoded) {
  int a = encoded + api::emit_event(3);
  int b = prefix_val - storage::io::transmit_chunk(a);
  return b;
}
""",
    }
    rep_tx, _ = _build_and_query_both_modes(
        tmp_path, "expr_tx", files, "include/io.hpp", "transmit_chunk"
    )
    assert rep_tx.impacted_code["direct_callers"] == ["src/io.cpp::combined_dispatch"]

    rep_em, _ = _build_and_query_both_modes(
        tmp_path, "expr_em", files, "include/io.hpp", "emit_event"
    )
    assert rep_em.impacted_code["direct_callers"] == ["src/io.cpp::combined_dispatch"]


def test_cpp_namespace_aliases_using_decls_and_using_directives(tmp_path: Path) -> None:
    files = {
        "include/net.hpp": """#pragma once
namespace telemetry::net {
int send_packet(int id);
}
namespace api {
using telemetry::net::send_packet;
}
""",
        "src/net.cpp": """#include "net.hpp"
namespace telemetry::net {
int send_packet(int id) { return id; }
}
namespace other {
int send_packet(int id) { return id + 1; }
}
namespace net_v2 = telemetry::net;
int call_via_alias() {
  return net_v2::send_packet(10);
}
int call_via_reexport() {
  return api::send_packet(20);
}
int call_via_directive() {
  using namespace telemetry::net;
  return send_packet(30);
}
int call_other_unrelated() {
  return other::send_packet(40);
}
""",
    }
    report, _ = _build_and_query_both_modes(
        tmp_path, "ns_using", files, "include/net.hpp", "send_packet"
    )
    assert sorted(report.impacted_code["direct_callers"]) == [
        "src/net.cpp::call_via_alias",
        "src/net.cpp::call_via_directive",
        "src/net.cpp::call_via_reexport",
    ]
    assert all("call_other_unrelated" not in e["source"] for e in report.graph_edges)


def test_cpp_overloads_variadic_packs_and_type_disambiguation(tmp_path: Path) -> None:
    files = {
        "include/metrics.hpp": """#pragma once
namespace metrics {
int compute_score(int a);
int compute_score(int a, int b);
class DiskEngine {
public:
  explicit DiskEngine(int mode);
  int write_block(int slot);
  int write_block(const char* tag, int slot);
};
template <typename... Args>
void log_fmt(const char* pattern, Args&&... args) {}
}
""",
        "src/metrics.cpp": """#include "metrics.hpp"
namespace metrics {
int compute_score(int a) { return a; }
int compute_score(int a, int b) { return a + b; }
DiskEngine::DiskEngine(int mode) {}
int DiskEngine::write_block(int slot) { return slot; }
int DiskEngine::write_block(const char* tag, int slot) { return tag ? slot : 0; }
}
int use_one_arg() { return metrics::compute_score(5); }
int use_two_args() { return metrics::compute_score(5, 6); }
int use_engine_write() {
  metrics::DiskEngine eng(1);
  return eng.write_block("hdr", 2);
}
void use_variadic_one() { metrics::log_fmt("hello"); }
void use_variadic_three() { metrics::log_fmt("{} {}", 1, 2); }
""",
    }
    rep_score, _ = _build_and_query_both_modes(
        tmp_path, "ov_score", files, "include/metrics.hpp", "compute_score"
    )
    assert sorted(rep_score.impacted_code["direct_callers"]) == [
        "src/metrics.cpp::use_one_arg",
        "src/metrics.cpp::use_two_args",
    ]

    rep_eng, _ = _build_and_query_both_modes(
        tmp_path, "ov_eng", files, "include/metrics.hpp", "write_block"
    )
    assert rep_eng.impacted_code["direct_callers"] == ["src/metrics.cpp::use_engine_write"]
    for edge in rep_eng.graph_edges:
        if edge["source"] == "symbol:use_engine_write@src/metrics.cpp" and edge["relationship"] == "calls":
            assert edge["confidence"] == 1.0

    rep_var, _ = _build_and_query_both_modes(
        tmp_path, "ov_var", files, "include/metrics.hpp", "log_fmt"
    )
    assert sorted(rep_var.impacted_code["direct_callers"]) == [
        "src/metrics.cpp::use_variadic_one",
        "src/metrics.cpp::use_variadic_three",
    ]


def test_cpp_templates_constructors_and_brace_init_without_local_fp(tmp_path: Path) -> None:
    files = {
        "include/guard.hpp": """#pragma once
template <typename T>
class Box {
public:
  T val;
};
class SessionGuard {
public:
  explicit SessionGuard(int token);
  int status() const;
};
""",
        "src/guard.cpp": """#include "guard.hpp"
SessionGuard::SessionGuard(int token) {}
int SessionGuard::status() const { return 1; }
int inspect_guard(int x) {
  Box<int> boxed{x};
  SessionGuard guard(boxed.val);
  return guard.status();
}
""",
    }
    rep_status, _ = _build_and_query_both_modes(
        tmp_path, "ctor_status", files, "include/guard.hpp", "status"
    )
    assert rep_status.impacted_code["direct_callers"] == ["src/guard.cpp::inspect_guard"]

    rep_ctor, _ = _build_and_query_both_modes(
        tmp_path, "ctor_guard", files, "include/guard.hpp", "SessionGuard"
    )
    assert rep_ctor.impacted_code["direct_callers"] == ["src/guard.cpp::inspect_guard"]
    assert all("boxed" not in e["source"] and "guard(" not in e["evidence"] for e in rep_ctor.graph_edges)


def test_cpp_bound_fn_ptr_vs_no_dynamic_filename_wildcard_and_unresolved_template(
    tmp_path: Path,
) -> None:
    files = {
        "include/dispatch.hpp": """#pragma once
namespace telemetry {
int emit_code(int x);
}
""",
        "src/dispatch.cpp": """#include "dispatch.hpp"
namespace telemetry {
int emit_code(int x) { return x; }
}
int run_bound_callback() {
  int (*cb)(int) = &telemetry::emit_code;
  return cb(42);
}
template <typename T>
int dependent_forwarder(T& x) {
  return x.emit_code(1);
}
""",
        "src/dynamic_routing_helpers.cpp": """int unrelated_helper(int v) {
  return v + 10;
}
""",
    }
    report, _ = _build_and_query_both_modes(
        tmp_path, "fn_ptr", files, "include/dispatch.hpp", "emit_code"
    )
    # Filename wildcard `dynamic` must NOT produce bogus edge for unrelated file
    assert all("dynamic_routing_helpers.cpp" not in e["source"] for e in report.graph_edges)
    assert all("dynamic_routing_helpers.cpp" not in h for h in report.impacted_code.get("heuristic_candidates", []))

    # Bound function pointer must be classified with heuristic confidence 0.60, not 1.0
    cb_edges = [e for e in report.graph_edges if "run_bound_callback" in e["source"]]
    assert len(cb_edges) == 1
    assert cb_edges[0]["confidence"] == pytest.approx(0.60)

    # Dependent template call must NOT produce a high-confidence verified call edge
    assert all(
        not ("dependent_forwarder" in e["source"] and float(e["confidence"]) >= 0.85)
        for e in report.graph_edges
    )


def test_cpp_macro_expansion_and_comment_preceded_include_guard(tmp_path: Path) -> None:
    files = {
        "include/fmt_like.hpp": """/* Multi-line license banner before include guard.
 * Guarantees comment-preceded #ifndef is recognized as header guard.
 */
// Single-line banner comment
#ifndef FMT_LIKE_HPP_
#define FMT_LIKE_HPP_
namespace fmtlike {
inline int core_sink(int x) { return x + 1; }
inline int public_api(int x) { return core_sink(x); }
}
#endif
""",
        "src/macro_caller.cpp": """#include "fmt_like.hpp"
#define CALL_SINK(v) fmtlike::core_sink(v)
int macro_dispatch() {
  return CALL_SINK(7);
}
""",
    }
    report, _ = _build_and_query_both_modes(
        tmp_path, "guard_macro", files, "include/fmt_like.hpp", "core_sink"
    )
    assert "include/fmt_like.hpp::public_api" in report.impacted_code["direct_callers"]
    pub_edges = [e for e in report.graph_edges if "public_api" in e["source"] and e["relationship"] == "calls"]
    assert len(pub_edges) == 1
    assert pub_edges[0]["confidence"] == 1.0
    assert pub_edges[0]["resolution_evidence"] == "STATIC_RESOLVED"

    macro_edges = [e for e in report.graph_edges if "macro_dispatch" in e["source"]]
    assert len(macro_edges) == 1
    assert macro_edges[0]["confidence"] < 0.85


def test_heldout_cpp17_corpus_semantic_precision_and_parity() -> None:
    summary = evaluate_accuracy_corpus(
        corpus_dir=HELDOUT_CORPUS_DIR,
        manifest_path=HELDOUT_CORPUS_DIR / "ground_truth_manifest.json",
        cross_check_clang_ast=True,
    )
    assert summary["compiler_reference"]["available"] is True
    assert summary["compiler_reference"]["default_syntax_zero_warnings"] is True
    assert summary["clang_ast_cross_check"]["available"] is True
    assert summary["clang_ast_cross_check"]["error_count"] == 0
    assert summary["legacy_vs_selective_all_cases_exact_parity"] is True
    assert summary["negative_cases_summary"]["violated_rules"] == 0
    assert summary["verified_relationships_summary"]["precision"] >= 0.90
    assert summary["verified_relationships_summary"]["recall"] >= 0.90
    assert summary["confidence_class_summary"]["verified_direct"]["precision"] == 1.0
    assert summary["function_call_verified_summary"]["precision"] == 1.0
    assert summary["high_confidence_fp_breakdown"]["verified_function_call_fp"] == 0
    assert (
        summary["high_confidence_fp_breakdown"]["package_export_exposure_valid_header_alias_count"]
        == summary["high_confidence_fp_breakdown"]["package_export_exposure_unlisted_fp"]
    )


def test_cpp_corpus_sha256_manifests_and_callsite_scope_compaction(tmp_path: Path) -> None:
    import hashlib
    import json
    import sqlite3
    from mcp_server.semantic_index.whole_graph import WholeGraphIndexBuilder, WholeGraphIndexStore

    fix_root = PI_LITE_ROOT / "tests" / "fixtures" / "fix_cpp_xray"
    for manifest_name in ("heldout_cpp17_corpus.sha256", "sealed_audit_cpp17_corpus.sha256"):
        mpath = fix_root / manifest_name
        assert mpath.exists(), f"Missing {manifest_name}"
        lines = [ln.strip() for ln in mpath.read_text(encoding="utf-8").splitlines() if ln.strip()]
        assert len(lines) >= 10
        for ln in lines:
            digest, rel = ln.split(None, 1)
            target = PI_LITE_ROOT / rel.strip()
            assert target.exists(), f"Missing hashed file {rel}"
            assert hashlib.sha256(target.read_bytes()).hexdigest() == digest

    db_path = tmp_path / "compact.db"
    store = WholeGraphIndexStore(db_path, enable_cpp_projections=True)
    WholeGraphIndexBuilder(store).build_full(HELDOUT_CORPUS_DIR, "cpp")
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as conn:
        rows = conn.execute("SELECT metadata_json FROM graph_callsites").fetchall()
        assert len(rows) > 0
        for (raw_meta,) in rows:
            meta = json.loads(raw_meta)
            assert "effective_ns_aliases" not in meta
            assert "effective_using_decls" not in meta
            assert "effective_using_namespaces" not in meta
        file_meta_rows = conn.execute("SELECT metadata_json FROM graph_file_metadata").fetchall()
        assert any("effective_scope" in json.loads(r[0]) for r in file_meta_rows)
        ctx_rows = conn.execute("SELECT ctx_json FROM wg_cpp_file_ctx").fetchall()
        assert any("effective_scope" in json.loads(r[0]) for r in ctx_rows)


def test_cpp_namespace_collision_and_qualified_inheritance_isolation(tmp_path: Path) -> None:
    files = {
        "include/dsp_a.hpp": """#pragma once
namespace alpha {
class IFilter {
public:
  virtual ~IFilter() = default;
  virtual int process_frame(int x) = 0;
};
class BiquadFilter final : public IFilter {
public:
  int process_frame(int x) override;
  static int default_q_factor();
};
}
""",
        "include/dsp_b.hpp": """#pragma once
namespace beta {
class IFilter {
public:
  virtual ~IFilter() = default;
  virtual int process_frame(int x) = 0;
};
class BiquadFilter : public IFilter {
public:
  int process_frame(int x) override;
  static int default_q_factor();
};
}
""",
        "src/dispatch.cpp": """#include "dsp_a.hpp"
#include "dsp_b.hpp"
int call_alpha_concrete() {
  alpha::BiquadFilter f;
  return f.process_frame(4);
}
int call_alpha_virtual(alpha::IFilter* ptr) {
  return ptr->process_frame(4);
}
int call_beta_decoy_concrete() {
  beta::BiquadFilter f;
  return f.process_frame(9);
}
int call_beta_decoy_virtual(beta::IFilter* ptr) {
  return ptr->process_frame(9);
}
int call_alpha_alias() {
  namespace a_ns = alpha;
  a_ns::BiquadFilter f;
  return f.process_frame(2);
}
""",
    }
    rep, _ = _build_and_query_both_modes(
        tmp_path, "ns_collision", files, "include/dsp_a.hpp", "process_frame"
    )
    all_sources = {e["source"] for e in rep.graph_edges}
    assert "symbol:call_alpha_concrete@src/dispatch.cpp" in all_sources
    assert "symbol:call_alpha_virtual@src/dispatch.cpp" in all_sources
    assert "symbol:call_alpha_alias@src/dispatch.cpp" in all_sources
    assert "symbol:call_beta_decoy_concrete@src/dispatch.cpp" not in all_sources
    assert "symbol:call_beta_decoy_virtual@src/dispatch.cpp" not in all_sources


def test_sealed_audit_cpp17_corpus_no_namespace_collision() -> None:
    sealed_dir = PI_LITE_ROOT / "tests" / "fixtures" / "fix_cpp_xray" / "sealed_audit_cpp17_corpus"
    summary = evaluate_accuracy_corpus(
        corpus_dir=sealed_dir,
        manifest_path=sealed_dir / "ground_truth_manifest.json",
        cross_check_clang_ast=True,
    )
    assert summary["compiler_reference"]["default_syntax_zero_warnings"] is True
    assert summary["clang_ast_cross_check"]["error_count"] == 0
    assert summary["legacy_vs_selective_all_cases_exact_parity"] is True
    assert summary["negative_cases_summary"]["violated_rules"] == 0
    assert summary["high_confidence_fp_breakdown"]["genuine_incorrect_high_conf_fp"] == 0
