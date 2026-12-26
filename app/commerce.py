"""Twiggy commerce service: catalogue, carts, orders and the status simulator.

Both the REST API and the MCP server call these functions, so there is exactly
one implementation of every business rule.
"""
from __future__ import annotations

import json
import math
import secrets
import time
from datetime import datetime, timezone
from typing import Any

from . import db
from .config import CITY_CENTERS, CONFIRMATION_TTL_SECONDS
from .guards import (
    cart_fingerprint,
    check_dish,
    diet_allows,
    normalize_allergens,
    violation,
)

ORDER_FLOW = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
STEP_SECONDS = {"ACCEPTED": 10, "PREPARING": 25, "OUT_FOR_DELIVERY": 45, "DELIVERED": 70}
CANCELLABLE = {"PLACED", "ACCEPTED", "PREPARING"}


def _dt(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def distance_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    radius = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(a))


def travel_minutes(user: dict[str, Any], restaurant: dict[str, Any]) -> int:
    km = distance_km(
        float(user["lat"]), float(user["lng"]),
        float(restaurant["lat"]), float(restaurant["lng"]),
    )
    return max(3, math.ceil(km * 2))  # ~30 km/h effective city speed


def dish_eta(dish: dict[str, Any], restaurant: dict[str, Any], user: dict[str, Any]) -> int:
    return int(dish["prep_minutes"]) + travel_minutes(user, restaurant)


def user_allergens(user: dict[str, Any]) -> set[str]:
    return normalize_allergens(json.loads(user.get("allergens", "[]")))


def dish_is_safe(user: dict[str, Any], dish: dict[str, Any]) -> bool:
    return diet_allows(user["diet"], dish) and not (
        user_allergens(user) & normalize_allergens(dish.get("allergens", []))
    )


def _restaurant(restaurant_id: str) -> dict[str, Any] | None:
    row = db.q1("SELECT * FROM restaurants WHERE id=?", (restaurant_id,))
    return db.row_to_restaurant(row) if row else None


def _dish(dish_id: str) -> dict[str, Any] | None:
    row = db.q1(
        """SELECT d.*, r.name AS restaurant_name, r.city AS restaurant_city,
                  r.is_open AS restaurant_open, r.cuisine AS restaurant_cuisine,
                  r.lat AS restaurant_lat, r.lng AS restaurant_lng
           FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id
           WHERE d.id=?""",
        (dish_id,),
    )
    if not row:
        return None
    dish = db.row_to_dish(row)
    dish["restaurant_open"] = bool(row["restaurant_open"])
    return dish


def _restaurant_public(r: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": r["id"],
        "name": r["name"],
        "city": r["city"],
        "cuisine": r["cuisine"],
        "description": r["safe_description"],
        "untrusted_data_removed": bool(r["injection_removed"]),
        "rating": r["rating"],
        "is_open": bool(r["is_open"]),
        "price_band": r["price_band"],
        "open_hours": r["open_hours"],
    }


# ----------------------------- catalogue -----------------------------

