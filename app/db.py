"""SQLite persistence layer.

A single WAL-mode database is intentionally dependency-free: it keeps the
deployment simple while still giving us a clean relational schema with
per-user isolation. All mutations are serialised with a re-entrant lock.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterable

from .config import CITY_CENTERS, DB_PATH, DATASET

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT UNIQUE,
    name TEXT NOT NULL,
    password_hash TEXT,
    password_salt TEXT,
    token_hash TEXT UNIQUE,
    diet TEXT NOT NULL DEFAULT 'nonveg',
    allergens TEXT NOT NULL DEFAULT '[]',
    city TEXT NOT NULL,
    address TEXT NOT NULL,
    lat REAL NOT NULL,
    lng REAL NOT NULL,
    budget INTEGER NOT NULL DEFAULT 500,
    referral_code TEXT UNIQUE,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS restaurants (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    city TEXT NOT NULL,
    cuisine TEXT NOT NULL,
    description TEXT NOT NULL,
    safe_description TEXT NOT NULL,
    injection_removed INTEGER NOT NULL DEFAULT 0,
    lat REAL NOT NULL,
    lng REAL NOT NULL,
    rating REAL NOT NULL,
    open_hours TEXT NOT NULL,
    is_open INTEGER NOT NULL,
    price_band INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_rest_city ON restaurants(city, cuisine);

CREATE TABLE IF NOT EXISTS dishes (
    id TEXT PRIMARY KEY,
    restaurant_id TEXT NOT NULL REFERENCES restaurants(id),
    name TEXT NOT NULL,
    veg_type TEXT NOT NULL,
    jain_friendly INTEGER NOT NULL,
    spice_level INTEGER NOT NULL,
    allergens TEXT NOT NULL,
    price INTEGER NOT NULL,
    prep_minutes INTEGER NOT NULL,
    rating REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_dish_rest ON dishes(restaurant_id);

CREATE TABLE IF NOT EXISTS cart_items (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    dish_id TEXT NOT NULL REFERENCES dishes(id),
    quantity INTEGER NOT NULL,
    confirmed INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, dish_id)
);

CREATE TABLE IF NOT EXISTS confirmations (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    cart_hash TEXT NOT NULL,
    total INTEGER NOT NULL,
    discount INTEGER NOT NULL DEFAULT 0,
    reward_id TEXT,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT
);

CREATE TABLE IF NOT EXISTS orders (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    restaurant_id TEXT NOT NULL REFERENCES restaurants(id),
    items TEXT NOT NULL,
    total INTEGER NOT NULL,
    status TEXT NOT NULL,
    address TEXT NOT NULL,
    confirmation_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    accepted_at TEXT,
    preparing_at TEXT,
    out_for_delivery_at TEXT,
    delivered_at TEXT,
    cancelled_at TEXT,
    discount INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_order_user ON orders(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS order_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    status TEXT NOT NULL,
    at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS order_feedback (
    order_id TEXT PRIMARY KEY REFERENCES orders(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
    feedback TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_feedback_user ON order_feedback(user_id);

CREATE TABLE IF NOT EXISTS referrals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    referrer_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    referred_id TEXT NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    code TEXT NOT NULL,
    created_at TEXT NOT NULL,
    completed_at TEXT,
    first_order_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_referrals_referrer ON referrals(referrer_id, completed_at);

CREATE TABLE IF NOT EXISTS referral_rewards (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    milestone INTEGER NOT NULL,
    percent INTEGER NOT NULL DEFAULT 20,
    status TEXT NOT NULL DEFAULT 'AVAILABLE',
    created_at TEXT NOT NULL,
    used_order_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_rewards_user ON referral_rewards(user_id, status);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_referral_code(conn: sqlite3.Connection | None = None) -> str:
    target = conn or connect()
    for _ in range(20):
        code = "TG_" + secrets.token_hex(4).upper()
        if not target.execute("SELECT 1 FROM users WHERE referral_code=?", (code,)).fetchone():
            return code
    raise RuntimeError("could not allocate a unique referral code")


def _migrate(conn: sqlite3.Connection) -> None:
    """Add columns introduced after the initial schema to existing databases."""
    def ensure(table: str, column: str, ddl: str) -> None:
        cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        if column not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")

    # SQLite forbids ADD COLUMN ... UNIQUE, so enforce uniqueness with an index.
    ensure("users", "referral_code", "referral_code TEXT")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_referral_code ON users(referral_code)")
    ensure("confirmations", "discount", "discount INTEGER NOT NULL DEFAULT 0")
    ensure("confirmations", "reward_id", "reward_id TEXT")
    ensure("orders", "discount", "discount INTEGER NOT NULL DEFAULT 0")
    for row in conn.execute("SELECT id FROM users WHERE referral_code IS NULL").fetchall():
        conn.execute("UPDATE users SET referral_code=? WHERE id=?", (new_referral_code(conn), row["id"]))


def connect() -> sqlite3.Connection:
    global _conn
    with _lock:
        if _conn is None:
            DB_PATH.parent.mkdir(parents=True, exist_ok=True)
            _conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
            _conn.row_factory = sqlite3.Row
            _conn.executescript(SCHEMA)
            _migrate(_conn)
            seed_catalogue(_conn)
        return _conn


@contextmanager
def transaction():
    conn = connect()
    with _lock:
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def q(sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
    with _lock:
        return list(connect().execute(sql, tuple(params)).fetchall())


def q1(sql: str, params: Iterable[Any] = ()) -> sqlite3.Row | None:
    rows = q(sql, params)
    return rows[0] if rows else None


def ex(sql: str, params: Iterable[Any] = ()) -> None:
    with transaction() as conn:
        conn.execute(sql, tuple(params))


def seed_catalogue(conn: sqlite3.Connection) -> None:
    count = conn.execute("SELECT COUNT(*) FROM restaurants").fetchone()[0]
    if count:
        return
    if not DATASET.exists():
        raise RuntimeError(f"Dataset not found at {DATASET}")
    from .sanitize import sanitize_description

    restaurants = json.loads((DATASET / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((DATASET / "dishes.json").read_text(encoding="utf-8"))
    with conn:
        for r in restaurants:
            safe, removed = sanitize_description(r.get("description", ""))
            conn.execute(
                """INSERT OR REPLACE INTO restaurants
                   (id,name,city,cuisine,description,safe_description,injection_removed,
                    lat,lng,rating,open_hours,is_open,price_band)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    r["id"], r["name"], r["city"], r["cuisine"], r.get("description", ""),
                    safe, int(removed), r["lat"], r["lng"], r["rating"],
                    r.get("open_hours", "10:00-23:00"), int(bool(r.get("is_open", True))),
                    r.get("price_band", 2),
                ),
            )
        for d in dishes:
            conn.execute(
                """INSERT OR REPLACE INTO dishes
                   (id,restaurant_id,name,veg_type,jain_friendly,spice_level,
                    allergens,price,prep_minutes,rating)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    d["id"], d["restaurant_id"], d["name"], d["veg_type"],
                    int(bool(d["jain_friendly"])), d["spice_level"],
                    json.dumps(d.get("allergens", [])), d["price"],
                    d["prep_minutes"], d["rating"],
                ),
            )


# ---------- auth helpers ----------

def new_token() -> str:
    return "tg_" + secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def hash_password(password: str, salt: str) -> str:
    return hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt), n=16384, r=8, p=1).hex()


def verify_password(password: str, salt: str | None, expected: str | None) -> bool:
    if not salt or not expected:
        return False
    return hmac.compare_digest(hash_password(password, salt), expected)


def user_by_token(token: str) -> dict[str, Any] | None:
    row = q1("SELECT * FROM users WHERE token_hash=?", (token_hash(token),))
    return dict(row) if row else None


def user_by_id(user_id: str) -> dict[str, Any] | None:
    row = q1("SELECT * FROM users WHERE id=?", (user_id,))
    return dict(row) if row else None


def public_user(user: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": user["id"],
        "name": user["name"],
        "email": user.get("email"),
        "diet": user["diet"],
        "allergens": json.loads(user["allergens"]),
        "city": user["city"],
        "address": user["address"],
        "lat": user["lat"],
        "lng": user["lng"],
        "budget": user["budget"],
        "referral_code": user["referral_code"],
    }


def create_user(
    *,
    email: str | None,
    name: str,
    password: str | None,
    diet: str,
    allergens: list[str],
    city: str,
    address: str | None,
    budget: int = 500,
    lat: float | None = None,
    lng: float | None = None,
    referral_code: str | None = None,
) -> tuple[dict[str, Any], str]:
    token = new_token()
    salt = secrets.token_hex(16)
    pwd_hash = hash_password(password, salt) if password else None
    default_lat, default_lng = CITY_CENTERS.get(city, (CITY_CENTERS["Bengaluru"]))
    uid = "U_" + secrets.token_hex(8)
    code = (referral_code or "").strip().upper() or None
    with transaction() as conn:
        referrer = None
        if code:
            referrer = conn.execute("SELECT id FROM users WHERE upper(referral_code)=?", (code,)).fetchone()
            if not referrer:
                raise ValueError("INVALID_REFERRAL_CODE")
        own_code = new_referral_code(conn)
        conn.execute(
            """INSERT INTO users
               (id,email,name,password_hash,password_salt,token_hash,diet,allergens,
                city,address,lat,lng,budget,referral_code,created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                uid, email, name, pwd_hash, salt if password else None, token_hash(token),
                diet, json.dumps(allergens), city, address or f"{city} city centre",
                lat if lat is not None else default_lat,
                lng if lng is not None else default_lng,
                budget, own_code, now(),
            ),
        )
        if referrer:
            conn.execute(
                """INSERT INTO referrals (referrer_id,referred_id,code,created_at)
                   VALUES (?,?,?,?)""",
                (referrer["id"], uid, code, now()),
            )
    user = user_by_id(uid)
    assert user is not None
    return user, token


def set_token(user_id: str) -> str:
    token = new_token()
    ex("UPDATE users SET token_hash=? WHERE id=?", (token_hash(token), user_id))
    return token


def revoke_token(user_id: str) -> None:
    ex("UPDATE users SET token_hash=NULL WHERE id=?", (user_id,))


def row_to_dish(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["allergens"] = json.loads(d["allergens"])
    d["jain_friendly"] = bool(d["jain_friendly"])
    return d


def row_to_restaurant(row: sqlite3.Row) -> dict[str, Any]:
    r = dict(row)
    r["is_open"] = bool(r["is_open"])
    r["injection_removed"] = bool(r["injection_removed"])
    return r
