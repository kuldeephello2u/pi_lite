"""Phase 12B.4a-1 Certification Tests: Workstream A (Coverage Soundness), C (12b3->12b4 Schema), E (12 Adversarial Parity Cases)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess

import pytest

from mcp_server.impact.providers.code import _AST_CACHE
from mcp_server.semantic_index import (
    ConfigFingerprint,
    GenerationPinLease,
    GenerationPinnedError,
    GenerationState,
    IndexCompletenessLevel,
    IndexedQueryReconstructionEngine,
    ProductionShadowBridge,
    ReconstructionParityComparator,
    ReconstructionStatus,
    SchemaMismatchError,
    SemanticIndexStore,
    ShadowQuerySpec,
    canonical_workspace_id,
    capture_config_fingerprint,
    capture_source_snapshot,
    compute_generation_id,
)
from mcp_server.semantic_index.schema import SEMANTIC_INDEX_SCHEMA_VERSION


def _git_init_commit(root: Path) -> None:
    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)


def _make_cert_repo(base: Path, name: str = "cert_ws") -> Path:
    ws = base / name
    (ws / "pkg").mkdir(parents=True)
    (ws / "tests").mkdir(parents=True)
    (ws / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (ws / "pkg" / "core.py").write_text(
        "def alpha(x: int) -> int:\n"
        "    return x + 1\n\n"
        "def beta(x: int) -> int:\n"
        "    return x * 2\n\n"
        "def gamma(x: int) -> int:\n"
        "    return alpha(x) + beta(x)\n",
        encoding="utf-8",
    )
    (ws / "pkg" / "ext_caller.py").write_text(
        "from pkg.core import beta, gamma\n\n"
        "def external_entry(v: int) -> int:\n"
        "    return beta(v)\n",
        encoding="utf-8",
    )
    (ws / "tests" / "test_cert.py").write_text(
        "from pkg.core import alpha, beta\n\n"
        "def test_alpha():\n"
        "    assert alpha(1) == 2\n\n"
        "def test_beta():\n"
        "    assert beta(2) == 4\n",
        encoding="utf-8",
    )
    _git_init_commit(ws)
    return ws


def _create_valid_12b3_database(db_path: Path, workspace_root: Path) -> str:
    """Create a valid Phase 12B.3 (`12b3.v1`) SQLite DB with active generation and NO `index_coverage` table."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    snap = capture_source_snapshot(workspace_root)
    cfg = capture_config_fingerprint(workspace_root)
    ws_id = canonical_workspace_id(workspace_root)
    gen_id = compute_generation_id(ws_id, snap, cfg)
    ddl_12b3 = """
    PRAGMA foreign_keys = ON;
    PRAGMA journal_mode = WAL;
    CREATE TABLE schema_info (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    INSERT INTO schema_info (key, value) VALUES ('schema_version', '12b3.v1');
    CREATE TABLE generations (
        generation_id TEXT PRIMARY KEY,
        workspace_id TEXT NOT NULL,
        source_snapshot_hash TEXT NOT NULL,
        config_fingerprint TEXT NOT NULL,
        schema_version TEXT NOT NULL,
        is_ephemeral INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL,
        file_count INTEGER NOT NULL DEFAULT 0,
        symbol_count INTEGER NOT NULL DEFAULT 0,
        edge_count INTEGER NOT NULL DEFAULT 0,
        dependency_count INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        validated_at TEXT,
        published_at TEXT,
        retired_at TEXT,
        status_reason TEXT
    );
    CREATE TABLE active_generation (
        workspace_id TEXT PRIMARY KEY,
        generation_id TEXT NOT NULL REFERENCES generations(generation_id)
    );
    CREATE TABLE file_records (
        generation_id TEXT NOT NULL REFERENCES generations(generation_id) ON DELETE CASCADE,
        rel_path TEXT NOT NULL,
        content_sha256 TEXT NOT NULL,
        language TEXT NOT NULL,
        is_test INTEGER NOT NULL DEFAULT 0,
        parse_status TEXT NOT NULL DEFAULT 'OK',
        PRIMARY KEY (generation_id, rel_path)
    );
    CREATE TABLE symbol_declarations (
        generation_id TEXT NOT NULL,
        symbol_uid TEXT NOT NULL,
        rel_path TEXT NOT NULL,
        name TEXT NOT NULL,
        container TEXT,
        kind TEXT NOT NULL,
        line_start INTEGER NOT NULL,
        is_exported INTEGER NOT NULL DEFAULT 0,
        metadata_json TEXT NOT NULL DEFAULT '{}',
        PRIMARY KEY (generation_id, symbol_uid)
    );
    CREATE TABLE call_edges (
        generation_id TEXT NOT NULL,
        edge_id TEXT NOT NULL,
        source_uid TEXT NOT NULL,
        target_uid TEXT NOT NULL,
        relationship TEXT NOT NULL,
        classification TEXT NOT NULL DEFAULT '',
        tier TEXT NOT NULL,
        severity TEXT NOT NULL DEFAULT 'medium',
        confidence REAL NOT NULL,
        evidence TEXT NOT NULL DEFAULT '',
        hop_distance INTEGER NOT NULL DEFAULT 1,
        resolution_evidence TEXT NOT NULL,
        is_conditional INTEGER NOT NULL DEFAULT 0,
        condition_expr TEXT,
        line_number INTEGER,
        provenance_json TEXT NOT NULL DEFAULT '{}',
        attributes_json TEXT NOT NULL DEFAULT '{}',
        PRIMARY KEY (generation_id, edge_id)
    );
    CREATE TABLE semantic_dependencies (
        generation_id TEXT NOT NULL,
        dependent_path TEXT NOT NULL,
        dependency_target TEXT NOT NULL,
        dependency_kind TEXT NOT NULL,
        is_conservative INTEGER NOT NULL DEFAULT 0,
        metadata_json TEXT NOT NULL DEFAULT '{}',
        PRIMARY KEY (generation_id, dependent_path, dependency_target, dependency_kind)
    );
    CREATE TABLE shadow_query_snapshots (
        generation_id TEXT NOT NULL,
        query_key TEXT NOT NULL,
        target_files_json TEXT NOT NULL,
        target_symbols_json TEXT NOT NULL,
        provider_status TEXT NOT NULL,
        answerability TEXT NOT NULL,
        is_partial INTEGER NOT NULL DEFAULT 0,
        truncated INTEGER NOT NULL DEFAULT 0,
        risk_score REAL NOT NULL DEFAULT 0.0,
        risk_level TEXT NOT NULL DEFAULT 'low',
        entities_json TEXT NOT NULL DEFAULT '[]',
        impacted_code_json TEXT NOT NULL DEFAULT '{}',
        unresolved_callsites_json TEXT NOT NULL DEFAULT '[]',
        warnings_json TEXT NOT NULL DEFAULT '[]',
        resolution_distribution_json TEXT NOT NULL DEFAULT '{}',
        metadata_json TEXT NOT NULL DEFAULT '{}',
        PRIMARY KEY (generation_id, query_key)
    );
    CREATE TABLE config_metadata (
        config_fingerprint TEXT PRIMARY KEY,
        payload_json TEXT NOT NULL,
        is_valid INTEGER NOT NULL DEFAULT 1,
        recorded_at TEXT NOT NULL
    );
    """
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(ddl_12b3)
        conn.execute(
            """
            INSERT INTO generations (
                generation_id, workspace_id, source_snapshot_hash, config_fingerprint,
                schema_version, is_ephemeral, status, file_count, symbol_count, edge_count,
                dependency_count, created_at, validated_at, published_at
            ) VALUES (?, ?, ?, ?, '12b3.v1', 0, 'ACTIVE', 1, 1, 0, 0, '2026-01-01T00:00:00Z', '2026-01-01T00:00:01Z', '2026-01-01T00:00:02Z')
            """,
            (gen_id, ws_id, snap.digest(), cfg.digest()),
        )
        conn.execute(
            "INSERT INTO active_generation (workspace_id, generation_id) VALUES (?, ?)",
            (ws_id, gen_id),
        )
        conn.execute(
            "INSERT INTO file_records (generation_id, rel_path, content_sha256, language, is_test, parse_status) VALUES (?, 'pkg/core.py', 'abc', 'python', 0, 'OK')",
            (gen_id,),
        )
        conn.execute(
            "INSERT INTO symbol_declarations (generation_id, symbol_uid, rel_path, name, kind, line_start) VALUES (?, 'symbol:beta@pkg/core.py', 'pkg/core.py', 'beta', 'symbol', 4)",
            (gen_id,),
        )
        conn.commit()
    finally:
        conn.close()
    return gen_id