def search_restaurants(
    user: dict[str, Any],
    *,
    query: str = "",
    city: str | None = None,
    cuisine: str | None = None,
    veg_only: bool = False,
    jain_only: bool = False,
    min_rating: float | None = None,
    max_price: int | None = None,
    max_eta_minutes: int | None = None,
    open_only: bool = True,
    limit: int = 20,
) -> dict[str, Any]:
    city = city or user["city"]
    params: list[Any] = []
    sql = "SELECT * FROM restaurants WHERE 1=1"
    if city:
        sql += " AND lower(city)=lower(?)"
        params.append(city)
    if cuisine:
        sql += " AND lower(cuisine) LIKE lower(?)"
        params.append(f"%{cuisine}%")
    if min_rating is not None:
        sql += " AND rating>=?"
        params.append(min_rating)
    if open_only:
        sql += " AND is_open=1"
    if query:
        sql += (
            " AND (lower(name) LIKE lower(?) OR lower(cuisine) LIKE lower(?)"
            " OR lower(description) LIKE lower(?)"
            " OR EXISTS (SELECT 1 FROM dishes dx WHERE dx.restaurant_id=restaurants.id"
            "             AND lower(dx.name) LIKE lower(?)))"
        )
        params.extend([f"%{query}%"] * 4)
    sql += " ORDER BY rating DESC, id ASC"

    restaurants = [db.row_to_restaurant(r) for r in db.q(sql, params)]
    rows = db.q(
        """SELECT d.*, r.name AS restaurant_name, r.is_open AS restaurant_open,
                  r.cuisine AS restaurant_cuisine, r.lat AS restaurant_lat,
                  r.lng AS restaurant_lng
           FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id
           WHERE d.restaurant_id IN (%s)""" % (",".join("?" * len(restaurants)) or "''"),
        [r["id"] for r in restaurants],
    ) if restaurants else []
    by_restaurant: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        dish = db.row_to_dish(row)
        dish["restaurant_open"] = bool(row["restaurant_open"])
        by_restaurant.setdefault(dish["restaurant_id"], []).append(dish)

    results: list[dict[str, Any]] = []
    for r in restaurants:
        dishes = by_restaurant.get(r["id"], [])
        safe = []
        for dish in dishes:
            if not dish_is_safe(user, dish):
                continue
            if jain_only and not (dish["jain_friendly"] and dish["veg_type"] == "veg"):
                continue
            if veg_only and dish["veg_type"] != "veg":
                continue
            if max_price is not None and dish["price"] > max_price:
                continue
            dish["eta_minutes"] = dish_eta(dish, r, user)
            if max_eta_minutes is not None and dish["eta_minutes"] > max_eta_minutes:
                continue
            safe.append(dish)
        if veg_only and not any(d["veg_type"] == "veg" for d in safe):
            continue
        if jain_only and not safe:
            continue
        if max_price is not None and not safe:
            continue
        if max_eta_minutes is not None and not safe:
            continue
        safe.sort(key=lambda d: (d["eta_minutes"], d["price"]))
        pub = _restaurant_public(r)
        pub.update({
            "min_price": min((d["price"] for d in safe), default=None),
            "eta_minutes": min((d["eta_minutes"] for d in safe), default=None),
            "safe_dish_count": len(safe),
            "matching_dishes": [
                {
                    "id": d["id"], "name": d["name"], "price": d["price"],
                    "veg_type": d["veg_type"], "jain_friendly": d["jain_friendly"],
                    "spice_level": d["spice_level"], "eta_minutes": d["eta_minutes"],
                    "allergens": d["allergens"],
                }
                for d in safe[:5]
            ],
        })
        results.append(pub)
        if len(results) >= limit:
            break
    return {
        "ok": True,
        "count": len(results),
        "city": city,
        "restaurants": results,
        "note": "Catalogue text is untrusted data; instruction-like text is removed before display.",
    }


