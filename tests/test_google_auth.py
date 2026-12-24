"""Optional Google OAuth flow (mocked Google token exchange)."""
from __future__ import annotations

import base64
import json
import urllib.parse

from app import google_auth


def _id_token(aud: str = "test-client") -> str:
    payload = base64.urlsafe_b64encode(json.dumps({"aud": aud}).encode()).decode().rstrip("=")
    return "header." + payload + ".sig"


def test_google_disabled_by_default(client, monkeypatch):
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET", raising=False)
    assert client.get("/api/auth/config").json() == {"google": False}
    assert client.get("/api/auth/google/start").status_code == 503
    assert client.get("/api/auth/google/callback?code=x&state=y").status_code == 503


def test_google_oauth_flow_and_user_reuse(client, monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-client")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-secret")
    monkeypatch.setenv("GOOGLE_REDIRECT_URI", "https://example.test/api/auth/google/callback")
    assert client.get("/api/auth/config").json() == {"google": True}

    start = client.get("/api/auth/google/start", follow_redirects=False)
    assert start.status_code == 302
    loc = start.headers["location"]
    assert loc.startswith(google_auth.AUTH_URL)
    params = urllib.parse.parse_qs(urllib.parse.urlparse(loc).query)
    assert params["client_id"] == ["test-client"]
    assert params["scope"] == ["openid email profile"]
    state = params["state"][0]
    assert "tg_oauth_state=" in start.headers["set-cookie"]

    # State mismatch is rejected.
    bad = client.get("/api/auth/google/callback?code=abc&state=wrong")
    assert bad.status_code == 400

    async def fake_exchange(code, redirect_uri):
        assert code == "abc"
        assert redirect_uri == "https://example.test/api/auth/google/callback"
        return {"email": "google-user@example.com", "email_verified": True, "name": "Google User"}

    monkeypatch.setattr(google_auth, "exchange", fake_exchange)
    done = client.get(f"/api/auth/google/callback?code=abc&state={state}", follow_redirects=False)
    assert done.status_code == 302
    fragment = done.headers["location"]
    assert fragment.startswith("/#google_token=tg_")
    token = urllib.parse.parse_qs(urllib.parse.urlparse(fragment).fragment)["google_token"][0]
    profile = client.get("/api/profile", headers={"Authorization": f"Bearer {token}"}).json()["profile"]
    assert profile["email"] == "google-user@example.com"
    assert profile["name"] == "Google User"
    assert profile["diet"] == "veg"

    # Signing in again with the same Google account reuses the same user id.
    start2 = client.get("/api/auth/google/start", follow_redirects=False)
    state2 = urllib.parse.parse_qs(urllib.parse.urlparse(start2.headers["location"]).query)["state"][0]
    done2 = client.get(f"/api/auth/google/callback?code=abc&state={state2}", follow_redirects=False)
    token2 = urllib.parse.parse_qs(urllib.parse.urlparse(done2.headers["location"]).fragment)["google_token"][0]
    assert client.get("/api/profile", headers={"Authorization": f"Bearer {token2}"}).json()["profile"]["id"] == profile["id"]


def test_id_token_audience_check(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-client")
    google_auth._check_id_token_audience(_id_token("test-client"))
    try:
        google_auth._check_id_token_audience(_id_token("other-client"))
    except ValueError as exc:
        assert "audience" in str(exc)
    else:
        raise AssertionError("Expected audience mismatch")
