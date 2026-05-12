import pytest
from mcp_server.core.xray.advisory import build_self_healing_response

def test_self_healing_response_formatting():
    # Simulate the raw response from self_healing_raw
    raw = {
        "symbol": "auth.validate_token",
        "path_suggestions": [
            {
                "path": "auth.validate_token -> session.create",
                "suggestions": [
                    {
                        "node": "session.create",
                        "fix": "Add null check for token",
                        "confidence": 0.86,
                        "reason": "Matched previous fix"
                    }
                ]
            }
        ]
    }
    
    response = build_self_healing_response(raw)
    
    # 1. Verify standard response structure
    assert response["summary"].startswith("Detected 1 self-healing opportunities")
    assert response["insight"]["risk"] == "medium"
    assert response["insight"]["confidence"] == 0.85
    
    # 2. Verify actions are populated (Fixes the silent failure)
    assert len(response["actions"]) > 0
    assert "Healing: Add null check for token in session.create" in response["actions"][0]
    
    # 3. Verify data payload
    assert response["data"]["symbol"] == "auth.validate_token"
    assert len(response["data"]["suggestions"]) == 1
    assert response["data"]["suggestions"][0]["node"] == "session.create"

def test_self_healing_empty_response():
    raw = {
        "symbol": "auth.validate_token",
        "path_suggestions": []
    }
    
    response = build_self_healing_response(raw)
    
    assert "No immediate healing patterns found" in response["summary"]
    assert response["insight"]["risk"] == "low"
    assert len(response["actions"]) == 0
    assert len(response["data"]["suggestions"]) == 0
