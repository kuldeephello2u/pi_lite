"""Phase 12B.3a Audit Tests: Parity Independence, Negative Controls, Schema Compatibility (12b1.v1 -> 12b3.v1) & CBM Isolation."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import pytest

from mcp_server.impact.providers.code import _AST_CACHE
from mcp_server.semantic_index import (
    GenerationPinLease,
    GenerationPinnedError,
    GenerationState,
    ProductionShadowBridge,
    SchemaMismatchError,
    SemanticIndexStore,
    ShadowParityComparator,
    ShadowQuerySpec,
    canonical_workspace_id,
)
from mcp_server.semantic_index.schema import SEMANTIC_INDEX_SCHEMA_VERSION


def _git_init_commit(root: Path) -> None:
    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)


def _make_python_workspace(base: Path) -> tuple[Path, ShadowQuerySpec]:
    ws = base / "ws_audit"
    (ws / "app").mkdir(parents=True)
    (ws / "tests").mkdir(parents=True)
    (ws / "app" / "__init__.py").write_text("", encoding="utf-8")
    (ws / "app" / "core.py").write_text("def compute(x: int) -> int:\n    return x * 2\n", encoding="utf-8")
    (ws / "app" / "caller.py").write_text(
        "from app.core import compute\ndef handle(v: int) -> int:\n    return compute(v)\n",
        encoding="utf-8",
    )
    (ws / "tests" / "test_core.py").write_text(
        "from app.core import compute\ndef test_compute():\n    assert compute(3) == 6\n",
        encoding="utf-8",
    )
    _git_init_commit(ws)
    return ws, ShadowQuerySpec(files=("app/core.py",), symbols=("compute",))


def _create_legacy_12b1_database(db_path: Path, workspace_root: Path) -> str:
    """Create an exact legacy Phase 12B.1/12B.2 SQLite database (`schema_version='12b1.v1'`, no `shadow_query_snapshots`)."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    ws_id = canonical_workspace_id(workspace_root)
    gen_id = "legacy_gen_" + hashlib.sha256(ws_id.encode("utf-8")).hexdigest()[:32]
    legacy_ddl = """
    PRAGMA foreign_keys = ON;
    PRAGMA journal_mode = WAL;
    CREATE TABLE schema_info (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    INSERT INTO schema_info (key, value) VALUES ('schema_version', '12b1.v1');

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
        generation_id TEXT NOT NULL REFERENCES generations(generation_id),
        source_snapshot_hash TEXT NOT NULL,
        config_fingerprint TEXT NOT NULL,
        published_at TEXT NOT NULL
    );
    CREATE TABLE file_records (
        generation_id TEXT NOT NULL REFERENCES generations(generation_id) ON DELETE CASCADE,
        rel_path TEXT NOT NULL,
        content_sha256 TEXT NOT NULL,
        language TEXT NOT NULL,
        is_test INTEGER NOT NULL DEFAULT 0,
        parse_status TEXT NOT NULL,
        PRIMARY KEY (generation_id, rel_path)
    );
    CREATE TABLE symbol_declarations (
        generation_id TEXT NOT NULL,
        symbol_uid TEXT NOT NULL,
        rel_path TEXT NOT NULL,
        name TEXT NOT NULL,
        container TEXT,
        kind TEXT NOT NULL,
        line_start INTEGER NOT NULL DEFAULT 1,
        is_exported INTEGER NOT NULL DEFAULT 0,
        metadata_json TEXT NOT NULL DEFAULT '{}',
        PRIMARY KEY (generation_id, symbol_uid),
        FOREIGN KEY (generation_id, rel_path) REFERENCES file_records(generation_id, rel_path) ON DELETE CASCADE
    );
    CREATE TABLE call_edges (
        generation_id TEXT NOT NULL REFERENCES generations(generation_id) ON DELETE CASCADE,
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
        resolution_evidence TEXT NOT NULL DEFAULT 'STATIC_RESOLVED',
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
        PRIMARY KEY (generation_id, dependent_path, dependency_target, dependency_kind),
        FOREIGN KEY (generation_id, dependent_path) REFERENCES file_records(generation_id, rel_path) ON DELETE CASCADE
    );
    """
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(legacy_ddl)
        conn.execute(
            """
            INSERT INTO generations (
                generation_id, workspace_id, source_snapshot_hash, config_fingerprint, schema_version,
                is_ephemeral, status, file_count, symbol_count, edge_count, dependency_count,
                created_at, validated_at, published_at, status_reason
            ) VALUES (?, ?, 'legacy_src', 'legacy_cfg', '12b1.v1', 0, 'ACTIVE', 1, 1, 0, 0,
                      '2026-11-10T00:00:00Z', '2026-11-10T00:00:01Z', '2026-11-10T00:00:02Z', 'LEGACY_ACTIVE')
            """,
            (gen_id, ws_id),
        )
        conn.execute(
            "INSERT INTO active_generation (workspace_id, generation_id, source_snapshot_hash, config_fingerprint, published_at) "
            "VALUES (?, ?, 'legacy_src', 'legacy_cfg', '2026-11-10T00:00:02Z')",
            (ws_id, gen_id),
        )
        conn.execute(
            "INSERT INTO file_records (generation_id, rel_path, content_sha256, language, is_test, parse_status) "
            "VALUES (?, 'app/core.py', 'abc', 'python', 0, 'OK')",
            (gen_id,),
        )
        conn.execute(
            "INSERT INTO symbol_declarations (generation_id, symbol_uid, rel_path, name, container, kind, line_start, is_exported, metadata_json) "
            "VALUES (?, 'symbol:compute@app/core.py', 'app/core.py', 'compute', NULL, 'symbol', 1, 1, '{}')",
            (gen_id,),
        )
        conn.commit()
    finally:
        conn.close()
    return gen_id


