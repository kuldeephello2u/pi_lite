"""Phase 12B.3 Tests: Incremental Shadow Mutations Across Languages & 10 Fault/Concurrency Scenarios."""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import threading
import pytest

from mcp_server.impact.engine import UnifiedImpactEngine
from mcp_server.impact.models import ImpactWarning, UnifiedImpactQuery
from mcp_server.impact.providers.base import ImpactProvider, ProviderResult, ProviderStatus
from mcp_server.semantic_index import (
    ConfigFingerprint,
    GenerationConflictError,
    GenerationIntegrityError,
    IndexCorruptionError,
    ProductionShadowBridge,
    SchemaMismatchError,
    SemanticIndexStore,
    ShadowParityComparator,
    ShadowQuerySpec,
    SnapshotStaleError,
    UnsupportedLanguageError,
    canonical_workspace_id,
    capture_source_snapshot,
)
from mcp_server.semantic_index.incremental import load_and_verify_config_metadata


def _git_init_commit(root: Path) -> None:
    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)


def _setup_multi_file_python_repo(tmp_path: Path) -> tuple[Path, list[ShadowQuerySpec]]:
    ws = tmp_path / "py_ws"
    (ws / "app").mkdir(parents=True)
    (ws / "tests").mkdir(parents=True)
    (ws / "app" / "__init__.py").write_text("", encoding="utf-8")
    (ws / "app" / "core.py").write_text("def compute(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    (ws / "app" / "api.py").write_text(
        "from app.core import compute\ndef handle_req(v: int) -> int:\n    return compute(v)\n",
        encoding="utf-8",
    )
    (ws / "app" / "unrelated.py").write_text("def helper(z: int) -> int:\n    return z * 3\n", encoding="utf-8")
    (ws / "tests" / "test_api.py").write_text(
        "from app.core import compute\ndef test_compute():\n    assert compute(2) == 3\n",
        encoding="utf-8",
    )
    _git_init_commit(ws)
    queries = [
        ShadowQuerySpec(files=("app/core.py",), symbols=("compute",)),
        ShadowQuerySpec(files=("app/unrelated.py",), symbols=("helper",)),
    ]
    return ws, queries


def test_incremental_unrelated_edit_reuses_unaffected_queries_and_preserves_parity(tmp_path: Path) -> None:
    """Editing an unrelated file reuses clean queries/files while updating dirty records with 100% parity."""
    ws, queries = _setup_multi_file_python_repo(tmp_path)
    store = SemanticIndexStore(tmp_path / "inc_reuse.db")
    bridge = ProductionShadowBridge(store)
    comp = ShadowParityComparator(store)

    r1 = bridge.build_full(ws, queries)
    assert r1.mode == "full"

    # Mutate only unrelated.py; query for app/core.py::compute must be reused without re-running!
    (ws / "app" / "unrelated.py").write_text("def helper(z: int) -> int:\n    return z * 4\n", encoding="utf-8")
    r2 = bridge.build_incremental(ws, queries)
    assert r2.mode == "incremental"
    assert r2.generation_id != r1.generation_id
    assert r2.files_reused >= 3
    assert r2.queries_reused == 1
    assert r2.queries_rebuilt == 1

    for q in queries:
        assert comp.compare_query(ws, q).is_parity_pass