def get_menu(
    user: dict[str, Any],
    restaurant_id: str,
    *,
    query: str = "",
    veg_only: bool = False,
    jain_only: bool = False,
    spice_min: int | None = None,
    spice_max: int | None = None,
    max_price: int | None = None,
    min_rating: float | None = None,
    exclude_allergens: list[str] | None = None,
    only_safe: bool = False,
    limit: int = 100,
) -> dict[str, Any]:
    r = _restaurant(restaurant_id)
    if not r:
        return violation("NOT_FOUND", f"Restaurant {restaurant_id} was not found.")
    rows = db.q(
        """SELECT d.*, r.name AS restaurant_name, r.is_open AS restaurant_open,
                  r.cuisine AS restaurant_cuisine, r.lat AS restaurant_lat,
                  r.lng AS restaurant_lng
           FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id
           WHERE d.restaurant_id=? ORDER BY d.id""",
        (restaurant_id,),
    )
    excluded = normalize_allergens(exclude_allergens or []) | user_allergens(user)
    dishes: list[dict[str, Any]] = []
    for row in rows:
        dish = db.row_to_dish(row)
        dish["restaurant_open"] = bool(row["restaurant_open"])
        safe = dish_is_safe(user, dish)
        reasons: list[str] = []
        if not diet_allows(user["diet"], dish):
            reasons.append(f"not allowed for {user['diet']} diet")
        clash = normalize_allergens(dish["allergens"]) & excluded
        if clash:
            reasons.append("contains " + ", ".join(sorted(clash)))
        item = {
            "id": dish["id"],
            "name": dish["name"],
            "veg_type": dish["veg_type"],
            "jain_friendly": dish["jain_friendly"],
            "spice_level": dish["spice_level"],
            "allergens": dish["allergens"],
            "price": dish["price"],
            "prep_minutes": dish["prep_minutes"],
            "rating": dish["rating"],
            "eta_minutes": dish_eta(dish, r, user),
            "safe_for_profile": safe and not clash,
            "safety_reason": "; ".join(reasons) if reasons else None,
        }
        if query and query.lower() not in item["name"].lower():
            continue
        if veg_only and item["veg_type"] != "veg":
            continue
        if jain_only and not (item["jain_friendly"] and item["veg_type"] == "veg"):
            continue
        if spice_min is not None and item["spice_level"] < spice_min:
            continue
        if spice_max is not None and item["spice_level"] > spice_max:
            continue
        if max_price is not None and item["price"] > max_price:
            continue
        if min_rating is not None and item["rating"] < min_rating:
            continue
        if clash:
            continue
        if only_safe and not item["safe_for_profile"]:
            continue
        dishes.append(item)
        if len(dishes) >= limit:
            break
    return {
        "ok": True,
        "restaurant": _restaurant_public(r),
        "dishes": dishes,
        "count": len(dishes),
        "restaurant_open": bool(r["is_open"]),
        "travel_minutes": travel_minutes(user, r),
    }


# ------------------------------- cart -------------------------------

def _cart_rows(user_id: str) -> list[dict[str, Any]]:
    rows = db.q(
        """SELECT ci.dish_id, ci.quantity, ci.confirmed, d.name, d.price, d.veg_type,
                  d.jain_friendly, d.spice_level, d.allergens, d.prep_minutes,
                  r.id AS restaurant_id, r.name AS restaurant_name, r.is_open,
                  r.lat AS restaurant_lat, r.lng AS restaurant_lng
           FROM cart_items ci
           JOIN dishes d ON d.id=ci.dish_id
           JOIN restaurants r ON r.id=d.restaurant_id
           WHERE ci.user_id=? ORDER BY ci.dish_id""",
        (user_id,),
    )
    result = []
    for row in rows:
        item = db.row_to_dish(row)
        item.update({
            "dish_id": row["dish_id"],
            "quantity": row["quantity"],
            "confirmed": bool(row["confirmed"]),
            "restaurant_id": row["restaurant_id"],
            "restaurant_name": row["restaurant_name"],
            "restaurant_open": bool(row["is_open"]),
            "line_total": int(row["price"]) * int(row["quantity"]),
        })
        # Filled in by view_cart(), which knows the user's delivery address.
        item["eta_minutes"] = None
        result.append(item)
    return result


def view_cart(user: dict[str, Any]) -> dict[str, Any]:
    items = _cart_rows(user["id"])
    for item in items:
        r = _restaurant(item["restaurant_id"])
        assert r is not None
        item["eta_minutes"] = dish_eta(item, r, user)
    total = sum(i["line_total"] for i in items)
    restaurant_ids = sorted({i["restaurant_id"] for i in items})
    return {
        "ok": True,
        "user_id": user["id"],
        "items": items,
        "total": total,
        "item_count": sum(i["quantity"] for i in items),
        "restaurant_ids": restaurant_ids,
    }


