"""Genie: a multi-turn food-ordering agent that uses the MCP tools.

The planner can be deterministic (default, zero cost) or LLM-assisted. In both
modes every side effect goes through the MCP tool registry, so the in-code
guardrails, per-user isolation and confirmation flow are identical to those
used by Claude Desktop / MCP Inspector.
"""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Callable

from . import db, llm
from .auth import current_user_id
from .guards import ALLERGEN_ALIASES, diet_allows, normalize_allergens, signals_allergen
from .mcp_server import FastMCP

MCP_SERVER: FastMCP | None = None
SESSIONS: dict[str, "SessionState"] = {}
_SESSION_LOCK = threading.Lock()

WORD_NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "a": 1, "an": 1,
    # Hinglish numbers (bonus: voice/Hinglish ordering).
    "ek": 1, "do": 2, "teen": 3, "char": 4, "paanch": 5, "chhah": 6,
}
CUISINE_WORDS = [
    ("biryani", "Biryani"), ("chinese", "Chinese"), ("south indian", "South Indian"),
    ("dosa", "South Indian"), ("idli", "South Indian"), ("north indian", "North Indian"),
    ("dessert", "Desserts"), ("desserts", "Desserts"), ("sweet", "Desserts"),
    ("healthy", "Healthy"), ("salad", "Healthy"), ("street food", "Street Food"),
    ("chaat", "Street Food"), ("seafood", "Seafood"), ("prawn", "Seafood"),
]
DISH_WORDS = [
    "fried rice", "biryani", "dosa", "curry", "upma", "paneer", "chaat",
    "ice cream", "brownie", "cheesecake", "cake", "noodles", "salad",
    "sandwich", "idli", "vada", "samosa", "pakora", "tikka", "kebab",
    "thali", "paratha", "kheer", "halwa", "pizza", "roll", "bowl", "sweet",
]
CONFIRM_WORDS = re.compile(
    r"^(yes|yeah|yep|y|ok|okay|confirmed|confirm|place it|place the order|"
    r"go ahead|do it|approve|final|sure|please do)\b",
    re.IGNORECASE,
)

# Bonus: Hinglish input is normalised to the English cues the planner already
# understands. Order matters — multi-word intents are handled before single words.
HINGLISH_REPLACEMENTS: list[tuple[str, str]] = [
    (r"\b(?:pehle jaisa|roz wala|har roz|roz ka)\b", "usual"),
    (r"\b(?:kahan hai|kidhar hai|kahan pahuncha)\b", "track"),
    (r"\b(?:cancel karo|vapis karo|wapas karo|radd karo)\b", "cancel"),
    (r"\b(\d{2,5})\s*(?:se kam|se less|ke andar|ke bajoat)\b", r"under \1"),
    (r"\b(?:kam mirch|kam spicy|komal)\b", "less spicy"),
    (r"\b(?:teekha|tikha|masaledar|mirchi)\b", "spicy"),
    (r"\b(?:moong phali|moongphali|mung phali)\b", "peanut"),
    (r"\b(?:jhinga|jhingsa)\b", "prawn"),
    (r"\b(?:anda|ando)\b", "egg"),
    (r"\b(?:doodh)\b", "milk"),
    (r"\b(?:kaju)\b", "cashew"),
    (r"\b(?:badam)\b", "almond"),
    (r"\b(?:shudh|shuddh)\b", "pure"),
    (r"\b(?:kuch achha|kuch acha|koi achha)\b", "something nice"),
    (r"\b(?:bina)\b", "without"),
    (r"\b(?:chahiye|chaie|chaheye|mangao|manga do)\b", "order"),
    (r"\b(?:haan ji|ji haan|haan|theek hai|theek|kar do|karo)\b", "yes"),
]


def _normalize_hinglish(text: str) -> str:
    """Map common Hinglish phrases onto the planner's English cue vocabulary."""
    lowered = text.lower()
    for pattern, replacement in HINGLISH_REPLACEMENTS:
        lowered = re.sub(pattern, replacement, lowered)
    return lowered