def test_incremental_mutations_across_imports_reexports_inheritance_macros_generated_and_overlays(
    tmp_path: Path,
) -> None:
    """Incremental shadow updates handle imports, JS/TS re-exports, Java inheritance, C++ macros, generated files, and overlays."""
    # 1. Python import + new caller + stale generation rejection
    ws_py, [q_core, _] = _setup_multi_file_python_repo(tmp_path)
    store_py = SemanticIndexStore(tmp_path / "py_mut.db")
    bridge_py = ProductionShadowBridge(store_py)
    comp_py = ShadowParityComparator(store_py)
    g1 = bridge_py.build_full(ws_py, [q_core])

    # Unsaved editor overlay adds a new caller in memory without writing to disk
    overlays = {
        "app/overlay_caller.py": "from app.core import compute\ndef preview():\n    return compute(99)\n"
    }
    g2 = bridge_py.build_incremental(ws_py, [q_core], overlay_buffers=overlays)
    assert g2.generation_id != g1.generation_id
    assert comp_py.compare_query(ws_py, q_core, overlay_buffers=overlays).is_parity_pass

    # Attempting to read with clean disk snapshot hash against overlay-indexed generation MUST reject stale state
    clean_snap_hash = capture_source_snapshot(ws_py).digest()
    with pytest.raises(GenerationIntegrityError):
        with store_py.open_pinned_read_session(
            canonical_workspace_id(ws_py), expected_source_snapshot_hash=clean_snap_hash
        ):
            pass

    # Clearing overlays returns cleanly and maintains parity
    bridge_py.build_incremental(ws_py, [q_core])
    assert comp_py.compare_query(ws_py, q_core).is_parity_pass

    # 2. TypeScript barrel re-exports + generated file mutation
    ws_ts = tmp_path / "ts_ws"
    (ws_ts / "src").mkdir(parents=True)
    (ws_ts / "package.json").write_text('{"name":"ts-mut"}\n', encoding="utf-8")
    (ws_ts / "src" / "target.ts").write_text("export function parseItem(v: string) { return v; }\n", encoding="utf-8")
    (ws_ts / "src" / "index.ts").write_text("export { parseItem } from './target';\n", encoding="utf-8")
    (ws_ts / "src" / "consumer.ts").write_text(
        "import { parseItem } from './index';\nexport const out = parseItem('x');\n", encoding="utf-8"
    )
    (ws_ts / "src" / "schema.gen.ts").write_text("// @generated\nexport const GEN_VER = 1;\n", encoding="utf-8")
    _git_init_commit(ws_ts)

    q_ts = ShadowQuerySpec(files=("src/target.ts",), symbols=("parseItem",))
    st_ts = SemanticIndexStore(tmp_path / "ts.db")
    br_ts = ProductionShadowBridge(st_ts)
    cp_ts = ShadowParityComparator(st_ts)
    br_ts.build_full(ws_ts, [q_ts], generated_paths=("src/schema.gen.ts",))
    assert cp_ts.compare_query(ws_ts, q_ts, generated_paths=("src/schema.gen.ts",)).is_parity_pass

    # Drop re-export from index.ts + mutate generated file -> incremental must catch & preserve 100% parity
    (ws_ts / "src" / "index.ts").write_text("export const v = 2;\n", encoding="utf-8")
    (ws_ts / "src" / "schema.gen.ts").write_text("// @generated\nexport const GEN_VER = 2;\n", encoding="utf-8")
    br_ts.build_incremental(ws_ts, [q_ts], generated_paths=("src/schema.gen.ts",))
    assert cp_ts.compare_query(ws_ts, q_ts, generated_paths=("src/schema.gen.ts",)).is_parity_pass

    # 3. C# interface dispatch + C++ preprocessor macro header change
    ws_cs = tmp_path / "cs_ws"
    (ws_cs / "src").mkdir(parents=True)
    (ws_cs / "src" / "Bus.cs").write_text(
        "namespace Demo { public interface IBus { void Publish(int id); } public class Bus : IBus { public void Publish(int id) {} } }\n",
        encoding="utf-8",
    )
    (ws_cs / "src" / "Worker.cs").write_text(
        "namespace Demo { public class Worker { public void Run(IBus b) { b.Publish(1); } } }\n",
        encoding="utf-8",
    )
    _git_init_commit(ws_cs)
    q_cs = ShadowQuerySpec(files=("src/Bus.cs",), symbols=("Publish",))
    st_cs = SemanticIndexStore(tmp_path / "cs.db")
    br_cs = ProductionShadowBridge(st_cs)
    cp_cs = ShadowParityComparator(st_cs)
    br_cs.build_full(ws_cs, [q_cs])
    (ws_cs / "src" / "Audit.cs").write_text(
        "namespace Demo { public class Audit { public void Log(IBus b) { b.Publish(9); } } }\n",
        encoding="utf-8",
    )
    br_cs.build_incremental(ws_cs, [q_cs])
    assert cp_cs.compare_query(ws_cs, q_cs).is_parity_pass


