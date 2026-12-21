"""Manual smoke test: real MCP client over Streamable HTTP."""
import asyncio
import json
from pathlib import Path

from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamablehttp_client

BASE = "http://127.0.0.1:8765"
TOKEN = Path(__file__).resolve().parent.parent.joinpath("token.txt").read_text().strip()


async def main() -> None:
    async with streamablehttp_client(
        BASE + "/mcp", headers={"Authorization": f"Bearer {TOKEN}"}
    ) as (reader, writer, _):
        async with ClientSession(reader, writer) as session:
            init = await session.initialize()
            print("server:", init.serverInfo.name)
            tools = await session.list_tools()
            print("tools:", [t.name for t in tools.tools])

            result = await session.call_tool("search_restaurants", {
                "city": "Bengaluru", "veg_only": True, "max_eta_minutes": 30, "limit": 2,
            })
            data = result.structuredContent
            print("restaurants:", data.get("count"), [r["name"] for r in data.get("restaurants", [])])

            menu = await session.call_tool("get_menu", {"restaurant_id": "R001", "only_safe": True})
            print("safe dishes at R001:", menu.structuredContent.get("count"))

            added = await session.call_tool("add_to_cart", {"dish_id": "D0003"})
            print("add:", added.structuredContent.get("ok"), "total", added.structuredContent.get("total"))

            preview = await session.call_tool("preview_order", {})
            cid = preview.structuredContent.get("confirmation_id")
            print("preview:", cid)

            bad = await session.call_tool("place_order", {"confirmation_id": "bogus"})
            print("bad place:", bad.structuredContent.get("code"))

            good = await session.call_tool("place_order", {"confirmation_id": cid})
            order = good.structuredContent.get("order", {})
            print("good place:", good.structuredContent.get("ok"), order.get("id"), order.get("status"))

            tracked = await session.call_tool("track_order", {})
            print("track:", tracked.structuredContent.get("order", {}).get("status"))


if __name__ == "__main__":
    asyncio.run(main())