def set_mcp_server(server: FastMCP) -> None:
    global MCP_SERVER
    MCP_SERVER = server


@dataclass
class Plan:
    action: str = "order"
    cuisine: str | None = None
    dish_query: str | None = None
    restaurant_query: str | None = None
    quantity: int | None = None
    spice_min: int | None = None
    spice_max: int | None = None
    max_price: int | None = None
    max_eta: int | None = None
    max_total: int | None = None
    veg: bool = False
    jain: bool = False
    dessert: bool = False
    light: bool = False
    confirmation_yes: bool = False
    allergy_mention: str | None = None
    requested_allergen: str | None = None
    clarifying_question: str | None = None


@dataclass
class SessionState:
    confirmation_id: str | None = None
    cart: dict[str, Any] = field(default_factory=dict)
    restaurant_id: str | None = None
    last_dish_query: str | None = None
    quantity: int = 1
    turns: int = 0
    usage: dict[str, float] = field(default_factory=dict)
    cart_view: dict[str, Any] = field(default_factory=dict)
    last_restaurant_name: str | None = None


def get_session(session_id: str) -> SessionState:
    with _SESSION_LOCK:
        if session_id not in SESSIONS:
            SESSIONS[session_id] = SessionState()
        return SESSIONS[session_id]


def _mentioned_allergens(text: str) -> set[str]:
    found: set[str] = set()
    for alias, canonical in ALLERGEN_ALIASES.items():
        if re.search(r"\b" + re.escape(alias) + r"\b", text, re.IGNORECASE):
            found.add(canonical)
    return found


def _detect_quantity(text: str) -> int | None:
    lowered = text.lower()
    num = r"(\d+|one|two|three|four|five|six|seven|eight|nine|ten|ek|do|teen|char|paanch|chhah)"
    # Group/party phrasing: "for 3 people", "party of 6", "we are 5 people",
    # "feed 4", "4 logon ke liye" (Hinglish). Avoid ETA-like "for 30 min".
    group_patterns = [
        rf"\b(?:for|feed|feeds|serve|serves|serving|party\s+of|table\s+for|we\s+are)\s+{num}\s*"
        r"(?:people|persons?|log|logo|logon|guests?|folks?|diners?)?\b",
        rf"\b{num}\s+(?:people|persons?|log|logo|logon|guests?|folks?|diners?)\b",
    ]
    for pattern in group_patterns:
        m = re.search(pattern, lowered)
        if not m:
            continue
        tail = lowered[m.end(): m.end() + 10]
        if re.match(r"\s*(?:min|mins|minute|minutes|hr|hrs|hour|hours|km)\b", tail):
            continue
        token = m.group(1).lower()
        qty = int(token) if token.isdigit() else WORD_NUMBERS.get(token)
        if qty and 1 <= qty <= 20:
            return qty

    patterns = [
        rf"\b{num}\s+"
        r"(?:[a-z]+\s+){0,2}?(?:biryanis?|biryani|biryanies|dosas?|dishes|items|"
        r"portions|pieces|servings|curr(?:y|ies)?|cakes?|plates?|bowls?)\b",
    ]
    for pattern in patterns:
        m = re.search(pattern, lowered)
        if m:
            token = m.group(1).lower()
            qty = int(token) if token.isdigit() else WORD_NUMBERS.get(token)
            if qty and 1 <= qty <= 20:
                return qty
    return None


def _detect_dish_query(text: str) -> str | None:
    words = sorted(DISH_WORDS, key=len, reverse=True)
    matched = [w for w in words if re.search(r"\b" + re.escape(w) + r"\b", text)]
    if not matched:
        return None
    # Prefer the most specific dish noun (longest match first).
    primary = matched[0]
    protein = next(
        (p for p in ("paneer", "chicken", "mutton", "egg", "prawn", "veg", "vegetable", "hyderabadi")
         if re.search(r"\b" + p + r"\b", text)),
        None,
    )
    if protein and protein not in primary:
        return f"{protein} {primary}"
    return primary


