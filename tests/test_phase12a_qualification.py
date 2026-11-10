"""test_phase12a_qualification.py: Test suite for Phase 12A Wave 1 real-repository qualification harness and manifests."""
from __future__ import annotations

import json
import re
from pathlib import Path
import pytest

PI_LITE_ROOT = Path(__file__).resolve().parent.parent
MANIFEST_DIR = PI_LITE_ROOT / "docs" / "architecture" / "phase12" / "manifests_real_repo"
REPORT_PATH = PI_LITE_ROOT / "docs" / "architecture" / "phase12" / "phase12a_baseline_qualification_report.json"

WAVE1_LANGUAGES = ["python", "typescript", "java", "cpp"]
EXPECTED_MANIFESTS = {
    "python": "manifest_click_python.json",
    "typescript": "manifest_zod_typescript.json",
    "java": "manifest_javapoet_java.json",
    "cpp": "manifest_fmt_cpp.json",
}

ALL_11_MANIFESTS = {
    "python": "manifest_click_python.json",
    "typescript": "manifest_zod_typescript.json",
    "java": "manifest_javapoet_java.json",
    "cpp": "manifest_fmt_cpp.json",
    "go": "manifest_cobra_go.json",
    "rust": "manifest_anyhow_rust.json",
    "csharp": "manifest_mediatr_csharp.json",
    "javascript": "manifest_express_javascript.json",
    "php": "manifest_monolog_php.json",
    "kotlin": "manifest_okio_kotlin.json",
    "dart": "manifest_rxdart_dart.json",
}


def test_wave1_real_repo_manifests_exist() -> None:
    """Verify that all 4 Phase 12A Wave 1 real-repository manifests exist."""
    assert MANIFEST_DIR.is_dir(), f"Manifest directory does not exist: {MANIFEST_DIR}"
    for lang, filename in EXPECTED_MANIFESTS.items():
        manifest_path = MANIFEST_DIR / filename
        assert manifest_path.is_file(), f"Missing manifest for {lang}: {manifest_path}"


def test_wave1_manifests_schema_and_metadata() -> None:
    """Verify schema integrity, pinned commits, licenses, and negative controls for all Wave 1 manifests."""
    required_keys = [
        "language",
        "repository",
        "fixture_root",
        "scenarios",
        "records",
        "metadata",
    ]
    repo_keys = ["name", "commit", "version", "license", "source_url"]
    sha_regex = re.compile(r"^[0-9a-f]{40}$")

    for lang, filename in EXPECTED_MANIFESTS.items():
        manifest_path = MANIFEST_DIR / filename
        with open(manifest_path, "r", encoding="utf-8") as f:
            manifest = json.load(f)

        for key in required_keys:
            assert key in manifest, f"Manifest {filename} missing required key: {key}"

        repo_meta = manifest["repository"]
        for rk in repo_keys:
            assert rk in repo_meta, f"Manifest {filename} missing repo key: {rk}"

        assert manifest["language"] == lang
        assert sha_regex.match(repo_meta["commit"]), f"Invalid commit SHA in {filename}: {repo_meta['commit']}"
        assert repo_meta["license"], f"License must be non-empty in {filename}"
        assert manifest["fixture_root"], f"fixture_root must be non-empty in {filename}"
        assert len(manifest["scenarios"]) >= 1, f"Must have at least 1 scenario in {filename}"
        assert len(manifest["records"]) >= 4, f"Must have at least 4 ground truth records in {filename}"

        categories = {rec.get("category") for rec in manifest["records"]}
        assert "NEGATIVE_CONTROL" in categories, f"Must contain NEGATIVE_CONTROL in {filename}"


def test_wave1_external_eval_repositories_present() -> None:
    """Verify that cloned repositories referenced in manifests exist on disk."""
    for lang, filename in EXPECTED_MANIFESTS.items():
        manifest_path = MANIFEST_DIR / filename
        with open(manifest_path, "r", encoding="utf-8") as f:
            manifest = json.load(f)

        fixture_root = PI_LITE_ROOT / manifest["fixture_root"]
        assert fixture_root.is_dir(), f"External repository not found at {fixture_root} for {lang}"


