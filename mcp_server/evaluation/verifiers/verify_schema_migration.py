"""Independent acceptance test suite for Task A: Database Schema Migration."""
import os
from pathlib import Path


def get_target_root() -> Path:
    wt = os.environ.get("TARGET_WORKTREE")
    if wt:
        return Path(wt).resolve()
    return Path.cwd().resolve()


def test_order_model_schema():
    """Verify Order domain model uses total_amount_cents instead of order_total."""
    root = get_target_root()
    model_path = root / "tests" / "fixtures" / "topology_evaluation" / "archetype_b_microservices" / "services" / "order_service" / "models.py"
    assert model_path.exists(), f"Missing model file: {model_path}"
    content = model_path.read_text(encoding="utf-8")
    assert "total_amount_cents" in content, "Model missing total_amount_cents field"
    assert "order_total" not in content, "Model still references deprecated order_total field"


def test_database_migration_script():
    """Verify database migration script exists and updates column to integer cents."""
    root = get_target_root()
    mig_path = root / "migrations" / "002_total_cents.sql"
    assert mig_path.exists(), f"Missing migration file: {mig_path}"
    content = mig_path.read_text(encoding="utf-8")
    assert "ALTER TABLE orders ADD COLUMN total_amount_cents" in content, "Migration missing column addition"
    assert "total_amount_cents" in content, "Migration missing total_amount_cents reference"


def test_database_documentation_updated():
    """Verify documentation reflects the schema change."""
    root = get_target_root()
    doc_path = root / "docs" / "database.md"
    assert doc_path.exists(), f"Missing documentation: {doc_path}"
    content = doc_path.read_text(encoding="utf-8")
    assert "total_amount_cents" in content, "Documentation missing total_amount_cents reference"

