"""Tests for Phase 12C.4: Generation-Safe SCIP Importer, Security, Freshness, Taxonomy, and Reconciliation."""
from __future__ import annotations

from pathlib import Path
import threading
import pytest

from mcp_server.impact.models import UnifiedImpactReport
from mcp_server.semantic_index.errors import (
    GenerationIntegrityError,
    IndexCorruptionError,
    SchemaMismatchError,
    SnapshotStaleError,
)
from mcp_server.semantic_index.fingerprint import capture_source_snapshot
from mcp_server.semantic_index.reconstruction import (
    IndexedReconstructionResult,
    ReconstructionStatus,
)
from mcp_server.semantic_index.scip_codec import (
    ScipDocument,
    ScipIndex,
    ScipMetadata,
    ScipOccurrence,
    ScipRange,
    ScipRelationship,
    ScipSymbolInformation,
    ScipSymbolKind,
    ScipSymbolRole,
    decode_scip_bytes,
    encode_scip_index,
)
from mcp_server.semantic_index.scip_importer import (
    ProvenanceCompleteness,
    SCIP_BRIDGE_SCHEMA_VERSION,
    ScipBridgeStore,
    ScipBundleImporter,
    ScipEdgeRelationship,
    ScipEvidenceEdge,
    ScipQueryResult,
)
from mcp_server.semantic_index.scip_reconciler import (
    ReconciledQueryEngine,
    ReconciliationMode,
    reconcile_evidence,
)
from mcp_server.semantic_index.whole_graph import (
    WholeGraphIndexBuilder,
    WholeGraphIndexStore,
    WholeGraphQueryEngine,
)