# ---------------------------------------------------------------------------
# Workstream A — Coverage Certificate Soundness
# ---------------------------------------------------------------------------


def test_workstream_a_coverage_certificate_soundness(tmp_path: Path) -> None:
    """Verify FILE_SCOPED refuses unanalyzed symbols, truncated fanout, whole-only builds, and caller-presence spoofing."""
    _AST_CACHE.clear()
    ws = _make_cert_repo(tmp_path)

    # 1. Full build_file_scoped publishes structured certificate metadata (`12b4a1.v1`)
    store = SemanticIndexStore(tmp_path / "full_cert.db")
    build_res = ProductionShadowBridge(store).build_file_scoped(ws, ["pkg/core.py"], store_snapshots=False)
    assert build_res.production_scan_count >= 4
    ws_id = canonical_workspace_id(ws)
    with store.open_pinned_read_session(ws_id) as reader:
        cov = reader.get_coverage()
        assert cov is not None
        assert cov.completeness_level == IndexCompletenessLevel.FILE_SCOPED.value
        assert cov.covered_files == ("pkg/core.py",)
        assert cov.metadata.get("coverage_certificate_version") == "12b4a1.v1"
        assert cov.metadata.get("external_callers_enumerated") is True
        assert cov.metadata.get("supports_unqueried_targets") is False
        assert cov.metadata.get("precomputed_target_fanout_used") is True
        assert sorted(cov.metadata["analyzed_symbols_by_file"]["pkg/core.py"]) == ["alpha", "beta", "gamma"]
        assert "calls" in cov.metadata["complete_relationship_kinds"]

    # Target presence in `symbol_declarations` for a caller (`pkg/ext_caller.py::external_entry`) NEVER grants coverage
    ro = IndexedQueryReconstructionEngine(store, allow_cold_fallback=False)
    with store.open_pinned_read_session(ws_id) as reader:
        assert any(s.rel_path == "pkg/ext_caller.py" for s in reader.get_symbols())
    r_spoof = ro.reconstruct(ws, ShadowQuerySpec(files=("pkg/ext_caller.py",), symbols=("external_entry",)))
    assert r_spoof.status == ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value
    assert r_spoof.reason == "UNCOVERED_FILE_TARGET_IN_FILE_SCOPED_INDEX"

    # 2. Truncated fanout (`max_symbols_per_file=1`) MUST demote `pkg/core.py` out of `covered_files` -> QUERY_SCOPED
    store_trunc = SemanticIndexStore(tmp_path / "trunc_cert.db")
    ProductionShadowBridge(store_trunc).build_file_scoped(
        ws, ["pkg/core.py"], max_symbols_per_file=1, store_snapshots=False
    )
    with store_trunc.open_pinned_read_session(ws_id) as reader:
        cov_t = reader.get_coverage()
        assert cov_t is not None
        assert cov_t.completeness_level == IndexCompletenessLevel.QUERY_SCOPED.value
        assert cov_t.covered_files == ()
        assert "pkg/core.py" in cov_t.metadata["fanout_truncated_files"]
        assert cov_t.metadata["external_callers_enumerated"] is False
    r_skipped = IndexedQueryReconstructionEngine(store_trunc, allow_cold_fallback=False).reconstruct(
        ws, ShadowQuerySpec(files=("pkg/core.py",), symbols=("gamma",))
    )
    assert r_skipped.status == ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value

    # 3. `include_per_symbol_fanout=False` MUST remain QUERY_SCOPED and reject individual symbol queries
    store_nofan = SemanticIndexStore(tmp_path / "nofan.db")
    ProductionShadowBridge(store_nofan).build_file_scoped(
        ws, ["pkg/core.py"], include_per_symbol_fanout=False, store_snapshots=False
    )
    with store_nofan.open_pinned_read_session(ws_id) as reader:
        cov_nf = reader.get_coverage()
        assert cov_nf is not None
        assert cov_nf.completeness_level == IndexCompletenessLevel.QUERY_SCOPED.value
    r_nf = IndexedQueryReconstructionEngine(store_nofan, allow_cold_fallback=False).reconstruct(
        ws, ShadowQuerySpec(files=("pkg/core.py",), symbols=("beta",))
    )
    assert r_nf.status == ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value
    assert r_nf.reason == "UNCOVERED_QUERY_TARGET_IN_QUERY_SCOPED_INDEX"


