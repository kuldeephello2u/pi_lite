import asyncio
import sys
import os
sys.path.append(os.getcwd())
from mcp_server.server import suggest_refactor

async def run():
    res = await suggest_refactor(workspace='/home/kuldeep/Desktop/code/option-chain-app')
    print(res)

asyncio.run(run())