def _make_sample_go_workspace(ws: Path) -> bytes:
    """Create a multi-file Go workspace and matching synthetic SCIP protobuf bundle."""
    (ws / "pkg" / "engine").mkdir(parents=True, exist_ok=True)
    (ws / "pkg" / "client").mkdir(parents=True, exist_ok=True)
    (ws / "pkg" / "api").mkdir(parents=True, exist_ok=True)

    (ws / "go.mod").write_text("module example.com/demo\n\ngo 1.21\n", encoding="utf-8")

    engine_src = (
        "package engine\n\n"
        "type Writer interface {\n\tSave(id string) error\n}\n\n"
        "type Store struct{}\n\n"
        "func (s *Store) Save(id string) error {\n\treturn nil\n}\n"
    )
    client_src = (
        "package client\n\n"
        'import "example.com/demo/pkg/engine"\n\n'
        "type Handler struct {\n\tFn func(string) error\n}\n\n"
        "func Run(s *engine.Store) error {\n\treturn s.Save(\"ok\")\n}\n"
    )
    api_src = (
        "package api\n\n"
        'import "example.com/demo/pkg/engine"\n\n'
        "func BuildRef(s *engine.Store) func(string) error {\n\treturn s.Save\n}\n"
    )
    test_src = (
        "package engine\n\n"
        "import \"testing\"\n\n"
        "func TestSave(t *testing.T) {\n\ts := &Store{}\n\t_ = s.Save(\"t\")\n}\n"
    )

    (ws / "pkg" / "engine" / "store.go").write_text(engine_src, encoding="utf-8")
    (ws / "pkg" / "client" / "runner.go").write_text(client_src, encoding="utf-8")
    (ws / "pkg" / "api" / "hooks.go").write_text(api_src, encoding="utf-8")
    (ws / "pkg" / "engine" / "store_test.go").write_text(test_src, encoding="utf-8")

    sym_pkg = "scip-go gomod demo v0 `demo/pkg/engine`/"
    sym_iface = "scip-go gomod demo v0 `demo/pkg/engine`/Writer#"
    sym_iface_save = "scip-go gomod demo v0 `demo/pkg/engine`/Writer#Save()."
    sym_store = "scip-go gomod demo v0 `demo/pkg/engine`/Store#"
    sym_save = "scip-go gomod demo v0 `demo/pkg/engine`/Store#Save()."
    sym_run = "scip-go gomod demo v0 `demo/pkg/client`/Run()."
    sym_build_ref = "scip-go gomod demo v0 `demo/pkg/api`/BuildRef()."
    sym_test_save = "scip-go gomod demo v0 `demo/pkg/engine`/TestSave()."

    idx = ScipIndex(
        metadata=ScipMetadata(
            version=0,
            tool_name="scip-go",
            tool_version="0.2.9",
            project_root=f"file://{ws.resolve()}",
            text_document_encoding=1,
        ),
        documents=(
            ScipDocument(
                relative_path="pkg/engine/store.go",
                language="go",
                text=engine_src,
                has_text=True,
                position_encoding=1,
                symbols=(
                    ScipSymbolInformation(sym_pkg, kind=ScipSymbolKind.PACKAGE),
                    ScipSymbolInformation(sym_iface, kind=ScipSymbolKind.INTERFACE),
                    ScipSymbolInformation(sym_iface_save, kind=ScipSymbolKind.METHOD),
                    ScipSymbolInformation(
                        sym_store,
                        kind=ScipSymbolKind.STRUCT,
                        relationships=(ScipRelationship(sym_iface, is_implementation=True),),
                    ),
                    ScipSymbolInformation(
                        sym_save,
                        kind=ScipSymbolKind.METHOD,
                        relationships=(ScipRelationship(sym_iface_save, is_implementation=True, is_reference=True),),
                    ),
                ),
                occurrences=(
                    ScipOccurrence(sym_iface_save, ScipRange(3, 1, 3, 5), ScipRange(3, 1, 3, 22), ScipSymbolRole.DEFINITION),
                    ScipOccurrence(sym_store, ScipRange(6, 5, 6, 10), ScipRange(6, 0, 6, 19), ScipSymbolRole.DEFINITION),
                    ScipOccurrence(sym_save, ScipRange(8, 16, 8, 20), ScipRange(8, 0, 10, 1), ScipSymbolRole.DEFINITION),
                ),
            ),
            ScipDocument(
                relative_path="pkg/client/runner.go",
                language="go",
                text=client_src,
                has_text=True,
                position_encoding=1,
                symbols=(ScipSymbolInformation(sym_run, kind=ScipSymbolKind.FUNCTION),),
                occurrences=(
                    ScipOccurrence(sym_pkg, ScipRange(2, 7, 2, 37), symbol_roles=ScipSymbolRole.READ_ACCESS),
                    ScipOccurrence(sym_run, ScipRange(8, 5, 8, 8), ScipRange(8, 0, 10, 1), ScipSymbolRole.DEFINITION),
                    ScipOccurrence(sym_store, ScipRange(8, 20, 8, 25), symbol_roles=ScipSymbolRole.READ_ACCESS),
                    ScipOccurrence(sym_save, ScipRange(9, 10, 9, 14), symbol_roles=ScipSymbolRole.READ_ACCESS),
                ),
            ),
            ScipDocument(
                relative_path="pkg/api/hooks.go",
                language="go",
                text=api_src,
                has_text=True,
                position_encoding=1,
                symbols=(ScipSymbolInformation(sym_build_ref, kind=ScipSymbolKind.FUNCTION),),
                occurrences=(
                    ScipOccurrence(sym_pkg, ScipRange(2, 7, 2, 37), symbol_roles=ScipSymbolRole.IMPORT),
                    ScipOccurrence(sym_build_ref, ScipRange(4, 5, 4, 13), ScipRange(4, 0, 6, 1), ScipSymbolRole.DEFINITION),
                    # Passive method value `return s.Save` (no parens -> must NOT become `calls`)
                    ScipOccurrence(sym_save, ScipRange(5, 10, 5, 14), symbol_roles=ScipSymbolRole.READ_ACCESS),
                ),
            ),
            ScipDocument(
                relative_path="pkg/engine/store_test.go",
                language="go",
                text=test_src,
                has_text=True,
                position_encoding=1,
                symbols=(ScipSymbolInformation(sym_test_save, kind=ScipSymbolKind.FUNCTION),),
                occurrences=(
                    ScipOccurrence(sym_test_save, ScipRange(4, 5, 4, 13), ScipRange(4, 0, 7, 1), ScipSymbolRole.DEFINITION | ScipSymbolRole.TEST),
                    ScipOccurrence(sym_store, ScipRange(5, 7, 5, 12), symbol_roles=ScipSymbolRole.READ_ACCESS),
                    ScipOccurrence(sym_save, ScipRange(6, 7, 6, 11), symbol_roles=ScipSymbolRole.READ_ACCESS | ScipSymbolRole.TEST),
                ),
            ),
        ),
    )
    return encode_scip_index(idx)