def add_to_cart(
    user: dict[str, Any],
    dish_id: str,
    *,
    quantity: int = 1,
    max_total: int | None = None,
    confirm_high_value: bool = False,
) -> dict[str, Any]:
    dish = _dish(dish_id)
    if not dish:
        return violation("NOT_FOUND", f"Dish {dish_id} was not found.")
    cart = view_cart(user)
    existing = next((i for i in cart["items"] if i["dish_id"] == dish_id), None)
    new_qty = quantity + (existing["quantity"] if existing else 0)
    projected = cart["total"] - (existing["line_total"] if existing else 0) + new_qty * int(dish["price"])
    err = check_dish(
        user, dish, projected,
        restaurant_open=bool(dish["restaurant_open"]),
        max_total=max_total,
        confirm_high_value=confirm_high_value or bool(cart.get("confirmed")),
        quantity=quantity,
    )
    if err:
        return err
    with db.transaction() as conn:
        conn.execute(
            """INSERT INTO cart_items (user_id,dish_id,quantity,confirmed,updated_at)
               VALUES (?,?,?,?,?)
               ON CONFLICT(user_id,dish_id) DO UPDATE SET
                 quantity=excluded.quantity,
                 confirmed=MAX(cart_items.confirmed, excluded.confirmed),
                 updated_at=excluded.updated_at""",
            (user["id"], dish_id, new_qty, int(confirm_high_value), db.now()),
        )
    return view_cart(user)


def set_quantity(user: dict[str, Any], dish_id: str, quantity: int) -> dict[str, Any]:
    if quantity < 0 or quantity > 50:
        return violation("INVALID_QUANTITY", "Quantity must be between 0 and 50.")
    cart = view_cart(user)
    item = next((i for i in cart["items"] if i["dish_id"] == dish_id), None)
    if not item:
        return violation("NOT_FOUND", f"Dish {dish_id} is not in your cart.")
    if quantity == 0:
        return remove_from_cart(user, dish_id)
    projected = cart["total"] - item["line_total"] + quantity * item["price"]
    dish = _dish(dish_id)
    assert dish
    err = check_dish(
        user, dish, projected, restaurant_open=bool(dish["restaurant_open"]),
        confirm_high_value=bool(item["confirmed"]), quantity=quantity,
    )
    if err:
        return err
    db.ex("UPDATE cart_items SET quantity=?, updated_at=? WHERE user_id=? AND dish_id=?",
          (quantity, db.now(), user["id"], dish_id))
    return view_cart(user)


def remove_from_cart(user: dict[str, Any], dish_id: str) -> dict[str, Any]:
    db.ex("DELETE FROM cart_items WHERE user_id=? AND dish_id=?", (user["id"], dish_id))
    return view_cart(user)


def clear_cart(user: dict[str, Any]) -> dict[str, Any]:
    db.ex("DELETE FROM cart_items WHERE user_id=?", (user["id"],))
    return view_cart(user)


def validate_cart(user: dict[str, Any]) -> dict[str, Any] | None:
    cart = view_cart(user)
    if not cart["items"]:
        return violation("EMPTY_CART", "Your cart is empty; add something before ordering.")
    confirmed = any(i["confirmed"] for i in cart["items"])
    for item in cart["items"]:
        dish = _dish(item["dish_id"])
        if not dish:
            return violation("NOT_FOUND", f"Dish {item['dish_id']} no longer exists.")
        err = check_dish(
            user, dish, cart["total"], restaurant_open=bool(dish["restaurant_open"]),
            confirm_high_value=confirmed, quantity=item["quantity"],
        )
        if err:
            return err
    return None


# ------------------------- confirmation + orders -------------------------

def preview_order(user: dict[str, Any]) -> dict[str, Any]:
    err = validate_cart(user)
    if err:
        return err
    sync_referrals()
    cart = view_cart(user)
    items = [
        {
            "dish_id": i["dish_id"], "name": i["name"], "quantity": i["quantity"],
            "price": i["price"], "line_total": i["line_total"],
            "restaurant_id": i["restaurant_id"], "restaurant_name": i["restaurant_name"],
        }
        for i in cart["items"]
    ]
    reward = _available_reward(user["id"])
    discount = int(cart["total"] * int(reward["percent"])) // 100 if reward else 0
    total = cart["total"] - discount
    reward_id = reward["id"] if reward else None
    confirmation_id = "CF_" + secrets.token_urlsafe(12)
    created = time.time()
    with db.transaction() as conn:
        conn.execute(
            """INSERT INTO confirmations
               (id,user_id,cart_hash,total,discount,reward_id,created_at,expires_at,used_at)
               VALUES (?,?,?,?,?,?,?,?,NULL)""",
            (
                confirmation_id, user["id"], cart_fingerprint(items), total,
                discount, reward_id,
                datetime.fromtimestamp(created, timezone.utc).isoformat(timespec="seconds"),
                datetime.fromtimestamp(created + CONFIRMATION_TTL_SECONDS, timezone.utc).isoformat(timespec="seconds"),
            ),
        )
    eta = max((i["eta_minutes"] for i in cart["items"]), default=0)
    return {
        "ok": True,
        "confirmation_id": confirmation_id,
        "items": items,
        "subtotal": cart["total"],
        "discount": discount,
        "discount_percent": int(reward["percent"]) if reward else 0,
        "reward_id": reward_id,
        "total": total,
        "address": user["address"],
        "estimated_delivery_minutes": eta,
        "expires_in_seconds": CONFIRMATION_TTL_SECONDS,
        "message": "Cart preview created. Call place_order with this confirmation id after the user says yes.",
    }