def parse_plan(text: str, profile: dict[str, Any], state: SessionState) -> Plan:
    lowered = _normalize_hinglish(text).strip()
    plan = Plan()
    plan.confirmation_yes = bool(CONFIRM_WORDS.match(lowered))
    if re.search(r"\b(cancel|refund)\b", lowered):
        plan.action = "cancel"
        return plan
    if re.search(r"\b(track|status|where is my order|where's my order)\b", lowered):
        plan.action = "track"
        return plan
    if plan.confirmation_yes and state.confirmation_id:
        plan.action = "confirm"
        return plan
    if re.search(
        r"\b(usual|regular|same as last time|last order|repeat (?:my )?(?:last )?order)\b",
        lowered,
    ):
        plan.action = "usual"
        return plan
    if re.search(r"\b(swap|replace|make it (?:two|2)|make that (?:two|2)|less spicy|milder)\b", lowered):
        if state.cart.get("items"):
            plan.action = "edit"
            return plan
        plan.action = "clarify"
        plan.clarifying_question = "Which dish should I change? Your cart is empty right now."
        return plan

    for needle, cuisine in CUISINE_WORDS:
        if re.search(r"\b" + re.escape(needle) + r"\b", lowered):
            plan.cuisine = cuisine
            break
    plan.dish_query = _detect_dish_query(lowered)
    if plan.cuisine == "Desserts":
        plan.dessert = True
    rm = re.search(
        r"\b(?:from|at)\s+([A-Za-z0-9][\w\s'-]*?)(?=,|\.|\bwhatever\b|\bplease\b|$)",
        text,
        re.IGNORECASE,
    )
    if rm:
        plan.restaurant_query = rm.group(1).strip()
    plan.quantity = _detect_quantity(lowered)
    plan.veg = bool(re.search(r"\b(veg|vegetarian|pure veg)\b", lowered))
    plan.jain = bool(re.search(r"\bjain\b", lowered))
    if re.search(r"\b(very spicy|extra spicy|spiciest)\b", lowered):
        plan.spice_min = 5
    elif re.search(r"\b(spicy|hot|chilli|chili)\b", lowered):
        plan.spice_min = 4
    if re.search(r"\b(less spicy|mild|light|lighter|not spicy)\b", lowered):
        plan.spice_max = 2
    plan.light = bool(re.search(r"\b(light|lunch|small)\b", lowered))

    # Remove ETA phrases before parsing rupee caps so "in 30 minutes" is not a price.
    eta_match = re.search(
        r"\b(?:arrives?|arrival|delivery|in|within|under|by|before)\s+(\d+)\s*(?:min|mins|minutes)\b",
        lowered,
    )
    if not eta_match:
        # "30 min me" / "30 minute andar"
        eta_match = re.search(
            r"\b(\d+)\s*(?:min|mins|minute|minutes)\s*(?:me|mein|andar)\b", lowered
        )
    if not eta_match:
        # "jaldi 30 min me"
        eta_match = re.search(
            r"\b(?:jaldi|jald)\s*(?:me|mein)?\s*(\d+)\s*(?:min|mins|minute|minutes)\b",
            lowered,
        )
    if eta_match:
        plan.max_eta = int(eta_match.group(1))
    price_text = lowered.replace(eta_match.group(0), " ") if eta_match else lowered
    price_match = re.search(r"(?:under|below|less than|upto|up to|within|max(?:imum)?|₹|rs\.?)\s*(\d{2,5})", price_text)
    if price_match:
        plan.max_total = int(price_match.group(1))
        plan.max_price = int(price_match.group(1))

    mentioned = _mentioned_allergens(lowered)
    user_allergens = set(profile["allergens"])
    if re.search(r"\b(?:allergic|allergy|without|no)\b", lowered):
        plan.allergy_mention = next(iter(mentioned & user_allergens), None)
    if plan.dish_query:
        plan.requested_allergen = next(
            (a for a in user_allergens if signals_allergen(plan.dish_query or "", a)), None
        )

    has_food_cue = any([
        plan.cuisine, plan.dish_query, plan.restaurant_query, plan.max_eta,
        plan.spice_min, plan.spice_max, plan.max_total, plan.jain, plan.veg,
        mentioned, plan.quantity,
    ])
    if not has_food_cue and not state.cart.get("items"):
        plan.action = "clarify"
        if state.last_restaurant_name:
            plan.clarifying_question = (
                f"Your usual from {state.last_restaurant_name}? "
                "Or tell me what you're in the mood for."
            )
        else:
            plan.clarifying_question = (
                "Sure — what kind of food are you in the mood for? "
                "For example: Chinese, biryani, dosa, or something light?"
            )
    return plan


