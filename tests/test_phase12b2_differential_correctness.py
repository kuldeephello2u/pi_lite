"""test_phase12b2_differential_correctness.py: 14-scenario differential graph parity suite (Step 6)."""
from __future__ import annotations

from pathlib import Path
import subprocess

import pytest

from mcp_server.semantic_index import (
    ConfigFingerprint,
    IncrementalIndexBuilder,
    SemanticIndexStore,
    canonical_workspace_id,
    capture_config_fingerprint,
    verify_generation_graph_parity,
)


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_git(repo: Path, files: dict[str, str]) -> None:
    _git(repo, "init")
    _git(repo, "config", "user.email", "12b2@pi-lite.local")
    _git(repo, "config", "user.name", "Pi Lite 12B2")
    for rel, content in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")


def _assert_incremental_matches_cold(
    ws: Path,
    inc_store: SemanticIndexStore,
    inc_gen_id: str,
    tmp_path: Path,
    *,
    overlay_buffers: dict[str, str] | None = None,
    generated_paths: tuple[str, ...] = (),
    config: ConfigFingerprint | None = None,
) -> None:
    import uuid
    cold_store = SemanticIndexStore(tmp_path / f"cold_{uuid.uuid4().hex[:8]}.db")
    cold_builder = IncrementalIndexBuilder(cold_store)
    cold_res = cold_builder.build_full_generation(
        ws,
        overlay_buffers=overlay_buffers,
        generated_paths=generated_paths,
        config=config,
    )
    # Build same generation into inc_store? No, export cold rows by copying or comparing across two stores:
    # Build cold into cold_store and compare pinned readers across the two stores cleanly!
    ws_id = canonical_workspace_id(ws)
    # Copy Parity check logic across two stores directly via builders
    with inc_store.open_pinned_read_session(ws_id, pinned_generation_id=inc_gen_id) as r_inc, \
         cold_store.open_pinned_read_session(ws_id, pinned_generation_id=cold_res.generation_id) as r_cold:
        import json
        assert {(f.rel_path, f.content_sha256, f.language, f.is_test) for f in r_inc.get_files()} == \
               {(f.rel_path, f.content_sha256, f.language, f.is_test) for f in r_cold.get_files()}
        assert {(s.symbol_uid, s.rel_path, s.name, s.container, s.kind, s.line_start, s.is_exported, json.dumps(s.metadata, sort_keys=True)) for s in r_inc.get_symbols()} == \
               {(s.symbol_uid, s.rel_path, s.name, s.container, s.kind, s.line_start, s.is_exported, json.dumps(s.metadata, sort_keys=True)) for s in r_cold.get_symbols()}
        inc_edges = {
            (e.source, e.target, e.relationship, e.classification, e.tier, e.severity, round(e.confidence, 6), e.evidence, e.hop_distance, e.resolution_evidence, e.is_conditional, json.dumps(e.attributes, sort_keys=True))
            for e in r_inc.get_edges()
        }
        cold_edges = {
            (e.source, e.target, e.relationship, e.classification, e.tier, e.severity, round(e.confidence, 6), e.evidence, e.hop_distance, e.resolution_evidence, e.is_conditional, json.dumps(e.attributes, sort_keys=True))
            for e in r_cold.get_edges()
        }
        assert inc_edges == cold_edges
        inc_deps = {(d.dependent_path, d.dependency_target, d.dependency_kind, d.is_conservative) for d in r_inc.get_dependencies()}
        cold_deps = {(d.dependent_path, d.dependency_target, d.dependency_kind, d.is_conservative) for d in r_cold.get_dependencies()}
        assert inc_deps == cold_deps


