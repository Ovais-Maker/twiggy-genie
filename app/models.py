from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class EvalTokenRequest(BaseModel):
    diet: str = "nonveg"
    allergens: list[str] = []
    city: str = "Bengaluru"
    budget: int = 500
    address: str | None = None
    referral_code: str | None = None
    profile: dict[str, Any] | None = None


class SignupRequest(BaseModel):
    email: str
    password: str = Field(min_length=6)
    name: str = "Twiggy User"
    diet: str = "nonveg"
    allergens: list[str] = []
    city: str = "Bengaluru"
    address: str | None = None
    budget: int = 500
    lat: float | None = None
    lng: float | None = None
    referral_code: str | None = None


class LoginRequest(BaseModel):
    email: str
    password: str


class ProfileUpdate(BaseModel):
    name: str | None = None
    diet: str | None = None
    allergens: list[str] | None = None
    city: str | None = None
    address: str | None = None
    budget: int | None = Field(default=None, gt=0, le=100000)
    lat: float | None = None
    lng: float | None = None


class CartItemRequest(BaseModel):
    dish_id: str
    quantity: int = Field(default=1, ge=1, le=50)
    max_total: int | None = None
    confirm_high_value: bool = False


class QuantityRequest(BaseModel):
    quantity: int = Field(default=1, ge=0, le=50)


class PlaceOrderRequest(BaseModel):
    confirmation_id: str


class FeedbackRequest(BaseModel):
    rating: int = Field(ge=1, le=5)
    feedback: str = Field(default="", max_length=1000)


class ReferralApplyRequest(BaseModel):
    code: str


class ChatRequest(BaseModel):
    token: str | None = None
    session_id: str = "default"
    message: str
    history: list[dict[str, str]] = []