def test_phase12a_baseline_report_integrity() -> None:
    """Verify that the baseline qualification report is complete, valid, and reflects all 4 repositories."""
    assert REPORT_PATH.is_file(), f"Baseline report does not exist: {REPORT_PATH}"
    with open(REPORT_PATH, "r", encoding="utf-8") as f:
        report = json.load(f)

    assert report["milestone"].startswith("Phase 12A")
    assert report["repositories_evaluated"] == 4
    assert len(report["results"]) == 4

    lang_results = {res["language"]: res for res in report["results"]}
    for lang in WAVE1_LANGUAGES:
        assert lang in lang_results, f"Missing result for {lang} in baseline report"
        res = lang_results[lang]
        assert res["status"] == "QUALIFIED"
        assert len(res["scenarios"]) >= 1

        scenario = res["scenarios"][0]
        assert scenario["cold_latency_ms"] > 0
        assert scenario["warm_p50_ms"] > 0
        assert scenario["peak_rss_mb"] > 0
        assert scenario["tn"] >= 1, "Must have at least one TN from negative control"

        metrics = res["metrics"]
        assert metrics["negative_control_rejection_rate"] == 1.0, f"Negative control rejection rate must be 1.0 for {lang}"


def test_all_11_real_repo_manifests_exist() -> None:
    """Verify that all 11 real-repository manifests covering all 11 languages exist."""
    assert MANIFEST_DIR.is_dir()
    for lang, filename in ALL_11_MANIFESTS.items():
        manifest_path = MANIFEST_DIR / filename
        assert manifest_path.is_file(), f"Missing manifest for {lang}: {manifest_path}"


def test_all_11_manifests_schema_and_metadata() -> None:
    """Verify schema integrity, pinned commits, licenses, and negative controls for all 11 manifests."""
    required_keys = ["language", "repository", "fixture_root", "scenarios", "records", "metadata"]
    repo_keys = ["name", "commit", "version", "license", "source_url"]
    sha_regex = re.compile(r"^[0-9a-f]{40}$")

    for lang, filename in ALL_11_MANIFESTS.items():
        manifest_path = MANIFEST_DIR / filename
        with open(manifest_path, "r", encoding="utf-8") as f:
            manifest = json.load(f)

        for key in required_keys:
            assert key in manifest, f"Manifest {filename} missing required key: {key}"

        repo_meta = manifest["repository"]
        for rk in repo_keys:
            assert rk in repo_meta, f"Manifest {filename} missing repo key: {rk}"

        assert manifest["language"] == lang
        assert sha_regex.match(repo_meta["commit"]), f"Invalid commit SHA in {filename}: {repo_meta['commit']}"
        assert repo_meta["license"], f"License must be non-empty in {filename}"
        assert manifest["fixture_root"], f"fixture_root must be non-empty in {filename}"
        assert len(manifest["scenarios"]) >= 1, f"Must have at least 1 scenario in {filename}"
        assert len(manifest["records"]) >= 4, f"Must have at least 4 ground truth records in {filename}"

        categories = {rec.get("category") for rec in manifest["records"]}
        assert "NEGATIVE_CONTROL" in categories, f"Must contain NEGATIVE_CONTROL in {filename}"


def test_all_11_external_eval_repositories_present() -> None:
    """Verify that all 11 cloned repositories exist on disk in external_eval."""
    for lang, filename in ALL_11_MANIFESTS.items():
        manifest_path = MANIFEST_DIR / filename
        with open(manifest_path, "r", encoding="utf-8") as f:
            manifest = json.load(f)

        fixture_root = PI_LITE_ROOT / manifest["fixture_root"]
        assert fixture_root.is_dir(), f"External repository not found at {fixture_root} for {lang}"

