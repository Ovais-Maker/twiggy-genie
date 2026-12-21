"""The confirmation id is in code, not in the model's memory."""
from __future__ import annotations

from app import commerce

SAFE_DISH = "D0003"
OTHER_DISH = "D0013"


def test_preview_place_flow(make_user):
    user, _ = make_user()
    assert commerce.add_to_cart(user, SAFE_DISH)["ok"]
    preview = commerce.preview_order(user)
    assert preview["ok"] and preview["confirmation_id"].startswith("CF_")
    assert preview["total"] == 343
    assert preview["expires_in_seconds"] == 600

    placed = commerce.place_order(user, preview["confirmation_id"])
    assert placed["ok"] and placed["order"]["status"] == "PLACED"
    assert placed["order"]["confirmation_id"] == preview["confirmation_id"]
    assert commerce.view_cart(user)["items"] == []


def test_invalid_used_and_foreign_confirmations(make_user):
    owner, _ = make_user()
    other, _ = make_user()
    commerce.add_to_cart(owner, SAFE_DISH)
    cid = commerce.preview_order(owner)["confirmation_id"]

    assert commerce.place_order(other, cid)["code"] == "UNAUTHORIZED_CONFIRMATION"
    assert commerce.place_order(owner, "CF_bogus")["code"] == "INVALID_CONFIRMATION"
    assert commerce.place_order(owner, cid)["ok"]
    assert commerce.place_order(owner, cid)["code"] == "CONFIRMATION_USED"


def test_cart_change_invalidates_confirmation(make_user):
    user, _ = make_user(budget=1000)
    commerce.add_to_cart(user, SAFE_DISH)
    cid = commerce.preview_order(user)["confirmation_id"]
    commerce.add_to_cart(user, OTHER_DISH)
    result = commerce.place_order(user, cid)
    assert result["code"] == "CART_CHANGED"


def test_order_lifecycle_and_cancel(make_user):
    user, _ = make_user()
    commerce.add_to_cart(user, SAFE_DISH)
    cid = commerce.preview_order(user)["confirmation_id"]
    order = commerce.place_order(user, cid)["order"]

    assert order["status"] == "PLACED"
    assert commerce.cancel_order(user, order["id"])["ok"]
    assert commerce.track_order(user, order["id"])["order"]["status"] == "CANCELLED"
    again = commerce.cancel_order(user, order["id"])
    assert again["code"] == "CANNOT_CANCEL"


def test_empty_cart_cannot_be_previewed(make_user):
    user, _ = make_user()
    assert commerce.preview_order(user)["code"] == "EMPTY_CART"
