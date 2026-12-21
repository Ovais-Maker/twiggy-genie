"""Bearer authentication shared by the REST API and the MCP endpoint."""
from __future__ import annotations

from contextvars import ContextVar
from typing import Any

from fastapi import HTTPException, Request

from . import db

# Set by HTTP middleware for every /mcp request (including the SSE stream).
current_user_id: ContextVar[str | None] = ContextVar("twiggy_current_user_id", default=None)


def token_from_request(request: Request) -> str | None:
    header = request.headers.get("authorization") or ""
    if not header.lower().startswith("bearer "):
        return None
    token = header[7:].strip()
    return token or None


def resolve_token(token: str | None) -> dict[str, Any] | None:
    if not token:
        return None
    return db.user_by_token(token)


def require_http_user(request: Request) -> dict[str, Any]:
    user = resolve_token(token_from_request(request))
    if not user:
        raise HTTPException(status_code=401, detail="Invalid or missing bearer token")
    return user


def mcp_user() -> dict[str, Any]:
    uid = current_user_id.get()
    if not uid:
        raise ValueError("Missing MCP bearer token. Send Authorization: Bearer <token>.")
    user = db.user_by_id(uid)
    if not user:
        raise ValueError("Authenticated user no longer exists.")
    return user
