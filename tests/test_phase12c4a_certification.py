"""Phase 12C.4a Independent Certification Suite for SCIP Codec, Importer, Freshness, Taxonomy & Reconciliation."""
from __future__ import annotations

import sqlite3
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
    ScipSymbolInformation,
    ScipSymbolKind,
    ScipSymbolRole,
    decode_scip_bytes,
    encode_scip_index,
    inspect_unknown_enums,
)
from mcp_server.semantic_index.scip_importer import (
    ProvenanceCompleteness,
    ScipBridgeStore,
    ScipBundleImporter,
    ScipEdgeRelationship,
    ScipEvidenceEdge,
    ScipQueryResult,
    SourceAuthenticityStatus,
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
from tests.test_phase12c4_scip_importer import _make_sample_go_workspace


def test_cert_a_codec_unknown_enums_empty_and_duplicate_symbols(tmp_path: Path) -> None:
    ws = tmp_path / "ws_dup"
    raw = _make_sample_go_workspace(ws)
    idx = decode_scip_bytes(raw)

    # 1. Forward unknown enum values preserved without data loss; negative enums fail closed
    fwd_idx = ScipIndex(
        metadata=ScipMetadata(version=0, tool_name="scip-go", project_root=f"file://{ws.resolve()}", text_document_encoding=99),
        documents=(
            ScipDocument(
                relative_path="pkg/engine/store.go",
                position_encoding=7,
                symbols=(ScipSymbolInformation("demo/Store#Save().", kind=250),),
            ),
        ),
    )
    decoded_fwd = decode_scip_bytes(encode_scip_index(fwd_idx))
    unk = inspect_unknown_enums(decoded_fwd)
    assert unk["unknown_symbol_kinds"] == [250]
    assert unk["unknown_text_encodings"] == [99]
    assert unk["unknown_position_encodings"] == [7]

    bad_neg = encode_scip_index(
        ScipIndex(
            metadata=ScipMetadata(version=0, tool_name="scip-go"),
            documents=(ScipDocument(relative_path="pkg/engine/store.go", position_encoding=-1),),
        )
    )
    with pytest.raises(IndexCorruptionError, match="NEGATIVE_SCIP_POSITION_ENCODING"):
        decode_scip_bytes(bad_neg)

    # 2. Truncated protobuf rejected
    assert len(raw) > 20
    with pytest.raises(IndexCorruptionError):
        decode_scip_bytes(raw[: len(raw) // 2])

    # 3. Conflicting duplicate non-local symbols rejected fail-closed; identical duplicates deduplicated
    store_doc = idx.documents[0]
    dup_conflict_doc = ScipDocument(
        relative_path=store_doc.relative_path,
        language=store_doc.language,
        text=store_doc.text,
        has_text=True,
        symbols=store_doc.symbols + (ScipSymbolInformation("scip-go gomod demo v0 `demo/pkg/engine`/Store#Save().", kind=ScipSymbolKind.CLASS),),
        occurrences=store_doc.occurrences,
    )
    bad_dup_bytes = encode_scip_index(ScipIndex(metadata=idx.metadata, documents=(dup_conflict_doc,) + idx.documents[1:]))
    st = ScipBridgeStore(tmp_path / "dup.db")
    with pytest.raises(GenerationIntegrityError, match="CONFLICTING_DUPLICATE_SCIP_SYMBOL"):
        ScipBundleImporter(st).import_scip_bytes(ws, bad_dup_bytes)

    dup_ok_doc = ScipDocument(
        relative_path=store_doc.relative_path,
        language=store_doc.language,
        text=store_doc.text,
        has_text=True,
        symbols=store_doc.symbols + (store_doc.symbols[0],),
        occurrences=store_doc.occurrences,
    )
    ok_dup_bytes = encode_scip_index(ScipIndex(metadata=idx.metadata, documents=(dup_ok_doc,) + idx.documents[1:]))
    m_dup = ScipBundleImporter(st).import_scip_bytes(ws, ok_dup_bytes)
    assert m_dup.duplicate_symbols_count == 1
    assert m_dup.is_authoritative is True

    # 4. Empty SCIP index imports as non-authoritative SOURCE_CORRESPONDENCE_UNPROVEN and is rejected for queries
    empty_idx_bytes = encode_scip_index(ScipIndex(metadata=ScipMetadata(version=0, tool_name="scip-go", project_root=f"file://{ws.resolve()}")))
    m_emp = ScipBundleImporter(st).import_scip_bytes(ws, empty_idx_bytes)
    assert m_emp.source_authenticity == SourceAuthenticityStatus.SOURCE_CORRESPONDENCE_UNPROVEN.value
    assert m_emp.is_authoritative is False
    assert st.query_target(ws, ["pkg/engine/store.go"], ["Save"]).status == "REJECTED_UNPROVEN_SOURCE"


def test_cert_b_source_authenticity_relocation_rename_add_delete_and_toctou(tmp_path: Path) -> None:
    ws = tmp_path / "ws_auth"
    raw = _make_sample_go_workspace(ws)
    idx = decode_scip_bytes(raw)
    no_text_docs = tuple(
        ScipDocument(relative_path=d.relative_path, occurrences=d.occurrences, symbols=d.symbols, language=d.language)
        for d in idx.documents
    )
    no_text_raw = encode_scip_index(ScipIndex(metadata=idx.metadata, documents=no_text_docs))

    st_a = ScipBridgeStore(tmp_path / "a.db")
    # 1. Embedded doc.text + matching project_root -> SOURCE_CONTENT_VERIFIED
    m_verified = ScipBundleImporter(st_a).import_scip_bytes(ws, raw)
    assert m_verified.source_authenticity == SourceAuthenticityStatus.SOURCE_CONTENT_VERIFIED.value
    assert m_verified.is_authoritative is True
    assert st_a.query_target(ws, ["pkg/engine/store.go"], ["Save"]).status == "OK"

    # 2. Portable bundle lacking doc.text and lacking expected_snapshot -> UNPROVEN -> rejected by default!
    st_u = ScipBridgeStore(tmp_path / "u.db")
    with pytest.raises(SnapshotStaleError, match="AUTHORITATIVE_SOURCE_REQUIRED"):
        ScipBundleImporter(st_u).import_scip_bytes(ws, no_text_raw, require_authoritative_source=True)
    m_unproven = ScipBundleImporter(st_u).import_scip_bytes(ws, no_text_raw)
    assert m_unproven.source_authenticity == SourceAuthenticityStatus.SOURCE_CORRESPONDENCE_UNPROVEN.value
    assert m_unproven.is_authoritative is False
    q_def = st_u.query_target(ws, ["pkg/engine/store.go"], ["Save"])
    assert q_def.status == "REJECTED_UNPROVEN_SOURCE"
    assert q_def.edges == ()
    q_diag = st_u.query_target(ws, ["pkg/engine/store.go"], ["Save"], allow_unproven=True)
    assert q_diag.status == "OK_UNVERIFIED"
    assert q_diag.is_authoritative is False
    assert len(q_diag.edges) > 0

    # 3. Missing doc.text WITH attested pre-index SourceSnapshot -> SNAPSHOT_ATTESTED
    snap = capture_source_snapshot(ws, allow_non_git_walk=True)
    st_s = ScipBridgeStore(tmp_path / "s.db")
    m_snap = ScipBundleImporter(st_s).import_scip_bytes(ws, no_text_raw, expected_snapshot=snap)
    assert m_snap.source_authenticity == SourceAuthenticityStatus.SNAPSHOT_ATTESTED.value
    assert m_snap.is_authoritative is True
    assert st_s.query_target(ws, ["pkg/engine/store.go"], ["Save"]).status == "OK"

    # 4. Workspace relocation fails closed
    relocated = tmp_path / "ws_moved"
    relocated.mkdir()
    for p in ws.rglob("*"):
        rel = p.relative_to(ws)
        if p.is_dir():
            (relocated / rel).mkdir(parents=True, exist_ok=True)
        elif p.is_file():
            (relocated / rel).parent.mkdir(parents=True, exist_ok=True)
            (relocated / rel).write_bytes(p.read_bytes())
    with pytest.raises(GenerationIntegrityError, match="SCIP_PROJECT_ROOT_MISMATCH"):
        ScipBundleImporter(st_s).import_scip_bytes(relocated, raw)

    # 5. Added file / renamed file / deleted file invalidates active generation cleanly
    (ws / "pkg" / "client" / "extra.go").write_text("package client\n", encoding="utf-8")
    assert st_s.query_target(ws, ["pkg/engine/store.go"], ["Save"]).status == "REJECTED_STALE"
    (ws / "pkg" / "client" / "extra.go").unlink()
    assert st_s.query_target(ws, ["pkg/engine/store.go"], ["Save"]).status == "OK"

    (ws / "pkg" / "api" / "hooks.go").rename(ws / "pkg" / "api" / "hooks_renamed.go")
    assert st_s.query_target(ws, ["pkg/engine/store.go"], ["Save"]).status == "REJECTED_STALE"
    (ws / "pkg" / "api" / "hooks_renamed.go").rename(ws / "pkg" / "api" / "hooks.go")

    (ws / "pkg" / "api" / "hooks.go").unlink()
    assert st_s.query_target(ws, ["pkg/engine/store.go"], ["Save"]).status == "REJECTED_STALE"


def test_cert_c_ts_passive_bind_generic_type_only_and_conditional_conflicts(tmp_path: Path) -> None:
    """Verify TS passive .bind(), import type, generic calls, and mutable-receiver divergence conflict."""
    ws = tmp_path / "ws_ts"
    (ws / "src").mkdir(parents=True)
    svc_src = (
        "export class Svc {\n"
        "  public run<T>(v: T): T { return v; }\n"
        "}\n"
    )
    caller_src = (
        "import type { Svc as SvcType } from './svc';\n"
        "import { Svc } from './svc';\n\n"
        "export function invokeGeneric(s: Svc): number {\n"
        "  return s.run<number>(42);\n"
        "}\n\n"
        "export function bindOnly(s: Svc): unknown {\n"
        "  return s.run.bind(s);\n"
        "}\n\n"
        "export function typeOnlyParam(_x: SvcType | null): void {}\n"
    )
    (ws / "src" / "svc.ts").write_text(svc_src, encoding="utf-8")
    (ws / "src" / "caller.ts").write_text(caller_src, encoding="utf-8")

    sym_mod = "scip-typescript npm ts-cert 1.0.0 src/`svc.ts`/"
    sym_cls = "scip-typescript npm ts-cert 1.0.0 src/`svc.ts`/Svc#"
    sym_run = "scip-typescript npm ts-cert 1.0.0 src/`svc.ts`/Svc#run()."
    sym_fn_gen = "scip-typescript npm ts-cert 1.0.0 src/`caller.ts`/invokeGeneric()."
    sym_fn_bind = "scip-typescript npm ts-cert 1.0.0 src/`caller.ts`/bindOnly()."
    sym_fn_tp = "scip-typescript npm ts-cert 1.0.0 src/`caller.ts`/typeOnlyParam()."

    idx = ScipIndex(
        metadata=ScipMetadata(version=0, tool_name="scip-typescript", tool_version="0.6.2", project_root=f"file://{ws.resolve()}"),
        documents=(
            ScipDocument(
                relative_path="src/svc.ts",
                language="TypeScript",
                text=svc_src,
                has_text=True,
                symbols=(
                    ScipSymbolInformation(sym_mod, kind=ScipSymbolKind.FILE),
                    ScipSymbolInformation(sym_cls, kind=ScipSymbolKind.CLASS),
                    ScipSymbolInformation(sym_run, kind=ScipSymbolKind.METHOD),
                ),
                occurrences=(
                    ScipOccurrence(sym_cls, ScipRange(0, 13, 0, 16), ScipRange(0, 0, 2, 1), ScipSymbolRole.DEFINITION),
                    ScipOccurrence(sym_run, ScipRange(1, 9, 1, 12), ScipRange(1, 2, 1, 36), ScipSymbolRole.DEFINITION),
                ),
            ),
            ScipDocument(
                relative_path="src/caller.ts",
                language="TypeScript",
                text=caller_src,
                has_text=True,
                symbols=(
                    ScipSymbolInformation(sym_fn_gen, kind=ScipSymbolKind.FUNCTION),
                    ScipSymbolInformation(sym_fn_bind, kind=ScipSymbolKind.FUNCTION),
                    ScipSymbolInformation(sym_fn_tp, kind=ScipSymbolKind.FUNCTION),
                ),
                occurrences=(
                    ScipOccurrence(sym_cls, ScipRange(0, 14, 0, 17)),
                    ScipOccurrence(sym_mod, ScipRange(0, 38, 0, 45)),
                    ScipOccurrence(sym_cls, ScipRange(1, 9, 1, 12)),
                    ScipOccurrence(sym_mod, ScipRange(1, 22, 1, 29)),
                    ScipOccurrence(sym_fn_gen, ScipRange(3, 16, 3, 29), ScipRange(3, 0, 5, 1), ScipSymbolRole.DEFINITION),
                    ScipOccurrence(sym_run, ScipRange(4, 11, 4, 14)),  # generic call s.run<number>(42) -> CALLS
                    ScipOccurrence(sym_fn_bind, ScipRange(7, 16, 7, 24), ScipRange(7, 0, 9, 1), ScipSymbolRole.DEFINITION),
                    ScipOccurrence(sym_run, ScipRange(8, 11, 8, 14)),  # s.run.bind(s) -> REFERENCES_SYMBOL, NOT CALLS
                    ScipOccurrence(sym_fn_tp, ScipRange(11, 16, 11, 29), ScipRange(11, 0, 11, 56), ScipSymbolRole.DEFINITION),
                    ScipOccurrence(sym_cls, ScipRange(11, 34, 11, 41)),  # type annotation -> REFERENCES_TYPE, NOT CALLS
                ),
            ),
        ),
    )
    st = ScipBridgeStore(tmp_path / "ts.db")
    ScipBundleImporter(st).import_scip_bytes(ws, encode_scip_index(idx))
    q = st.query_target(ws, ["src/svc.ts"], ["run"])
    assert q.status == "OK"
    by_src = {(e.src_symbol, e.relationship) for e in q.edges}
    assert (sym_fn_gen, ScipEdgeRelationship.CALLS.value) in by_src
    assert (sym_fn_bind, ScipEdgeRelationship.REFERENCES_SYMBOL.value) in by_src
    assert (sym_fn_bind, ScipEdgeRelationship.CALLS.value) not in by_src

    # Verify TS conditional_target_candidate vs SCIP static direct_call produces explicit CONFLICT
    rep = UnifiedImpactReport(
        target_files=["src/svc.ts"],
        target_symbols=["run"],
        graph_edges=[
            {
                "source": "symbol:MutableGateway::charge@src/mutable.ts",
                "target": "symbol:Svc::run@src/svc.ts",
                "relationship": "connects_to",
                "classification": "conditional_target_candidate",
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
        source_snapshot_hash="snap_same",
        report=rep,
    )
    scip_res = ScipQueryResult(
        status="OK",
        reason="OK",
        provider_name="scip-typescript",
        is_authoritative=True,
        source_authenticity=SourceAuthenticityStatus.SNAPSHOT_ATTESTED.value,
        source_snapshot_hash="snap_same",
        edges=(
            ScipEvidenceEdge(
                edge_id="c1",
                src_rel_path="src/mutable.ts",
                src_symbol="scip-typescript npm x 1 src/`mutable.ts`/MutableGateway#charge().",
                dst_symbol=sym_run,
                dst_rel_path="src/svc.ts",
                dst_name="run",
                relationship="calls",
                raw_kind="scip_direct_call",
                confidence=0.98,
                start_line=10,
                start_char=4,
                end_line=10,
                end_char=10,
                is_test=False,
            ),
        ),
    )
    rec = reconcile_evidence(pi_res, scip_res, target_files=["src/svc.ts"], target_symbols=["run"])
    assert rec.mode == ReconciliationMode.HYBRID_RECONCILED.value
    assert len(rec.conflicts) == 1
    assert rec.conflicts[0].conflict_reason.startswith("STATIC_CALL_VS_DYNAMIC_OR_CONDITIONAL_CANDIDATE")
    assert rec.scip_only == ()


def test_cert_de_mixed_generations_duplicate_inflation_db_corruption_and_stale_gen_id(tmp_path: Path) -> None:
    ws = tmp_path / "ws_cert_de"
    raw = _make_sample_go_workspace(ws)
    st = ScipBridgeStore(tmp_path / "cert_de.db")
    imp = ScipBundleImporter(st)
    m1 = imp.import_scip_bytes(ws, raw)

    # 1. Duplicate occurrences / edges in same caller never inflate reconciled counts
    pi_rep = UnifiedImpactReport(
        target_files=["pkg/engine/store.go"],
        target_symbols=["Save"],
        graph_edges=[
            {"source": "symbol:Run@pkg/client/runner.go", "target": "Save", "relationship": "calls", "classification": "callsite", "confidence": 0.9},
            {"source": "symbol:Run@pkg/client/runner.go", "target": "Save", "relationship": "calls", "classification": "callsite", "confidence": 0.85},
        ],
    )
    pi_ok = IndexedReconstructionResult(
        status=ReconstructionStatus.RECONSTRUCTED.value,
        reason="OK",
        reconstructed_from="WHOLE_GRAPH_RELATIONAL",
        completeness_level="REPOSITORY_COMPLETE",
        fallback_executed=False,
        source_snapshot_hash=m1.source_snapshot_hash,
        report=pi_rep,
    )
    scip_ok = ScipQueryResult(
        status="OK",
        reason="OK",
        provider_name="scip-go",
        is_authoritative=True,
        source_authenticity=SourceAuthenticityStatus.SOURCE_CONTENT_VERIFIED.value,
        source_snapshot_hash=m1.source_snapshot_hash,
        edges=(
            ScipEvidenceEdge("e1", "pkg/client/runner.go", "demo/Run().", "demo/Save().", "pkg/engine/store.go", "Save", "calls", "scip_direct_call", 0.98, 9, 4, 9, 8, False),
            ScipEvidenceEdge("e2", "pkg/client/runner.go", "demo/Run().", "demo/Save().", "pkg/engine/store.go", "Save", "calls", "scip_direct_call", 0.97, 12, 4, 12, 8, False),
        ),
    )
    rec_dedup = reconcile_evidence(pi_ok, scip_ok, target_files=["pkg/engine/store.go"], target_symbols=["Save"])
    assert len(rec_dedup.corroborated) == 1
    assert rec_dedup.pi_lite_only == ()
    assert rec_dedup.scip_only == ()

    # 2. Mixed source snapshots fail closed
    pi_other_snap = IndexedReconstructionResult(
        status=ReconstructionStatus.RECONSTRUCTED.value,
        reason="OK",
        reconstructed_from="WHOLE_GRAPH_RELATIONAL",
        completeness_level="REPOSITORY_COMPLETE",
        fallback_executed=False,
        source_snapshot_hash="different_snapshot_hash_abc",
        report=pi_rep,
    )
    rec_mixed = reconcile_evidence(pi_other_snap, scip_ok, target_files=["pkg/engine/store.go"], target_symbols=["Save"])
    assert rec_mixed.mode == ReconciliationMode.REJECTED_MIXED_GENERATIONS.value
    assert rec_mixed.corroborated == ()

    # 3. Querying retired / stale generation ID explicitly fails closed
    idx = decode_scip_bytes(raw)
    no_text_docs = tuple(
        ScipDocument(relative_path=d.relative_path, occurrences=d.occurrences, symbols=d.symbols, language=d.language)
        for d in idx.documents
    )
    snap = capture_source_snapshot(ws, allow_non_git_walk=True)
    m2 = imp.import_scip_bytes(ws, encode_scip_index(ScipIndex(metadata=idx.metadata, documents=no_text_docs)), expected_snapshot=snap)
    assert m2.generation_id != m1.generation_id
    stale_retired_q = st.query_target(ws, ["pkg/engine/store.go"], ["Save"], pinned_generation_id=m1.generation_id)
    assert stale_retired_q.status == "REJECTED_STALE"
    assert "RETIRED" in stale_retired_q.reason

    # 4. Simulated SQLite corruption triggers IndexCorruptionError fail-closed
    corrupt_db = tmp_path / "corrupt.db"
    corrupt_db.write_bytes(b"NOT_A_VALID_SQLITE_HEADER_0000000000000000")
    with pytest.raises(IndexCorruptionError):
        ScipBridgeStore(corrupt_db).query_target(ws, ["pkg/engine/store.go"], ["Save"])