def test_codec_roundtrip_and_corruption_guards() -> None:
    raw = encode_scip_index(
        ScipIndex(
            metadata=ScipMetadata(version=0, tool_name="scip-go", tool_version="0.2.9", project_root="file:///tmp/ws"),
            documents=(
                ScipDocument(
                    relative_path="main.go",
                    language="go",
                    occurrences=(ScipOccurrence("pkg/Foo().", ScipRange(1, 2, 1, 5), ScipRange(1, 0, 3, 1), 1),),
                ),
            ),
        )
    )
    decoded = decode_scip_bytes(raw)
    assert decoded.metadata is not None
    assert decoded.metadata.tool_name == "scip-go"
    assert decoded.documents[0].occurrences[0].range == ScipRange(1, 2, 1, 5)
    assert decoded.documents[0].occurrences[0].enclosing_range == ScipRange(1, 0, 3, 1)

    with pytest.raises(IndexCorruptionError):
        decode_scip_bytes(b"")
    with pytest.raises(IndexCorruptionError):
        decode_scip_bytes(b"\xff\xff\xff\x7f\x00not_protobuf")

    bad_proto = encode_scip_index(ScipIndex(metadata=ScipMetadata(version=99, tool_name="x")))
    with pytest.raises(SchemaMismatchError):
        decode_scip_bytes(bad_proto)