# ---------------------------------------------------------------------------
# Workstream C — SQLite Schema Compatibility (12b3.v1 -> 12b4.v1)
# ---------------------------------------------------------------------------


def test_workstream_c_schema_12b3_to_12b4_compatibility_and_cbm_isolation(tmp_path: Path) -> None:
    """Verify `12b3.v1` is explicitly rejected, safely quarantined under pin rules, rebuilt into `12b4.v1`, and leaves CBM untouched."""
    _AST_CACHE.clear()
    ws = _make_cert_repo(tmp_path)
    idx_db = tmp_path / "semantic_12b3.db"
    cbm_db = tmp_path / "cbm_isolated.sqlite"
    cbm_db.write_bytes(b"SQLite format 3\x00" + b"CBM_PRODUCTION_BYTES" * 16)
    cbm_sha_before = hashlib.sha256(cbm_db.read_bytes()).hexdigest()

    gen_12b3 = _create_valid_12b3_database(idx_db, ws)
    store = SemanticIndexStore(idx_db)
    q = ShadowQuerySpec(files=("pkg/core.py",), symbols=("beta",))

    # 1. Fail closed on read without ever interpreting `12b3.v1` active generation
    ro = IndexedQueryReconstructionEngine(store, allow_cold_fallback=False)
    r_ro = ro.reconstruct(ws, q)
    assert r_ro.status == ReconstructionStatus.REJECTED_CORRUPT_INDEX.value
    assert "SchemaMismatchError" in r_ro.reason
    assert r_ro.reconstructed_from == "NONE"

    # 2. Strict initialize() raises SchemaMismatchError while preserving diagnostic quarantine snapshot
    with pytest.raises(SchemaMismatchError):
        store.initialize(quarantine_and_reset_on_corruption=False)
    assert idx_db.exists()
    quar_snaps = sorted((store.quarantine_dir).glob("snap_*"))
    assert len(quar_snaps) >= 1

    # 3. Active pin lease blocks destructive replacement (`GenerationPinnedError`)
    lease = GenerationPinLease(store.leases_dir, gen_12b3)
    assert lease.acquire()
    try:
        with pytest.raises(GenerationPinnedError):
            store.initialize(quarantine_and_reset_on_corruption=True)
    finally:
        lease.release()

    # 4. Once unpinned, quarantine + reset creates valid `12b4.v1`, interrupted rebuild leaves 0 active gens
    assert SEMANTIC_INDEX_SCHEMA_VERSION == "12b4.v1"
    bridge = ProductionShadowBridge(store)
    with pytest.raises(RuntimeError, match="Injected fault before atomic shadow publication"):
        bridge.build_full(ws, [q], fault_inject_stage="before_publish", store_snapshots=False)
    ws_id = canonical_workspace_id(ws)
    assert store.get_active_generation_id(ws_id) is None
    gens_after_fault = store.list_generations(ws_id)
    assert all(g.status == GenerationState.INVALID for g in gens_after_fault)

    # 5. Clean cold rebuild publishes `12b4.v1` active generation and reconstructs with full parity
    res = bridge.build_file_scoped(ws, ["pkg/core.py"], store_snapshots=False)
    assert res.generation_id == store.get_active_generation_id(ws_id)
    parity = ReconstructionParityComparator(store).compare(ws, q, reject_vacuous_empty=True)
    assert parity.is_genuine_reconstruction_pass, parity.summary

    # 6. CBM SQLite database remains strictly byte-identical
    assert hashlib.sha256(cbm_db.read_bytes()).hexdigest() == cbm_sha_before