def test_step6_1_2_3_4_python_direct_transitive_circular_inheritance(tmp_path: Path) -> None:
    """Scenarios 1-4: Direct import, transitive closure, circular imports & class inheritance."""
    ws = tmp_path / "py_ws"
    ws.mkdir()
    _init_git(ws, {
        "src/base.py": "class BaseService:\n    pass\ndef helper():\n    return 1\n",
        "src/mid.py": "from .base import helper\ndef mid_fn():\n    return helper()\n",
        "src/top.py": "from .mid import mid_fn\ndef top_fn():\n    return mid_fn()\n",
        "src/child.py": "from .base import BaseService\nclass ChildService(BaseService):\n    pass\n",
        "src/cyc_a.py": "from .cyc_b import b_fn\ndef a_fn():\n    return b_fn()\n",
        "src/cyc_b.py": "from .cyc_a import a_fn\ndef b_fn():\n    return a_fn()\n",
        "src/unrelated.py": "def standalone():\n    return 42\n",
    })
    store = SemanticIndexStore(ws / ".pi_lite" / "idx.db")
    builder = IncrementalIndexBuilder(store)
    b1 = builder.build_full_generation(ws)
    assert b1.files_total == 7

    # Modify base.py (keep helper & BaseService, or change body): invalidates mid, top, child; preserves cyc_a, cyc_b, unrelated!
    (ws / "src" / "base.py").write_text("class BaseService:\n    pass\n# updated comment\ndef helper():\n    return 2\n", encoding="utf-8")
    b2 = builder.build_incremental_generation(ws)
    assert b2.mode == "incremental"
    assert b2.files_reused == 3  # cyc_a, cyc_b, unrelated carried forward!
    assert set(b2.dirty_files) == {"src/base.py"}
    assert set(b2.transitively_invalidated_files) == {"src/child.py", "src/mid.py", "src/top.py"}
    _assert_incremental_matches_cold(ws, store, b2.generation_id, tmp_path)

    # Remove `helper` from base.py -> mid & top must lose edge to removed target cleanly!
    (ws / "src" / "base.py").write_text("class BaseService:\n    pass\n", encoding="utf-8")
    b3 = builder.build_incremental_generation(ws)
    assert b3.mode == "incremental"
    _assert_incremental_matches_cold(ws, store, b3.generation_id, tmp_path)

    # Circular import edit (cyc_a.py): cycle terminates safely, cyc_a & cyc_b rebuilt, rest carried forward!
    (ws / "src" / "cyc_a.py").write_text("from .cyc_b import b_fn\ndef a_fn():\n    return 10\n", encoding="utf-8")
    b4 = builder.build_incremental_generation(ws)
    assert b4.mode == "incremental"
    assert set(b4.dirty_files) == {"src/cyc_a.py"}
    assert set(b4.transitively_invalidated_files) == {"src/cyc_b.py"}
    assert b4.files_reused == 5
    _assert_incremental_matches_cold(ws, store, b4.generation_id, tmp_path)


def test_step6_5_and_10_js_reexports_and_dart_barrels(tmp_path: Path) -> None:
    """Scenarios 5 & 10: JavaScript re-exports and Dart barrel exports."""
    ws = tmp_path / "barrel_ws"
    ws.mkdir()
    _init_git(ws, {
        "src/real.js": "export function compute() { return 1; }\n",
        "src/index.js": "export { compute } from './real.js';\n",
        "src/consumer.js": "import { compute } from './index.js';\nfunction main() { compute(); }\n",
        "lib/src/subject.dart": "class BehaviorSubject {}\n",
        "lib/rx.dart": "export 'src/subject.dart';\n",
        "lib/app.dart": "import 'rx.dart';\nvoid run() { BehaviorSubject(); }\n",
        "src/unrelated.py": "def iso():\n    return 0\n",
    })
    store = SemanticIndexStore(ws / ".pi_lite" / "idx.db")
    builder = IncrementalIndexBuilder(store)
    builder.build_full_generation(ws)

    # Change JS real.js -> invalidates index.js (BARREL_REEXPORT), unrelated & Dart untouched
    (ws / "src" / "real.js").write_text("export function compute() { return 99; }\n", encoding="utf-8")
    r_js = builder.build_incremental_generation(ws)
    assert r_js.mode == "incremental"
    assert "src/index.js" in r_js.transitively_invalidated_files
    assert r_js.files_reused >= 4
    _assert_incremental_matches_cold(ws, store, r_js.generation_id, tmp_path)

    # Change Dart subject.dart -> invalidates lib/rx.dart (BARREL_REEXPORT)
    (ws / "lib" / "src" / "subject.dart").write_text("class BehaviorSubject { final int v = 1; }\n", encoding="utf-8")
    r_dart = builder.build_incremental_generation(ws)
    assert r_dart.mode == "incremental"
    assert "lib/rx.dart" in r_dart.transitively_invalidated_files
    _assert_incremental_matches_cold(ws, store, r_dart.generation_id, tmp_path)


