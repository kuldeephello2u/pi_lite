import pytest
import pi_core_lite
import os

def test_empty_paths_rejected():
    engine = pi_core_lite.GraphEngine(os.getcwd())
    with pytest.raises(ValueError, match="Path cannot be empty"):
        engine.index_directory("")
    
    with pytest.raises(ValueError, match="Path cannot be empty"):
        engine.index_file("")

def test_empty_simulation_input_rejected():
    engine = pi_core_lite.GraphEngine(os.getcwd())
    with pytest.raises(ValueError, match="Files map cannot be empty"):
        engine.simulate_change({})

def test_invalid_symbol_id_rejected():
    engine = pi_core_lite.GraphEngine(os.getcwd())
    # analyze_impact should fail on empty symbol
    with pytest.raises(ValueError, match="Symbol ID cannot be empty"):
        engine.analyze_impact("")

def test_invalid_fix_entry_rejected():
    engine = pi_core_lite.GraphEngine(os.getcwd())
    # FixEntry with empty ID or symbol_id
    entry = pi_core_lite.FixEntry(
        id="",
        symbol_id="",
        problem_pattern="",
        fix_summary="",
        files_changed=[],
        embedding=[],
        timestamp=0,
        success=False
    )
    with pytest.raises(ValueError, match="Invalid FixEntry"):
        engine.record_fix(entry)

def test_type_mismatches():
    engine = pi_core_lite.GraphEngine(os.getcwd())
    # Passing wrong types to a method that expects strings
    with pytest.raises(TypeError):
        engine.index_file(123)
    
    with pytest.raises(TypeError):
        engine.simulate_change({"file": 123})
