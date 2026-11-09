"""test_phase11_evaluation.py: Verification suite for Phase 11 multi-language ground-truth benchmarks."""
from __future__ import annotations

import glob
import json
import os
import pytest
from pathlib import Path

PI_LITE_ROOT = Path(__file__).resolve().parent.parent
MANIFEST_DIR = PI_LITE_ROOT / "docs" / "architecture" / "phase11" / "manifests"
TRANSFER_MANIFEST_DIR = PI_LITE_ROOT / "docs" / "architecture" / "phase11" / "manifests_transfer"
SEMANTIC_HOLDOUT_DIR = PI_LITE_ROOT / "docs" / "architecture" / "phase11" / "manifests_semantic_holdout"

EXPECTED_LANGUAGES = [
    "python",
    "rust",
    "go",
    "javascript",
    "typescript",
    "java",
    "php",
    "dart",
    "kotlin",
    "csharp",
    "cpp",
]


def test_all_11_language_manifests_exist() -> None:
    """Verify that manifests exist for all 11 required languages in dev and transfer datasets."""
    for m_dir, name in [(MANIFEST_DIR, "dev"), (TRANSFER_MANIFEST_DIR, "transfer")]:
        manifest_files = list(m_dir.glob("manifest_*.json"))
        manifest_languages = []
        for mf in manifest_files:
            with open(mf, "r", encoding="utf-8") as f:
                data = json.load(f)
                manifest_languages.append(data.get("language"))

        assert len(manifest_languages) == 11, f"Expected 11 language manifests in {name}, found {len(manifest_languages)}"
        for lang in EXPECTED_LANGUAGES:
            assert lang in manifest_languages, f"Missing {name} manifest for language: {lang}"


def test_semantic_holdout_manifests_exist() -> None:
    """Verify that semantic holdout manifests exist for prioritized languages."""
    manifest_files = list(SEMANTIC_HOLDOUT_DIR.glob("manifest_*.json"))
    langs = []
    for mf in manifest_files:
        with open(mf, "r", encoding="utf-8") as f:
            data = json.load(f)
            langs.append(data.get("language"))
    assert "rust" in langs
    assert "python" in langs
    assert "typescript" in langs


def test_manifest_schema_and_integrity() -> None:
    """Verify schema integrity, categories, and field completeness for every dev manifest."""
    manifest_files = list(MANIFEST_DIR.glob("manifest_*.json"))
    required_keys = ["language", "version", "fixture_root", "scenarios", "records", "metadata"]

    for mf in manifest_files:
        with open(mf, "r", encoding="utf-8") as f:
            manifest = json.load(f)

        for key in required_keys:
            assert key in manifest, f"Manifest {mf.name} missing required key: {key}"

        fixture_root = PI_LITE_ROOT / manifest["fixture_root"]
        assert fixture_root.is_dir(), f"Manifest {mf.name} specifies non-existent fixture_root: {fixture_root}"

        # Verify scenarios
        assert len(manifest["scenarios"]) >= 1, f"Manifest {mf.name} has no scenarios"
        for sc in manifest["scenarios"]:
            assert "scenario_id" in sc
            assert "target_file" in sc
            assert "target_symbol" in sc
            target_path = fixture_root / sc["target_file"]
            assert target_path.is_file(), f"Scenario target file not found: {target_path}"

        # Verify records and categories
        records = manifest["records"]
        assert len(records) >= 7, f"Manifest {mf.name} should have at least 7 comprehensive records"

        # Check file references on disk
        for rec in records:
            src_file = fixture_root / rec["source_file"]
            assert src_file.is_file(), f"Record {rec['id']} in {mf.name} references non-existent source file: {src_file}"


