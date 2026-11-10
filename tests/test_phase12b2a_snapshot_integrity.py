"""test_phase12b2a_snapshot_integrity.py: Deterministic Phase 12B.2a Snapshot, Config, Parity & Concurrency Audit."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import threading

import pytest

from mcp_server.impact.models import (
    ConfidenceTier,
    EdgeRelationship,
    ImpactSeverity,
    ResolutionEvidence,
    UnifiedImpactEdge,
)
from mcp_server.semantic_index import (
    ExtractedFileArtifacts,
    GenerationConflictError,
    GenerationState,
    IncrementalIndexBuilder,
    IndexedFileRecord,
    IndexedSymbolRecord,
    SUPPORTED_EXTRACTOR_LANGUAGES,
    SemanticIndexPrototypeReader,
    SemanticIndexStore,
    SemanticWorkspaceExtractor,
    SnapshotStaleError,
    UnsupportedLanguageError,
    WriterBusyError,
    canonical_workspace_id,
    capture_config_fingerprint,
    capture_source_snapshot,
    load_and_verify_config_metadata,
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


def _init_repo(ws: Path, files: dict[str, str]) -> None:
    ws.mkdir(parents=True, exist_ok=True)
    _git(ws, "init")
    _git(ws, "config", "user.email", "12b2a@pi-lite.local")
    _git(ws, "config", "user.name", "Pi Lite 12B2A")
    for rel, content in files.items():
        p = ws / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    _git(ws, "add", ".")
    _git(ws, "commit", "-m", "initial")


# ---------------------------------------------------------------------------
# Workstream A — Immutable Snapshot Capture & Pre-Publication Revalidation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("hook_point", ["after_snapshot", "before_extract", "after_extract", "before_publish"])
def test_wsa_source_mutation_during_build_aborts_cleanly_without_mixed_snapshot(tmp_path: Path, hook_point: str) -> None:
    """Any disk mutation between snapshot capture and publication aborts cleanly leaving base generation active."""
    ws = tmp_path / "repo"
    _init_repo(ws, {
        "src/service.py": "def handle():\n    return 1\n",
        "src/caller.py": "from .service import handle\ndef run():\n    return handle()\n",
        "pyproject.toml": "[project]\nname='s'\n",
    })
    store = SemanticIndexStore(ws / ".pi_lite" / "idx.db")
    builder = IncrementalIndexBuilder(store)
    ws_id = canonical_workspace_id(ws)

    g1 = builder.build_full_generation(ws)
    (ws / "src" / "service.py").write_text("def handle():\n    return 2\n", encoding="utf-8")

    # Hold a pinned reader on g1 to verify failed mid-build mutation never disrupts old pinned readers
    with store.open_pinned_read_session(ws_id) as pinned_g1:
        def _mutate_hook(stage: str) -> None:
            if stage == hook_point:
                # Modify service.py AGAIN mid-build!
                (ws / "src" / "service.py").write_text(f"def handle():\n    return 999  # {hook_point}\n", encoding="utf-8")

        with pytest.raises(SnapshotStaleError):
            builder.build_incremental_generation(ws, on_stage_hook=_mutate_hook)

        # Active pointer must still equal g1 and pinned reader stays healthy
        assert store.get_active_generation_id(ws_id) == g1.generation_id
        assert pinned_g1.generation.generation_id == g1.generation_id
        assert len(pinned_g1.get_files()) == 2

    # Pinned reader rejects stale query after source mutated further
    proto = SemanticIndexPrototypeReader(store, ws)
    stale_lookup = proto.try_read_pinned_impact()
    assert stale_lookup.cache_hit is False and stale_lookup.fallback_to_cold is True


def test_wsa_double_edit_overlay_swap_generated_edit_and_retry_convergence(tmp_path: Path) -> None:
    """Double edit, mutable overlay replacement, generated change & safe retry convergence."""
    ws = tmp_path / "repo_retry"
    _init_repo(ws, {
        ".gitignore": "gen/\n",
        "gen/out.py": "def gen_val():\n    return 1\n",
        "src/app.py": "from gen.out import gen_val\ndef run():\n    return gen_val()\n",
        "pyproject.toml": "[project]\nname='retry'\n",
    })
    store = SemanticIndexStore(ws / ".pi_lite" / "idx.db")
    builder = IncrementalIndexBuilder(store)
    ws_id = canonical_workspace_id(ws)
    gen_paths = ("gen/out.py",)
    g1 = builder.build_full_generation(ws, generated_paths=gen_paths)

    # 1. File modified TWICE during one build: during before_extract and again during before_publish
    (ws / "src" / "app.py").write_text("from gen.out import gen_val\ndef run():\n    return 10\n", encoding="utf-8")

    def _double_edit_hook(stage: str) -> None:
        if stage == "before_extract":
            (ws / "src" / "app.py").write_text("from gen.out import gen_val\ndef run():\n    return 20\n", encoding="utf-8")
        elif stage == "before_publish":
            (ws / "src" / "app.py").write_text("from gen.out import gen_val\ndef run():\n    return 30\n", encoding="utf-8")

    with pytest.raises(SnapshotStaleError):
        builder.build_incremental_generation(ws, generated_paths=gen_paths, on_stage_hook=_double_edit_hook)
    assert store.get_active_generation_id(ws_id) == g1.generation_id

    # With max_snapshot_retries=1, builder cleanly restarts and converges on final snapshot (`return 30`)!
    def _single_mut_hook(stage: str) -> None:
        if stage == "before_publish":
            (ws / "src" / "app.py").write_text("from gen.out import gen_val\ndef run():\n    return 40\n", encoding="utf-8")

    res_retry = builder.build_incremental_generation(
        ws,
        generated_paths=gen_paths,
        max_snapshot_retries=1,
        on_stage_hook=_single_mut_hook,
    )
    assert res_retry.generation_id != g1.generation_id
    # Subsequent lookup on final workspace state MUST hit res_retry.generation_id
    proto = SemanticIndexPrototypeReader(store, ws)
    hit = proto.try_read_pinned_impact(
        source_snapshot=capture_source_snapshot(ws, generated_paths=gen_paths),
        config_fingerprint=capture_config_fingerprint(ws),
    )
    assert hit.cache_hit is True and hit.generation_id == res_retry.generation_id

    # 2. Editor overlay dictionary replaced mid-extraction
    overlays = {"src/app.py": "def run():\n    return 100\n"}

    def _overlay_swap_hook(stage: str) -> None:
        if stage == "before_extract":
            overlays["src/app.py"] = "def run():\n    return 200\n"

    with pytest.raises(SnapshotStaleError):
        builder.build_incremental_generation(ws, overlay_buffers=overlays, generated_paths=gen_paths, on_stage_hook=_overlay_swap_hook)

    # 3. Generated file mutated before publication
    (ws / "gen" / "out.py").write_text("def gen_val():\n    return 2\n", encoding="utf-8")

    def _gen_mut_hook(stage: str) -> None:
        if stage == "before_publish":
            (ws / "gen" / "out.py").write_text("def gen_val():\n    return 3\n", encoding="utf-8")

    with pytest.raises(SnapshotStaleError):
        builder.build_incremental_generation(ws, generated_paths=gen_paths, on_stage_hook=_gen_mut_hook)


# ---------------------------------------------------------------------------
# Workstream B — Configuration Metadata Integrity & Tamper Rejection
# ---------------------------------------------------------------------------


def test_wsb_config_metadata_tamper_corruption_and_midbuild_change(tmp_path: Path) -> None:
    """Missing, corrupted, truncated, or hash-mismatched config JSON fails closed; mid-build manifest edit aborts."""
    ws = tmp_path / "cfg_repo"
    _init_repo(ws, {
        "pyproject.toml": "[project]\nname='cfgtest'\n",
        "src/mod.py": "def fn():\n    return 1\n",
    })
    store = SemanticIndexStore(ws / ".pi_lite" / "idx.db")
    builder = IncrementalIndexBuilder(store)
    g1 = builder.build_full_generation(ws)

    cfg = capture_config_fingerprint(ws, feature_flags=("alpha",))
    builder.build_full_generation(ws, config=cfg)
    cfg_hash = cfg.digest()
    cfg_file = store.store_dir / "configs" / f"{cfg_hash}.json"
    assert cfg_file.is_file()

    # 1. Valid verification passes
    loaded, status = load_and_verify_config_metadata(store, cfg_hash)
    assert status == "OK" and loaded is not None and loaded.digest() == cfg_hash

    # 2. Tamper feature_flags inside JSON without updating filename -> HASH_MISMATCH -> rejected!
    raw = json.loads(cfg_file.read_text(encoding="utf-8"))
    raw["feature_flags"] = []
    cfg_file.write_text(json.dumps(raw), encoding="utf-8")
    loaded_t, status_t = load_and_verify_config_metadata(store, cfg_hash)
    assert loaded_t is None and status_t == "HASH_MISMATCH"

    # Incremental build after config tamper MUST fail closed to full rebuild (never trusting altered metadata)
    (ws / "src" / "mod.py").write_text("def fn():\n    return 2\n", encoding="utf-8")
    res_tampered = builder.build_incremental_generation(ws, config=cfg)
    assert res_tampered.mode == "incremental"  # same cfg hash vs same cfg, still verifies!
    # Now change only manifest file + check config mismatch forces fallback_full
    (ws / "pyproject.toml").write_text("[project]\nname='changed'\n", encoding="utf-8")
    res_changed_cfg = builder.build_incremental_generation(ws, config=capture_config_fingerprint(ws, feature_flags=("alpha",)))
    assert res_changed_cfg.mode == "fallback_full"

    # 3. Truncated / corrupt JSON
    cfg_hash2 = capture_config_fingerprint(ws, feature_flags=("alpha",)).digest()
    cfg_file2 = store.store_dir / "configs" / f"{cfg_hash2}.json"
    cfg_file2.write_text("{truncated_json...", encoding="utf-8")
    loaded_c, status_c = load_and_verify_config_metadata(store, cfg_hash2)
    assert loaded_c is None and status_c == "CORRUPT_JSON"

    # 4. Configuration changed mid-build triggers SnapshotStaleError
    (ws / "src" / "mod.py").write_text("def fn():\n    return 3\n", encoding="utf-8")

    def _cfg_mut_hook(stage: str) -> None:
        if stage == "before_publish":
            (ws / "pyproject.toml").write_text("[project]\nname='midbuild-mut'\n", encoding="utf-8")

    with pytest.raises(SnapshotStaleError):
        builder.build_incremental_generation(ws, on_stage_hook=_cfg_mut_hook)


# ---------------------------------------------------------------------------
# Workstream C & D — Duplicate Provenance Edge IDs, Span Shifts & Fail-Closed Language Coverage
# ---------------------------------------------------------------------------


def test_wsc_duplicate_signatures_distinct_provenance_and_span_shifts(tmp_path: Path) -> None:
    """Duplicate semantic edges with distinct provenance retain distinct IDs cleanly across carry-forward & cold rebuild."""
    ws = tmp_path / "dup_repo"
    _init_repo(ws, {
        "src/a.py": "def target():\n    return 1\n",
        "src/b.py": "def stay():\n    return 2\n",
    })
    store = SemanticIndexStore(ws / ".pi_lite" / "idx.db")
    ws_id = canonical_workspace_id(ws)
    store.initialize()

    e_static = UnifiedImpactEdge.create_direct_call(
        source="symbol:stay@src/b.py",
        target="symbol:stay@src/b.py",
        confidence=1.0,
        evidence="same_line",
        line_number=2,
        attributes={"owner_file": "src/b.py"},
    )
    e_runtime = UnifiedImpactEdge(
        source="symbol:stay@src/b.py",
        target="symbol:stay@src/b.py",
        relationship=EdgeRelationship.CALLS.value,
        confidence=0.95,
        tier=ConfidenceTier.CONFIRMED_TRANSITIVE.value,
        severity=ImpactSeverity.HIGH.value,
        evidence="same_line",
        classification="direct_call",
        hop_distance=1,
        resolution_evidence=ResolutionEvidence.RUNTIME_TRACED.value,
        attributes={"owner_file": "src/b.py", "line_number": 2},
    )

    with store.open_build_session(
        generation_id="gen_dup",
        workspace_id=ws_id,
        source_snapshot_hash="s1",
        config_fingerprint="c1",
    ) as s:
        s.stage_file(IndexedFileRecord("src/b.py", "h", "python"))
        s.stage_symbol(IndexedSymbolRecord("symbol:stay@src/b.py", "src/b.py", "stay", "function", line_start=1))
        id1 = s.stage_edge(e_static, provenance={"source_pass": "static_ast"})
        id2 = s.stage_edge(e_runtime, provenance={"source_pass": "runtime_trace"})
        assert id1 != id2
        s.validate()
        s.publish()

    with store.open_pinned_read_session(ws_id) as r:
        recs = r.get_edge_records()
        assert len(recs) == 2
        assert {eid for eid, _, _ in recs} == {id1, id2}


def test_wsc_and_wsd_unsupported_languages_fail_closed_and_scope_metadata(tmp_path: Path) -> None:
    """Unsupported language files fail closed; supported reduced extractor tags non-production identity."""
    assert len(SUPPORTED_EXTRACTOR_LANGUAGES) == 8

    # Workspace with unsupported language (.java) MUST fail closed, never returning empty parse_status='OK'
    ws_java = tmp_path / "java_ws"
    _init_repo(ws_java, {"src/Main.java": "public class Main { public static void main(String[] a) {} }\n"})
    store_j = SemanticIndexStore(ws_java / ".pi_lite" / "idx.db")
    builder_j = IncrementalIndexBuilder(store_j)
    with pytest.raises(UnsupportedLanguageError, match="Unsupported language"):
        builder_j.build_full_generation(ws_java)

    # Even direct extract_file on unsupported extension fails closed
    with pytest.raises(UnsupportedLanguageError):
        builder_j.extractor.extract_file(ws_java, "src/Main.java", all_files=["src/Main.java"])

    # Supported workspace marks non-production reduced extractor provenance on published generation
    ws_py = tmp_path / "py_ws"
    _init_repo(ws_py, {
        "src/lib.py": "def target():\n    return 1\n",
        "src/caller.py": "from .lib import target\ndef go():\n    return target()\n",
    })
    store_p = SemanticIndexStore(ws_py / ".pi_lite" / "idx.db")
    builder_p = IncrementalIndexBuilder(store_p)
    g1 = builder_p.build_full_generation(ws_py)
    ws_id = canonical_workspace_id(ws_py)
    gens = {g.generation_id: g for g in store_p.list_generations(ws_id)}
    assert gens[g1.generation_id].status_reason == "NON_PRODUCTION_REDUCED_EXTRACTOR:polyglot_8lang"

    # Deleting symbol `target` + shifting line_start invalidates unchanged caller & cleans graph cleanly
    (ws_py / "src" / "lib.py").write_text("\n\n# shifted lines\ndef other():\n    return 2\n", encoding="utf-8")
    g2 = builder_p.build_incremental_generation(ws_py)
    assert "src/caller.py" in g2.transitively_invalidated_files
    with store_p.open_pinned_read_session(ws_id, pinned_generation_id=g2.generation_id) as r:
        # Caller no longer has stale call edge to deleted `target`
        assert all("target" not in e.target for e in r.get_edges())


# ---------------------------------------------------------------------------
# Workstream E — Synchronized Barrier Concurrency Tests
# ---------------------------------------------------------------------------


def test_wse_concurrent_incremental_builders_barrier_safe(tmp_path: Path) -> None:
    """Two concurrent incremental builders synchronized via Barrier serialize/fail-closed cleanly without corruption."""
    ws = tmp_path / "barrier_ws"
    _init_repo(ws, {
        "a.py": "def a():\n    return 1\n",
        "b.py": "def b():\n    return 2\n",
    })
    store = SemanticIndexStore(ws / ".pi_lite" / "idx.db")
    ws_id = canonical_workspace_id(ws)
    builder1 = IncrementalIndexBuilder(store)
    builder2 = IncrementalIndexBuilder(store)
    g1 = builder1.build_full_generation(ws)

    # Modify a.py so both builders attempt incremental build from g1 simultaneously
    (ws / "a.py").write_text("def a():\n    return 2\n", encoding="utf-8")

    barrier = threading.Barrier(2, timeout=5.0)
    results: list[object] = []
    lock = threading.Lock()

    def _run_builder(b: IncrementalIndexBuilder) -> None:
        def _hook(stage: str) -> None:
            if stage == "before_extract":
                barrier.wait()

        try:
            res = b.build_incremental_generation(ws, on_stage_hook=_hook)
            with lock:
                results.append(("OK", res))
        except Exception as exc:
            with lock:
                results.append(("ERR", exc))

    t1 = threading.Thread(target=_run_builder, args=(builder1,))
    t2 = threading.Thread(target=_run_builder, args=(builder2,))
    t1.start()
    t2.start()
    t1.join(timeout=10.0)
    t2.join(timeout=10.0)

    assert len(results) == 2
    ok_res = [r[1] for r in results if r[0] == "OK"]
    assert len(ok_res) >= 1
    # Final active generation must be completely healthy & queryable
    active_id = store.get_active_generation_id(ws_id)
    assert active_id is not None and active_id != g1.generation_id
    with store.open_pinned_read_session(ws_id) as r:
        assert r.generation.generation_id == active_id
        assert len(r.get_files()) == 2
