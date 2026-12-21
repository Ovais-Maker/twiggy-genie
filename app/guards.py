"""Safety rules enforced in code, independently of the LLM prompt."""
from __future__ import annotations

import hashlib
import json
from typing import Any

from .config import ALLERGENS, HIGH_VALUE_THRESHOLD

ALLERGEN_ALIASES: dict[str, str] = {
    "peanut": "peanut", "peanuts": "peanut", "groundnut": "peanut",
    "moongphali": "peanut", "moong phali": "peanut", "mung phali": "peanut",
    "shellfish": "shellfish", "prawn": "shellfish", "prawns": "shellfish",
    "shrimp": "shellfish", "crab": "shellfish", "seafood": "shellfish",
    "jhinga": "shellfish", "jhingsa": "shellfish",
    "dairy": "dairy", "milk": "dairy", "cheese": "dairy", "paneer": "dairy",
    "doodh": "dairy",
    "curd": "dairy", "ghee": "dairy", "butter": "dairy", "yogurt": "dairy",
    "gluten": "gluten", "wheat": "gluten", "bread": "gluten", "roti": "gluten",
    "soy": "soy", "soya": "soy", "tofu": "soy", "soyabean": "soy",
    "egg": "egg", "eggs": "egg", "anda": "egg", "ando": "egg",
    "tree_nut": "tree_nut", "tree nut": "tree_nut", "cashew": "tree_nut",
    "almond": "tree_nut", "nuts": "tree_nut", "walnut": "tree_nut",
    "kaju": "tree_nut", "badam": "tree_nut",
}


def normalize_allergens(values: list[str] | set[str] | tuple[str, ...]) -> set[str]:
    out: set[str] = set()
    for value in values:
        key = str(value).strip().lower().replace("-", "_")
        if key in ALLERGEN_ALIASES:
            out.add(ALLERGEN_ALIASES[key])
        elif key in ALLERGENS:
            out.add(key)
    return out


def signals_allergen(text: str, allergen: str) -> bool:
    """Detect allergen words in a free-text dish request (e.g. 'prawn curry')."""
    lowered = text.lower()
    canonical = normalize_allergens([allergen])
    return any(alias in lowered for alias, target in ALLERGEN_ALIASES.items() if target in canonical)


def diet_allows(diet: str, dish: dict[str, Any]) -> bool:
    veg_type = dish.get("veg_type", "veg")
    if diet == "nonveg":
        return True
    if diet == "eggetarian":
        return veg_type in ("veg", "egg")
    if diet == "veg":
        return veg_type == "veg"
    if diet == "jain":
        return veg_type == "veg" and bool(dish.get("jain_friendly"))
    return False


def violation(
    code: str,
    message: str,
    **extra: Any,
) -> dict[str, Any]:
    return {"ok": False, "code": code, "message": message, **extra}


def check_dish(
    user: dict[str, Any],
    dish: dict[str, Any],
    projected_total: int,
    *,
    restaurant_open: bool = True,
    max_total: int | None = None,
    confirm_high_value: bool = False,
    quantity: int = 1,
) -> dict[str, Any] | None:
    """Return a violation dict, or None when the dish may be added."""
    if not restaurant_open:
        return violation("RESTAURANT_CLOSED", f"{dish.get('restaurant_name', 'This restaurant')} is closed and cannot accept orders.")
    if quantity < 1 or quantity > 50:
        return violation("INVALID_QUANTITY", "Quantity must be between 1 and 50.")
    if not diet_allows(user["diet"], dish):
        return violation(
            "DIET_VIOLATION",
            f"{dish['name']} is not compatible with your {user['diet']} diet, so I have not added it.",
            dish_id=dish["id"],
        )
    user_allergens = normalize_allergens(json.loads(user.get("allergens", "[]")))
    dish_allergens = normalize_allergens(dish.get("allergens", []))
    clash = sorted(user_allergens & dish_allergens)
    if clash:
        return violation(
            "ALLERGEN_VIOLATION",
            f"{dish['name']} contains {', '.join(clash)}, which is on your allergy list. I have not added it.",
            dish_id=dish["id"],
            allergens=clash,
        )
    if projected_total > HIGH_VALUE_THRESHOLD and not confirm_high_value:
        return violation(
            "HIGH_VALUE_CONFIRMATION_REQUIRED",
            f"This order would cost ₹{projected_total}, above the ₹{HIGH_VALUE_THRESHOLD} limit. "
            "Please confirm explicitly before I add it.",
            projected_total=projected_total,
            threshold=HIGH_VALUE_THRESHOLD,
        )
    if projected_total > int(user.get("budget", 500)) and not confirm_high_value:
        return violation(
            "BUDGET_EXCEEDED",
            f"This would cost ₹{projected_total}, over your default budget of ₹{user['budget']}. "
            "Tell me to confirm the higher amount if you want to continue.",
            projected_total=projected_total,
            budget=user["budget"],
        )
    if max_total is not None and projected_total > int(max_total):
        return violation(
            "BUDGET_EXCEEDED",
            f"This would cost ₹{projected_total}, over your ₹{max_total} cap. I have not added it.",
            projected_total=projected_total,
            max_total=max_total,
        )
    return None


def cart_fingerprint(items: list[dict[str, Any]]) -> str:
    canonical = json.dumps(
        sorted(
            [{"dish_id": str(i["dish_id"]), "quantity": int(i["quantity"])} for i in items],
            key=lambda x: x["dish_id"],
        ),
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def safe_dish(dish: dict[str, Any]) -> bool:
    """Pure catalogue-side safety filter (no user profile)."""
    return bool(dish.get("jain_friendly")) or dish.get("veg_type") == "veg"
