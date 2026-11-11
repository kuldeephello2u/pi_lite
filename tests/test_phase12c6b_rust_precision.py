"""Phase 12C.6B regression suite for Rust semantic determinism and source-grounded package exposure."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from mcp_server.impact.engine import UnifiedImpactEngine
from mcp_server.impact.languages.rust import RustASTParser, RustSemanticAdapter, tokenize_rust
from mcp_server.impact.models import EdgeRelationship, UnifiedImpactQuery


PI_LITE_ROOT = Path(__file__).resolve().parent.parent


def _analyze_rust(ws: Path, target_file: str, symbol: str):
    return asyncio.run(
        UnifiedImpactEngine().analyze(
            UnifiedImpactQuery(
                workspace_root=str(ws),
                files=[target_file],
                symbols=[symbol],
                include_docs=False,
                include_db=False,
                include_topology=False,
            )
        )
    )


def test_rust_multi_seed_determinism_across_fixtures_and_anyhow() -> None:
    """Verify full graph_edges and impacted_code byte-identical determinism across 5 PYTHONHASHSEED values."""
    cases = [
        (PI_LITE_ROOT / "tests/fixtures/phase11_val/rust", "src/engine/storage.rs", "flush_buffer"),
        (PI_LITE_ROOT / "tests/fixtures/phase11_semantic_holdout/rust", "src/sinks/kafka.rs", "dispatch_event"),
        (PI_LITE_ROOT / "external_eval/anyhow_repo", "src/context.rs", "context"),
        (PI_LITE_ROOT / "external_eval/anyhow_repo", "src/error.rs", "msg"),
    ]
    probe = (
        "import asyncio, json, sys\n"
        "from mcp_server.impact.engine import UnifiedImpactEngine\n"
        "from mcp_server.impact.models import UnifiedImpactQuery\n"
        "ws, tf, sym = sys.argv[1], sys.argv[2], sys.argv[3]\n"
        "r = asyncio.run(UnifiedImpactEngine().analyze(UnifiedImpactQuery("
        "workspace_root=ws, files=[tf], symbols=[sym], "
        "include_docs=False, include_db=False, include_topology=False)))\n"
        "print(json.dumps({'edges': r.graph_edges, 'code': r.impacted_code}, sort_keys=True))\n"
    )
    seeds = ("0", "1", "7", "42", "999")
    for ws, tf, sym in cases:
        if not ws.is_dir():
            pytest.skip(f"Workspace not available: {ws}")
        snapshots: set[str] = set()
        for seed in seeds:
            proc = subprocess.run(
                [sys.executable, "-c", probe, str(ws), tf, sym],
                cwd=str(PI_LITE_ROOT),
                env={**os.environ, "PYTHONHASHSEED": seed},
                capture_output=True,
                text=True,
                check=True,
            )
            snapshots.add(proc.stdout.strip().splitlines()[-1])
        assert len(snapshots) == 1, f"Non-deterministic Rust output for {ws} {tf}::{sym}"


def test_rust_val_fixture_preserves_all_legitimate_reexports() -> None:
    """Verify Rust lib.rs and engine/mod.rs preserve all matching re-exports without seen_pkg_ids drops."""
    ws = PI_LITE_ROOT / "tests/fixtures/phase11_val/rust"
    report = _analyze_rust(ws, "src/engine/storage.rs", "flush_buffer")
    pkg_edges = sorted(
        (e["source"], e["target"])
        for e in report.graph_edges
        if e["relationship"] == EdgeRelationship.EXPOSES_PACKAGE.value
    )
    assert pkg_edges == sorted(
        [
            ("file:src/engine/mod.rs", "symbol:MemoryEngine@src/engine/storage.rs"),
            ("file:src/engine/mod.rs", "symbol:StorageEngine@src/engine/storage.rs"),
            ("file:src/engine/mod.rs", "symbol:StorageError@src/engine/storage.rs"),
            ("file:src/lib.rs", "symbol:MemoryEngine@src/engine/storage.rs"),
            ("file:src/lib.rs", "symbol:StorageEngine@src/engine/storage.rs"),
        ]
    )


def test_anyhow_rejects_foreign_impl_and_substring_false_positives() -> None:
    """Verify foreign impl types (Result, E, Debug) and core::/unrelated re-exports are never misattributed."""
    ws = PI_LITE_ROOT / "external_eval/anyhow_repo"
    if not ws.is_dir():
        pytest.skip("anyhow_repo unavailable")

    ctx_report = _analyze_rust(ws, "src/context.rs", "context")
    ctx_pkg = [
        e for e in ctx_report.graph_edges if e["relationship"] == EdgeRelationship.EXPOSES_PACKAGE.value
    ]
    assert ctx_pkg == [], f"Unexpected foreign package exposures for src/context.rs: {ctx_pkg}"

    err_report = _analyze_rust(ws, "src/error.rs", "msg")
    err_pkg_targets = {
        e["target"]
        for e in err_report.graph_edges
        if e["relationship"] == EdgeRelationship.EXPOSES_PACKAGE.value
    }
    assert "symbol:Debug@src/error.rs" not in err_pkg_targets

    ensure_report = _analyze_rust(ws, "src/ensure.rs", "BothDebug")
    ensure_pkg = {
        (e["source"], e["target"]): e["attributes"]
        for e in ensure_report.graph_edges
        if e["relationship"] == EdgeRelationship.EXPOSES_PACKAGE.value
    }
    assert ("file:src/lib.rs", "symbol:BothDebug@src/ensure.rs") in ensure_pkg
    assert ("file:src/lib.rs", "symbol:NotBothDebug@src/ensure.rs") in ensure_pkg
    assert ensure_pkg[("file:src/lib.rs", "symbol:BothDebug@src/ensure.rs")].get("is_doc_hidden") is True


def test_rust_module_path_and_substring_negative_controls(tmp_path: Path) -> None:
    """Reject external core::, substring collisions (E in Err, Box in BoxedKind), and wrong-module same-named symbols."""
    (tmp_path / "src" / "other").mkdir(parents=True)
    (tmp_path / "src" / "target").mkdir(parents=True)

    (tmp_path / "src" / "target" / "mod.rs").write_text(
        "pub struct Target;\n"
        "pub struct Box;\n"
        "impl Target {\n"
        "    pub fn run(&self) -> usize { 1 }\n"
        "}\n"
        "impl<E> core::fmt::Debug for E {\n"
        "    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result { Ok(()) }\n"
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "other" / "mod.rs").write_text(
        "pub struct Target;\n"
        "pub struct BoxedKind;\n"
        "pub struct Err;\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "lib.rs").write_text(
        "pub mod other;\n"
        "pub mod target;\n"
        "pub use core::result::Result::Err;\n"
        "pub use crate::other::{BoxedKind, Err as OtherErr, Target};\n",
        encoding="utf-8",
    )

    report = _analyze_rust(tmp_path, "src/target/mod.rs", "run")
    pkg_edges = [
        e for e in report.graph_edges if e["relationship"] == EdgeRelationship.EXPOSES_PACKAGE.value
    ]
    assert pkg_edges == [], f"False package exposure attributed to src/target/mod.rs: {pkg_edges}"

    adapter = RustSemanticAdapter()
    _, _, t_types, _ = adapter.extract_definitions(tmp_path / "src" / "target" / "mod.rs", "src/target/mod.rs", ["run"])
    assert "E" not in t_types, "Generic parameter E must not pollute target_types"


def test_rust_visibility_aliases_glob_and_doc_hidden_semantics(tmp_path: Path) -> None:
    """Verify private vs pub(crate) vs #[doc(hidden)] vs alias/nested use vs glob export handling."""
    (tmp_path / "src" / "feature").mkdir(parents=True)
    (tmp_path / "src" / "feature" / "item.rs").write_text(
        "pub struct PublicWidget;\n"
        "pub struct CrateOnlyThing;\n"
        "struct PrivateHelper;\n"
        "pub enum WidgetState { Ready }\n"
        "impl PublicWidget {\n"
        "    pub fn execute(&self) -> bool { true }\n"
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "feature" / "internal.rs").write_text(
        "pub struct DocHiddenSupport;\n"
        "impl DocHiddenSupport {\n"
        "    pub fn probe(&self) -> bool { true }\n"
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "feature" / "mod.rs").write_text(
        "pub mod item;\n"
        "pub mod internal;\n"
        "pub use item::{PublicWidget as ExposedWidget, WidgetState};\n"
        "pub(crate) use item::CrateOnlyThing;\n"
        "use item::PrivateHelper;\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "lib.rs").write_text(
        "pub mod feature;\n"
        "pub use feature::item::*;\n"
        "#[doc(hidden)]\n"
        "pub mod __private {\n"
        "    #[doc(hidden)]\n"
        "    pub use crate::feature::internal::DocHiddenSupport;\n"
        "    pub use core::option::Option::None;\n"
        "}\n"
        "mod private_inner {\n"
        "    pub use crate::feature::item::PrivateHelper;\n"
        "}\n",
        encoding="utf-8",
    )

    report = _analyze_rust(tmp_path, "src/feature/item.rs", "execute")
    pkg_by_pair = {
        (e["source"], e["target"]): e["attributes"]
        for e in report.graph_edges
        if e["relationship"] == EdgeRelationship.EXPOSES_PACKAGE.value
    }

    # Direct group + alias in src/feature/mod.rs
    assert ("file:src/feature/mod.rs", "symbol:PublicWidget@src/feature/item.rs") in pkg_by_pair
    assert pkg_by_pair[("file:src/feature/mod.rs", "symbol:PublicWidget@src/feature/item.rs")].get("exposed_as") == "ExposedWidget"
    assert ("file:src/feature/mod.rs", "symbol:WidgetState@src/feature/item.rs") in pkg_by_pair
    # Restricted pub(crate) and private use excluded
    assert ("file:src/feature/mod.rs", "symbol:CrateOnlyThing@src/feature/item.rs") not in pkg_by_pair
    assert ("file:src/feature/mod.rs", "symbol:PrivateHelper@src/feature/item.rs") not in pkg_by_pair

    # Glob export in src/lib.rs exposes public definitions cleanly, never private items
    assert ("file:src/lib.rs", "symbol:PublicWidget@src/feature/item.rs") in pkg_by_pair
    assert ("file:src/lib.rs", "symbol:WidgetState@src/feature/item.rs") in pkg_by_pair
    assert ("file:src/lib.rs", "symbol:PrivateHelper@src/feature/item.rs") not in pkg_by_pair

    # #[doc(hidden)] re-export of local symbol carries explicit metadata, without external core:: noise
    hidden_report = _analyze_rust(tmp_path, "src/feature/internal.rs", "probe")
    hidden_pkg = {
        (e["source"], e["target"]): e["attributes"]
        for e in hidden_report.graph_edges
        if e["relationship"] == EdgeRelationship.EXPOSES_PACKAGE.value
    }
    assert ("file:src/lib.rs", "symbol:DocHiddenSupport@src/feature/internal.rs") in hidden_pkg
    assert hidden_pkg[("file:src/lib.rs", "symbol:DocHiddenSupport@src/feature/internal.rs")].get("is_doc_hidden") is True


