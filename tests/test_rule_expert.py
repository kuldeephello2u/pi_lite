import pytest
import time
from pathlib import Path
from mcp_server.rule_expert import RuleExpert, Rule, DEFAULT_RULES
from mcp_server.skill_sync_expert import SkillSyncExpert

def test_single_line_matching(tmp_path):
    rule = Rule(
        rule_id="test_single",
        pattern=r"TODO:\s*critical",
        description="Critical TODO found",
        multiline=False
    )
    expert = RuleExpert([rule])
    
    file_content = (
        "line 1\n"
        "line 2 TODO: critical issue here\n"
        "line 3\n"
    )
    test_file = tmp_path / "test.py"
    test_file.write_text(file_content, encoding="utf-8")
    
    results = expert.scan_file(test_file)
    assert len(results) == 1
    assert results[0].start_line == 2
    assert results[0].end_line == 2
    assert "TODO: critical issue here" in results[0].matched_text

def test_multiline_fastapi_decorator(tmp_path):
    expert = RuleExpert(DEFAULT_RULES)
    
    # Valid multiline FastAPI decorator
    file_content = (
        "import fastapi\n"
        "@app.get(\n"
        "    '/api/chain',\n"
        "    response_model=OptionChainResponse\n"
        ")\n"
        "async def get_chain():\n"
        "    pass\n"
    )
    test_file = tmp_path / "routes.py"
    test_file.write_text(file_content, encoding="utf-8")
    
    results = [r for r in expert.scan_file(test_file) if r.rule_id == "fastapi_multiline_decorator"]
    assert len(results) == 1
    assert results[0].start_line == 2
    assert results[0].end_line == 5
    assert "@app.get" in results[0].matched_text
    assert "response_model=OptionChainResponse" in results[0].matched_text

def test_multiline_dart_constructor(tmp_path):
    expert = RuleExpert(DEFAULT_RULES)
    
    file_content = (
        "void main() {\n"
        "  final model = OptionChainModel.fromMap(\n"
        "    map,\n"
        "    instrumentKey: key\n"
        "  );\n"
        "}\n"
    )
    test_file = tmp_path / "model.dart"
    test_file.write_text(file_content, encoding="utf-8")
    
    results = [r for r in expert.scan_file(test_file) if r.rule_id == "dart_multiline_constructor"]
    assert len(results) == 1
    assert results[0].start_line == 2
    assert results[0].end_line == 5
    assert "OptionChainModel.fromMap" in results[0].matched_text

def test_multiline_binary_contract_constant(tmp_path):
    expert = RuleExpert(DEFAULT_RULES)
    
    file_content = (
        "const List<String> COLUMN_NAMES = [\n"
        "  'openInterest',\n"
        "  'changeInOpenInterest',\n"
        "  'volume',\n"
        "  'impliedVolatility'\n"
        "];\n"
    )
    test_file = tmp_path / "columns.dart"
    test_file.write_text(file_content, encoding="utf-8")
    
    results = [r for r in expert.scan_file(test_file) if r.rule_id == "multiline_binary_contract_constant"]
    assert len(results) == 1
    assert results[0].start_line == 1
    assert results[0].end_line == 6
    assert "COLUMN_NAMES" in results[0].matched_text

def test_false_positives(tmp_path):
    expert = RuleExpert(DEFAULT_RULES)
    
    # Wrong decorator, wrong syntax, single item in array
    file_content = (
        "@app.get('/api/chain')\n" # Valid single-line, but doesn't meet the multiline target rule constraints
        "const List<String> SHORT_ARRAY = [\n"
        "  'single'\n"
        "];\n"
    )
    test_file = tmp_path / "wrong.py"
    test_file.write_text(file_content, encoding="utf-8")
    
    results = expert.scan_file(test_file)
    # None of the multiline target rules should match this
    assert len(results) == 0

def test_window_line_byte_cutoff(tmp_path):
    # Rule with strict 3-line max_window_lines
    rule = Rule(
        rule_id="strict_window",
        pattern=r"START.*?END",
        description="Bounded window check",
        multiline=True,
        max_window_lines=3,
        max_window_bytes=100
    )
    expert = RuleExpert([rule])
    
    # Across 4 lines, should NOT match because window line cutoff is 3 lines
    file_content = (
        "START\n"
        "line 1\n"
        "line 2\n"
        "line 3 END\n"
    )
    test_file = tmp_path / "strict.txt"
    test_file.write_text(file_content, encoding="utf-8")
    
    results = expert.scan_file(test_file)
    assert len(results) == 0

    # Across 3 lines, SHOULD match
    file_content_valid = (
        "START\n"
        "line 1\n"
        "line 2 END\n"
    )
    test_file_valid = tmp_path / "strict_valid.txt"
    test_file_valid.write_text(file_content_valid, encoding="utf-8")
    
    results_valid = expert.scan_file(test_file_valid)
    assert len(results_valid) == 1
    assert results_valid[0].start_line == 1
    assert results_valid[0].end_line == 3

def test_complexity_timeout_guard(tmp_path):
    # A rule with a catastrophic backtracking pattern
    # e.g. (a+)+b matched against aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaac
    rule = Rule(
        rule_id="backtracking",
        pattern=r"(a+)+b",
        description="Backtracking regex",
        multiline=True,
        max_window_lines=5,
        max_window_bytes=1024
    )
    expert = RuleExpert([rule])
    
    file_content = "a" * 100 + "c\n"
    test_file = tmp_path / "backtrack.txt"
    test_file.write_text(file_content, encoding="utf-8")
    
    # Measure execution time. Catastrophic backtracking usually takes seconds or minutes.
    # The complexity timeout guard should trigger within 50ms and proceed safely.
    t0 = time.perf_counter()
    results = expert.scan_file(test_file)
    t1 = time.perf_counter()
    
    assert len(results) == 0
    assert (t1 - t0) < 0.15 # Ensure it returns immediately and does not hang the scan

def test_skill_sync_expert_path_normalization(tmp_path):
    # Setup mock workspace structure
    project_root = tmp_path / "option-chain-app"
    project_root.mkdir()
    
    backend_dir = project_root / "backend"
    backend_dir.mkdir()
    
    planes_dir = backend_dir / "planes"
    planes_dir.mkdir()
    
    target_file = planes_dir / "compute.py"
    target_file.touch()
    
    expert = SkillSyncExpert(str(project_root))
    
    # 1. Exact path
    res_path, confidence, warning = expert.normalize_candidate_path(str(target_file))
    assert Path(res_path).resolve() == target_file.resolve()
    assert confidence == 1.0
    assert warning is None
    
    # 2. Project relative path
    res_path, confidence, warning = expert.normalize_candidate_path("backend/planes/compute.py")
    assert Path(res_path).resolve() == target_file.resolve()
    assert confidence == 1.0
    assert warning is None

    # 3. Duplicate root segment collapse
    res_path, confidence, warning = expert.normalize_candidate_path("backend/backend/planes/compute.py")
    assert Path(res_path).resolve() == target_file.resolve()
    assert confidence >= 0.85
    assert "duplicate" in warning.lower()

    # 4. Project folder name prepend
    res_path, confidence, warning = expert.normalize_candidate_path("option-chain-app/backend/planes/compute.py")
    assert Path(res_path).resolve() == target_file.resolve()
    assert confidence >= 0.85
    assert "redundant" in warning.lower()

    # 5. Non-existent path but parent directory exists
    res_path, confidence, warning = expert.normalize_candidate_path("backend/planes/missing.py")
    assert confidence == 0.5
    assert "parent directory found" in warning.lower()
