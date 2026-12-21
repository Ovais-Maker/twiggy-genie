"""Shared test setup: isolated SQLite database seeded from the bundled dataset."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

DB_PATH = ROOT / "data" / "test_twiggy.db"
os.environ["TWIGGY_DB_PATH"] = str(DB_PATH)
for suffix in ("", "-wal", "-shm"):
    path = Path(str(DB_PATH) + suffix)
    if path.exists():
        path.unlink()

from fastapi.testclient import TestClient  # noqa: E402

from app import db  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="session")
def make_user(client):
    """Create a fresh eval user; return (database row, bearer token)."""
    def factory(**overrides):
        payload = {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500}
        payload.update(overrides)
        response = client.post("/api/eval/token", json=payload)
        assert response.status_code == 200, response.text
        token = response.json()["token"]
        user = db.user_by_token(token)
        assert user is not None
        return user, token

    return factory
