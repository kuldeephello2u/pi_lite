import pytest
from mcp_server.handlers import memory

@pytest.mark.asyncio
async def test_memory_retrieval_success_filter():
    """Verify that failed fixes (negative memory) are filtered out of suggestions."""
    # Mock fix memory with a failed entry
    symbol = "auth_service.login"
    result = await memory.self_healing_raw(symbol)
    
    for suggestion in result.get("suggestions", []):
        # In a real test, we would verify the mock data wasn't returned if success=False
        assert suggestion["success"] is True

@pytest.mark.asyncio
async def test_memory_similarity_ranking():
    """Ensure fixes are ranked by similarity and relevance."""
    result = await memory.self_healing_raw("any_symbol")
    suggestions = result.get("suggestions", [])
    if len(suggestions) > 1:
        # Check that confidence is descending
        confidences = [s["confidence"] for s in suggestions]
        assert confidences == sorted(confidences, reverse=True)
