"""test_phase11_evaluation.py: Verification suite for Phase 11 multi-language ground-truth benchmarks."""
from __future__ import annotations

import glob
import json
import os
import pytest
from pathlib import Path

PI_LITE_ROOT = Path(__file__).resolve().parent.parent
MANIFEST_DIR = PI_LITE_ROOT / "docs" / "architecture" / "phase11" / "manifests"
FIXTURE_DIR = PI_LITE_ROOT / "tests" / "fixtures" / "phase11"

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
    """Verify that manifests exist for all 11 required languages."""
    manifest_files = list(MANIFEST_DIR.glob("manifest_*.json"))
    manifest_languages = []
    for mf in manifest_files:
        with open(mf, "r", encoding="utf-8") as f:
            data = json.load(f)
            manifest_languages.append(data.get("language"))

    assert len(manifest_languages) == 11, f"Expected 11 language manifests, found {len(manifest_languages)}"
    for lang in EXPECTED_LANGUAGES:
        assert lang in manifest_languages, f"Missing manifest for language: {lang}"


def test_manifest_schema_and_integrity() -> None:
    """Verify schema integrity, categories, and field completeness for every manifest."""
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

        categories = {r["category"] for r in records}
        expected_categories = {
            "DEFINES_TARGET",
            "CALLS_DIRECT",
            "DISPATCHES_INDIRECT",
            "EXPOSES_PACKAGE",
            "NEGATIVE_CONTROL",
            "HEURISTIC_CANDIDATE",
            "COVERS_TEST",
        }
        for exp_cat in expected_categories:
            assert exp_cat in categories, f"Manifest {mf.name} missing category: {exp_cat}"

        # Check file references on disk
        for rec in records:
            src_file = fixture_root / rec["source_file"]
            assert src_file.is_file(), f"Record {rec['id']} in {mf.name} references non-existent source file: {src_file}"


@pytest.mark.asyncio
async def test_phase11_evaluator_execution() -> None:
    """Verify execution of the Phase 11 accuracy evaluator across manifests."""
    from scripts.evaluate_phase11_accuracy import run_evaluation

    manifest_files = [str(mf) for mf in sorted(MANIFEST_DIR.glob("manifest_*.json"))]
    ledger = await run_evaluation(manifest_files, output_path=None)

    assert ledger["total_languages"] == 11
    lang_map = {l["language"]: l for l in ledger["languages"]}

    # Python should be actively resolved
    py_metrics = lang_map["python"]["metrics"]
    assert py_metrics["direct_invocation_recall"] == 1.0
    assert py_metrics["direct_caller_precision"] == 1.0
    assert py_metrics["negative_control_rejection_rate"] == 1.0

    # All languages must satisfy the Zero Hallucination Gate (100% negative rejection)
    for lang, data in lang_map.items():
        assert data["metrics"]["negative_control_rejection_rate"] == 1.0, (
            f"Language {lang} had negative control hallucinations: {data['negative_control_violations']}"
        )

