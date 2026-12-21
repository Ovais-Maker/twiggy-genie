"""Manual smoke test: real MCP client over Streamable HTTP.

Start the server on port 8765, then run this script. A fresh eval token is
created automatically; set TWIGGY_TOKEN to reuse an existing one.
"""
import asyncio
import json
import os
import urllib.request

from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamablehttp_client

BASE = os.getenv("TWIGGY_BASE_URL", "http://127.0.0.1:8765")


def new_token() -> str:
    token = os.getenv("TWIGGY_TOKEN")
    if token:
        return token
    req = urllib.request.Request(
        BASE + "/api/eval/token",
        data=json.dumps({"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as response:
        return json.load(response)["token"]


async def main() -> None:
    token = new_token()
    print("token:", token[:12] + "...")
    async with streamablehttp_client(
        BASE + "/mcp", headers={"Authorization": f"Bearer {token}"}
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