# ---------------------------------------------------------------------------
# Workstream A — Parity Independence & Negative Controls
# ---------------------------------------------------------------------------


def test_wsa_1_symbol_declarations_corruption_detected_even_when_snapshot_intact(tmp_path: Path) -> None:
    """Saved shadow_query_snapshots CANNOT conceal altered or deleted symbol_declarations rows."""
    ws, q = _make_python_workspace(tmp_path)
    db_path = tmp_path / "wsa1.db"
    store = SemanticIndexStore(db_path)
    res = ProductionShadowBridge(store).build_full(ws, [q])
    comp = ShadowParityComparator(store)

    _AST_CACHE.clear()
    assert comp.compare_query(ws, q).is_parity_pass

    # 1. Corrupt metadata_json tier & confidence in symbol_declarations WITHOUT touching shadow_query_snapshots
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "UPDATE symbol_declarations SET line_start = 999, kind = 'corrupt_kind' WHERE generation_id = ? AND rel_path = 'app/core.py'",
            (res.generation_id,),
        )
        conn.commit()
    finally:
        conn.close()

    rep_mut = comp.compare_query(ws, q)
    assert not rep_mut.is_parity_pass
    assert any(m.startswith("symbol_declarations:") for m in rep_mut.symbol_mismatches)

    # 2. Delete a symbol_declarations row while leaving shadow_query_snapshots.entities_json untouched
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute(
            "DELETE FROM symbol_declarations WHERE generation_id = ? AND rel_path = 'app/caller.py'",
            (res.generation_id,),
        )
        conn.commit()
    finally:
        conn.close()

    rep_del = comp.compare_query(ws, q)
    assert not rep_del.is_parity_pass
    assert any(m.startswith("symbol_declarations:") for m in rep_del.missing_symbols)