def test_step6_6_7_8_9_cpp_macros_rust_features_php_composer_kotlin_extensions(tmp_path: Path) -> None:
    """Scenarios 6, 7, 8 & 9: C++ macros, Rust feature flags, PHP composer autoload, Kotlin extensions."""
    ws = tmp_path / "polyglot_ws"
    ws.mkdir()
    _init_git(ws, {
        "include/macros.hpp": "#define FMT_LOG(x) do_log(x)\n",
        "src/worker.cpp": '#include "macros.hpp"\nvoid work() { FMT_LOG(1); }\n',
        "src/lib.rs": '#[cfg(feature = "experimental")]\npub fn exp_hook() {}\nfn main() {\n#[cfg(feature = "experimental")]\nexp_hook();\n}\n',
        "composer.json": '{"autoload": {"psr-4": {"App\\\\": "php_src/"}}}\n',
        "php_src/Logger.php": "<?php\nnamespace App;\nclass Logger {}\n",
        "php_src/App.php": "<?php\nuse App\\Logger;\n",
        "kt/Ext.kt": "package okio\nfun String.encodeUtf8(): Int = 1\n",
        "kt/Caller.kt": "package okio\nimport okio.encodeUtf8\nfun run() { \"hi\".encodeUtf8() }\n",
        "other/clean.py": "def ok():\n    return True\n",
    })
    store = SemanticIndexStore(ws / ".pi_lite" / "idx.db")
    builder = IncrementalIndexBuilder(store)
    cfg_base = capture_config_fingerprint(ws, feature_flags=())
    builder.build_full_generation(ws, config=cfg_base)

    # 6. C++ macro header change -> worker.cpp invalidated via MACRO_PREPROCESSOR
    (ws / "include" / "macros.hpp").write_text("#define FMT_LOG(x) do_log_v2(x)\n", encoding="utf-8")
    r_cpp = builder.build_incremental_generation(ws, config=cfg_base)
    assert r_cpp.mode == "incremental"
    assert "src/worker.cpp" in r_cpp.transitively_invalidated_files
    _assert_incremental_matches_cold(ws, store, r_cpp.generation_id, tmp_path, config=cfg_base)

    # 9. Kotlin extension file change -> Caller.kt invalidated via import
    (ws / "kt" / "Ext.kt").write_text("package okio\nfun String.encodeUtf8(): Int = 2\n", encoding="utf-8")
    r_kt = builder.build_incremental_generation(ws, config=cfg_base)
    assert r_kt.mode == "incremental"
    assert "kt/Caller.kt" in r_kt.transitively_invalidated_files
    _assert_incremental_matches_cold(ws, store, r_kt.generation_id, tmp_path, config=cfg_base)

    # 8. PHP composer.json change -> selective invalidation of PHP files (config_file:composer.json), other/clean.py reused!
    (ws / "composer.json").write_text('{"autoload": {"psr-4": {"App\\\\": "php_lib/"}}}\n', encoding="utf-8")
    cfg_comp = capture_config_fingerprint(ws, feature_flags=())
    r_php = builder.build_incremental_generation(ws, config=cfg_comp)
    assert r_php.mode == "incremental"
    assert "php_src/Logger.php" in r_php.transitively_invalidated_files
    assert "php_src/App.php" in r_php.transitively_invalidated_files
    assert r_php.files_reused >= 4  # C++, Rust, Kotlin, Python carried forward!
    _assert_incremental_matches_cold(ws, store, r_php.generation_id, tmp_path, config=cfg_comp)

    # 7. Rust feature-flag toggle -> global config change forces cold full rebuild cleanly
    cfg_exp = capture_config_fingerprint(ws, feature_flags=("experimental",))
    r_rust = builder.build_incremental_generation(ws, config=cfg_exp)
    assert r_rust.mode == "fallback_full"
    assert r_rust.reason == "GLOBAL_CONFIG_OR_FLAG_CHANGE"
    _assert_incremental_matches_cold(ws, store, r_rust.generation_id, tmp_path, config=cfg_exp)


