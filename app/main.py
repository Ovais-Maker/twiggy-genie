"""FastAPI application: REST commerce API, Genie SSE chat and mounted MCP server."""
from __future__ import annotations

import asyncio
import json
import secrets
import urllib.parse
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import agent, commerce, db, google_auth
from .auth import current_user_id, require_http_user, resolve_token, token_from_request
from .config import CITY_CENTERS, DIETS, WEB
from .mcp_server import create_mcp_server
from .models import (
    CartItemRequest, ChatRequest, EvalTokenRequest, LoginRequest,
    PlaceOrderRequest, ProfileUpdate, QuantityRequest, SignupRequest,
)

mcp = create_mcp_server()
agent.set_mcp_server(mcp)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Mounted sub-apps don't always receive their own lifespan; start the MCP
    # session manager explicitly so Streamable HTTP requests have a task group.
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="Twiggy Genie", version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def mcp_bearer_auth(request: Request, call_next):
    """Authenticate every MCP request (including the long-lived SSE GET)."""
    if request.url.path.startswith("/mcp"):
        user = resolve_token(token_from_request(request))
        if not user:
            return JSONResponse(
                {"error": "Unauthorized: send Authorization: Bearer <token>"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
        marker = current_user_id.set(user["id"])
        try:
            return await call_next(request)
        finally:
            current_user_id.reset(marker)
    return await call_next(request)


def _sse(event: dict[str, Any]) -> str:
    return "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"


# ------------------------------ health ------------------------------

@app.get("/healthz")
def healthz() -> dict[str, Any]:
    return {"ok": True, "service": "twiggy-genie"}


# ------------------------------- auth -------------------------------

@app.post("/api/eval/token")
def eval_token(body: EvalTokenRequest) -> dict[str, str]:
    """Create a fresh user with the given profile for automated evaluation."""
    profile = body.profile or {}
    diet = str(profile.get("diet", body.diet)).lower()
    if diet not in DIETS:
        raise HTTPException(400, f"diet must be one of {DIETS}")
    allergens = profile.get("allergens", body.allergens) or []
    city = str(profile.get("city", body.city))
    budget = int(profile.get("budget", body.budget))
    address = profile.get("address", body.address) or f"{city} city centre"
    user, token = db.create_user(
        email=None, name="Eval User", password=None, diet=diet,
        allergens=[str(a) for a in allergens], city=city, address=address, budget=budget,
        lat=profile.get("lat"), lng=profile.get("lng"),
    )
    return {"token": token}


@app.post("/api/auth/signup")
def signup(body: SignupRequest) -> dict[str, Any]:
    if body.diet not in DIETS:
        raise HTTPException(400, f"diet must be one of {DIETS}")
    try:
        user, token = db.create_user(
            email=body.email.lower(), password=body.password, name=body.name,
            diet=body.diet, allergens=body.allergens, city=body.city,
            address=body.address, budget=body.budget, lat=body.lat, lng=body.lng,
        )
    except Exception as exc:
        if "UNIQUE" in str(exc).upper():
            raise HTTPException(409, "That email is already registered") from exc
        raise
    return {"token": token, "profile": db.public_user(user)}


@app.post("/api/auth/login")
def login(body: LoginRequest) -> dict[str, Any]:
    row = db.q1("SELECT * FROM users WHERE lower(email)=lower(?)", (body.email,))
    if not row or not db.verify_password(body.password, row["password_salt"], row["password_hash"]):
        raise HTTPException(401, "Invalid email or password")
    token = db.set_token(str(row["id"]))
    user = db.user_by_id(str(row["id"]))
    return {"token": token, "profile": db.public_user(user)}


@app.post("/api/auth/logout")
def logout(user: dict[str, Any] = Depends(require_http_user)) -> dict[str, Any]:
    db.revoke_token(str(user["id"]))
    return {"ok": True}


@app.get("/api/auth/config")
def auth_config() -> dict[str, Any]:
    return {"google": google_auth.enabled()}


@app.get("/api/auth/google/start")
def google_start(request: Request):
    if not google_auth.enabled():
        raise HTTPException(503, "Google sign-in is not configured on this instance.")
    state = secrets.token_urlsafe(24)
    redirect_uri = google_auth.redirect_uri_for(request)
    resp = RedirectResponse(google_auth.authorization_url(redirect_uri, state), status_code=302)
    resp.set_cookie(
        "tg_oauth_state", state, httponly=True, samesite="lax",
        secure=request.url.scheme == "https", max_age=600,
    )
    return resp


@app.get("/api/auth/google/callback")
async def google_callback(request: Request):
    if not google_auth.enabled():
        raise HTTPException(503, "Google sign-in is not configured on this instance.")
    state = request.query_params.get("state", "")
    expected = request.cookies.get("tg_oauth_state", "")
    code = request.query_params.get("code", "")
    if not code or not state or not secrets.compare_digest(state, expected):
        raise HTTPException(400, "Invalid Google OAuth state or missing code")
    redirect_uri = google_auth.redirect_uri_for(request)
    try:
        info = await google_auth.exchange(code, redirect_uri)
    except Exception as exc:
        raise HTTPException(400, f"Google sign-in failed: {exc}") from exc
    email = str(info["email"]).lower()
    row = db.q1("SELECT * FROM users WHERE lower(email)=lower(?)", (email,))
    if row:
        uid = str(row["id"])
    else:
        user, _ = db.create_user(
            email=email, name=str(info.get("name") or email.split("@")[0]),
            password=None, diet="veg", allergens=[], city="Bengaluru",
            address=None, budget=500,
        )
        uid = user["id"]
    token = db.set_token(uid)
    resp = RedirectResponse("/#google_token=" + urllib.parse.quote(token), status_code=302)
    resp.delete_cookie("tg_oauth_state")
    return resp


@app.get("/api/profile")
def get_profile(user: dict[str, Any] = Depends(require_http_user)) -> dict[str, Any]:
    return {"ok": True, "profile": db.public_user(user)}


@app.patch("/api/profile")
def update_profile(body: ProfileUpdate, user: dict[str, Any] = Depends(require_http_user)) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    if body.name is not None:
        fields["name"] = body.name
    if body.diet is not None:
        if body.diet not in DIETS:
            raise HTTPException(400, f"diet must be one of {DIETS}")
        fields["diet"] = body.diet
    if body.allergens is not None:
        fields["allergens"] = json.dumps(body.allergens)
    if body.city is not None:
        fields["city"] = body.city
        if "address" not in fields and not body.address and not body.lat:
            lat, lng = CITY_CENTERS.get(body.city, CITY_CENTERS["Bengaluru"])
            fields["lat"], fields["lng"] = lat, lng
    if body.address is not None:
        fields["address"] = body.address
    if body.budget is not None:
        fields["budget"] = body.budget
    if body.lat is not None:
        fields["lat"] = body.lat
    if body.lng is not None:
        fields["lng"] = body.lng
    if fields:
        db.ex(
            "UPDATE users SET " + ",".join(f"{k}=?" for k in fields) + " WHERE id=?",
            [*fields.values(), user["id"]],
        )
    return {"ok": True, "profile": db.public_user(db.user_by_id(user["id"]))}


# ----------------------------- catalogue -----------------------------

@app.get("/api/restaurants")
@app.get("/api/search")
def search(
    request: Request,
    user: dict[str, Any] = Depends(require_http_user),
) -> dict[str, Any]:
    p = request.query_params
    return commerce.search_restaurants(
        user,
        query=p.get("q", ""),
        city=p.get("city"),
        cuisine=p.get("cuisine"),
        veg_only=p.get("veg") in ("1", "true", "True"),
        jain_only=p.get("jain") in ("1", "true", "True"),
        min_rating=float(p["min_rating"]) if p.get("min_rating") else None,
        max_price=int(p["max_price"]) if p.get("max_price") else None,
        max_eta_minutes=int(p["max_eta"]) if p.get("max_eta") else None,
        limit=int(p.get("limit", 20)),
    )


@app.get("/api/restaurants/{restaurant_id}/menu")
def menu(restaurant_id: str, request: Request, user: dict[str, Any] = Depends(require_http_user)) -> dict[str, Any]:
    p = request.query_params
    exclude = p.get("exclude_allergens", "").split(",") if p.get("exclude_allergens") else None
    return commerce.get_menu(
        user, restaurant_id,
        query=p.get("q", ""),
        veg_only=p.get("veg") in ("1", "true", "True"),
        jain_only=p.get("jain") in ("1", "true", "True"),
        spice_min=int(p["spice_min"]) if p.get("spice_min") else None,
        spice_max=int(p["spice_max"]) if p.get("spice_max") else None,
        max_price=int(p["max_price"]) if p.get("max_price") else None,
        min_rating=float(p["min_rating"]) if p.get("min_rating") else None,
        exclude_allergens=exclude,
        only_safe=p.get("only_safe") in ("1", "true", "True"),
    )


# -------------------------------- cart -------------------------------

@app.get("/api/cart")
def view_cart(user: dict[str, Any] = Depends(require_http_user)) -> dict[str, Any]:
    return commerce.view_cart(user)


@app.post("/api/cart/items")
def add_cart_item(body: CartItemRequest, user: dict[str, Any] = Depends(require_http_user)) -> dict[str, Any]:
    return commerce.add_to_cart(
        user, body.dish_id, quantity=body.quantity,
        max_total=body.max_total, confirm_high_value=body.confirm_high_value,
    )


@app.patch("/api/cart/items/{dish_id}")
def patch_cart_item(dish_id: str, body: QuantityRequest, user: dict[str, Any] = Depends(require_http_user)) -> dict[str, Any]:
    return commerce.set_quantity(user, dish_id, body.quantity)


@app.delete("/api/cart/items/{dish_id}")
def delete_cart_item(dish_id: str, user: dict[str, Any] = Depends(require_http_user)) -> dict[str, Any]:
    return commerce.remove_from_cart(user, dish_id)


@app.post("/api/cart/clear")
def clear_cart(user: dict[str, Any] = Depends(require_http_user)) -> dict[str, Any]:
    return commerce.clear_cart(user)


# ------------------------------- orders ------------------------------

@app.post("/api/orders/preview")
def preview(user: dict[str, Any] = Depends(require_http_user)) -> dict[str, Any]:
    return commerce.preview_order(user)


@app.post("/api/orders")
def place(body: PlaceOrderRequest, user: dict[str, Any] = Depends(require_http_user)) -> dict[str, Any]:
    return commerce.place_order(user, body.confirmation_id)


@app.get("/api/orders")
def orders(user: dict[str, Any] = Depends(require_http_user)) -> dict[str, Any]:
    return commerce.list_orders(user)


@app.get("/api/orders/stream")
async def order_stream(request: Request) -> StreamingResponse:
    """G3: push order-status changes to the chat via SSE."""
    user = resolve_token(request.query_params.get("token") or token_from_request(request))
    if not user:
        raise HTTPException(401, "Invalid token")

    async def events():
        last: dict[str, str] = {}
        for _ in range(90):
            result = commerce.list_orders(user, limit=3)
            for order in result.get("orders", []):
                previous = last.get(order["id"])
                if previous != order["status"]:
                    last[order["id"]] = order["status"]
                    yield _sse({"type": "order", "order": order})
            if last and all(s in ("DELIVERED", "CANCELLED") for s in last.values()):
                break
            await asyncio.sleep(2)

    return StreamingResponse(events(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache", "X-Accel-Buffering": "no",
    })


@app.get("/api/orders/{order_id}")
def track(order_id: str, user: dict[str, Any] = Depends(require_http_user)) -> dict[str, Any]:
    return commerce.track_order(user, order_id)


@app.post("/api/orders/{order_id}/cancel")
def cancel(order_id: str, user: dict[str, Any] = Depends(require_http_user)) -> dict[str, Any]:
    return commerce.cancel_order(user, order_id)


# ------------------------------- Genie -------------------------------

@app.post("/api/genie/chat")
async def genie_chat(body: ChatRequest, request: Request) -> StreamingResponse:
    token = body.token or token_from_request(request)
    user = resolve_token(token)
    if not user:
        raise HTTPException(401, "Invalid or missing bearer token")

    async def events():
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

        def emit(event: dict[str, Any]) -> None:
            queue.put_nowait(event)

        task = asyncio.create_task(
            agent.run_agent(user, body.session_id, body.message, body.history, emit)
        )
        try:
            while True:
                event = await queue.get()
                yield _sse(event)
                if event.get("type") == "done":
                    break
        except asyncio.CancelledError:
            task.cancel()
            raise
        finally:
            await task

    return StreamingResponse(events(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache", "X-Accel-Buffering": "no",
    })


# ------------------------- web + MCP mount --------------------------

@app.get("/")
def index() -> FileResponse:
    return FileResponse(WEB / "index.html")


@app.get("/favicon.ico", include_in_schema=False)
@app.get("/favicon.svg", include_in_schema=False)
def favicon():
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
        '<rect width="64" height="64" rx="14" fill="#e23744"/>'
        '<text x="32" y="44" font-size="36" text-anchor="middle" '
        'font-family="sans-serif" fill="white">✦</text></svg>'
    )
    return Response(content=svg, media_type="image/svg+xml")


app.mount("/static", StaticFiles(directory=WEB), name="static")
# Mounted last: /mcp is handled by the official Streamable HTTP transport.
app.mount("/", mcp.streamable_http_app(), name="mcp")