def test_wsa_2_call_edges_and_unreferenced_edge_detected_when_snapshot_intact(tmp_path: Path) -> None:
    """Saved shadow_query_snapshots CANNOT hide corrupted, missing, or unreferenced call_edges rows."""
    ws, q = _make_python_workspace(tmp_path)
    db_path = tmp_path / "wsa2.db"
    store = SemanticIndexStore(db_path)
    res = ProductionShadowBridge(store).build_full(ws, [q])
    comp = ShadowParityComparator(store)
    assert comp.compare_query(ws, q).is_parity_pass

    # Insert an unreferenced edge row tagged with this query's key in provenance_json without touching snapshot edge_ids
    conn = sqlite3.connect(str(db_path))
    try:
        prov = json.dumps({"query_keys": [q.canonical_key()], "tier": "confirmed_direct"})
        conn.execute(
            """
            INSERT INTO call_edges (
                generation_id, edge_id, source_uid, target_uid, relationship,
                classification, tier, severity, confidence, evidence, hop_distance,
                resolution_evidence, is_conditional, condition_expr, line_number,
                provenance_json, attributes_json
            ) VALUES (?, 'rogue_edge_001', 'symbol:fake@app/caller.py', 'symbol:compute@app/core.py',
                      'calls', 'direct_call', 'confirmed_direct', 'high', 1.0, 'fake', 1,
                      'STATIC_RESOLVED', 0, NULL, 12, ?, '{}')
            """,
            (res.generation_id, prov),
        )
        conn.commit()
    finally:
        conn.close()

    rep_extra = comp.compare_query(ws, q)
    assert not rep_extra.is_parity_pass
    assert any("call_edges_unreferenced_by_snapshot:" in e for e in rep_extra.extra_edges)


def test_wsa_3_file_records_and_snapshot_corruption_detected_independently(tmp_path: Path) -> None:
    """Corrupting file_records OR shadow_query_snapshots triggers explicit parity failure."""
    ws, q = _make_python_workspace(tmp_path)
    db_path = tmp_path / "wsa3.db"
    store = SemanticIndexStore(db_path)
    res = ProductionShadowBridge(store).build_full(ws, [q])
    comp = ShadowParityComparator(store)

    # Corrupt file_records hash without changing shadow_query_snapshots
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "UPDATE file_records SET content_sha256 = '0000bad', language = 'ruby' WHERE generation_id = ? AND rel_path = 'app/core.py'",
            (res.generation_id,),
        )
        conn.commit()
    finally:
        conn.close()

    rep_file = comp.compare_query(ws, q)
    assert not rep_file.is_parity_pass
    assert any("app/core.py" in d for d in rep_file.file_mismatches)

    # Restore clean generation and corrupt ONLY shadow_query_snapshots.impacted_code_json
    db_path2 = tmp_path / "wsa3b.db"
    store2 = SemanticIndexStore(db_path2)
    res2 = ProductionShadowBridge(store2).build_full(ws, [q])
    conn2 = sqlite3.connect(str(db_path2))
    try:
        conn2.execute(
            "UPDATE shadow_query_snapshots SET impacted_code_json = ? WHERE generation_id = ?",
            (json.dumps({"symbols_analyzed": [], "direct_callers": [], "tests_affected": [], "heuristic_candidates": [], "invariant_tests": []}), res2.generation_id),
        )
        conn2.commit()
    finally:
        conn2.close()

    rep_snap = ShadowParityComparator(store2).compare_query(ws, q)
    assert not rep_snap.is_parity_pass
    assert len(rep_snap.impacted_code_diffs) > 0


# ---------------------------------------------------------------------------
# Workstream B — Schema Version Compatibility (12b1.v1 -> 12b3.v1) & CBM Isolation
# ---------------------------------------------------------------------------