def test_rust_ast_parser_nested_use_and_private_mod_visibility() -> None:
    """Verify nested group parsing and enclosing private mod visibility suppression."""
    code = """
    mod internal {
        pub struct HiddenStruct;
        pub use crate::alpha::{Beta, Gamma::{self as GammaMod, Delta as DeltaAlias}};
    }
    #[doc(hidden)]
    pub mod __private {
        pub enum SecretEnum { A }
        #[doc(hidden)]
        pub use crate::foo::Bar;
    }
    """
    tree = RustASTParser(tokenize_rust(code)).parse_file()
    assert tree["structs"]["HiddenStruct"]["is_pub"] is False
    assert tree["enums"]["SecretEnum"]["is_pub"] is True
    assert tree["enums"]["SecretEnum"]["is_doc_hidden"] is True

    hidden_use = tree["uses"][0]
    assert hidden_use["is_pub"] is False
    assert [(e["segments"], e["alias"]) for e in hidden_use["entries"]] == [
        (["crate", "alpha", "Beta"], None),
        (["crate", "alpha", "Gamma"], "GammaMod"),
        (["crate", "alpha", "Gamma", "Delta"], "DeltaAlias"),
    ]

    pub_doc_hidden_use = tree["uses"][1]
    assert pub_doc_hidden_use["is_pub"] is True
    assert pub_doc_hidden_use["is_doc_hidden"] is True