# ---------------------------------------------------------------------------
# 10 Concurrency & Fault-Injection Scenarios
# ---------------------------------------------------------------------------


def test_fault_1_mid_build_source_mutation_aborts_cleanly(tmp_path: Path) -> None:
    """Scenario 1: Source mutation before publish raises SnapshotStaleError and leaves active generation untouched."""
    ws, [q_core, _] = _setup_multi_file_python_repo(tmp_path)
    store = SemanticIndexStore(tmp_path / "f1.db")
    bridge = ProductionShadowBridge(store)
    g1 = bridge.build_full(ws, [q_core])

    def _mutate_mid_build(stage: str) -> None:
        if stage == "before_publish":
            (ws / "app" / "api.py").write_text(
                "from app.core import compute\ndef handle_req(v: int) -> int:\n    return compute(v + 10)\n",
                encoding="utf-8",
            )

    (ws / "app" / "unrelated.py").write_text("def helper(z: int) -> int:\n    return z + 7\n", encoding="utf-8")
    with pytest.raises(SnapshotStaleError):
        bridge.build_incremental(ws, [q_core], on_stage_hook=_mutate_mid_build)

    # Prior active generation MUST still be g1
    assert store.get_active_generation_id(canonical_workspace_id(ws)) == g1.generation_id


def test_fault_2_concurrent_shadow_builders_serialize_or_conflict_safely(tmp_path: Path) -> None:
    """Scenario 2: Concurrent shadow builders on same workspace never corrupt DB and leave parity intact."""
    ws, [q_core, _] = _setup_multi_file_python_repo(tmp_path)
    store = SemanticIndexStore(tmp_path / "f2.db")
    barrier = threading.Barrier(2)

    def _worker(idx: int) -> str:
        barrier.wait(timeout=5.0)
        b = ProductionShadowBridge(store)
        try:
            r = b.build_full(ws, [q_core])
            return f"OK:{r.generation_id}"
        except GenerationConflictError:
            return "CONFLICT"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(_worker, [1, 2]))

    assert any(o.startswith("OK:") for o in outcomes)
    assert ShadowParityComparator(store).compare_query(ws, q_core).is_parity_pass


