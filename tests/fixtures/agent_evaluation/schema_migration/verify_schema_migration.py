"""Acceptance test suite for Task A: Database Schema Migration."""
from pathlib import Path


def test_order_model_schema():
    """Verify Order domain model uses total_amount_cents instead of order_total."""
    model_path = Path("tests/fixtures/topology_evaluation/archetype_b_microservices/services/order_service/models.py")
    assert model_path.exists(), f"Missing model file: {model_path}"
    content = model_path.read_text(encoding="utf-8")
    assert "total_amount_cents" in content, "Model missing total_amount_cents field"
    assert "order_total" not in content, "Model still references deprecated order_total field"


def test_database_migration_script():
    """Verify database migration script exists and updates column to integer cents."""
    mig_path = Path("migrations/002_total_cents.sql")
    assert mig_path.exists(), f"Missing migration file: {mig_path}"
    content = mig_path.read_text(encoding="utf-8")
    assert "ALTER TABLE orders ADD COLUMN total_amount_cents" in content, "Migration missing column addition"
    assert "total_amount_cents" in content, "Migration missing total_amount_cents reference"


def test_database_documentation_updated():
    """Verify documentation reflects the schema change."""
    doc_path = Path("docs/database.md")
    assert doc_path.exists(), f"Missing documentation: {doc_path}"
    content = doc_path.read_text(encoding="utf-8")
    assert "total_amount_cents" in content, "Documentation missing total_amount_cents reference"