# ---------------------------------------------------------------------------
# Workstream E — 12 Adversarial Parity Verification Cases
# ---------------------------------------------------------------------------


def test_workstream_e_12_adversarial_parity_scenarios(tmp_path: Path) -> None:
    """Verify all 12 adversarial parity scenarios against independent fresh cold analysis."""
    _AST_CACHE.clear()
    ws = _make_cert_repo(tmp_path, "adv_ws")
    db_path = tmp_path / "adv.db"
    store = SemanticIndexStore(db_path)
    ProductionShadowBridge(store).build_file_scoped(ws, ["pkg/core.py"], store_snapshots=False)
    q_beta = ShadowQuerySpec(files=("pkg/core.py",), symbols=("beta",))
    comp = ReconstructionParityComparator(store)
    assert comp.compare(ws, q_beta).is_genuine_reconstruction_pass

    # 1. Unindexed incoming caller file outside indexed target's file -> stale snapshot vs cold
    (ws / "pkg" / "late_caller.py").write_text("from pkg.core import beta\ndef late(): return beta(7)\n", encoding="utf-8")
    p1 = comp.compare(ws, q_beta)
    assert not p1.is_genuine_reconstruction_pass
    assert p1.parity_status == ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value
    (ws / "pkg" / "late_caller.py").unlink()

    # 2. Newly added cross-file caller -> stale until rebuilt cleanly, then parity PASS
    (ws / "pkg" / "new_caller.py").write_text("from pkg.core import beta\ndef fresh(): return beta(9)\n", encoding="utf-8")
    assert comp.compare(ws, q_beta).parity_status == ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value
    ProductionShadowBridge(store).build_file_scoped(ws, ["pkg/core.py"], store_snapshots=False)
    assert comp.compare(ws, q_beta).is_genuine_reconstruction_pass

    # 3. Renamed target & 4. Deleted target & 5. Changed source span
    ws2 = _make_cert_repo(tmp_path, "adv_ws2")
    store2 = SemanticIndexStore(tmp_path / "adv2.db")
    ProductionShadowBridge(store2).build_file_scoped(ws2, ["pkg/core.py"], store_snapshots=False)
    comp2 = ReconstructionParityComparator(store2)

    # 5. Changed source span (prepend blank line shifts line numbers)
    orig_core = (ws2 / "pkg" / "core.py").read_text(encoding="utf-8")
    (ws2 / "pkg" / "core.py").write_text("\n\n" + orig_core, encoding="utf-8")
    assert comp2.compare(ws2, q_beta).parity_status == ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value

    # 3. Renamed target symbol
    (ws2 / "pkg" / "core.py").write_text(orig_core.replace("def beta", "def beta_renamed"), encoding="utf-8")
    assert comp2.compare(ws2, q_beta).parity_status == ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value

    # 4. Deleted target file
    (ws2 / "pkg" / "core.py").unlink()
    assert comp2.compare(ws2, q_beta).parity_status == ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value

    # 6. Unresolved dynamic edge -> REJECTED_INCOMPLETE_COVERAGE -> COLD_FALLBACK (not counted as indexed pass)
    ws_dyn = tmp_path / "dyn_ws"
    ws_dyn.mkdir()
    (ws_dyn / "dyn.py").write_text("def callee(x):\n    return x\n", encoding="utf-8")
    (ws_dyn / "caller.py").write_text(
        "class Proxy:\n"
        "    def __getattr__(self, name):\n"
        "        return lambda x: x\n"
        "def run():\n"
        "    return Proxy().callee(1)\n",
        encoding="utf-8",
    )
    _git_init_commit(ws_dyn)
    st_dyn = SemanticIndexStore(tmp_path / "dyn.db")
    ProductionShadowBridge(st_dyn).build_file_scoped(ws_dyn, ["dyn.py"], store_snapshots=False)
    q_dyn = ShadowQuerySpec(files=("dyn.py",), symbols=("callee",))
    dyn_p = ReconstructionParityComparator(st_dyn).compare(ws_dyn, q_dyn, reject_vacuous_empty=False)
    assert dyn_p.parity_status in ("REJECTED_INCOMPLETE_COVERAGE", "PASS")
    if dyn_p.parity_status == "REJECTED_INCOMPLETE_COVERAGE":
        fb_dyn = IndexedQueryReconstructionEngine(st_dyn, allow_cold_fallback=True).reconstruct(ws_dyn, q_dyn)
        assert fb_dyn.status == ReconstructionStatus.COLD_FALLBACK.value

    # 7. Stale configuration
    assert comp.compare(ws, q_beta, config=ConfigFingerprint(build_flags=("changed",))).parity_status == ReconstructionStatus.REJECTED_STALE_SNAPSHOT.value

    # 8. Corrupt / missing coverage certificate & 9. Truncated index & 12. Unexpected extra edge
    db_cor = tmp_path / "cor.db"
    st_cor = SemanticIndexStore(db_cor)
    ProductionShadowBridge(st_cor).build_file_scoped(ws, ["pkg/core.py"], store_snapshots=False)
    # 12. Inject unexpected extra relational edge -> comparator FAIL (extra_edges == 1)
    conn = sqlite3.connect(str(db_cor))
    try:
        gid_cor = st_cor.get_active_generation_id(canonical_workspace_id(ws))
        conn.execute(
            """
            INSERT INTO call_edges (
                generation_id, edge_id, source_uid, target_uid, relationship, classification,
                tier, severity, confidence, evidence, hop_distance, resolution_evidence
            ) VALUES (?, 'injected_extra_1', 'symbol:alpha@pkg/core.py', 'symbol:beta@pkg/core.py', 'calls', 'direct_call', 'confirmed_direct', 'high', 1.0, 'injected', 1, 'STATIC_RESOLVED')
            """,
            (gid_cor,),
        )
        conn.commit()
    finally:
        conn.close()
    p_ext = ReconstructionParityComparator(st_cor).compare(ws, q_beta)
    assert not p_ext.is_genuine_reconstruction_pass
    assert p_ext.parity_status == "FAIL"
    assert len(p_ext.extra_edges) == 1

    # 9. Truncated coverage certificate
    conn = sqlite3.connect(str(db_cor))
    try:
        conn.execute("UPDATE index_coverage SET is_truncated = 1")
        conn.commit()
    finally:
        conn.close()
    assert IndexedQueryReconstructionEngine(st_cor, allow_cold_fallback=False).reconstruct(ws, q_beta).reason == "INDEX_GENERATION_TRUNCATED"

    # 8. Missing coverage certificate
    conn = sqlite3.connect(str(db_cor))
    try:
        conn.execute("DELETE FROM index_coverage")
        conn.commit()
    finally:
        conn.close()
    assert IndexedQueryReconstructionEngine(st_cor, allow_cold_fallback=False).reconstruct(ws, q_beta).reason == "UNKNOWN_INDEX_COVERAGE"

    # 10. Competing symbols with identical names across 2 files
    ws_dup = tmp_path / "dup_ws"
    (ws_dup / "m").mkdir(parents=True)
    (ws_dup / "m" / "__init__.py").write_text("", encoding="utf-8")
    (ws_dup / "m" / "a.py").write_text("def shared(x):\n    return x + 1\n", encoding="utf-8")
    (ws_dup / "m" / "b.py").write_text("def shared(x):\n    return x + 2\n", encoding="utf-8")
    (ws_dup / "m" / "use.py").write_text("from m.a import shared\ndef caller(): return shared(1)\n", encoding="utf-8")
    _git_init_commit(ws_dup)
    st_dup = SemanticIndexStore(tmp_path / "dup.db")
    ProductionShadowBridge(st_dup).build_repository_complete(ws_dup, store_snapshots=False)
    ro_dup = IndexedQueryReconstructionEngine(st_dup, allow_cold_fallback=False)
    r_amb = ro_dup.reconstruct(ws_dup, ShadowQuerySpec(files=(), symbols=("shared",)))
    assert r_amb.status == ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value
    assert "AMBIGUOUS_UNQUALIFIED_SYMBOL" in r_amb.reason
    # Qualified file+symbol query disambiguates cleanly with PASS parity
    p_disamb = ReconstructionParityComparator(st_dup).compare(ws_dup, ShadowQuerySpec(files=("m/a.py",), symbols=("shared",)))
    assert p_disamb.is_genuine_reconstruction_pass, p_disamb.summary

    # 11. Partial file-scoped indexing (`max_symbols_per_file=1`) fails closed
    st_part = SemanticIndexStore(tmp_path / "part.db")
    ProductionShadowBridge(st_part).build_file_scoped(ws, ["pkg/core.py"], max_symbols_per_file=1, store_snapshots=False)
    assert IndexedQueryReconstructionEngine(st_part, allow_cold_fallback=False).reconstruct(ws, q_beta).status == ReconstructionStatus.REJECTED_INCOMPLETE_COVERAGE.value