def test_importer_taxonomy_security_quarantine_and_determinism(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    raw = _make_sample_go_workspace(ws)

    # 1. Legitimate Go build cache + valid workspace docs import cleanly and deterministically
    idx_with_cache = decode_scip_bytes(raw)
    cache_doc = ScipDocument(
        relative_path="../../../home/user/.cache/go-build/00/00abcdef-d",
        language="go",
    )
    node_mod_doc = ScipDocument(relative_path="node_modules/pkg/index.ts", language="typescript")
    raw_with_cache = encode_scip_index(
        ScipIndex(
            metadata=idx_with_cache.metadata,
            documents=idx_with_cache.documents + (cache_doc, node_mod_doc),
        )
    )

    st1 = ScipBridgeStore(tmp_path / "b1.db")
    st2 = ScipBridgeStore(tmp_path / "b2.db")
    m1 = ScipBundleImporter(st1).import_scip_bytes(ws, raw_with_cache)
    m2 = ScipBundleImporter(st2).import_scip_bytes(ws, raw_with_cache)
    assert m1.generation_id == m2.generation_id
    assert m1.indexed_docs_count == 4
    assert m1.skipped_external_docs_count == 2
    assert m1.provenance_completeness == ProvenanceCompleteness.COMPLETE.value

    skipped = st1.list_skipped_external_docs(m1.generation_id)
    assert {s["category"] for s in skipped} == {"EXTERNAL_BUILD_CACHE", "EXTERNAL_DEPENDENCY"}

    q = st1.query_target(ws, ["pkg/engine/store.go"], ["Save"])
    assert q.status == "OK"
    edges_by_file = {(e.src_rel_path, e.relationship) for e in q.edges}
    assert ("pkg/client/runner.go", ScipEdgeRelationship.CALLS.value) in edges_by_file
    assert ("pkg/engine/store_test.go", ScipEdgeRelationship.COVERS_TEST.value) in edges_by_file
    # Passive reference in pkg/api/hooks.go must NEVER be promoted to calls
    assert ("pkg/api/hooks.go", ScipEdgeRelationship.REFERENCES_SYMBOL.value) in edges_by_file
    assert ("pkg/api/hooks.go", ScipEdgeRelationship.CALLS.value) not in edges_by_file
    assert ("pkg/client/runner.go", ScipEdgeRelationship.EXPOSES_PACKAGE.value) in edges_by_file
    # Type references on Store struct are kept explicitly as references_type and never promoted to calls
    q_store = st1.query_target(ws, ["pkg/engine/store.go"], ["Store"])
    store_edges = {(e.src_rel_path, e.relationship) for e in q_store.edges}
    assert ("pkg/client/runner.go", ScipEdgeRelationship.REFERENCES_TYPE.value) in store_edges
    assert ("pkg/client/runner.go", ScipEdgeRelationship.CALLS.value) not in store_edges


@pytest.mark.parametrize(
    "bad_rel_path",
    [
        "../outside.go",
        "pkg/../../etc/passwd",
        "pkg/\x00evil.go",
        "\\\\server\\share\\file.go",
        "/etc/passwd",
    ],
)
def test_importer_rejects_path_traversal_and_malformed_paths(tmp_path: Path, bad_rel_path: str) -> None:
    ws = tmp_path / "ws"
    raw = _make_sample_go_workspace(ws)
    idx = decode_scip_bytes(raw)
    bad_idx = ScipIndex(
        metadata=idx.metadata,
        documents=idx.documents + (ScipDocument(relative_path=bad_rel_path, language="go"),),
    )
    st = ScipBridgeStore(tmp_path / "sec.db")
    with pytest.raises(GenerationIntegrityError):
        ScipBundleImporter(st).import_scip_bytes(ws, encode_scip_index(bad_idx))


def test_importer_rejects_symlink_escape(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    outside = tmp_path / "outside_secret.go"
    outside.write_text("package secret\n", encoding="utf-8")
    raw = _make_sample_go_workspace(ws)
    (ws / "pkg" / "evil_link.go").symlink_to(outside)

    idx = decode_scip_bytes(raw)
    bad_idx = ScipIndex(
        metadata=idx.metadata,
        documents=idx.documents + (ScipDocument(relative_path="pkg/evil_link.go", language="go"),),
    )
    st = ScipBridgeStore(tmp_path / "sym.db")
    with pytest.raises(GenerationIntegrityError):
        ScipBundleImporter(st).import_scip_bytes(ws, encode_scip_index(bad_idx))


def test_freshness_provenance_atomic_activation_and_pinned_readers(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    raw = _make_sample_go_workspace(ws)
    st = ScipBridgeStore(tmp_path / "gen.db")
    imp = ScipBundleImporter(st)

    # Initial valid active generation
    m1 = imp.import_scip_bytes(ws, raw)
    assert st.get_active_generation_id(m1.workspace_id) == m1.generation_id

    # Stale doc.text mismatch fails closed
    idx = decode_scip_bytes(raw)
    stale_docs = tuple(
        ScipDocument(
            relative_path=d.relative_path,
            occurrences=d.occurrences,
            symbols=d.symbols,
            language=d.language,
            text=(d.text + "\n// tampered") if d.relative_path == "pkg/client/runner.go" else d.text,
            has_text=d.has_text,
            position_encoding=d.position_encoding,
        )
        for d in idx.documents
    )
    with pytest.raises(SnapshotStaleError):
        imp.import_scip_bytes(ws, encode_scip_index(ScipIndex(metadata=idx.metadata, documents=stale_docs)))
    assert st.get_active_generation_id(m1.workspace_id) == m1.generation_id

    # Partial provenance without doc.text allowed in default mode, fails closed under strict mode
    no_text_docs = tuple(
        ScipDocument(relative_path=d.relative_path, occurrences=d.occurrences, symbols=d.symbols, language=d.language)
        for d in idx.documents
    )
    no_text_raw = encode_scip_index(ScipIndex(metadata=idx.metadata, documents=no_text_docs))
    with pytest.raises(GenerationIntegrityError):
        imp.import_scip_bytes(ws, no_text_raw, require_complete_provenance=True)
    m_partial = imp.import_scip_bytes(ws, no_text_raw)
    assert m_partial.provenance_completeness == ProvenanceCompleteness.PARTIAL_NO_DOC_TEXT.value

    # Atomic fault before commit preserves active generation
    # Restore m1 active first
    imp.import_scip_bytes(ws, raw)
    with pytest.raises(RuntimeError, match="FAULT_INJECTED_BEFORE_COMMIT"):
        imp.import_scip_bytes(ws, no_text_raw, fault_inject_stage="before_commit")
    assert st.get_active_generation_id(m1.workspace_id) == m1.generation_id

    # Pinned reader stays on m1 while concurrent writer activates m_partial
    pinned_seen: list[str] = []
    ready_ev = threading.Event()
    proceed_ev = threading.Event()

    def _reader() -> None:
        with st.open_pinned_read_session(m1.workspace_id) as (conn, gen_id):
            pinned_seen.append(gen_id)
            ready_ev.set()
            proceed_ev.wait(timeout=5.0)
            row = conn.execute("SELECT state FROM scip_generations WHERE generation_id = ?", (gen_id,)).fetchone()
            pinned_seen.append(str(row[0]))
            cur_act = conn.execute(
                "SELECT generation_id FROM active_scip_generation WHERE workspace_id = ?", (m1.workspace_id,)
            ).fetchone()
            pinned_seen.append(str(cur_act[0]))

    t = threading.Thread(target=_reader, daemon=True)
    t.start()
    assert ready_ev.wait(timeout=5.0)
    snap_now = capture_source_snapshot(ws, allow_non_git_walk=True)
    m_partial_att = imp.import_scip_bytes(ws, no_text_raw, expected_snapshot=snap_now)
    proceed_ev.set()
    t.join(timeout=5.0)
    # Pinned WAL snapshot must still see m1 as active with state ACTIVE inside its transaction!
    assert pinned_seen == [m1.generation_id, "ACTIVE", m1.generation_id]
    assert st.get_active_generation_id(m1.workspace_id) == m_partial_att.generation_id

    # Live source file edit triggers REJECTED_STALE on query_target
    (ws / "pkg" / "client" / "runner.go").write_text(
        (ws / "pkg" / "client" / "runner.go").read_text(encoding="utf-8") + "\n// live edit\n",
        encoding="utf-8",
    )
    stale_q = st.query_target(ws, ["pkg/engine/store.go"], ["Save"], verify_freshness=True)
    assert stale_q.status == "REJECTED_STALE"


def test_reconciler_five_states_conflicts_dynamic_and_native_fallback(tmp_path: Path) -> None:
    # Build synthetic native vs SCIP results testing all 5 reconciliation states simultaneously
    rep = UnifiedImpactReport(
        target_files=["pkg/target.go"],
        target_symbols=["Save"],
        impacted_code={
            "direct_callers": [],
            "heuristic_candidates": ["pkg/dyn.go::ReflectSave heuristic_reflection"],
        },
        graph_edges=[
            # 1. Corroborated direct call
            {
                "source": "Run@pkg/agreed.go",
                "target": "Save@pkg/target.go",
                "relationship": "calls",
                "classification": "callsite",
                "confidence": 0.9,
            },
            # 2. Pi Lite only import
            {
                "source": "file:pkg/native_only.go",
                "target": "pkg/target.go",
                "relationship": "exposes_package",
                "classification": "importer",
                "confidence": 0.85,
            },
            # 3. Conflict: Pi Lite thinks HookFn is direct call; SCIP says passive reference
            {
                "source": "HookFn@pkg/conflict.go",
                "target": "Save@pkg/target.go",
                "relationship": "calls",
                "classification": "callsite",
                "confidence": 0.78,
            },
            # 5. Unresolved / dynamic candidate must stay in unresolved_or_dynamic
            {
                "source": "ReflectSave@pkg/dyn.go",
                "target": "Save@pkg/target.go",
                "relationship": "connects_to",
                "classification": "reflection_call_candidate",
                "confidence": 0.5,
            },
        ],
    )
    pi_res = IndexedReconstructionResult(
        status=ReconstructionStatus.RECONSTRUCTED.value,
        reason="OK",
        reconstructed_from="WHOLE_GRAPH_RELATIONAL",
        completeness_level="REPOSITORY_COMPLETE",
        fallback_executed=False,
        report=rep,
    )
    scip_res = ScipQueryResult(
        status="OK",
        reason="OK",
        provider_name="scip-go",
        provider_version="0.2.9",
        provenance_completeness=ProvenanceCompleteness.COMPLETE.value,
        is_authoritative=True,
        edges=(
            ScipEvidenceEdge(
                edge_id="e1",
                src_rel_path="pkg/agreed.go",
                src_symbol="demo/pkg/agreed/Run().",
                dst_symbol="demo/pkg/target/Save().",
                dst_rel_path="pkg/target.go",
                dst_name="Save",
                relationship=ScipEdgeRelationship.CALLS.value,
                raw_kind="scip_direct_call",
                confidence=0.98,
                start_line=10,
                start_char=4,
                end_line=10,
                end_char=8,
                is_test=False,
            ),
            # 4. SCIP only callsite
            ScipEvidenceEdge(
                edge_id="e2",
                src_rel_path="pkg/scip_only.go",
                src_symbol="demo/pkg/scip/Extra().",
                dst_symbol="demo/pkg/target/Save().",
                dst_rel_path="pkg/target.go",
                dst_name="Save",
                relationship=ScipEdgeRelationship.CALLS.value,
                raw_kind="scip_direct_call",
                confidence=0.98,
                start_line=12,
                start_char=2,
                end_line=12,
                end_char=6,
                is_test=False,
            ),
            # Conflict counterpart on HookFn
            ScipEvidenceEdge(
                edge_id="e3",
                src_rel_path="pkg/conflict.go",
                src_symbol="demo/pkg/conflict/HookFn().",
                dst_symbol="demo/pkg/target/Save().",
                dst_rel_path="pkg/target.go",
                dst_name="Save",
                relationship=ScipEdgeRelationship.REFERENCES_SYMBOL.value,
                raw_kind="scip_passive_callable_reference",
                confidence=0.97,
                start_line=8,
                start_char=10,
                end_line=8,
                end_char=14,
                is_test=False,
            ),
            # Uncertain/dynamic candidate must never be promoted
            ScipEvidenceEdge(
                edge_id="e4",
                src_rel_path="pkg/dyn.go",
                src_symbol="demo/pkg/dyn/ReflectSave().",
                dst_symbol="demo/pkg/target/Save().",
                dst_rel_path="pkg/target.go",
                dst_name="Save",
                relationship=ScipEdgeRelationship.REFERENCES_SYMBOL.value,
                raw_kind="scip_ambiguous_candidate",
                confidence=0.45,
                start_line=20,
                start_char=1,
                end_line=20,
                end_char=5,
                is_test=False,
            ),
        ),
    )

    rec = reconcile_evidence(pi_res, scip_res, target_files=["pkg/target.go"], target_symbols=["Save"])
    assert rec.mode == ReconciliationMode.HYBRID_RECONCILED.value
    assert [c.src_rel_path for c in rec.corroborated] == ["pkg/agreed.go"]
    assert [r.src_rel_path for r in rec.pi_lite_only] == ["pkg/native_only.go"]
    assert [r.src_rel_path for r in rec.scip_only] == ["pkg/scip_only.go"]
    assert len(rec.conflicts) == 1
    assert rec.conflicts[0].resolution_policy == "EXPLICIT_REVIEW_REQUIRED_NO_SILENT_OVERWRITE"
    assert rec.conflicts[0].pi_lite_record.category == "direct_call"
    assert rec.conflicts[0].scip_record.category == "symbol_reference"
    assert {d.src_rel_path for d in rec.unresolved_or_dynamic} == {"pkg/dyn.go"}

    # Missing SCIP fallback on real WholeGraph workspace
    ws = tmp_path / "ws_fb"
    _make_sample_go_workspace(ws)
    wg_store = WholeGraphIndexStore(tmp_path / "wg_fb.db")
    WholeGraphIndexBuilder(wg_store).build_full(ws, "go")
    missing_scip = ScipBridgeStore(tmp_path / "missing_scip.db")
    fb = ReconciledQueryEngine(WholeGraphQueryEngine(wg_store), missing_scip).query(ws, ["pkg/engine/store.go"], ["Save"])
    assert fb.mode == ReconciliationMode.NATIVE_ONLY_SCIP_UNAVAILABLE.value
    assert len(fb.pi_lite_only) > 0


def test_project_root_and_invalid_range_validation(tmp_path: Path) -> None:
    ws = tmp_path / "ws_pr"
    raw = _make_sample_go_workspace(ws)
    idx = decode_scip_bytes(raw)

    # Project root mismatch must fail closed
    wrong_root = encode_scip_index(
        ScipIndex(
            metadata=ScipMetadata(version=0, tool_name="scip-go", tool_version="0.2.9", project_root="file:///nonexistent/other"),
            documents=idx.documents,
        )
    )
    st = ScipBridgeStore(tmp_path / "pr.db")
    with pytest.raises(GenerationIntegrityError, match="SCIP_PROJECT_ROOT_MISMATCH"):
        ScipBundleImporter(st).import_scip_bytes(ws, wrong_root)

    # Missing project_root succeeds cleanly as PARTIAL_MISSING_PROJECT_ROOT unless strict mode required
    no_root = encode_scip_index(
        ScipIndex(
            metadata=ScipMetadata(version=0, tool_name="scip-go", tool_version="0.2.9", project_root=""),
            documents=idx.documents,
        )
    )
    with pytest.raises(GenerationIntegrityError, match="MISSING_SCIP_PROJECT_ROOT"):
        ScipBundleImporter(st).import_scip_bytes(ws, no_root, require_project_root=True)
    m_partial = ScipBundleImporter(st).import_scip_bytes(ws, no_root)
    assert m_partial.provenance_completeness == ProvenanceCompleteness.PARTIAL_MISSING_PROJECT_ROOT.value

    # Negative/inverted range coordinates fail closed at codec decode
    bad_range_bytes = encode_scip_index(
        ScipIndex(
            metadata=ScipMetadata(version=0, tool_name="scip-go", project_root=f"file://{ws.resolve()}"),
            documents=(
                ScipDocument(
                    relative_path="pkg/engine/store.go",
                    occurrences=(ScipOccurrence("pkg/Foo().", ScipRange(-1, 0, 1, 2)),),
                ),
            ),
        )
    )
    with pytest.raises(IndexCorruptionError):
        decode_scip_bytes(bad_range_bytes)
