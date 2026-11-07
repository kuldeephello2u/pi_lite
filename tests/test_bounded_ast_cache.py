"""Tests for BoundedASTCache in CodeImpactProvider verifying correctness, LRU bounds, and invalidation safety."""
import ast
import pytest
from pathlib import Path
from mcp_server.impact.providers.code import BoundedASTCache, _AST_CACHE, CodeImpactProvider
from mcp_server.impact.models import UnifiedImpactQuery


def test_bounded_ast_cache_hits_and_misses():
    cache = BoundedASTCache(maxsize=10)
    code = "def calculate_total(price, qty):\n    return price * qty\n"

    tree1 = cache.get_or_parse(code, filename="math.py")
    assert isinstance(tree1, ast.AST)
    assert cache.stats["misses"] == 1
    assert cache.stats["hits"] == 0
    assert cache.stats["size"] == 1

    # Second call with identical source text must produce a cache hit
    tree2 = cache.get_or_parse(code, filename="math.py")
    assert tree1 is tree2
    assert cache.stats["misses"] == 1
    assert cache.stats["hits"] == 1
    assert cache.stats["size"] == 1


def test_bounded_ast_cache_invalidation_on_content_mutation():
    """Proves that mutating file content produces a distinct SHA-256 hash, invalidating the cache and preventing stale AST reuse."""
    cache = BoundedASTCache(maxsize=10)
    v1_code = "def process():\n    return 'v1'\n"
    v2_code = "def process():\n    return 'v2_mutated'\n"

    tree_v1 = cache.get_or_parse(v1_code, filename="service.py")
    assert cache.stats["misses"] == 1

    # File mutated: new source content
    tree_v2 = cache.get_or_parse(v2_code, filename="service.py")
    assert cache.stats["misses"] == 2
    assert cache.stats["hits"] == 0
    assert cache.stats["size"] == 2
    assert tree_v1 is not tree_v2

    # Verify that tree_v2 represents the mutated AST
    ret_stmt = tree_v2.body[0].body[0]
    assert isinstance(ret_stmt, ast.Return)
    assert ret_stmt.value.value == "v2_mutated"


def test_bounded_ast_cache_lru_eviction():
    """Proves that cache capacity is strictly bounded by maxsize via LRU eviction."""
    cache = BoundedASTCache(maxsize=5)

    for i in range(10):
        code = f"x_{i} = {i}\n"
        cache.get_or_parse(code, filename=f"mod_{i}.py")

    assert cache.stats["size"] == 5
    assert cache.stats["misses"] == 10

    # Oldest entries (0 to 4) should be evicted; newest (5 to 9) should hit
    for i in range(5, 10):
        code = f"x_{i} = {i}\n"
        cache.get_or_parse(code, filename=f"mod_{i}.py")

    assert cache.stats["hits"] == 5
    assert cache.stats["size"] == 5


@pytest.mark.asyncio
async def test_code_impact_provider_e2e_ast_caching(tmp_path):
    """End-to-end test proving that CodeImpactProvider utilizes the AST cache across repeated queries."""
    _AST_CACHE.clear()
    initial_stats = _AST_CACHE.stats

    repo = tmp_path / "cache_e2e_repo"
    repo.mkdir()

    target = repo / "api.py"
    target.write_text("def handle_request():\n    pass\n", encoding="utf-8")

    caller = repo / "router.py"
    caller.write_text("from api import handle_request\ndef route():\n    handle_request()\n", encoding="utf-8")

    query = UnifiedImpactQuery(
        files=["api.py"],
        symbols=["handle_request"],
        workspace_root=str(repo),
        include_db=False,
        include_topology=False,
        include_docs=False,
    )

    provider = CodeImpactProvider()

    # Query 1 (Cold): misses occur
    res1 = await provider.analyze(query, {})
    stats1 = res1.metadata["ast_cache_stats"]
    assert stats1["misses"] >= 2  # api.py and router.py parsed

    # Query 2 (Warm): identical content hits AST cache
    res2 = await provider.analyze(query, {})
    stats2 = res2.metadata["ast_cache_stats"]
    assert stats2["hits"] >= 2  # api.py and router.py reused from cache

    # Direct callers and entity results must be identical
    assert res1.metadata["direct_callers"] == res2.metadata["direct_callers"]
    assert len(res1.entities) == len(res2.entities)


