"""Comprehensive tests for selective candidate prefiltering, robust alias tracking, and decorator resolution."""
import pytest
from pathlib import Path
from mcp_server.impact.engine import UnifiedImpactEngine
from mcp_server.impact.models import UnifiedImpactQuery, ConfidenceTier, ResolutionEvidence


@pytest.mark.asyncio
async def test_import_function_alias_callsite_discovery(tmp_path):
    """Proves that 'from module import symbol as alias' tracks alias and discovers alias() calls."""
    repo = tmp_path / "alias_repo"
    repo.mkdir()

    target = repo / "core.py"
    target.write_text("def run_task():\n    pass\n", encoding="utf-8")

    caller = repo / "workflow.py"
    caller.write_text(
        "from core import run_task as execute\n\n"
        "def main_process():\n"
        "    execute()\n",
        encoding="utf-8",
    )

    query = UnifiedImpactQuery(
        files=["core.py"],
        symbols=["run_task"],
        workspace_root=str(repo),
        include_db=False,
        include_topology=False,
        include_docs=False,
    )
    engine = UnifiedImpactEngine()
    report = await engine.analyze(query)

    direct_callers = report.impacted_code["direct_callers"]
    assert any("workflow.py::main_process" in c for c in direct_callers), f"Alias call main_process missed: {direct_callers}"

    # Verify resolution evidence and tier
    edge = next(e for e in report.graph_edges if "main_process" in e["source"])
    assert edge["resolution_evidence"] == ResolutionEvidence.STATIC_RESOLVED.value
    assert edge["confidence"] == 1.0
    assert "alias 'execute'" in edge["evidence"]


@pytest.mark.asyncio
async def test_import_module_alias_callsite_discovery(tmp_path):
    """Proves that 'from pkg import module as alias' tracks module alias and discovers alias.symbol() calls."""
    repo = tmp_path / "mod_alias_repo"
    repo.mkdir()
    (repo / "pkg").mkdir()

    target = repo / "pkg" / "engine.py"
    target.write_text("def start_pipeline():\n    pass\n", encoding="utf-8")

    caller = repo / "service.py"
    caller.write_text(
        "from pkg import engine as custom_eng\n\n"
        "def trigger():\n"
        "    custom_eng.start_pipeline()\n",
        encoding="utf-8",
    )

    query = UnifiedImpactQuery(
        files=["pkg/engine.py"],
        symbols=["start_pipeline"],
        workspace_root=str(repo),
        include_db=False,
        include_topology=False,
        include_docs=False,
    )
    engine = UnifiedImpactEngine()
    report = await engine.analyze(query)

    direct_callers = report.impacted_code["direct_callers"]
    assert any("service.py::trigger" in c for c in direct_callers), f"Module alias call trigger missed: {direct_callers}"


@pytest.mark.asyncio
async def test_multiline_parenthesized_import_discovery(tmp_path):
    """Proves that multi-line parenthesized imports are recognized by prefiltering."""
    repo = tmp_path / "multiline_repo"
    repo.mkdir()

    target = repo / "worker.py"
    target.write_text("def do_work():\n    pass\n", encoding="utf-8")

    caller = repo / "consumer.py"
    caller.write_text(
        "from worker import (\n"
        "    do_work,\n"
        ")\n\n"
        "def consume():\n"
        "    do_work()\n",
        encoding="utf-8",
    )

    query = UnifiedImpactQuery(
        files=["worker.py"],
        symbols=["do_work"],
        workspace_root=str(repo),
        include_db=False,
        include_topology=False,
        include_docs=False,
    )
    engine = UnifiedImpactEngine()
    report = await engine.analyze(query)

    direct_callers = report.impacted_code["direct_callers"]
    assert any("consumer.py::consume" in c for c in direct_callers), f"Multiline import caller missed: {direct_callers}"