def test_wsb_1_and_2_legacy_12b1_schema_rejected_quarantined_and_safely_rebuilt_with_cbm_isolated(
    tmp_path: Path,
) -> None:
    """Valid Phase 12B.1/12B.2 (`12b1.v1`) DB is rejected with diagnostic evidence, quarantined, and rebuilt cleanly."""
    ws, q = _make_python_workspace(tmp_path)
    legacy_db = tmp_path / "index" / "semantic.db"
    legacy_gen_id = _create_legacy_12b1_database(legacy_db, ws)

    # Create sibling mock CBM SQLite database to prove zero mutation/cross-contamination
    cbm_db = tmp_path / "cbm" / "workspace_cbm.db"
    cbm_db.parent.mkdir(parents=True)
    cbm_conn = sqlite3.connect(str(cbm_db))
    cbm_conn.execute("CREATE TABLE nodes (id TEXT PRIMARY KEY, name TEXT);")
    cbm_conn.execute("INSERT INTO nodes VALUES ('n1', 'keep_untouched');")
    cbm_conn.commit()
    cbm_conn.close()
    cbm_sha_before = hashlib.sha256(cbm_db.read_bytes()).hexdigest()

    store = SemanticIndexStore(legacy_db)

    # 1. Strict initialization rejects `12b1.v1` and preserves observed_schema_version in quarantine diagnostic
    with pytest.raises(SchemaMismatchError, match="12b1.v1"):
        store.initialize(quarantine_and_reset_on_corruption=False)

    diag_files = sorted(store.quarantine_dir.glob("diag_*.json"))
    assert len(diag_files) >= 1
    diag_payload = json.loads(diag_files[-1].read_text(encoding="utf-8"))
    assert diag_payload["observed_schema_version"] == "12b1.v1"
    assert diag_payload["expected_schema_version"] == SEMANTIC_INDEX_SCHEMA_VERSION

    # 2. Opening a pinned reader on `12b1.v1` fails closed and never interprets old layout silently
    with pytest.raises(SchemaMismatchError):
        with store.open_pinned_read_session(canonical_workspace_id(ws)):
            pass

    # 3. While an active pin lease holds the legacy generation, destructive reset is blocked (GenerationPinnedError)
    lease = GenerationPinLease(store.leases_dir, legacy_gen_id)
    with lease:
        with pytest.raises(GenerationPinnedError):
            store.initialize(quarantine_and_reset_on_corruption=True)

    # 4. Once unpinned, ProductionShadowBridge quarantines `12b1.v1`, initializes `12b3.v1`, and executes cold rebuild
    bridge = ProductionShadowBridge(store)
    upgrade_res = bridge.build_incremental(ws, [q])
    assert upgrade_res.mode == "fallback_full"
    assert upgrade_res.reason == "SCHEMA_VERSION_MISMATCH_COLD_REBUILD"

    # Verify quarantined binary snapshot of legacy DB is preserved non-destructively
    snaps = list(store.quarantine_dir.glob("snap_*"))
    assert len(snaps) >= 1
    assert any((s / "semantic.db").is_file() for s in snaps)

    # Verify parity passes under upgraded `12b3.v1` store and CBM SQLite file remained byte-identical
    assert ShadowParityComparator(store).compare_query(ws, q).is_parity_pass
    assert hashlib.sha256(cbm_db.read_bytes()).hexdigest() == cbm_sha_before


def test_wsb_3_interrupted_legacy_rebuild_recovers_cleanly_without_partial_publication(tmp_path: Path) -> None:
    """Interrupting post-quarantine rebuild before publish exposes zero partial generations and recovers cleanly."""
    ws, q = _make_python_workspace(tmp_path)
    legacy_db = tmp_path / "interrupted_upgrade.db"
    _create_legacy_12b1_database(legacy_db, ws)
    store = SemanticIndexStore(legacy_db)
    bridge = ProductionShadowBridge(store)

    with pytest.raises(RuntimeError, match="Injected fault before atomic shadow publication"):
        bridge.build_full(ws, [q], fault_inject_stage="before_publish")

    # Legacy DB was preserved in quarantine; fresh `12b3.v1` DB has ZERO active generation
    assert any((s / "interrupted_upgrade.db").is_file() for s in store.quarantine_dir.glob("snap_*"))
    assert store.get_active_generation_id(canonical_workspace_id(ws)) is None

    # Next initialize recovers any interrupted BUILDING row to INVALID, and subsequent build succeeds cleanly
    rec = store.initialize()
    assert rec.healthy and not rec.fallback_to_cold
    gens = store.list_generations(canonical_workspace_id(ws))
    assert all(g.status != GenerationState.ACTIVE for g in gens)

    ok_res = bridge.build_full(ws, [q])
    assert store.get_active_generation_id(canonical_workspace_id(ws)) == ok_res.generation_id
    assert ShadowParityComparator(store).compare_query(ws, q).is_parity_pass