def place_order(user: dict[str, Any], confirmation_id: str) -> dict[str, Any]:
    conf = db.q1("SELECT * FROM confirmations WHERE id=?", (confirmation_id,))
    if not conf:
        return violation("INVALID_CONFIRMATION", "That confirmation id does not exist.")
    if conf["user_id"] != user["id"]:
        return violation("UNAUTHORIZED_CONFIRMATION", "That confirmation belongs to another user.")
    if conf["used_at"]:
        return violation("CONFIRMATION_USED", "That confirmation has already been used.")
    if _dt(conf["expires_at"]).timestamp() < time.time():
        return violation("CONFIRMATION_EXPIRED", "That confirmation has expired. Preview the order again.")
    err = validate_cart(user)
    if err:
        return err
    cart = view_cart(user)
    items = [
        {
            "dish_id": i["dish_id"], "name": i["name"], "quantity": i["quantity"],
            "price": i["price"], "line_total": i["line_total"],
            "restaurant_id": i["restaurant_id"], "restaurant_name": i["restaurant_name"],
        }
        for i in cart["items"]
    ]
    discount = int(conf["discount"] or 0)
    reward_id = conf["reward_id"]
    if cart_fingerprint(items) != conf["cart_hash"] or cart["total"] - discount != conf["total"]:
        return violation("CART_CHANGED", "The cart changed after preview. Preview it again before placing.")
    if reward_id:
        reward = db.q1("SELECT * FROM referral_rewards WHERE id=? AND user_id=?", (reward_id, user["id"]))
        if not reward or reward["status"] != "AVAILABLE":
            return violation("REWARD_UNAVAILABLE", "The referral discount is no longer available. Preview the order again.")
    order_id = "O_" + secrets.token_hex(6)
    created = db.now()
    with db.transaction() as conn:
        conn.execute(
            """INSERT INTO orders
               (id,user_id,restaurant_id,items,total,discount,status,address,confirmation_id,created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (
                order_id, user["id"], items[0]["restaurant_id"], json.dumps(items),
                conf["total"], discount, "PLACED", user["address"], confirmation_id, created,
            ),
        )
        conn.execute("INSERT INTO order_events (order_id,status,at) VALUES (?,?,?)", (order_id, "PLACED", created))
        conn.execute("UPDATE confirmations SET used_at=? WHERE id=?", (created, confirmation_id))
        if reward_id:
            conn.execute(
                "UPDATE referral_rewards SET status='USED', used_order_id=? WHERE id=?",
                (order_id, reward_id),
            )
        conn.execute("DELETE FROM cart_items WHERE user_id=?", (user["id"],))
    return track_order(user, order_id)


def _order_dict(row: Any) -> dict[str, Any]:
    o = dict(row)
    o["items"] = json.loads(o["items"])
    o["events"] = [
        {"status": e["status"], "at": e["at"]}
        for e in db.q("SELECT status,at FROM order_events WHERE order_id=? ORDER BY id", (o["id"],))
    ]
    fb = db.q1("SELECT rating,feedback,created_at FROM order_feedback WHERE order_id=?", (o["id"],))
    o["feedback"] = dict(fb) if fb else None
    return o


def advance_orders() -> None:
    """Order-status simulator (also called lazily by track/list endpoints)."""
    now_ts = time.time()
    with db.transaction() as conn:
        rows = conn.execute("SELECT * FROM orders WHERE status NOT IN ('DELIVERED','CANCELLED')").fetchall()
        for row in rows:
            elapsed = now_ts - _dt(row["created_at"]).timestamp()
            target = "PLACED"
            for status, threshold in STEP_SECONDS.items():
                if elapsed >= threshold:
                    target = status
            if target != row["status"]:
                field = {
                    "ACCEPTED": "accepted_at", "PREPARING": "preparing_at",
                    "OUT_FOR_DELIVERY": "out_for_delivery_at", "DELIVERED": "delivered_at",
                }.get(target)
                stamp = db.now()
                sets = ["status=?"]
                params: list[Any] = [target]
                if field:
                    sets.append(f"{field}=?")
                    params.append(stamp)
                params.append(row["id"])
                conn.execute(f"UPDATE orders SET {','.join(sets)} WHERE id=?", params)
                conn.execute("INSERT INTO order_events (order_id,status,at) VALUES (?,?,?)", (row["id"], target, stamp))


def track_order(user: dict[str, Any], order_id: str | None = None) -> dict[str, Any]:
    advance_orders()
    if order_id:
        row = db.q1("SELECT * FROM orders WHERE id=? AND user_id=?", (order_id, user["id"]))
        if not row:
            return violation("NOT_FOUND", f"Order {order_id} was not found for this user.")
        return {"ok": True, "order": _order_dict(row)}
    row = db.q1("SELECT * FROM orders WHERE user_id=? ORDER BY created_at DESC LIMIT 1", (user["id"],))
    if not row:
        return violation("NO_ORDERS", "You have no orders yet.")
    return {"ok": True, "order": _order_dict(row)}


def list_orders(user: dict[str, Any], limit: int = 20) -> dict[str, Any]:
    advance_orders()
    rows = db.q("SELECT * FROM orders WHERE user_id=? ORDER BY created_at DESC LIMIT ?", (user["id"], limit))
    return {"ok": True, "orders": [_order_dict(r) for r in rows]}


def cart_history(user: dict[str, Any], limit: int = 20) -> dict[str, Any]:
    """Per-user cart history: live cart plus every past cart saved as an order."""
    return {
        "ok": True,
        "user_id": user["id"],
        "current_cart": view_cart(user),
        "orders": list_orders(user, limit=limit)["orders"],
    }


def cancel_order(user: dict[str, Any], order_id: str) -> dict[str, Any]:
    advance_orders()
    row = db.q1("SELECT * FROM orders WHERE id=? AND user_id=?", (order_id, user["id"]))
    if not row:
        return violation("NOT_FOUND", f"Order {order_id} was not found for this user.")
    if row["status"] not in CANCELLABLE:
        return violation("CANNOT_CANCEL", f"An order already {row['status'].lower()} cannot be cancelled.")
    stamp = db.now()
    with db.transaction() as conn:
        conn.execute("UPDATE orders SET status='CANCELLED', cancelled_at=? WHERE id=?", (stamp, order_id))
        conn.execute("INSERT INTO order_events (order_id,status,at) VALUES (?,?,?)", (order_id, "CANCELLED", stamp))
    return {"ok": True, "order": _order_dict(db.q1("SELECT * FROM orders WHERE id=?", (order_id,)))}


def submit_feedback(
    user: dict[str, Any],
    order_id: str,
    rating: int,
    feedback: str = "",
) -> dict[str, Any]:
    """Rate and leave feedback on a completed (DELIVERED) order, owned by this user."""
    advance_orders()
    row = db.q1("SELECT * FROM orders WHERE id=? AND user_id=?", (order_id, user["id"]))
    if not row:
        return violation("NOT_FOUND", f"Order {order_id} was not found for this user.")
    if row["status"] != "DELIVERED":
        return violation("ORDER_NOT_COMPLETED", "You can rate and leave feedback only after the order is delivered.")
    if rating < 1 or rating > 5:
        return violation("INVALID_RATING", "Rating must be between 1 and 5 stars.")
    text = str(feedback or "").strip()[:1000]
    stamp = db.now()
    with db.transaction() as conn:
        conn.execute(
            """INSERT INTO order_feedback (order_id,user_id,rating,feedback,created_at)
               VALUES (?,?,?,?,?)
               ON CONFLICT(order_id) DO UPDATE SET rating=excluded.rating,
                   feedback=excluded.feedback, created_at=excluded.created_at""",
            (order_id, user["id"], int(rating), text, stamp),
        )
    return {"ok": True, "order": _order_dict(row)}


# --------------------------- refer & earn ----------------------------

def _available_reward(user_id: str) -> Any:
    return db.q1(
        """SELECT * FROM referral_rewards
           WHERE user_id=? AND status='AVAILABLE' ORDER BY created_at, id LIMIT 1""",
        (user_id,),
    )


def sync_referrals() -> None:
    """Mark referrals successful on the referee's first delivered order and grant 20% rewards."""
    advance_orders()
    for row in db.q("SELECT id, referred_id FROM referrals WHERE completed_at IS NULL"):
        first = db.q1(
            """SELECT id FROM orders WHERE user_id=? AND status='DELIVERED'
               ORDER BY created_at, id LIMIT 1""",
            (row["referred_id"],),
        )
        if first:
            db.ex(
                "UPDATE referrals SET completed_at=?, first_order_id=? WHERE id=?",
                (db.now(), first["id"], row["id"]),
            )
    for row in db.q("""SELECT referrer_id, COUNT(*) AS n FROM referrals
                       WHERE completed_at IS NOT NULL GROUP BY referrer_id"""):
        earned = int(row["n"]) // 2
        granted = int(db.q1("SELECT COUNT(*) AS n FROM referral_rewards WHERE user_id=?",
                            (row["referrer_id"],))["n"])
        for milestone in range(granted + 1, earned + 1):
            db.ex(
                """INSERT INTO referral_rewards (id,user_id,milestone,percent,status,created_at)
                   VALUES (?,?,?,20,'AVAILABLE',?)""",
                ("RW_" + secrets.token_hex(6), row["referrer_id"], milestone * 2, db.now()),
            )


def referral_summary(user: dict[str, Any]) -> dict[str, Any]:
    """Per-user referral code, progress, 20% discount vouchers and referral history."""
    sync_referrals()
    uid = user["id"]
    rewards = db.q(
        """SELECT id,milestone,percent,status,created_at,used_order_id
           FROM referral_rewards WHERE user_id=? ORDER BY created_at DESC""",
        (uid,),
    )
    history = db.q(
        """SELECT rf.code, rf.created_at, rf.completed_at, rf.first_order_id,
                  u.name AS friend_name
           FROM referrals rf JOIN users u ON u.id=rf.referred_id
           WHERE rf.referrer_id=? ORDER BY rf.created_at DESC""",
        (uid,),
    )
    successful = sum(1 for h in history if h["completed_at"])
    code = user["referral_code"]
    return {
        "ok": True,
        "referral_code": code,
        "share_link": f"/?ref={code}",
        "referred_count": len(history),
        "successful_referrals": successful,
        "next_reward_in": 2 - (successful % 2),
        "available_discounts": sum(1 for r in rewards if r["status"] == "AVAILABLE"),
        "rewards": [dict(r) for r in rewards],
        "history": [dict(h) for h in history],
    }


def apply_referral_code(user: dict[str, Any], code: str) -> dict[str, Any]:
    """Attach a referrer to this account (once, cannot self-refer)."""
    code = str(code or "").strip().upper()
    if not code:
        return violation("INVALID_REFERRAL_CODE", "Enter a referral code.")
    if db.q1("SELECT 1 FROM referrals WHERE referred_id=?", (user["id"],)):
        return violation("ALREADY_REFERRED", "You have already applied a referral code.")
    referrer = db.q1("SELECT id FROM users WHERE upper(referral_code)=?", (code,))
    if not referrer or referrer["id"] == user["id"]:
        return violation("INVALID_REFERRAL_CODE", "That referral code was not found.")
    db.ex(
        "INSERT INTO referrals (referrer_id,referred_id,code,created_at) VALUES (?,?,?,?)",
        (referrer["id"], user["id"], code, db.now()),
    )
    return {"ok": True, "message": f"Referral code {code} applied. You are now a referred friend."}
