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
