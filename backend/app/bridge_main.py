"""Start the isolated MCP bridge even when a client ignores its configured cwd."""
import asyncio
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app.services.tool_bridge import serve

    asyncio.run(serve(sys.argv[1:]))
