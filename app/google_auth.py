"""Optional Google OAuth2 sign-in, enabled only when Google credentials are set."""
from __future__ import annotations

import asyncio
import base64
import json
import os
import urllib.parse
import urllib.request
from typing import Any

from fastapi import Request

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"


def enabled() -> bool:
    return bool(os.getenv("GOOGLE_CLIENT_ID") and os.getenv("GOOGLE_CLIENT_SECRET"))


def redirect_uri_for(request: Request) -> str:
    override = os.getenv("GOOGLE_REDIRECT_URI")
    if override:
        return override
    scheme = request.headers.get("x-forwarded-proto") or request.url.scheme
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    return f"{scheme}://{host}/api/auth/google/callback"


def authorization_url(redirect_uri: str, state: str) -> str:
    params = {
        "client_id": os.environ["GOOGLE_CLIENT_ID"],
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "prompt": "select_account",
    }
    return AUTH_URL + "?" + urllib.parse.urlencode(params)


def _post_token(code: str, redirect_uri: str) -> dict[str, Any]:
    body = urllib.parse.urlencode({
        "code": code,
        "client_id": os.environ["GOOGLE_CLIENT_ID"],
        "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }).encode()
    req = urllib.request.Request(
        TOKEN_URL, data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    with urllib.request.urlopen(req, timeout=15) as res:
        return json.loads(res.read().decode())


def _get_userinfo(access_token: str) -> dict[str, Any]:
    req = urllib.request.Request(
        USERINFO_URL, headers={"Authorization": f"Bearer {access_token}"},
    )
    with urllib.request.urlopen(req, timeout=15) as res:
        return json.loads(res.read().decode())


def _check_id_token_audience(id_token: str | None) -> None:
    if not id_token:
        return
    try:
        payload = id_token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload))
    except Exception as exc:
        raise ValueError("Invalid Google ID token") from exc
    if claims.get("aud") != os.environ["GOOGLE_CLIENT_ID"]:
        raise ValueError("Google ID token audience mismatch")


async def exchange(code: str, redirect_uri: str) -> dict[str, Any]:
    """Exchange an OAuth code directly with Google and return the verified profile."""
    def work() -> dict[str, Any]:
        tokens = _post_token(code, redirect_uri)
        _check_id_token_audience(tokens.get("id_token"))
        info = _get_userinfo(tokens["access_token"])
        if not info.get("email_verified") or not info.get("email"):
            raise ValueError("Google account email is not verified")
        return info

    return await asyncio.to_thread(work)