@pytest.mark.asyncio
async def test_phase11_evaluator_metrics_qualification_dev() -> None:
    """Verify that undefined precision is reported as None/null and negative rejection is qualified."""
    from scripts.evaluate_phase11_accuracy import run_evaluation

    manifest_files = [str(mf) for mf in sorted(MANIFEST_DIR.glob("manifest_*.json"))]
    ledger = await run_evaluation(manifest_files, output_path=None, dataset_name="dev")

    assert ledger["total_languages"] == 11
    lang_map = {l["language"]: l for l in ledger["languages"]}

    # Actively resolved languages: Python, Rust (Phase 11C.1), Go (Phase 11C.2), JavaScript (Phase 11C.3), TypeScript (Phase 11C.4), Java (Phase 11C.5), C# (Phase 11C.9)
    for lang in ["python", "rust", "go", "javascript", "typescript", "java", "csharp"]:
        data = lang_map[lang]
        assert data["metrics"]["direct_invocation_recall"] == 1.0
        assert data["metrics"]["direct_caller_precision"] == 1.0
        assert data["metrics"]["is_negative_rejection_vacuous"] is False
        assert data["metrics"]["negative_control_status"] == "VERIFIED_DISCRIMINATING"

    # Baseline languages without adapters yet
    for lang in ["cpp"]:
        data = lang_map[lang]
        preds = data["prediction_counts"]["total_predictions"]
        assert preds == 0, f"Expected 0 predictions on baseline for {lang}, got {preds}"
        assert data["metrics"]["direct_caller_precision"] is None, (
            f"Expected undefined precision (None) for {lang} when TP+FP=0, got {data['metrics']['direct_caller_precision']}"
        )
        assert data["metrics"]["is_negative_rejection_vacuous"] is True, (
            f"Expected is_negative_rejection_vacuous=True for {lang}"
        )
        assert data["metrics"]["negative_control_status"] == "VACUOUS_PASS (0 predictions)"


@pytest.mark.asyncio
async def test_phase11_evaluator_semantic_holdout_execution() -> None:
    """Verify semantic holdout dataset execution across prioritized holdout manifests."""
    from scripts.evaluate_phase11_accuracy import run_evaluation

    manifest_files = [str(mf) for mf in sorted(SEMANTIC_HOLDOUT_DIR.glob("manifest_*.json"))]
    ledger = await run_evaluation(manifest_files, output_path=None, dataset_name="holdout")

    assert ledger["total_languages"] >= 4
    lang_map = {l["language"]: l for l in ledger["languages"]}

    py = lang_map["python"]
    assert py["metrics"]["direct_invocation_recall"] == 1.0
    assert py["metrics"]["direct_caller_precision"] == 1.0
    assert py["metrics"]["negative_control_status"] == "VERIFIED_DISCRIMINATING"

    rs = lang_map["rust"]
    assert rs["metrics"]["direct_invocation_recall"] == 1.0
    assert rs["metrics"]["direct_caller_precision"] == 1.0
    assert rs["metrics"]["is_negative_rejection_vacuous"] is False
    assert rs["metrics"]["negative_control_status"] == "VERIFIED_DISCRIMINATING"

    go = lang_map["go"]
    assert go["metrics"]["direct_invocation_recall"] == 1.0
    assert go["metrics"]["direct_caller_precision"] == 1.0
    assert go["metrics"]["is_negative_rejection_vacuous"] is False
    assert go["metrics"]["negative_control_status"] == "VERIFIED_DISCRIMINATING"

    js = lang_map["javascript"]
    assert js["metrics"]["direct_invocation_recall"] == 1.0
    assert js["metrics"]["direct_caller_precision"] == 1.0
    assert js["metrics"]["is_negative_rejection_vacuous"] is False
    assert js["metrics"]["negative_control_status"] == "VERIFIED_DISCRIMINATING"

    ts = lang_map["typescript"]
    assert ts["metrics"]["direct_invocation_recall"] == 1.0
    assert ts["metrics"]["direct_caller_precision"] == 1.0
    assert ts["metrics"]["is_negative_rejection_vacuous"] is False
    assert ts["metrics"]["negative_control_status"] == "VERIFIED_DISCRIMINATING"

    ja = lang_map["java"]
    assert ja["metrics"]["direct_invocation_recall"] == 1.0
    assert ja["metrics"]["direct_caller_precision"] == 1.0
    assert ja["metrics"]["is_negative_rejection_vacuous"] is False
    assert ja["metrics"]["negative_control_status"] == "VERIFIED_DISCRIMINATING"

    csharp = lang_map["csharp"]
    assert csharp["metrics"]["direct_invocation_recall"] == 1.0
    assert csharp["metrics"]["direct_caller_precision"] == 1.0
    assert csharp["metrics"]["is_negative_rejection_vacuous"] is False
    assert csharp["metrics"]["negative_control_status"] == "VERIFIED_DISCRIMINATING"


