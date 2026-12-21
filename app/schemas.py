"""Pydantic output models used for MCP structured tool results.

`extra="allow"` keeps forward-compatible fields (errors, warnings, etc.) while
still giving MCP clients a real JSON Schema for the stable fields.
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict


class ToolOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    ok: bool
    code: str | None = None
    message: str | None = None


class SearchOut(ToolOut):
    restaurants: list[dict[str, Any]] = []
    count: int = 0
    city: str | None = None


class MenuOut(ToolOut):
    restaurant: dict[str, Any] = {}
    dishes: list[dict[str, Any]] = []
    count: int = 0
    restaurant_open: bool = False


class CartOut(ToolOut):
    items: list[dict[str, Any]] = []
    total: int = 0
    item_count: int = 0
    restaurant_ids: list[str] = []


class PreviewOut(ToolOut):
    confirmation_id: str | None = None
    items: list[dict[str, Any]] = []
    total: int = 0
    address: str | None = None
    estimated_delivery_minutes: int = 0
    expires_in_seconds: int = 0


class OrderOut(ToolOut):
    order: dict[str, Any] = {}


class OrdersOut(ToolOut):
    orders: list[dict[str, Any]] = []


class ProfileOut(ToolOut):
    profile: dict[str, Any] = {}
