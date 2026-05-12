import pytest
import pi_core_lite
import os
import json

def test_engine_initialization():
    # Test with valid root
    root = os.getcwd()
    engine = pi_core_lite.GraphEngine(root)
    assert engine is not None
    assert engine.get_revision_id() >= 0

def test_index_file_contract():
    engine = pi_core_lite.GraphEngine(os.getcwd())
    # Should work on itself
    res = engine.index_file(__file__)
    assert res is None # Returns PyResult<()>

def test_simulate_change_contract():
    engine = pi_core_lite.GraphEngine(os.getcwd())
    files = {
        "test.rs": "fn main() { println!(\"hello\"); }"
    }
    decision = engine.simulate_change(files)
    # Check decision shape (Decision is a pyclass from pi_shared)
    assert hasattr(decision, "action")
    assert hasattr(decision, "confidence")

def test_analyze_impact_contract():
    engine = pi_core_lite.GraphEngine(os.getcwd())
    # This returns a JSON string
    res_json = engine.analyze_impact("test_symbol")
    res = json.loads(res_json)
    assert isinstance(res, dict)
    # The actual output might have different keys depending on GraphEngine implementation
    # But it should at least be a dict

def test_fix_memory_contract():
    engine = pi_core_lite.GraphEngine(os.getcwd())
    entry = pi_core_lite.FixEntry(
        id="fix_1",
        symbol_id="sym_1",
        problem_pattern="pattern",
        fix_summary="summary",
        files_changed=["file.rs"],
        embedding=[0.1, 0.2, 0.3],
        timestamp=123456789,
        success=True
    )
    engine.record_fix(entry)
    
    similar = engine.get_similar_fixes("sym_1")
    assert len(similar) > 0
    assert similar[0].id == "fix_1"