def test_ast_cache_stores_syntax_trees_only():
    """Confirms that BoundedASTCache strictly stores parsed ast.AST syntax trees and zero semantic or resolution metadata."""
    cache = BoundedASTCache(maxsize=10)
    code = "def compute(x):\n    return x * 2\n"
    tree = cache.get_or_parse(code, filename="compute.py")

    # Entry value must be a tuple of (ast.AST, entry_bytes)
    for key, val in cache._cache.items():
        assert len(key) == 2
        assert isinstance(key[0], str) and len(key[0]) == 64  # sha256 hex digest
        assert isinstance(key[1], tuple) and len(key[1]) == 3  # sys.version_info[:3]
        tree_obj, entry_sz = val
        assert isinstance(tree_obj, ast.AST)
        assert isinstance(entry_sz, int) and entry_sz > 0
        # Verify no semantic or contextual attributes are injected
        assert not hasattr(tree_obj, "resolved_callers")
        assert not hasattr(tree_obj, "worktree_identity")
        assert not hasattr(tree_obj, "confidence")


def test_ast_cache_concurrent_access():
    """Proves thread-safety and race-free concurrent read/write access to BoundedASTCache."""
    import concurrent.futures

    cache = BoundedASTCache(maxsize=50)
    snippets = [f"def worker_{i}():\n    return {i}\n" for i in range(20)]

    def worker_job(idx):
        code = snippets[idx % len(snippets)]
        tree = cache.get_or_parse(code, filename=f"w_{idx}.py")
        assert isinstance(tree, ast.AST)

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
        futures = [executor.submit(worker_job, i) for i in range(100)]
        for f in concurrent.futures.as_completed(futures):
            f.result()

    assert cache.stats["size"] <= 50
    assert cache.stats["hits"] + cache.stats["misses"] == 100


@pytest.mark.asyncio
async def test_ast_cache_cross_worktree_semantic_isolation(tmp_path):
    """Proves that reusing identical syntax trees from the AST cache across distinct worktrees never causes semantic cross-contamination."""
    _AST_CACHE.clear()

    # Worktree 1: caller.py imports target from service_alpha.py
    wt1 = tmp_path / "worktree_alpha"
    wt1.mkdir()
    (wt1 / "service_alpha.py").write_text("def target(): pass\n", encoding="utf-8")
    (wt1 / "caller.py").write_text("from service_alpha import target\ndef run(): target()\n", encoding="utf-8")

    # Worktree 2: caller.py has IDENTICAL source code text, but service_alpha does not exist; instead service_beta.py exists
    wt2 = tmp_path / "worktree_beta"
    wt2.mkdir()
    (wt2 / "service_beta.py").write_text("def target(): pass\n", encoding="utf-8")
    (wt2 / "caller.py").write_text("from service_beta import target\ndef run(): target()\n", encoding="utf-8")

    provider = CodeImpactProvider()

    # Query 1 on Worktree 1
    q1 = UnifiedImpactQuery(files=["service_alpha.py"], symbols=["target"], workspace_root=str(wt1), include_db=False, include_topology=False, include_docs=False)
    res1 = await provider.analyze(q1, {})
    callers1 = res1.metadata["direct_callers"]
    assert any("caller.py" in c for c in callers1)

    # Query 2 on Worktree 2 targeting service_beta
    q2 = UnifiedImpactQuery(files=["service_beta.py"], symbols=["target"], workspace_root=str(wt2), include_db=False, include_topology=False, include_docs=False)
    res2 = await provider.analyze(q2, {})
    callers2 = res2.metadata["direct_callers"]
    assert any("caller.py" in c for c in callers2)

    # Query 3 on Worktree 2 targeting service_alpha (which does NOT exist in wt2)
    # Must NOT return caller.py as STATIC_RESOLVED via cached semantic leakage!
    q3 = UnifiedImpactQuery(files=["service_alpha.py"], symbols=["target"], workspace_root=str(wt2), include_db=False, include_topology=False, include_docs=False)
    res3 = await provider.analyze(q3, {})
    # Verify no caller in Worktree 2 is marked as STATIC_RESOLVED for service_alpha
    static_resolved_entities = [e for e in res3.entities if e.resolution_evidence == "STATIC_RESOLVED"]
    assert len(static_resolved_entities) == 0
    # Any caller found must be classified as an unlinked heuristic match
    for e in res3.entities:
        assert e.resolution_evidence == "HEURISTIC_TEXTUAL"
        assert e.confidence == 0.35


