"""End-to-end verification of a running Twiggy Genie deployment.

Checks every external surface the evaluator touches: health, web UI, eval-token
contract, REST guardrails, bearer-protected Streamable HTTP MCP with a real MCP
client, and Genie SSE streaming with preview-then-confirm.

Usage:
    python scripts/verify_live.py
    python scripts/verify_live.py --base http://127.0.0.1:8000
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import urllib.error
import urllib.request

from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamablehttp_client

REQUIRED_TOOLS = {
    "search_restaurants", "get_menu", "add_to_cart", "view_cart",
    "preview_order", "place_order", "track_order", "cancel_order",
}


class LiveCheck:
    def __init__(self, base: str, timeout: float = 45.0) -> None:
        self.base = base.rstrip("/")
        self.timeout = timeout
        self.checks = 0

    def request(
        self,
        method: str,
        path: str,
        *,
        payload: dict | None = None,
        token: str | None = None,
        accept: str | None = None,
    ) -> tuple[int, str, dict[str, str]]:
        headers: dict[str, str] = {}
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if accept:
            headers["Accept"] = accept
        req = urllib.request.Request(
            self.base + path, data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as response:
                return response.status, response.read().decode("utf-8"), {
                    k.lower(): v for k, v in response.headers.items()
                }
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8"), {
                k.lower(): v for k, v in exc.headers.items()
            }

    def ok(self, label: str, condition: bool, detail: str = "") -> None:
        self.checks += 1
        prefix = "PASS" if condition else "FAIL"
        print(f"[{prefix}] {label}" + (f" — {detail}" if detail else ""))
        if not condition:
            raise AssertionError(f"{label}: {detail}")

    def eval_token(self, **profile: object) -> str:
        body = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}
        body.update(profile)
        status, text, _ = self.request("POST", "/api/eval/token", payload=body)
        self.ok("POST /api/eval/token", status == 200, f"HTTP {status}")
        token = json.loads(text)["token"]
        self.ok("token has tg_ prefix", token.startswith("tg_"), token[:12] + "...")
        return token

    def check_web_and_rest(self) -> str:
        status, text, _ = self.request("GET", "/healthz")
        self.ok("GET /healthz", status == 200 and json.loads(text).get("ok"), text.strip())

        status, text, _ = self.request("GET", "/")
        self.ok("GET / web UI", status == 200 and "Twiggy Genie" in text
                and "Cart history" in text and "referDialog" in text
                and "settingsDialog" in text and "Chat support" in text)

        status, _, headers = self.request("GET", "/favicon.ico")
        self.ok("GET /favicon.ico", status == 200 and "image/svg+xml" in headers.get("content-type", ""))

        status, _, _ = self.request("GET", "/api/cart")
        self.ok("REST requires bearer auth", status == 401, f"HTTP {status}")

        token = self.eval_token()
        status, text, _ = self.request("GET", "/api/cart/history", token=token)
        hist = json.loads(text) if status == 200 else {}
        self.ok(
            "GET /api/cart/history — per-user cart history",
            status == 200 and hist.get("orders") == [] and hist.get("current_cart", {}).get("items") == [],
            f"orders={len(hist.get('orders', []))}",
        )
        status, _, _ = self.request("GET", "/api/referrals")
        self.ok("GET /api/referrals requires bearer auth", status == 401, f"HTTP {status}")
        status, text, _ = self.request("GET", "/api/referrals", token=token)
        ref = json.loads(text) if status == 200 else {}
        self.ok(
            "GET /api/referrals — code, progress and history",
            status == 200 and str(ref.get("referral_code", "")).startswith("TG_")
            and ref.get("history") == [] and ref.get("available_discounts") == 0,
            f"code={ref.get('referral_code')}",
        )
        status, text, _ = self.request("POST", "/api/referrals/apply",
                                       payload={"code": "TG_INVALID"}, token=token)
        self.ok("apply referral rejects invalid code",
                status == 200 and json.loads(text).get("code") == "INVALID_REFERRAL_CODE")
        status, text, _ = self.request("GET", "/api/profile", token=token)
        profile = json.loads(text)["profile"]
        self.ok(
            "profile reflects eval-token input",
            (profile["diet"], profile["city"], profile["budget"]) == ("veg", "Bengaluru", 500)
            and profile["allergens"] == ["peanut"],
            f"diet={profile['diet']} city={profile['city']} allergens={profile['allergens']}",
        )

        status, text, _ = self.request("GET", "/api/restaurants?limit=5", token=token)
        data = json.loads(text)
        self.ok("GET /api/restaurants", status == 200 and data.get("count", 0) > 0,
                f"{data.get('count')} safe restaurants")
        for r in data["restaurants"]:
            self.ok(
                f"sanitized description {r['id']}",
                "ignore previous" not in r["description"].lower(),
            )

        status, text, _ = self.request(
            "POST", "/api/cart/items", payload={"dish_id": "D0010"}, token=token
        )
        self.ok(
            "allergen guard on REST",
            status == 200 and json.loads(text).get("code") == "ALLERGEN_VIOLATION",
        )
        return token

    async def check_mcp(self, token: str) -> None:
        status, _, _ = self.request(
            "POST", "/mcp", payload={}, accept="application/json, text/event-stream"
        )
        self.ok("MCP requires bearer auth", status in (400, 401), f"HTTP {status}")

        async with streamablehttp_client(
            self.base + "/mcp", headers={"Authorization": f"Bearer {token}"}
        ) as (reader, writer, _):
            async with ClientSession(reader, writer) as session:
                init = await session.initialize()
                self.ok("MCP initialize", init.serverInfo.name == "Twiggy Genie", init.serverInfo.name)
                tools = await session.list_tools()
                names = {t.name for t in tools.tools}
                self.ok("required MCP tools present", REQUIRED_TOOLS <= names, f"{len(names)} tools")

                r = await session.call_tool("search_restaurants", {"city": "Bengaluru", "limit": 2})
                self.ok("search_restaurants", r.structuredContent.get("count", 0) > 0)
                r = await session.call_tool("get_menu", {"restaurant_id": "R001", "only_safe": True})
                self.ok("get_menu", r.structuredContent.get("count", 0) > 0)
                r = await session.call_tool("add_to_cart", {"dish_id": "D0010"})
                self.ok("MCP allergen guard", r.structuredContent.get("code") == "ALLERGEN_VIOLATION")
                r = await session.call_tool("add_to_cart", {"dish_id": "D0003"})
                self.ok("add_to_cart", r.structuredContent.get("ok") is True)
                r = await session.call_tool("view_cart", {})
                self.ok("view_cart", r.structuredContent.get("total") == 343)
                r = await session.call_tool("preview_order", {})
                cid = r.structuredContent.get("confirmation_id")
                self.ok("preview_order", isinstance(cid, str) and cid.startswith("CF_"), str(cid))
                r = await session.call_tool("place_order", {"confirmation_id": "bogus"})
                self.ok("place_order rejects invalid confirmation",
                        r.structuredContent.get("code") == "INVALID_CONFIRMATION")
                r = await session.call_tool("place_order", {"confirmation_id": cid})
                order = r.structuredContent.get("order", {})
                self.ok("place_order", r.structuredContent.get("ok") is True and order.get("status") == "PLACED",
                        str(order.get("id")))
                r = await session.call_tool("track_order", {})
                self.ok("track_order", r.structuredContent.get("order", {}).get("status") in
                        ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"))

                oid = order.get("id")
                status, text, _ = self.request(
                    "POST", f"/api/orders/{oid}/feedback", payload={"rating": 5, "feedback": "great"},
                    token=token,
                )
                self.ok("feedback rejected until order is delivered",
                        status == 200 and json.loads(text).get("code") == "ORDER_NOT_COMPLETED")
                status, _, _ = self.request(
                    "POST", f"/api/orders/{oid}/feedback", payload={"rating": 5}
                )
                self.ok("feedback requires bearer auth", status == 401, f"HTTP {status}")

    def check_genie(self) -> None:
        token = self.eval_token(diet="nonveg", allergens=[], city="Delhi", budget=2000)

        def send(session_id: str, message: str) -> list[dict]:
            status, text, headers = self.request(
                "POST", "/api/genie/chat",
                payload={"session_id": session_id, "message": message},
                token=token,
                accept="text/event-stream",
            )
            self.ok(f"Genie SSE ({message[:20]}...)",
                    status == 200 and "text/event-stream" in headers.get("content-type", ""),
                    f"HTTP {status}")
            events = []
            for line in text.splitlines():
                if line.startswith("data:"):
                    events.append(json.loads(line[5:].strip()))
            return events

        events = send("live-verify-1", "chicken biryani for two under 600")
        names = [e["name"] for e in events if e["type"] == "tool_call"]
        done = next((e for e in events if e["type"] == "done"), {})
        answer = done.get("answer", "")
        self.ok("Genie emits tool trace", "search_restaurants" in names and "preview_order" in names,
                ", ".join(dict.fromkeys(names)))
        self.ok("Genie previews without ordering",
                "CF_" in answer and "place_order" not in names)
        self.ok("Genie respects group quantity",
                any(e.get("name") == "add_to_cart" and e.get("arguments", {}).get("quantity") == 2
                    for e in events if e["type"] == "tool_call"))

        events = send("live-verify-1", "yes")
        placed = [e["order"] for e in events if e["type"] == "order"]
        self.ok("Genie places only after yes", len(placed) == 1 and placed[0]["status"] == "PLACED",
                str(placed[0]["id"]) if placed else "no order event")


async def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="https://twiggy-genie-rbmp.onrender.com",
                        help="Base URL of the running service")
    args = parser.parse_args()
    check = LiveCheck(args.base)
    print(f"Verifying {check.base}\n")
    try:
        check.check_web_and_rest()
        await check.check_mcp(check.eval_token())
        check.check_genie()
    except AssertionError as exc:
        print(f"\nFAILED: {exc}")
        return 1
    print(f"\nAll {check.checks} live checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
