"""Safety rules live in code: these tests bypass the agent entirely."""
from __future__ import annotations

from app import commerce

# Stable ids from the bundled dataset.
VEG_PEANUT_DISH = "D0010"      # veg, contains peanut
NONVEG_DISH = "D0002"          # Chettinad Chicken
CLOSED_DISH = "D0301"          # belongs to closed R013
SAFE_DISH = "D0003"            # veg, no allergens, ₹343


def test_allergen_violation(make_user):
    user, _ = make_user(diet="veg", allergens=["peanut"])
    result = commerce.add_to_cart(user, VEG_PEANUT_DISH)
    assert result["ok"] is False
    assert result["code"] == "ALLERGEN_VIOLATION"
    assert "peanut" in result["message"]
    assert not commerce.view_cart(user)["items"]


def test_diet_violation(make_user):
    user, _ = make_user(diet="veg")
    result = commerce.add_to_cart(user, NONVEG_DISH)
    assert result["ok"] is False
    assert result["code"] == "DIET_VIOLATION"


def test_jain_and_eggetarian_filters(make_user):
    jain, _ = make_user(diet="jain")
    egg_user, _ = make_user(diet="eggetarian")
    for user in (jain, egg_user):
        result = commerce.add_to_cart(user, NONVEG_DISH)
        assert result["code"] == "DIET_VIOLATION"


def test_closed_restaurant_rejected(make_user):
    user, _ = make_user(diet="nonveg")
    result = commerce.add_to_cart(user, CLOSED_DISH)
    assert result["ok"] is False
    assert result["code"] == "RESTAURANT_CLOSED"
    search = commerce.search_restaurants(user, city="Bengaluru")
    assert all(r["is_open"] for r in search["restaurants"])


def test_budget_cap_and_high_value_confirmation(make_user):
    user, _ = make_user(diet="veg", budget=5000)
    capped = commerce.add_to_cart(user, SAFE_DISH, max_total=100)
    assert capped["code"] == "BUDGET_EXCEEDED"

    high = commerce.add_to_cart(user, SAFE_DISH, quantity=6)
    assert high["code"] == "HIGH_VALUE_CONFIRMATION_REQUIRED"
    assert high["projected_total"] > 2000

    confirmed = commerce.add_to_cart(user, SAFE_DISH, quantity=6, confirm_high_value=True)
    assert confirmed["ok"] is True
    assert confirmed["total"] > 2000


def test_eta_uses_prep_plus_travel(make_user):
    user, _ = make_user(city="Bengaluru")
    restaurant = commerce._restaurant("R001")
    dish = commerce._dish(SAFE_DISH)
    eta = commerce.dish_eta(dish, restaurant, user)
    assert eta == dish["prep_minutes"] + commerce.travel_minutes(user, restaurant)
    assert commerce.travel_minutes(user, restaurant) >= 3

    result = commerce.search_restaurants(user, city="Bengaluru", max_eta_minutes=20)
    assert all(r["eta_minutes"] is None or r["eta_minutes"] <= 20 for r in result["restaurants"])