def test_step6_11_12_13_14_generated_overlays_rename_delete_and_ambiguous(tmp_path: Path) -> None:
    """Scenarios 11-14: Generated files, unsaved overlays, rename/delete, and ambiguous dynamic boundary."""
    ws = tmp_path / "dyn_ws"
    ws.mkdir()
    _init_git(ws, {
        ".gitignore": "generated/\n",
        "generated/api.py": "def gen_fn():\n    return 1\n",
        "src/client.py": "from generated.api import gen_fn\ndef use_gen():\n    return gen_fn()\n",
        "src/extra.py": "def keep_me():\n    return 7\n",
    })
    store = SemanticIndexStore(ws / ".pi_lite" / "idx.db")
    builder = IncrementalIndexBuilder(store)
    gen_paths = ("generated/api.py",)
    builder.build_full_generation(ws, generated_paths=gen_paths)

    # 11. Generated file replacement while gitignored
    (ws / "generated" / "api.py").write_text("def gen_fn():\n    return 2\n", encoding="utf-8")
    r_gen = builder.build_incremental_generation(ws, generated_paths=gen_paths)
    assert r_gen.mode == "incremental"
    assert "src/client.py" in r_gen.transitively_invalidated_files
    assert r_gen.files_reused == 1  # src/extra.py
    _assert_incremental_matches_cold(ws, store, r_gen.generation_id, tmp_path, generated_paths=gen_paths)

    # 12. Unsaved editor overlay without disk change
    overlays = {"src/client.py": "from generated.api import gen_fn\ndef use_gen():\n    return gen_fn()\n# overlay edit\n"}
    r_ov = builder.build_incremental_generation(ws, overlay_buffers=overlays, generated_paths=gen_paths)
    assert r_ov.mode == "incremental"
    assert set(r_ov.dirty_files) == {"src/client.py"}
    assert r_ov.files_reused == 2  # generated/api.py & src/extra.py carried forward
    _assert_incremental_matches_cold(ws, store, r_ov.generation_id, tmp_path, overlay_buffers=overlays, generated_paths=gen_paths)

    # Removing overlay reverts back to disk contents accurately
    r_ov_clear = builder.build_incremental_generation(ws, overlay_buffers=None, generated_paths=gen_paths)
    _assert_incremental_matches_cold(ws, store, r_ov_clear.generation_id, tmp_path, generated_paths=gen_paths)

    # 13. File rename & deletion leaves zero orphaned references
    _git(ws, "mv", "src/extra.py", "src/extra_renamed.py")
    r_ren = builder.build_incremental_generation(ws, generated_paths=gen_paths)
    assert r_ren.mode == "incremental"
    _assert_incremental_matches_cold(ws, store, r_ren.generation_id, tmp_path, generated_paths=gen_paths)

    (ws / "generated" / "api.py").unlink()
    r_del = builder.build_incremental_generation(ws, generated_paths=gen_paths)
    assert r_del.mode == "incremental"
    assert "src/client.py" in r_del.transitively_invalidated_files
    _assert_incremental_matches_cold(ws, store, r_del.generation_id, tmp_path, generated_paths=gen_paths)

    # 14. Ambiguous dynamic dependency triggers conservative fallback full rebuild
    (ws / "src" / "client.py").write_text("def dynamic_dispatch(code):\n    return eval(code)\n", encoding="utf-8")
    builder.build_full_generation(ws, generated_paths=gen_paths)
    # Now mutate src/extra_renamed.py -> because client.py holds DYNAMIC_AMBIGUOUS_BOUNDARY (*), fail closed to full rebuild!
    (ws / "src" / "extra_renamed.py").write_text("def keep_me():\n    return 99\n", encoding="utf-8")
    r_amb = builder.build_incremental_generation(ws, generated_paths=gen_paths)
    assert r_amb.mode == "fallback_full"
    assert "AMBIGUOUS" in r_amb.reason
    _assert_incremental_matches_cold(ws, store, r_amb.generation_id, tmp_path, generated_paths=gen_paths)
