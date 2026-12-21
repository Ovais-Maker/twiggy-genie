import asyncio
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db
from app.auth import current_user_id
from app.main import mcp


async def main():
    user = db.q1("SELECT * FROM users ORDER BY created_at DESC LIMIT 1")
    current_user_id.set(user["id"])
    try:
        result = await mcp._tool_manager.call_tool(
            "search_restaurants",
            {"city": "Bengaluru", "veg_only": True, "max_price": 300, "max_eta_minutes": 30, "limit": 5},
            context=None,
            convert_result=True,
        )
        print(result)
    except Exception:
        traceback.print_exc()


asyncio.run(main())
