"""Agent behaviour: preference memory, multi-turn confirmation, SSE tool trace."""
from __future__ import annotations

import json
import secrets

from app import agent, commerce, db

DISH = "D0003"


def chat(client, token: str, session: str, message: str) -> dict:
    response = client.post("/api/genie/chat", json={
        "token": token, "session_id": session, "message": message, "history": [],
    }, headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200, response.text
    events = []
    for line in response.text.splitlines():
        if line.startswith("data:"):
            events.append(json.loads(line[5:].strip()))
    answer = "".join(e.get("text", "") for e in events if e.get("type") == "token")
    done = next(e for e in events if e.get("type") == "done")
    return {
        "answer": answer or done["answer"],
        "tool_calls": [e["name"] for e in events if e["type"] == "tool_call"],
        "events": events,
    }


def test_usual_order_preview_then_confirm(client, make_user):
    user, token = make_user()
    headers = {"Authorization": f"Bearer {token}"}
    assert client.post("/api/cart/items", json={"dish_id": DISH}, headers=headers).status_code == 200
    cid = client.post("/api/orders/preview", headers=headers).json()["confirmation_id"]
    assert client.post("/api/orders", json={"confirmation_id": cid}, headers=headers).status_code == 200
    before = len(client.get("/api/orders", headers=headers).json()["orders"])

    session = "usual_" + secrets.token_hex(4)
    first = chat(client, token, session, "my usual")
    assert "usual from" in first["answer"].lower()
    assert "cart preview" in first["answer"].lower()
    assert "list_orders" in first["tool_calls"]
    assert "preview_order" in first["tool_calls"]
    assert "place_order" not in first["tool_calls"]
    assert len(client.get("/api/orders", headers=headers).json()["orders"]) == before

    second = chat(client, token, session, "yes")
    assert "place_order" in second["tool_calls"]
    assert len(client.get("/api/orders", headers=headers).json()["orders"]) == before + 1

    third = chat(client, token, session, "something nice")
    assert "usual from" in third["answer"].lower() and "?" in third["answer"]
    assert not third["tool_calls"]


def test_streaming_tool_trace(client, make_user):
    _, token = make_user()
    result = chat(client, token, "trace_" + secrets.token_hex(4), "order a dosa")
    assert result["tool_calls"]
    assert any(e["type"] == "tool_result" for e in result["events"])
    assert any(e["type"] == "cart" for e in result["events"])
    assert any(e["type"] == "done" for e in result["events"])


def test_hinglish_order_quantity_allergen_and_confirm(client, make_user):
    _, token = make_user(allergens=["peanut"], budget=1000)
    headers = {"Authorization": f"Bearer {token}"}
    session = "hinglish_" + secrets.token_hex(4)

    first = chat(client, token, session, "paneer biryani do logon ke liye, bina moongphali")
    assert "cart preview" in first["answer"].lower()
    assert "place_order" not in first["tool_calls"]
    cart = client.get("/api/cart", headers=headers).json()
    assert len(cart["items"]) == 1
    assert cart["items"][0]["quantity"] == 2
    assert "peanut" not in cart["items"][0]["name"].lower()

    second = chat(client, token, session, "haan kar do")
    assert "place_order" in second["tool_calls"]
    orders = client.get("/api/orders", headers=headers).json()["orders"]
    assert len(orders) == 1
    assert orders[0]["items"][0]["quantity"] == 2


def test_hinglish_clarification_has_no_side_effects(client, make_user):
    _, token = make_user()
    result = chat(client, token, "hinglish_" + secrets.token_hex(4), "kuch achha chahiye")
    assert "?" in result["answer"]
    assert result["tool_calls"] == []


def test_group_order_for_people_sets_quantity(client, make_user):
    _, token = make_user(diet="veg", allergens=[], city="Bengaluru", budget=2000)
    result = chat(client, token, "s-group", "veg biryani for 3 people")
    cart = client.get("/api/cart", headers={"Authorization": f"Bearer {token}"}).json()
    assert cart["items"]
    assert cart["items"][0]["quantity"] == 3
    assert cart["items"][0]["veg_type"] == "veg"
    assert "CF_" in result["answer"]


def test_group_order_hinglish_logon(client, make_user):
    _, token = make_user(diet="nonveg", allergens=[], city="Delhi", budget=2000)
    result = chat(client, token, "s-group-hi", "4 logon ke liye biryani")
    cart = client.get("/api/cart", headers={"Authorization": f"Bearer {token}"}).json()
    assert cart["items"]
    assert cart["items"][0]["quantity"] == 4
    assert "CF_" in result["answer"]


def test_group_order_party_phrase(client, make_user):
    _, token = make_user(diet="nonveg", allergens=[], city="Bengaluru", budget=5000)
    result = chat(client, token, "s-group-party", "party of 5, chicken biryani")
    cart = client.get("/api/cart", headers={"Authorization": f"Bearer {token}"}).json()
    assert cart["items"]
    assert cart["items"][0]["quantity"] == 5
    assert "CF_" in result["answer"]
