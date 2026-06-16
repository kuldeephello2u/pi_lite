import asyncio
import os
import sys
from pathlib import Path

# Add project root to sys.path
PI_LITE_ROOT = Path(__file__).resolve().parents[1]
if str(PI_LITE_ROOT) not in sys.path:
    sys.path.insert(0, str(PI_LITE_ROOT))

from mcp_server.server import explore_repository

async def main():
    # Make sure we have an API key set
    api_key = os.getenv("GROQ_API_KEY") or os.getenv("GEMINI_API_KEY")
    if not api_key:
        print("⚠️ Warning: Neither GROQ_API_KEY nor GEMINI_API_KEY is configured in the environment.")
        print("Please export one of them to run a live API exploration test.")
        print("Running mock configuration check...")
        
        # Test missing key response
        res = await explore_repository(query="test query")
        print("Missing API Key Response:")
        print(res)
        return
        
    print(f"🔑 API Key found! Using provider: {'gemini' if os.getenv('GEMINI_API_KEY') else 'groq'}")
    
    query = "find the database connection url in backend/db"
    print(f"🔍 Running explore_repository with query: '{query}'...")
    
    res = await explore_repository(query=query, workspace="/home/kuldeep/Desktop/code/option-chain-app")
    print("\n=== Tool Output ===")
    print(res)

if __name__ == "__main__":
    asyncio.run(main())
