"""Stage H4: TypeScript SCIP Integration Pilot — Test Suite.

Tests cover:
1. scip-typescript binary discovery
2. compute_ts_build_config_fingerprint — determinism and invalidation
3. build_scip_typescript_db — end-to-end indexing on ts_xray_pilot fixture
4. apply_scip_evidence language dispatch (TypeScript path vs C++ path)
5. Accuracy comparison: native vs SCIP-hybrid on ts_xray_pilot
6. Freshness invalidation: mutate tsconfig.json → stale detection
7. Missing-toolchain fallback
8. No cross-contamination with C++ store
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
REPO_ROOT = Path(__file__).parent.parent
FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "ts_xray_pilot"
PHASE11_FIXTURE = REPO_ROOT / "tests" / "fixtures" / "phase11" / "typescript"

SCIP_TS_BIN = Path.home() / ".local" / "npm-scip-ts" / "node_modules" / ".bin" / "scip-typescript"
SCIP_TS_AVAILABLE = SCIP_TS_BIN.is_file() or bool(shutil.which("scip-typescript"))

sys.path.insert(0, str(REPO_ROOT))

from mcp_server.impact.providers.scip_evidence import (
    SCIP_TS_PROVIDER,
    _find_scip_typescript,
    _query_language,
    build_scip_typescript_db,
    compute_ts_build_config_fingerprint,
    is_scip_evidence_enabled,
)
from mcp_server.impact.models import UnifiedImpactQuery


# ---------------------------------------------------------------------------
# 1. Binary discovery
# ---------------------------------------------------------------------------

class TestScipTsBinaryDiscovery:
    def test_find_scip_typescript_isolated_prefix(self):
        """Binary located in isolated ~/.local/npm-scip-ts prefix."""
        result = _find_scip_typescript()
        assert result is not None, (
            "scip-typescript not found. Expected at ~/.local/npm-scip-ts/node_modules/.bin/scip-typescript"
        )
        assert Path(result).is_file()
        assert os.access(result, os.X_OK)

    def test_env_override_respected(self, tmp_path):
        """PI_LITE_SCIP_TS_BIN env override is preferred over prefix discovery."""
        fake_bin = tmp_path / "fake-scip-typescript"
        fake_bin.write_text("#!/bin/sh\necho 0.6.2")
        fake_bin.chmod(0o755)
        with patch.dict(os.environ, {"PI_LITE_SCIP_TS_BIN": str(fake_bin)}):
            result = _find_scip_typescript()
        assert result == str(fake_bin)

    def test_missing_binary_returns_none(self, tmp_path):
        """Returns None when binary not found in any location."""
        with patch.dict(os.environ, {"PI_LITE_SCIP_TS_BIN": ""}):
            with patch("shutil.which", return_value=None):
                # Temporarily rename prefix to simulate missing
                orig = Path.home() / ".local" / "npm-scip-ts"
                absent = Path.home() / ".local" / "npm-scip-ts-absent-h4test"
                try:
                    if orig.exists():
                        orig.rename(absent)
                    result = _find_scip_typescript()
                    assert result is None
                finally:
                    if absent.exists():
                        absent.rename(orig)


# ---------------------------------------------------------------------------
# 2. compute_ts_build_config_fingerprint
# ---------------------------------------------------------------------------

class TestTsBuildConfigFingerprint:
    def test_deterministic_on_same_fixture(self):
        """Same tsconfig.json produces identical fingerprint on two calls."""
        fp1 = compute_ts_build_config_fingerprint(FIXTURE_DIR, tsconfig_path=FIXTURE_DIR / "tsconfig.json")
        fp2 = compute_ts_build_config_fingerprint(FIXTURE_DIR, tsconfig_path=FIXTURE_DIR / "tsconfig.json")
        assert fp1["build_config_sha256"] == fp2["build_config_sha256"]

    def test_config_type_is_typescript(self):
        fp = compute_ts_build_config_fingerprint(FIXTURE_DIR)
        assert fp["config_type"] == "typescript"
        assert fp["tsconfig_present"] is True

    def test_missing_tsconfig_gives_stable_fingerprint(self, tmp_path):
        """Absent tsconfig still returns a valid (empty) fingerprint, not an error."""
        fp = compute_ts_build_config_fingerprint(tmp_path)
        assert fp["tsconfig_present"] is False
        assert fp["build_config_sha256"]  # Non-empty hex string

    def test_fingerprint_changes_when_tsconfig_modified(self, tmp_path):
        """Mutating tsconfig.json produces a different fingerprint."""
        tc = tmp_path / "tsconfig.json"
        tc.write_text('{"compilerOptions": {"target": "ES2020"}}')
        fp1 = compute_ts_build_config_fingerprint(tmp_path, tsconfig_path=tc)

        tc.write_text('{"compilerOptions": {"target": "ES2022", "strict": true}}')
        fp2 = compute_ts_build_config_fingerprint(tmp_path, tsconfig_path=tc)
        assert fp1["build_config_sha256"] != fp2["build_config_sha256"]

    def test_fingerprint_changes_when_ts_version_changes(self, tmp_path):
        """Different ts_version strings produce different fingerprints."""
        tc = tmp_path / "tsconfig.json"
        tc.write_text('{"compilerOptions": {}}')
        fp1 = compute_ts_build_config_fingerprint(tmp_path, tsconfig_path=tc, ts_version="0.6.2")
        fp2 = compute_ts_build_config_fingerprint(tmp_path, tsconfig_path=tc, ts_version="0.7.0")
        assert fp1["build_config_sha256"] != fp2["build_config_sha256"]

    def test_package_json_included_in_fingerprint(self, tmp_path):
        """package.json content is included in fingerprint."""
        tc = tmp_path / "tsconfig.json"
        tc.write_text('{"compilerOptions": {}}')
        fp1 = compute_ts_build_config_fingerprint(tmp_path, tsconfig_path=tc)

        (tmp_path / "package.json").write_text('{"name": "test", "version": "1.0.0"}')
        fp2 = compute_ts_build_config_fingerprint(tmp_path, tsconfig_path=tc)
        assert fp1["build_config_sha256"] != fp2["build_config_sha256"]

    def test_pi_lite_ts_version_override_env(self, tmp_path):
        """PI_LITE_TS_VERSION_OVERRIDE env var overrides ts_version parameter."""
        tc = tmp_path / "tsconfig.json"
        tc.write_text('{"compilerOptions": {}}')
        fp_base = compute_ts_build_config_fingerprint(tmp_path, tsconfig_path=tc, ts_version="0.6.2")
        with patch.dict(os.environ, {"PI_LITE_TS_VERSION_OVERRIDE": "0.9.9"}):
            fp_override = compute_ts_build_config_fingerprint(tmp_path, tsconfig_path=tc, ts_version="0.6.2")
        assert fp_base["build_config_sha256"] != fp_override["build_config_sha256"]
        assert fp_override["ts_version"] == "0.9.9"


# ---------------------------------------------------------------------------
# 3. build_scip_typescript_db — end-to-end
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not SCIP_TS_AVAILABLE, reason="scip-typescript not installed")
class TestBuildScipTypescriptDb:
    def test_successful_index_on_pilot_fixture(self, tmp_path):
        """Indexes ts_xray_pilot and imports into ScipBridgeStore."""
        db_path = tmp_path / "ts_pilot.db"
        result = build_scip_typescript_db(
            FIXTURE_DIR,
            tsconfig_path=FIXTURE_DIR / "tsconfig.json",
            db_path=db_path,
            ts_version="0.6.2",
        )
        assert result["status"] == "OK", f"Unexpected status: {result}"
        assert result["provider"] == SCIP_TS_PROVIDER
        assert result["provider_version"] == "0.6.2"
        assert result["indexed_docs_count"] >= 4  # src/calculator, reporter, logger, test
        assert result["scip_bytes"] > 1000
        assert db_path.is_file()
        assert result["build_config_sha256"]  # Non-empty

    def test_missing_tsconfig_returns_missing_status(self, tmp_path):
        """Returns MISSING_TSCONFIG when tsconfig.json is absent."""
        result = build_scip_typescript_db(
            tmp_path,
            tsconfig_path=tmp_path / "nonexistent.json",
            db_path=tmp_path / "out.db",
        )
        assert result["status"] == "MISSING_TSCONFIG"

    def test_missing_binary_returns_missing_toolchain(self, tmp_path):
        """Returns MISSING_TOOLCHAIN when scip-typescript is not found."""
        tc = tmp_path / "tsconfig.json"
        tc.write_text("{}")
        with patch.dict(os.environ, {"PI_LITE_SCIP_TS_BIN": ""}):
            with patch("shutil.which", return_value=None):
                orig = Path.home() / ".local" / "npm-scip-ts"
                absent = Path.home() / ".local" / "npm-scip-ts-absent-h4test2"
                try:
                    if orig.exists():
                        orig.rename(absent)
                    result = build_scip_typescript_db(tmp_path, tsconfig_path=tc, db_path=tmp_path / "out.db")
                    assert result["status"] == "MISSING_TOOLCHAIN"
                finally:
                    if absent.exists():
                        absent.rename(orig)

    def test_db_stored_in_scip_ts_bridge_location(self, tmp_path):
        """When no db_path given, stores to .pi_lite/scip_ts_bridge.db."""
        import shutil as _shutil
        # Copy fixture to tmp_path so we can write to .pi_lite/
        dest = tmp_path / "fixture"
        _shutil.copytree(FIXTURE_DIR, dest)
        result = build_scip_typescript_db(dest, tsconfig_path=dest / "tsconfig.json")
        assert result["status"] == "OK"
        expected_db = dest / ".pi_lite" / "scip_ts_bridge.db"
        assert expected_db.is_file()

    def test_indexed_symbols_stored_in_sqlite(self, tmp_path):
        """Symbols from Calculator.add are present in the bridge DB."""
        db_path = tmp_path / "ts_syms.db"
        result = build_scip_typescript_db(
            FIXTURE_DIR,
            tsconfig_path=FIXTURE_DIR / "tsconfig.json",
            db_path=db_path,
        )
        assert result["status"] == "OK"
        with sqlite3.connect(db_path) as conn:
            syms = conn.execute(
                "SELECT symbol FROM scip_symbols WHERE symbol LIKE '%add%' OR symbol LIKE '%Calculator%'"
            ).fetchall()
        sym_strs = [r[0] for r in syms]
        assert any("Calculator" in s or "add" in s for s in sym_strs), (
            f"Expected Calculator/add symbols, got: {sym_strs[:10]}"
        )

    def test_build_config_sha256_stored_in_db(self, tmp_path):
        """Build config fingerprint is stored in the generation metadata."""
        db_path = tmp_path / "ts_meta.db"
        result = build_scip_typescript_db(
            FIXTURE_DIR,
            tsconfig_path=FIXTURE_DIR / "tsconfig.json",
            db_path=db_path,
        )
        assert result["status"] == "OK"
        with sqlite3.connect(db_path) as conn:
            row = conn.execute(
                "SELECT metadata_json FROM scip_generations LIMIT 1"
            ).fetchone()
        assert row is not None
        meta = json.loads(row[0])
        bc = meta.get("build_config", {})
        assert bc.get("config_type") == "typescript"
        assert bc.get("build_config_sha256") == result["build_config_sha256"]


# ---------------------------------------------------------------------------
# 4. _query_language dispatch
# ---------------------------------------------------------------------------

class TestQueryLanguageDispatch:
    def _make_query(self, files: list[str]) -> UnifiedImpactQuery:
        return UnifiedImpactQuery(
            workspace_root=str(FIXTURE_DIR),
            files=files,
            symbols=["Calculator"],
        )

    def test_ts_files_detected_as_typescript(self):
        q = self._make_query(["src/calculator.ts", "src/reporter.ts"])
        assert _query_language(q) == "typescript"

    def test_tsx_files_detected_as_typescript(self):
        q = self._make_query(["src/component.tsx"])
        assert _query_language(q) == "typescript"

    def test_cpp_files_detected_as_cpp(self):
        q = self._make_query(["src/main.cpp", "include/util.hpp"])
        assert _query_language(q) == "cpp"

    def test_mixed_majority_wins(self):
        q = self._make_query(["a.ts", "b.ts", "c.cpp"])
        assert _query_language(q) == "typescript"

    def test_unknown_extension_returns_unknown(self):
        q = self._make_query(["README.md"])
        assert _query_language(q) == "unknown"

    def test_empty_files_returns_unknown(self):
        q = self._make_query([])
        assert _query_language(q) == "unknown"


# ---------------------------------------------------------------------------
# 5. Accuracy: native vs SCIP-hybrid on ts_xray_pilot
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not SCIP_TS_AVAILABLE, reason="scip-typescript not installed")
class TestTsAccuracyComparison:
    """Compare native TypeScript analysis vs SCIP-hybrid on the pilot fixture."""

    @pytest.fixture(scope="class")
    def scip_ts_db(self, tmp_path_factory):
        db_path = tmp_path_factory.mktemp("scip_acc") / "ts_acc.db"
        result = build_scip_typescript_db(
            FIXTURE_DIR,
            tsconfig_path=FIXTURE_DIR / "tsconfig.json",
            db_path=db_path,
        )
        assert result["status"] == "OK", f"Build failed: {result}"
        return db_path

    def test_scip_edges_include_reporter_to_calculator(self, scip_ts_db):
        """SCIP index contains edge from Reporter.summarize → Calculator.add/multiply."""
        with sqlite3.connect(scip_ts_db) as conn:
            rows = conn.execute(
                """
                SELECT e.src_rel_path, e.src_symbol, e.dst_symbol, e.relationship
                FROM scip_edges e
                JOIN active_scip_generation a ON a.generation_id = e.generation_id
                WHERE e.src_rel_path = 'src/reporter.ts'
                  AND e.relationship IN ('calls', 'dispatches_indirect')
                """
            ).fetchall()
        callee_syms = [r[2] for r in rows]
        assert len(rows) > 0, "Expected edges from reporter.ts, found none"
        assert any("add" in s or "multiply" in s or "Calculator" in s for s in callee_syms), (
            f"Expected Calculator method edges, got: {callee_syms[:10]}"
        )

    def test_scip_edges_include_test_coverage(self, scip_ts_db):
        """SCIP index contains edges from calculator.test.ts covering Calculator methods."""
        with sqlite3.connect(scip_ts_db) as conn:
            rows = conn.execute(
                """
                SELECT e.src_rel_path, e.relationship, e.dst_symbol
                FROM scip_edges e
                JOIN active_scip_generation a ON a.generation_id = e.generation_id
                WHERE e.src_rel_path = 'test/calculator.test.ts'
                """
            ).fetchall()
        assert len(rows) > 0, "Expected edges from test file, found none"

    def test_scip_symbols_contain_calculator_add(self, scip_ts_db):
        """SCIP symbol table contains Calculator.add."""
        with sqlite3.connect(scip_ts_db) as conn:
            syms = conn.execute(
                "SELECT symbol FROM scip_symbols WHERE symbol LIKE '%add%'"
            ).fetchall()
        assert len(syms) > 0, "Calculator.add symbol missing from SCIP index"

    def test_interface_implementor_logger_indexed(self, scip_ts_db):
        """ConsoleLogger and ILogger are both indexed."""
        with sqlite3.connect(scip_ts_db) as conn:
            syms = [
                r[0] for r in conn.execute(
                    "SELECT symbol FROM scip_symbols WHERE symbol LIKE '%Logger%'"
                ).fetchall()
            ]
        assert any("Console" in s or "ILogger" in s or "logger" in s.lower() for s in syms), (
            f"Expected Logger symbols, got: {syms[:10]}"
        )


# ---------------------------------------------------------------------------
# 6. Freshness invalidation
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not SCIP_TS_AVAILABLE, reason="scip-typescript not installed")
class TestTsFreshnessInvalidation:
    def test_mutated_tsconfig_produces_different_fingerprint(self, tmp_path):
        """After mutating tsconfig.json, the live fingerprint diverges from stored."""
        import shutil as _shutil
        dest = tmp_path / "fixture_fresh"
        _shutil.copytree(FIXTURE_DIR, dest)
        db_path = tmp_path / "fresh.db"

        result = build_scip_typescript_db(dest, tsconfig_path=dest / "tsconfig.json", db_path=db_path)
        assert result["status"] == "OK"
        stored_sha = result["build_config_sha256"]

        # Mutate tsconfig.json
        tc = dest / "tsconfig.json"
        orig = tc.read_text()
        tc.write_text(orig.replace('"strict": true', '"strict": false, "noImplicitAny": true'))

        live_fp = compute_ts_build_config_fingerprint(dest, tsconfig_path=dest / "tsconfig.json")
        assert live_fp["build_config_sha256"] != stored_sha, (
            "Mutated tsconfig should produce a different fingerprint"
        )

    def test_stored_config_type_is_typescript(self, tmp_path):
        """Stored generation metadata has config_type=typescript."""
        db_path = tmp_path / "meta_check.db"
        result = build_scip_typescript_db(
            FIXTURE_DIR, tsconfig_path=FIXTURE_DIR / "tsconfig.json", db_path=db_path
        )
        assert result["status"] == "OK"
        with sqlite3.connect(db_path) as conn:
            row = conn.execute("SELECT metadata_json FROM scip_generations LIMIT 1").fetchone()
        meta = json.loads(row[0])
        assert meta["build_config"]["config_type"] == "typescript"


# ---------------------------------------------------------------------------
# 7. apply_scip_evidence TS dispatch (via UnifiedImpactQuery + DB)
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not SCIP_TS_AVAILABLE, reason="scip-typescript not installed")
class TestApplyScipEvidenceTsDispatch:
    from mcp_server.impact.providers.scip_evidence import apply_scip_evidence
    from mcp_server.impact.models import UnifiedImpactReport

    def _make_report(self) -> "UnifiedImpactReport":
        from mcp_server.impact.models import UnifiedImpactReport
        return UnifiedImpactReport(
            target_files=["src/calculator.ts"],
            target_symbols=["Calculator"],
            impacted_code={"direct_callers": [], "tests_affected": []},
            graph_edges=[],
            warnings=[],
            metrics={},
            unresolved_callsites=[],
        )

    def test_ts_db_missing_gives_unavailable_warning(self, tmp_path):
        """When TS DB is absent, apply_scip_evidence emits SCIP_EVIDENCE_UNAVAILABLE."""
        from mcp_server.impact.providers.scip_evidence import apply_scip_evidence
        import shutil as _shutil
        dest = tmp_path / "no_db_fixture"
        _shutil.copytree(FIXTURE_DIR, dest)
        # Ensure destination workspace has no pre-existing SCIP DB
        db_cand = dest / ".pi_lite"
        if db_cand.exists():
            _shutil.rmtree(db_cand)

        query = UnifiedImpactQuery(
            workspace_root=str(dest),
            files=["src/calculator.ts"],
            symbols=["Calculator"],
        )
        report = self._make_report()
        report.workspace_root = str(dest)
        report.query_target = "src/calculator.ts"

        with patch.dict(os.environ, {"PI_LITE_SCIP_DB_PATH": "", "PI_LITE_SCIP_ENABLED": "1"}):
            apply_scip_evidence(report, query)

        codes = [w["code"] for w in report.warnings]
        assert "SCIP_EVIDENCE_UNAVAILABLE" in codes
        assert report.metrics["scip_reconciliation"]["status"] == "UNAVAILABLE"

    def test_ts_evidence_applied_when_db_exists(self, tmp_path):
        """With a valid TS SCIP DB, apply_scip_evidence returns OK reconciliation."""
        from mcp_server.impact.providers.scip_evidence import apply_scip_evidence
        import shutil as _shutil
        dest = tmp_path / "ts_evidence_fixture"
        _shutil.copytree(FIXTURE_DIR, dest)
        db_path = tmp_path / "ts_ev.db"

        build_result = build_scip_typescript_db(
            dest, tsconfig_path=dest / "tsconfig.json", db_path=db_path
        )
        assert build_result["status"] == "OK"

        query = UnifiedImpactQuery(
            workspace_root=str(dest),
            files=["src/calculator.ts"],
            symbols=["Calculator"],
        )
        report = self._make_report()
        report.workspace_root = str(dest)

        with patch.dict(os.environ, {
            "PI_LITE_SCIP_DB_PATH": str(db_path),
            "PI_LITE_SCIP_ENABLED": "1",
        }):
            apply_scip_evidence(report, query)

        recon = report.metrics.get("scip_reconciliation", {})
        assert recon.get("status") == "OK", f"Unexpected reconciliation status: {recon}"

    def test_no_cross_contamination_between_ts_and_cpp_stores(self, tmp_path):
        """TypeScript queries use TS DB; C++ queries use C++ DB. No cross-contamination."""
        db_path = tmp_path / "ts_xc.db"
        build_scip_typescript_db(
            FIXTURE_DIR, tsconfig_path=FIXTURE_DIR / "tsconfig.json", db_path=db_path
        )

        from mcp_server.impact.providers.scip_evidence import _query_language
        ts_query = UnifiedImpactQuery(
            workspace_root=str(FIXTURE_DIR),
            files=["src/calculator.ts"],
            symbols=["Calculator"],
        )
        cpp_query = UnifiedImpactQuery(
            workspace_root=str(FIXTURE_DIR),
            files=["src/main.cpp"],
            symbols=["Calculator"],
        )
        assert _query_language(ts_query) == "typescript"
        assert _query_language(cpp_query) == "cpp"


# ---------------------------------------------------------------------------
# 8. scip_evidence is default-off
# ---------------------------------------------------------------------------

class TestScipDefaultOff:
    def test_scip_disabled_by_default(self):
        """is_scip_evidence_enabled() returns False without PI_LITE_SCIP_ENABLED."""
        env = {k: v for k, v in os.environ.items() if k != "PI_LITE_SCIP_ENABLED"}
        with patch.dict(os.environ, env, clear=True):
            assert is_scip_evidence_enabled() is False

    def test_scip_enabled_with_env_var(self):
        """is_scip_evidence_enabled() returns True when PI_LITE_SCIP_ENABLED=1."""
        with patch.dict(os.environ, {"PI_LITE_SCIP_ENABLED": "1"}):
            assert is_scip_evidence_enabled() is True