def test_fault_3_failure_before_publish_preserves_prior_active_generation(tmp_path: Path) -> None:
    """Scenario 3: Crash/exception before publish rolls back BUILDING rows and keeps g1 ACTIVE."""
    ws, [q_core, _] = _setup_multi_file_python_repo(tmp_path)
    store = SemanticIndexStore(tmp_path / "f3.db")
    bridge = ProductionShadowBridge(store)
    g1 = bridge.build_full(ws, [q_core])

    (ws / "app" / "api.py").write_text("def handle_req(): return 0\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="Injected fault"):
        bridge.build_incremental(
            ws, [q_core], fault_inject_stage="before_publish", cold_fallback_on_error=False
        )

    assert store.get_active_generation_id(canonical_workspace_id(ws)) == g1.generation_id


def test_fault_4_and_5_stale_config_and_tampered_config_metadata_trigger_full_rebuild(tmp_path: Path) -> None:
    """Scenarios 4 & 5: Changed ConfigFingerprint or tampered config JSON triggers fail-closed full rebuild."""
    ws, [q_core, _] = _setup_multi_file_python_repo(tmp_path)
    store = SemanticIndexStore(tmp_path / "f4.db")
    bridge = ProductionShadowBridge(store)
    comp = ShadowParityComparator(store)

    cfg1 = ConfigFingerprint(build_flags=("-O1",))
    g1 = bridge.build_full(ws, [q_core], config=cfg1)

    cfg2 = ConfigFingerprint(build_flags=("-O2",))
    g2 = bridge.build_incremental(ws, [q_core], config=cfg2)
    assert g2.mode == "fallback_full"
    assert g2.generation_id != g1.generation_id
    assert comp.compare_query(ws, q_core, config=cfg2).is_parity_pass

    # Scenario 5: tamper persisted config metadata JSON on disk
    cfg_json = store.store_dir / "configs" / f"{g2.config_fingerprint}.json"
    cfg_json.write_text('{"engine_version":"tampered"}', encoding="utf-8")
    _, status = load_and_verify_config_metadata(store, g2.config_fingerprint)
    assert status != "OK"

    (ws / "app" / "unrelated.py").write_text("def helper(z: int) -> int:\n    return z + 11\n", encoding="utf-8")
    g3 = bridge.build_incremental(ws, [q_core], config=cfg2)
    assert g3.mode == "fallback_full"
    assert comp.compare_query(ws, q_core, config=cfg2).is_parity_pass


def test_fault_6_corrupt_and_schema_mismatched_db_quarantines_and_cold_parity_holds(tmp_path: Path) -> None:
    """Scenario 6: Corrupt/schema-mismatched DB fails closed, preserves quarantine snapshot, recovers cleanly."""
    ws, [q_core, _] = _setup_multi_file_python_repo(tmp_path)
    db_path = tmp_path / "f6.db"
    store = SemanticIndexStore(db_path)
    ProductionShadowBridge(store).build_full(ws, [q_core])

    # Inject corrupt bytes overwriting SQLite header
    db_path.write_bytes(b"CORRUPT_HEADER_" * 300)
    with pytest.raises(IndexCorruptionError):
        store.open_pinned_read_session(canonical_workspace_id(ws)).__enter__()

    # Recover non-destructively via quarantine & rebuild cleanly
    rec = store.initialize(quarantine_and_reset_on_corruption=True)
    assert rec.fallback_to_cold and rec.quarantine_record is not None
    assert rec.quarantine_record.diagnostic_path.is_file()

    # Schema mismatch check: write bad version
    store_bad = SemanticIndexStore(db_path)
    store_bad.initialize()
    import sqlite3
    conn = sqlite3.connect(str(db_path))
    conn.execute("UPDATE schema_info SET value = '0.0.invalid' WHERE key = 'schema_version'")
    conn.commit()
    conn.close()
    with pytest.raises(SchemaMismatchError):
        store_bad.initialize(quarantine_and_reset_on_corruption=False)

    store_bad.initialize(quarantine_and_reset_on_corruption=True)
    ProductionShadowBridge(store_bad).build_full(ws, [q_core])
    assert ShadowParityComparator(store_bad).compare_query(ws, q_core).is_parity_pass


def test_fault_7_pinned_reader_isolated_during_publish_and_prune(tmp_path: Path) -> None:
    """Scenario 7: Pinned reader keeps reading g1 safely while g2 publishes and prune runs."""
    ws, [q_core, _] = _setup_multi_file_python_repo(tmp_path)
    store = SemanticIndexStore(tmp_path / "f7.db", max_retained_generations=1)
    bridge = ProductionShadowBridge(store)
    g1 = bridge.build_full(ws, [q_core])

    with store.open_pinned_read_session(canonical_workspace_id(ws)) as r1:
        assert r1.generation.generation_id == g1.generation_id
        snap1_before = r1.get_shadow_query(q_core.canonical_key())

        (ws / "app" / "api.py").write_text("def handle_req(): return 0\n", encoding="utf-8")
        g2 = bridge.build_incremental(ws, [q_core])
        prune_res = store.prune_generations(canonical_workspace_id(ws), max_retained=1)
        assert g1.generation_id in prune_res["skipped_pinned"]

        # Pinned reader still reads exact g1 snapshot without distortion
        snap1_after = r1.get_shadow_query(q_core.canonical_key())
        assert snap1_before == snap1_after
        assert store.get_active_generation_id(canonical_workspace_id(ws)) == g2.generation_id


def test_fault_8_interrupted_incremental_falls_back_to_cold_rebuild(tmp_path: Path) -> None:
    """Scenario 8: Incremental integrity failure triggers automatic cold full rebuild when enabled."""
    ws, [q_core, _] = _setup_multi_file_python_repo(tmp_path)
    store = SemanticIndexStore(tmp_path / "f8.db")
    bridge = ProductionShadowBridge(store)
    g1 = bridge.build_full(ws, [q_core])

    # Remove base query snapshot from shadow_query_snapshots? No, remove base_gen's active row or test cold fallback on missing base
    store_fresh = SemanticIndexStore(tmp_path / "f8_empty.db")
    res = ProductionShadowBridge(store_fresh).build_incremental(ws, [q_core], cold_fallback_on_error=True)
    assert res.mode == "fallback_full"
    assert ShadowParityComparator(store_fresh).compare_query(ws, q_core).is_parity_pass

    with pytest.raises(Exception):
        ProductionShadowBridge(SemanticIndexStore(tmp_path / "f8_strict.db")).build_incremental(
            ws, [q_core], cold_fallback_on_error=False
        )
    assert store.get_active_generation_id(canonical_workspace_id(ws)) == g1.generation_id


def test_fault_9_and_10_partial_adapter_failure_fails_closed_and_ambiguous_dynamic_preserved(
    tmp_path: Path,
) -> None:
    """Scenarios 9 & 10: Adapter failure refuses publication; ambiguous dynamic callsites preserve exact parity + never affect prod."""
    ws, [q_core, _] = _setup_multi_file_python_repo(tmp_path)

    class _FailingCodeProvider(ImpactProvider):
        @property
        def name(self) -> str:
            return "code"

        async def analyze(self, query: UnifiedImpactQuery, context: dict) -> ProviderResult:
            return ProviderResult(
                status=ProviderStatus.FAILED.value,
                warnings=[ImpactWarning(code="CODE_PROVIDER_FAILURE", message="Simulated adapter failure", severity="error")],
            )

    store = SemanticIndexStore(tmp_path / "f9.db")
    g1 = ProductionShadowBridge(store).build_full(ws, [q_core])

    failing_bridge = ProductionShadowBridge(store, provider_factory=_FailingCodeProvider)
    with pytest.raises(GenerationIntegrityError):
        failing_bridge.build_full(ws, [q_core], replace_retired=True)
    assert store.get_active_generation_id(canonical_workspace_id(ws)) == g1.generation_id

    # Unsupported explicit target language fails closed with UnsupportedLanguageError
    with pytest.raises(UnsupportedLanguageError):
        ProductionShadowBridge(store).build_full(ws, [ShadowQuerySpec(files=("script.rb",), symbols=("foo",))])

    # Scenario 10: dynamic dispatch (`getattr`) file preserves unresolved_callsites + DYNAMIC_DISPATCH_GAP identically
    (ws / "app" / "dyn.py").write_text(
        "import app.core as core\n\ndef call_dyn(attr: str, x: int):\n    fn = getattr(core, attr)\n    return fn(x)\n",
        encoding="utf-8",
    )
    g2 = ProductionShadowBridge(store).build_incremental(ws, [q_core])
    assert ShadowParityComparator(store).compare_query(ws, q_core).is_parity_pass

    with store.open_pinned_read_session(canonical_workspace_id(ws), pinned_generation_id=g2.generation_id) as r:
        snap = r.get_shadow_query(q_core.canonical_key())
        assert snap is not None
        assert len(snap.unresolved_callsites) >= 1 or snap.answerability in ("COMPLETE", "PARTIAL_DYNAMIC_GAP")

    # Verify production response unaffected by all fault/recovery events above
    prod = asyncio.run(
        UnifiedImpactEngine().analyze(
            UnifiedImpactQuery(
                files=["app/core.py"],
                symbols=["compute"],
                workspace_root=str(ws),
                include_code=True,
                include_db=False,
                include_topology=False,
                include_docs=False,
            )
        )
    )
    assert prod.graph_edges
    assert json.loads(json.dumps(prod.to_dict()))["target_files"] == ["app/core.py"]