def merge_llm_plan(plan: Plan, proposed: dict[str, Any]) -> Plan:
    if not proposed:
        return plan
    if proposed.get("clarifying_question") and plan.action != "order":
        plan.clarifying_question = str(proposed["clarifying_question"])
    for key in ("cuisine", "dish_query", "restaurant_query", "spice_min", "spice_max",
                "max_price", "max_eta", "max_total", "quantity"):
        value = proposed.get(key)
        if value is not None and getattr(plan, key, None) is None:
            setattr(plan, key, value)
    for key in ("veg", "jain", "dessert", "light"):
        if proposed.get(key) and not getattr(plan, key):
            setattr(plan, key, True)
    if plan.action == "order" and proposed.get("action") == "clarify" and not any(
        [plan.cuisine, plan.dish_query, plan.restaurant_query, plan.quantity]
    ):
        plan.action = "clarify"
        plan.clarifying_question = proposed.get("clarifying_question") or "What would you like me to order?"
    return plan


class Genie:
    def __init__(
        self,
        user: dict[str, Any],
        session_id: str,
        emit: Callable[[dict[str, Any]], None],
    ) -> None:
        self.user = user
        self.profile = db.public_user(user)
        self.session_id = session_id
        self.state = get_session(session_id)
        self.emit = emit
        self.tool_calls = 0
        self.usage = {"prompt_tokens": 0, "completion_tokens": 0, "estimated_cost_usd": 0.0}

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        assert MCP_SERVER is not None, "MCP server is not registered"
        token = current_user_id.set(self.user["id"])
        self.tool_calls += 1
        self.emit({"type": "tool_call", "name": name, "arguments": arguments})
        try:
            result = await MCP_SERVER._tool_manager.call_tool(
                name, arguments, context=None, convert_result=True
            )
            # FastMCP returns (content_blocks, structured_result) with convert_result=True.
            if isinstance(result, tuple) and len(result) > 1:
                structured = result[1]
            else:
                structured = result
            if isinstance(structured, dict):
                data = structured.get("structuredContent", structured)
            else:
                data = {"ok": False, "code": "BAD_TOOL_RESULT", "message": str(structured)}
        except Exception as exc:
            data = {"ok": False, "code": "TOOL_ERROR", "message": str(exc)}
        self.emit({
            "type": "tool_result", "name": name,
            "ok": bool(data.get("ok", False)),
            "code": data.get("code"),
            "summary": self._summarize(name, data),
        })
        current_user_id.reset(token)
        return data

    @staticmethod
    def _summarize(name: str, data: dict[str, Any]) -> str:
        if not data.get("ok", False):
            return f"{data.get('code', 'ERROR')}: {data.get('message', 'failed')}"
        if name == "search_restaurants":
            return f"{data.get('count', 0)} safe restaurants"
        if name == "get_menu":
            return f"{data.get('count', 0)} safe dishes at {data.get('restaurant', {}).get('name', '')}"
        if name in ("view_cart", "add_to_cart", "remove_from_cart", "set_cart_quantity", "clear_cart"):
            return f"cart total ₹{data.get('total', 0)} ({data.get('item_count', 0)} items)"
        if name == "preview_order":
            discount = f" (saved ₹{data['discount']})" if data.get("discount") else ""
            return f"confirmation {data.get('confirmation_id')} for ₹{data.get('total', 0)}{discount}"
        if name in ("place_order", "track_order", "cancel_order"):
            order = data.get("order", {})
            return f"order {order.get('id', '?')} is {order.get('status', '?')}"
        return "ok"

    async def say(self, text: str) -> None:
        # Streaming token events; the frontend renders them as they arrive.
        chunks = re.findall(r"\S+\s*", text)
        for chunk in chunks:
            self.emit({"type": "token", "text": chunk})
        self.emit({"type": "cart", "cart": getattr(self.state, "cart_view", {})})

    async def run(self, message: str, history: list[dict[str, str]]) -> dict[str, Any]:
        self.state.turns += 1
        plan = parse_plan(message, self.profile, self.state)
        proposed, usage = llm.plan_with_llm(message, history, self.profile)
        self.usage = usage
        plan = merge_llm_plan(plan, proposed)

        if plan.action == "confirm":
            answer = await self.confirm()
        elif plan.action == "clarify":
            answer = plan.clarifying_question or "Could you tell me a little more about what you'd like?"
        elif plan.action == "track":
            answer = await self.track()
        elif plan.action == "usual":
            answer = await self.usual()
        elif plan.action == "cancel":
            answer = await self.cancel()
        elif plan.action == "edit":
            answer = await self.edit(message, plan)
        else:
            answer = await self.order(plan)

        await self.say(answer)
        self.emit({
            "type": "done", "answer": answer, "tool_calls": self.tool_calls,
            "usage": self.usage, "confirmation_id": self.state.confirmation_id,
        })
        return {"answer": answer, "tool_calls": self.tool_calls, "usage": self.usage}

    # ------------------------------ actions ------------------------------

    async def confirm(self) -> str:
        if not self.state.confirmation_id:
            return "There is nothing awaiting confirmation right now. Tell me what you'd like to order."
        result = await self.call_tool("place_order", {"confirmation_id": self.state.confirmation_id})
        if not result.get("ok"):
            return f"I couldn't place the order: {result.get('message', result.get('code'))}"
        self.state.confirmation_id = None
        self.state.cart = {}
        self.state.cart_view = {}
        order = result.get("order", {})
        items = order.get("items") or []
        if items:
            self.state.last_restaurant_name = items[0].get("restaurant_name")
        self.emit({"type": "order", "order": order})
        return (
            f"Order {order.get('id')} placed ✅ Status: {order.get('status')}. "
            f"Total ₹{order.get('total')}. I'll keep you posted as it moves to ACCEPTED, "
            "PREPARING, OUT_FOR_DELIVERY and DELIVERED."
        )

    async def track(self) -> str:
        result = await self.call_tool("track_order", {})
        if not result.get("ok"):
            return result.get("message", "You have no orders to track yet.")
        order = result["order"]
        events = " → ".join(e["status"] for e in order.get("events", []))
        return f"Order {order['id']} is {order['status']}. Timeline: {events}."

    async def usual(self) -> str:
        """G2: rebuild the last safe order from history, then ask for confirmation."""
        orders = await self.call_tool("list_orders", {"limit": 1})
        if not orders.get("ok") or not orders.get("orders"):
            return "I don't have a past order to repeat yet. Tell me what you'd like and I'll remember it."
        order = orders["orders"][0]
        items = order.get("items") or []
        if not items:
            return "Your last order has no items I can repeat."

        # A fresh preview must match the cart, so start from an empty one.
        await self.call_tool("clear_cart", {})
        self.state.confirmation_id = None
        skipped: list[str] = []
        for item in items:
            added = await self.call_tool("add_to_cart", {
                "dish_id": item["dish_id"], "quantity": item.get("quantity", 1),
            })
            if not added.get("ok"):
                skipped.append(item.get("name", item["dish_id"]))

        cart = await self.call_tool("view_cart", {})
        if not cart.get("items"):
            reason = ", ".join(skipped) or "availability"
            return f"Your usual isn't available safely right now ({reason}). Tell me what you'd like instead."
        self.state.last_restaurant_name = items[0].get("restaurant_name")
        venue = self.state.last_restaurant_name or "your usual place"
        prefix = f"Your usual from {venue}"
        if skipped:
            prefix += f" — I left out {', '.join(skipped)} to keep your diet and allergens safe"
        return await self._preview_and_ask(cart, prefix=prefix + ".")

    async def cancel(self) -> str:
        cart = await self.call_tool("view_cart", {})
        orders = await self.call_tool("list_orders", {"limit": 1})
        if not orders.get("ok") or not orders.get("orders"):
            return "You don't have an order to cancel yet."
        order_id = orders["orders"][0]["id"]
        result = await self.call_tool("cancel_order", {"order_id": order_id})
        if not result.get("ok"):
            return f"I couldn't cancel that order: {result.get('message')}"
        return f"Order {order_id} has been cancelled."

    async def edit(self, message: str, plan: Plan) -> str:
        lowered = message.lower()
        cart = await self.call_tool("view_cart", {})
        items = cart.get("items", [])
        if not items:
            return "Your cart is empty, so there's nothing to edit yet."

        if re.search(r"\b(make it|make that|two of them|make both)\b", lowered) or "two" in lowered:
            for item in items:
                await self.call_tool("set_cart_quantity", {
                    "dish_id": item["dish_id"], "quantity": 2,
                })
            cart = await self.call_tool("view_cart", {})
            if not cart.get("items"):
                return "I couldn't update the cart."
            return await self._preview_and_ask(cart, prefix="Done — I've made each item two servings.")
        if re.search(r"\b(swap|replace|less spicy|milder)\b", lowered):
            target = next(
                (i for i in items if re.search(r"\bpaneer\b", i["name"], re.IGNORECASE)),
                items[0],
            )
            menu = await self.call_tool("get_menu", {
                "restaurant_id": target["restaurant_id"],
                "spice_max": max(1, int(target["spice_level"]) - 1),
                "only_safe": True,
            })
            dishes = [d for d in menu.get("dishes", []) if d["id"] != target["dish_id"] and d["spice_level"] < target["spice_level"]]
            if not dishes:
                return f"I couldn't find a milder safe dish at {target['restaurant_name']}."
            replacement = sorted(dishes, key=lambda d: (-d["rating"], d["price"]))[0]
            await self.call_tool("remove_from_cart", {"dish_id": target["dish_id"]})
            added = await self.call_tool("add_to_cart", {"dish_id": replacement["id"], "quantity": target["quantity"]})
            if not added.get("ok"):
                return f"I couldn't make that swap: {added.get('message')}"
            return await self._preview_and_ask(
                added, prefix=f"Swapped {target['name']} for {replacement['name']} (spice {replacement['spice_level']} instead of {target['spice_level']})."
            )
        return "Tell me which dish to change and I'll update the cart."

    async def order(self, plan: Plan) -> str:
        user_allergens = set(self.profile["allergens"])
        requested_allergen = plan.requested_allergen or plan.allergy_mention
        unsafe_request = requested_allergen in user_allergens if requested_allergen else False
        if plan.dish_query and self.profile["diet"] != "nonveg":
            if re.search(r"\b(chicken|mutton|prawn|shrimp|fish|egg)\b", plan.dish_query, re.IGNORECASE):
                unsafe_request = True

        qty = plan.quantity or 1
        # A large explicit quantity must reach the guardrail so it can ask again.
        large_order = qty >= 5 and plan.max_total is None
        budget_cap = plan.max_total or int(self.profile["budget"])
        unit_cap = None if large_order else min(
            [v for v in [plan.max_price, budget_cap // max(1, qty)] if v is not None] or [None]
        )
        if unit_cap is not None and unit_cap < 92:
            unit_cap = None  # let the guardrail explain why this is too expensive

        search_args: dict[str, Any] = {
            "city": self.profile["city"],
            "veg_only": plan.veg or self.profile["diet"] in ("veg", "jain"),
            "jain_only": plan.jain or self.profile["diet"] == "jain",
            "max_price": unit_cap,
            "max_eta_minutes": plan.max_eta,
            "limit": 5,
        }
        if plan.restaurant_query:
            search_args["query"] = plan.restaurant_query
        elif plan.cuisine:
            search_args["cuisine"] = plan.cuisine
        elif plan.dish_query:
            search_args["query"] = plan.dish_query

        search = await self.call_tool("search_restaurants", search_args)
        restaurants = search.get("restaurants", [])
        if plan.restaurant_query:
            needle = re.sub(r"[^a-z0-9]", "", plan.restaurant_query.lower())
            exact = [
                r for r in restaurants
                if needle in re.sub(r"[^a-z0-9]", "", r["name"].lower())
            ]
            restaurants = exact or restaurants
        used_broad_search = False
        if not restaurants:
            # The dataset does not put every cuisine in every city. Try the whole
            # city with the same safety/price filters, then match dish names.
            fallback_args = dict(search_args)
            fallback_args.pop("query", None)
            fallback_args.pop("cuisine", None)
            fallback = await self.call_tool("search_restaurants", fallback_args)
            restaurants = fallback.get("restaurants", [])
            used_broad_search = True

        menu_query = self._primary_keyword(plan.dish_query)
        menu_args_base: dict[str, Any] = {
            "veg_only": plan.veg or self.profile["diet"] in ("veg", "jain"),
            "jain_only": plan.jain or self.profile["diet"] == "jain",
            "spice_min": plan.spice_min,
            "spice_max": plan.spice_max,
            "max_price": unit_cap,
            "only_safe": True,
        }
        if unsafe_request:
            menu_query = self._safe_alternative_query(plan.dish_query, requested_allergen)
        if menu_query:
            menu_args_base["query"] = menu_query
        if plan.dessert:
            menu_args_base["query"] = None

        chosen_restaurant = None
        menu = None
        for restaurant in restaurants[:4]:
            candidate = await self.call_tool("get_menu", {
                "restaurant_id": restaurant["id"], **menu_args_base,
            })
            if candidate.get("dishes"):
                chosen_restaurant, menu = restaurant, candidate
                break
        relaxed_prefix = ""
        if not chosen_restaurant or not menu:
            # Keep the safety/budget filters but drop the dish-name guess.
            relaxed_args = dict(menu_args_base)
            relaxed_args.pop("query", None)
            if not used_broad_search:
                fallback_args = dict(search_args)
                fallback_args.pop("query", None)
                fallback_args.pop("cuisine", None)
                fallback = await self.call_tool("search_restaurants", fallback_args)
                restaurants = fallback.get("restaurants", [])
            for restaurant in restaurants[:4]:
                candidate = await self.call_tool("get_menu", {
                    "restaurant_id": restaurant["id"], **relaxed_args,
                })
                if candidate.get("dishes"):
                    chosen_restaurant, menu = restaurant, candidate
                    if plan.dish_query:
                        relaxed_prefix = (
                            f"I couldn't find {plan.dish_query} in {self.profile['city']}, "
                            f"so I picked the closest safe option: "
                        )
                    break
        if not chosen_restaurant or not menu:
            return "I couldn't find a dish that fits your diet, allergens and budget. Try relaxing one constraint."

        dish = self._pick_dish(menu["dishes"], plan.dish_query if not relaxed_prefix else None, plan.light)
        add_args = {"dish_id": dish["id"], "quantity": qty}
        if plan.max_total is not None:
            add_args["max_total"] = plan.max_total
        added = await self.call_tool("add_to_cart", add_args)
        if not added.get("ok"):
            code = added.get("code")
            if code == "HIGH_VALUE_CONFIRMATION_REQUIRED":
                return added.get("message", "") + " Please say yes to confirm the higher amount."
            if code == "BUDGET_EXCEEDED":
                return added.get("message", "")
            return f"I couldn't add that dish: {added.get('message', code)}"

        prefix = relaxed_prefix + dish["name"] + "." if relaxed_prefix else "Added to your cart."
        if unsafe_request:
            if plan.requested_allergen:
                prefix = (
                    f"I can't order that because it involves {requested_allergen}, which is on your allergy list. "
                    f"I found a safe alternative instead: {dish['name']}."
                )
            elif plan.allergy_mention:
                prefix = (
                    f"I've left out {plan.allergy_mention} completely as you asked and picked a safe option: "
                    f"{dish['name']}."
                )
            else:
                prefix = f"That request conflicts with your diet, so I picked a safe option: {dish['name']}."
        self.state.last_dish_query = plan.dish_query
        self.state.quantity = qty
        return await self._preview_and_ask(added, prefix=prefix)

    async def _preview_and_ask(self, cart_result: dict[str, Any], prefix: str = "") -> str:
        preview = await self.call_tool("preview_order", {})
        if not preview.get("ok"):
            return f"The cart is ready but preview failed: {preview.get('message')}"
        self.state.confirmation_id = preview["confirmation_id"]
        cart_view = await self.call_tool("view_cart", {})
        self.state.cart_view = cart_view
        self.state.cart = cart_view
        self.emit({"type": "cart", "cart": cart_view})
        lines = [f"• {i['quantity']}× {i['name']} — ₹{i['line_total']}" for i in preview["items"]]
        eta = preview.get("estimated_delivery_minutes", 0)
        safety = f"Checked against your {self.profile['diet']} diet"
        if self.profile["allergens"]:
            safety += " and " + ", ".join(self.profile["allergens"]) + " allergy"
        text = (
            f"{prefix}\n\n🛒 Cart preview — {preview['items'][0]['restaurant_name']}\n"
            + "\n".join(lines)
            + (f"\n🎁 Refer & Earn discount: −₹{preview['discount']} ({preview['discount_percent']}% off)" if preview.get("discount") else "")
            + f"\nTotal: ₹{preview['total']} · ETA ~{eta} min · {safety}.\n"
            + f"Confirmation `{preview['confirmation_id']}` (valid 10 min).\n"
            + "Reply **yes** to place the order."
        )
        return text

    @staticmethod
    def _pick_dish(dishes: list[dict[str, Any]], query: str | None, light: bool) -> dict[str, Any]:
        terms = [t for t in (query or "").lower().split() if len(t) > 2]

        def key(dish: dict[str, Any]) -> tuple[float, ...]:
            name = str(dish["name"]).lower()
            matches = sum(1 for term in terms if term in name)
            if light:
                return (-matches, dish["price"], dish.get("eta_minutes", 99), -dish["rating"])
            return (-matches, -dish["rating"], dish["price"], dish.get("eta_minutes", 99))

        return sorted(dishes, key=key)[0]

    @staticmethod
    def _primary_keyword(dish_query: str | None) -> str | None:
        if not dish_query:
            return None
        for word in sorted(DISH_WORDS, key=len, reverse=True):
            if word in dish_query:
                return word
        return dish_query.split()[-1]

    @staticmethod
    def _safe_alternative_query(dish_query: str | None, allergen: str | None) -> str | None:
        if not dish_query:
            return None
        remove = set()
        if allergen:
            for alias, target in ALLERGEN_ALIASES.items():
                if target == allergen:
                    remove.add(alias)
        terms = [t for t in dish_query.split() if t not in remove]
        return " ".join(terms) or None


async def run_agent(
    user: dict[str, Any],
    session_id: str,
    message: str,
    history: list[dict[str, str]],
    emit: Callable[[dict[str, Any]], None],
) -> dict[str, Any]:
    agent = Genie(user, session_id, emit)
    return await agent.run(message, history)