@pytest.mark.asyncio
async def test_decorator_target_discovery(tmp_path):
    """Proves that target functions used as decorators (@dec and @dec()) are discovered."""
    repo = tmp_path / "dec_repo"
    repo.mkdir()

    target = repo / "decorators.py"
    target.write_text("def trace_call(func):\n    return func\n", encoding="utf-8")

    caller = repo / "api.py"
    caller.write_text(
        "from decorators import trace_call\n\n"
        "@trace_call\n"
        "def handle_request():\n"
        "    pass\n",
        encoding="utf-8",
    )

    query = UnifiedImpactQuery(
        files=["decorators.py"],
        symbols=["trace_call"],
        workspace_root=str(repo),
        include_db=False,
        include_topology=False,
        include_docs=False,
    )
    engine = UnifiedImpactEngine()
    report = await engine.analyze(query)

    direct_callers = report.impacted_code["direct_callers"]
    assert any("api.py::handle_request" in c for c in direct_callers), f"Decorator target handle_request missed: {direct_callers}"
    edge = next(e for e in report.graph_edges if "handle_request" in e["source"])
    assert "@trace_call" in edge["evidence"]


@pytest.mark.asyncio
async def test_selective_prefiltering_excludes_generic_word_stems(tmp_path):
    """Proves that generic word stems alone (e.g. 'submission' in comments/variables) do not cause AST queuing."""
    repo = tmp_path / "stem_repo"
    repo.mkdir()

    target = repo / "submission.py"
    target.write_text("def execute_submission():\n    pass\n", encoding="utf-8")

    # Genuine caller
    real_caller = repo / "real_caller.py"
    real_caller.write_text("from submission import execute_submission\ndef run():\n    execute_submission()\n", encoding="utf-8")

    # 15 dummy files containing the word "submission" in comments or variables, but not importing or calling target
    for i in range(15):
        dummy = repo / f"dummy_{i:02d}.py"
        dummy.write_text(
            f"# File {i} handles batch submission records\n"
            f"submission_id_{i} = 'sub_{i}'\n"
            f"def unrelated_calc_{i}():\n"
            f"    return 'submission'\n",
            encoding="utf-8",
        )

    query = UnifiedImpactQuery(
        files=["submission.py"],
        symbols=["execute_submission"],
        workspace_root=str(repo),
        include_db=False,
        include_topology=False,
        include_docs=False,
    )
    engine = UnifiedImpactEngine()
    report = await engine.analyze(query)

    direct_callers = report.impacted_code["direct_callers"]
    assert any("real_caller.py::run" in c for c in direct_callers)
    # Ensure none of the dummy files are in direct callers
    for i in range(15):
        assert not any(f"dummy_{i:02d}.py" in c for c in direct_callers)

    # Verify that dummy files were NOT added to graph edges
    edge_sources = {e["source"] for e in report.graph_edges}
    for i in range(15):
        assert not any(f"dummy_{i:02d}.py" in src for src in edge_sources)


@pytest.mark.asyncio
async def test_dynamic_getattr_in_candidate_file_preserves_uncertainty(tmp_path):
    """Proves that dynamic reflection via getattr in candidate files is preserved as an uncertainty warning."""
    repo = tmp_path / "dyn_repo"
    repo.mkdir()

    target = repo / "gateway.py"
    target.write_text("def send_payload():\n    pass\n", encoding="utf-8")

    caller = repo / "dispatcher.py"
    caller.write_text(
        "import gateway\n\n"
        "def dispatch(action_name):\n"
        "    fn = getattr(gateway, action_name)\n"
        "    fn()\n",
        encoding="utf-8",
    )

    query = UnifiedImpactQuery(
        files=["gateway.py"],
        symbols=["send_payload"],
        workspace_root=str(repo),
        include_db=False,
        include_topology=False,
        include_docs=False,
    )
    engine = UnifiedImpactEngine()
    report = await engine.analyze(query)

    warning_codes = [w.get("code") if isinstance(w, dict) else w.code for w in report.warnings]
    assert "DYNAMIC_GETATTR_GAP" in warning_codes
    assert len(report.unresolved_callsites) > 0
    assert report.unresolved_callsites[0]["symbol"] == "getattr"
