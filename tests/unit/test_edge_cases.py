import pytest
import pi_core_lite
import os
import json

def test_empty_graph_queries():
    # Initialize engine in an empty temp directory
    import tempfile
    with tempfile.TemporaryDirectory() as tmpdir:
        engine = pi_core_lite.GraphEngine(tmpdir)
        
        # Querying non-existent symbol
        res_json = engine.analyze_impact("non_existent")
        res = json.loads(res_json)
        # Should return a valid but empty-ish result (not crash)
        assert isinstance(res, dict)
        
        trace = engine.get_trace("non_existent", 3)
        assert trace == []

def test_fix_memory_capacity_limit():
    engine = pi_core_lite.GraphEngine(os.getcwd())
    symbol_id = "test_limit"
    
    # Push 60 fixes (limit is 50 per symbol)
    for i in range(60):
        entry = pi_core_lite.FixEntry(
            id=f"fix_{i}",
            symbol_id=symbol_id,
            problem_pattern="pattern",
            fix_summary="summary",
            files_changed=[],
            embedding=[],
            timestamp=i,
            success=True
        )
        engine.record_fix(entry)
    
    fixes = engine.get_similar_fixes(symbol_id)
    # Should be capped at 50
    assert len(fixes) <= 50
    # fix_0 should have been evicted
    ids = [f.id for f in fixes]
    assert "fix_0" not in ids
    assert "fix_59" in ids

def test_extreme_recursion_depth():
    engine = pi_core_lite.GraphEngine(os.getcwd())
    # Trace with huge depth
    res = engine.get_trace("any", 9999)
    assert isinstance(res, list)

def test_unsupported_language_file():
    engine = pi_core_lite.GraphEngine(os.getcwd())
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".txt") as tmp:
        # Indexing a .txt file should raise a RuntimeError since no adapter exists
        with pytest.raises(RuntimeError, match="No adapter for"):
            engine.index_file(tmp.name)
