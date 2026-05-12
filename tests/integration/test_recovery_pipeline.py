import pytest
import asyncio
import os
import subprocess
import time
import uuid
from mcp_server.rpc_client import RPCClient
from mcp_server.handlers.perception import perceive_raw
from mcp_server.core.xray.advisory import build_perception_response



@pytest.mark.asyncio
async def test_self_healing_pipeline(pi_substrate):
    fabric = pi_substrate
    
    # 1. Record a historical fix in the substrate
    try:
        symbol = "auth.validate_token"
        import uuid
        await fabric.rpc.call("record_fix", {
            "id": uuid.uuid4().hex,
            "symbol_id": symbol,
            "problem_pattern": "Token can be None",
            "fix_summary": "Add null check for token",
            "files_changed": ["auth.py"],
            "embedding": [0.1, 0.2, 0.3],
            "timestamp": int(time.time()),
            "success": True
        }, timeout=30.0)
    except Exception as e:
        # If it fails, capture server output before raising
        raise
    
    # 2. Trigger perception retrieval (includes self-healing)
    raw_response = await perceive_raw(symbol)
    
    # 3. Build the final response
    response = build_perception_response(raw_response)
    
    # 4. Verify the pipeline integrity
    # Risk might be 'low' if confidence is high or vice versa
    assert response["insight"]["risk"] in ["low", "medium"]
    assert len(response["data"]["self_healing"]["suggestions"]) > 0
    
    suggestion = response["data"]["self_healing"]["suggestions"][0]
    assert suggestion["node"] == symbol
    assert "Add null check" in suggestion["fix"]
    
    # Verify action is present
    assert any("Healing:" in a for a in response["actions"])

@pytest.mark.asyncio
async def test_self_healing_fallback_pipeline(pi_substrate):
    fabric = pi_substrate
    
    # Query a symbol with NO history
    symbol = "non_existent_symbol_123"
    raw_response = await perceive_raw(symbol)
    response = build_perception_response(raw_response)
    
    # Verify fallback hint
    assert response["insight"]["risk"] in ["low", "medium"]
    assert len(response["data"]["self_healing"]["suggestions"]) >= 1
    suggestions = response["data"]["self_healing"]["suggestions"]
    assert any("validation" in s["fix"].lower() or "Consider" in s["fix"] for s in suggestions)
    # The node name for fallback is usually "Unknown" or the symbol name itself depending on path
    assert any(s["node"] in ["Unknown", "General Architecture", symbol] for s in suggestions)