@pytest.mark.asyncio
async def test_phase11_evaluator_blind_generalization_execution() -> None:
    """Verify blind generalization dataset execution for hardened adapters (Go, JavaScript)."""
    from scripts.evaluate_phase11_accuracy import run_evaluation

    blind_manifest_dir = PI_LITE_ROOT / "docs" / "architecture" / "phase11" / "manifests_blind"
    manifest_files = [str(mf) for mf in sorted(blind_manifest_dir.glob("manifest_*.json"))]
    ledger = await run_evaluation(manifest_files, output_path=None, dataset_name="blind")

    assert ledger["total_languages"] >= 4
    lang_map = {l["language"]: l for l in ledger["languages"]}

    go = lang_map["go"]
    assert go["metrics"]["direct_invocation_recall"] == 1.0
    assert go["metrics"]["direct_caller_precision"] == 1.0
    assert go["metrics"]["negative_control_status"] == "VERIFIED_DISCRIMINATING"

    js = lang_map["javascript"]
    assert js["metrics"]["direct_invocation_recall"] == 1.0
    assert js["metrics"]["direct_caller_precision"] == 1.0
    assert js["metrics"]["negative_control_status"] == "VERIFIED_DISCRIMINATING"

    ts = lang_map["typescript"]
    assert ts["metrics"]["direct_invocation_recall"] == 1.0
    assert ts["metrics"]["direct_caller_precision"] == 1.0
    assert ts["metrics"]["negative_control_status"] == "VERIFIED_DISCRIMINATING"

    ja = lang_map["java"]
    assert ja["metrics"]["direct_invocation_recall"] == 1.0
    assert ja["metrics"]["direct_caller_precision"] == 1.0
    assert ja["metrics"]["negative_control_status"] == "VERIFIED_DISCRIMINATING"

    php = lang_map["php"]
    assert php["metrics"]["direct_invocation_recall"] == 1.0
    assert php["metrics"]["direct_caller_precision"] == 1.0
    assert php["metrics"]["negative_control_status"] == "VERIFIED_DISCRIMINATING"

    dart = lang_map["dart"]
    assert dart["metrics"]["direct_invocation_recall"] == 1.0
    assert dart["metrics"]["direct_caller_precision"] == 1.0
    assert dart["metrics"]["negative_control_status"] == "VERIFIED_DISCRIMINATING"

    csharp = lang_map["csharp"]
    assert csharp["metrics"]["direct_invocation_recall"] == 1.0
    assert csharp["metrics"]["direct_caller_precision"] == 1.0
    assert csharp["metrics"]["negative_control_status"] == "VERIFIED_DISCRIMINATING"


def test_fixture_toolchain_validations() -> None:
    """Verify that fixture validation script executes and no available toolchains fail."""
    from scripts.validate_phase11_fixtures import run_all_validations

    report = run_all_validations()
    assert report["summary"]["total_fixtures"] == 11
    assert report["summary"]["validation_failed"] == 0, f"Found fixture validation failures: {report}"
    passed_langs = [
        lang for lang, res in report["fixtures"].items()
        if res.get("status") == "VALIDATED_PASSED"
    ]
    assert "python" in passed_langs
    assert "rust" in passed_langs
    assert "go" in passed_langs
    assert "javascript" in passed_langs
    assert "typescript" in passed_langs
    assert "java" in passed_langs
    assert "dart_flutter" in passed_langs
    assert "csharp" in passed_langs
    assert "cpp" in passed_langs