def test_ast_cache_byte_budget_eviction():
    """Proves that exceeding max_bytes triggers automatic LRU eviction even when maxsize entry count is not reached."""
    # 5 entries max, but only 10,000 bytes budget (~9 entries of 1,024 bytes will exceed it)
    cache = BoundedASTCache(maxsize=100, max_bytes=10000, max_entry_bytes=50000)

    for i in range(15):
        code = f"var_{i} = {i}\n"
        cache.get_or_parse(code, filename=f"m_{i}.py")

    assert cache.stats["bytes_used"] <= 10000
    assert cache.stats["evictions"] > 0
    assert cache.stats["size"] < 15


def test_ast_cache_oversized_entry_rejection():
    """Proves that individual AST entries exceeding max_entry_bytes are parsed and returned but rejected from cache retention."""
    cache = BoundedASTCache(maxsize=10, max_bytes=100000, max_entry_bytes=2048)
    huge_source = "data = " + str(list(range(500))) + "\n"

    tree = cache.get_or_parse(huge_source, filename="huge.py")
    assert isinstance(tree, ast.AST)
    # Must NOT be retained in cache because estimated AST bytes exceed max_entry_bytes
    assert cache.stats["size"] == 0
    assert cache.stats["misses"] == 1
    assert cache.stats["bytes_used"] == 0
    assert cache.stats["oversized_rejections"] == 1


def test_ast_cache_telemetry_metrics():
    """Verifies that stats exposes hits, misses, evictions, oversized_rejections, bytes_used, multiplier, and peak_rss_mb."""
    cache = BoundedASTCache(maxsize=10, max_bytes=50000, max_entry_bytes=2000, multiplier=48)
    st = cache.stats

    assert st["multiplier"] == 48
    assert st["max_bytes"] == 50000
    assert st["max_entry_bytes"] == 2000
    assert st["oversized_rejections"] == 0
    assert "peak_rss_mb" in st
    assert isinstance(st["peak_rss_mb"], float) and st["peak_rss_mb"] > 0.0


def test_ast_cache_concurrent_parsing_and_eviction():
    """Proves thread-safety and byte conservation under concurrent parsing with active eviction."""
    import concurrent.futures

    # Small byte budget so 20 threads parsing 50 distinct files will repeatedly trigger evictions
    cache = BoundedASTCache(maxsize=20, max_bytes=25000, max_entry_bytes=5000, multiplier=48)

    def worker_job(worker_id):
        results = []
        for i in range(10):
            # Mix shared and unique code snippets
            code = f"def fn_{worker_id}_{i}():\n    return {i * worker_id}\n"
            tree = cache.get_or_parse(code, filename=f"w_{worker_id}_{i}.py")
            assert isinstance(tree, ast.AST)
            results.append(tree)
        return len(results)

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
        futures = [executor.submit(worker_job, w) for w in range(15)]
        for f in concurrent.futures.as_completed(futures):
            assert f.result() == 10

    st = cache.stats
    assert st["size"] <= 20
    assert st["bytes_used"] <= 25000
    assert st["evictions"] > 0
    assert st["hits"] + st["misses"] == 150
    # Bytes used must equal the sum of bytes of currently held entries
    actual_held_bytes = sum(b for _, b in cache._cache.values())
    assert st["bytes_used"] == actual_held_bytes
