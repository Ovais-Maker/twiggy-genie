# 20-minute AI code walkthrough — Twiggy Genie

Use this as a run-of-show for the live code walkthrough. Repo: `https://github.com/Ovais-Maker/twiggy-genie`. Live: `https://twiggy-genie-rbmp.onrender.com`. Everything below refers to files in this repository.

## 0. 2 min — the one-sentence pitch and the live URL

> "Twiggy Genie is a FastAPI + SQLite food-ordering API over the 120-restaurant / 3,000-dish dataset, exposed both as REST and as a bearer-authenticated Streamable HTTP MCP server, with a streaming web agent that only places an order after an explicit confirmation id."

Open `/` in the browser (incognito works — click **Sign up** first; there are no shared seeded accounts). Point at:
- auth gate + **Sign up / Log in / Log out** (`web/index.html`, `web/app.js:25-85,615-664`)
- **Profile** panel with **Edit profile** (`web/app.js:133-149,673-709`)
- **Cart history** panel (`web/app.js:157-286`, `GET /api/cart/history`): per-user past carts with items, status timeline, Rate us & feedback, and Reorder
- **🎁 Refer & earn** pop-up (`GET /api/referrals`): code, share link, 20% vouchers and referral history
- **Settings** panel on the right (`web/app.js:811-994`, `openSettings` / `renderDashboard` / `renderAbout` / `renderSettingsHistory` / `renderSettingsFeedback` / `renderSupport`): dashboard, about us, profile, order history, rate us & feedback, chat support
- **Browse menu** and **Send** (`web/app.js:394-459,460-513`)

## 1. 3 min — data and auth foundation

- `app/config.py`: `CITY_CENTERS`, `DIETS`, `ALLERGENS`, `HIGH_VALUE_THRESHOLD = 2000`, dataset path.
- `app/db.py:122-165,207-296`: stdlib `sqlite3` WAL, `scrypt` password hashes with per-user salt, opaque `tg_…` tokens stored only as SHA-256 hashes, one active token per user (`revoke_token` on logout), seed of 120 restaurants / 3,000 dishes at startup via `seed_catalogue` (`app/db.py:165-206`), prices untouched from supplied dataset.
- `app/auth.py:15-40`: `token_from_request` → `resolve_token` → `require_http_user` for REST; `mcp_user()` reads the `ContextVar` set by middleware.
- `app/main.py:45-61`: `mcp_bearer_auth` middleware wraps **every** `/mcp` request including the long-lived SSE GET, sets `auth.current_user_id` in a `ContextVar`, and resets it in `finally`.
- `app/main.py:77-94`: exact `/api/eval/token` contract → `{"token": "tg_…"}`, fresh isolated user. The UI deliberately does **not** call this endpoint; it is for the hidden harness.

**Profile editor (newest feature):** `app/models.py:35-44` `ProfileUpdate` bounds (`budget` 1..100000), `app/main.py:134-166` `PATCH /api/profile` normalises diet/allergens/city, rejects invalid diet or empty city, and re-centres lat/lng when the city changes; `web/app.js:673-709` opens a modal (`#profileDialog`), calls `PATCH`, re-renders profile, cancels any stale `CF_…` preview and refreshes the menu. `tests/test_api_and_mcp.py::test_update_profile` covers normalisation, coordinates and 400/422 validation.

## 2. 4 min — one business layer, two transports

- `app/commerce.py` is the single source of truth. `distance_km` / `travel_minutes` / `dish_eta` (`app/commerce.py:34-54`) implement **ETA = prep + distance travel** using Haversine.
- `search_restaurants` (`:103`) and `get_menu` (`:209`) enforce open-restaurant rules and diet/allergen safety; closed restaurants are excluded from search and their dishes cannot be added.
- `add_to_cart` (`:342`), `view_cart` (`:324`), `validate_cart` (`:412`): cart is per `user_id`, all additions go through `guards.check_dish`.
- **Confirmation contract:** `preview_order` (`:432-468`) stores `CF_…` in SQLite bound to `user_id`, `cart_fingerprint(items)` and `total`, TTL 600 s. `place_order` (`:471-510`) checks existence, ownership, single-use, expiry, re-validates the cart and fingerprint, then inserts `orders` + `order_events` and clears the cart in one transaction. You cannot place an order without a valid unexpired `confirmation_id`.
- `advance_orders` / `track_order` (`:523-562`) simulate `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED` on a clock (10/25/45/70 s); `main.py:264-287` streams `/api/orders/stream` SSE (G3).
- **Cart history:** `commerce.cart_history` (`app/commerce.py:592-598`) + `GET /api/cart/history` (`app/main.py:226-228`) return only the authenticated user's live cart and past carts (stored as orders with items, status and event trail). The UI loads it on login (`web/app.js:93-115`), clears it on logout, refreshes on order events and offers a guarded **Reorder**.
- **Ratings & feedback:** `order_feedback` table (`app/db.py:124-131`), `commerce.submit_feedback` (`app/commerce.py:616-639`) and `POST /api/orders/{id}/feedback` (`app/main.py:306-308`) accept 1–5 stars + ≤1,000 chars only for a `DELIVERED` order owned by the caller; `_order_dict` (`:513`) attaches `feedback` to each order. The UI renders the form in both **Order tracking** and **Cart history** for every delivered order and allows updating it (`web/app.js:167-257,446-459`).
- **Refer & earn:** `users.referral_code`, `referrals`, `referral_rewards` (`app/db.py:42,133-153`) plus `_migrate` (`:170-183`) for pre-existing DBs. `db.create_user` (`:313`) mints a unique `TG_…` code and links a referee once; `commerce.sync_referrals` (`:654`) marks a referral completed when the friend's first order reaches `DELIVERED` and grants one 20% voucher per 2 completed referrals. `preview_order` (`:432`) binds the discount + `reward_id` into `CF_…`, `place_order` (`:481`) re-checks reward availability and records `orders.discount`; `referral_summary` / `apply_referral_code` (`:681,712`) back `GET /api/referrals` and `POST /api/referrals/apply`. The pop-up (`web/app.js:720-802`) refreshes on open and on order events; `/?ref=CODE` pre-fills signup. `tests/test_api_and_mcp.py::test_refer_and_earn_discount_and_history` and `::test_legacy_db_migration` cover the full milestone/discount flow and migration.
- **Right-side Settings menu** (`web/index.html`, `web/app.js:811-994`): six entries backed entirely by the user's real state — Dashboard (`/api/cart/history` + `/api/referrals` aggregates: orders, spend, discounts saved, vouchers, average rating, active order), About us, Profile (`#profileDialog`), Order history (items, status trail, guarded Reorder), Rate us & feedback (rating forms for delivered orders, shared with the sidebar), and Chat support (account-aware automated helpdesk with quick topics; no external support backend). Open dialogs re-render on order and rating events.
- `app/mcp_server.py:25-...`: `FastMCP("Twiggy Genie", streamable_http_path="/mcp", ...)`, 13 typed tools with `Annotated`/Pydantic schemas (8 required + `set_cart_quantity`, `remove_from_cart`, `clear_cart`, `list_orders`, `get_profile`). Mounted in `app/main.py` (`create_mcp_server()` + `streamable_http_app()`).
- `TransportSecuritySettings(enable_dns_rebinding_protection=False)` at `app/mcp_server.py:32-35` — deliberate: FastMCP's localhost Host check caused HTTP 421 on the remote Render hostname; bearer auth is enforced by our middleware instead.

## 3. 4 min — guardrails and prompt-injection defence

- `app/guards.py:28-57`: allergen alias normalisation (`prawn` → `shellfish`, `paneer` → `dairy`, Hinglish `moongphali`, `jhinga`, `doodh`, …) and `diet_allows` (`veg`, `nonveg`, `jain`, `eggetarian`).
- `app/guards.py:67-121` `check_dish`: closed restaurant, quantity 1–50, diet, allergen, hard **₹2,000** threshold, default budget, per-command `max_total`. Every REST route and every MCP tool funnels through this function.
- `app/sanitize.py:22-48`: seed-time stripping of injected instructions from dataset descriptions (so poisoned catalogue text never reaches an LLM prompt or tool result) plus `strip_injections_for_prompt`.
- Demo the guardrails live: edit profile to **jain + peanut, dairy + ₹650**, then (a) click **Browse menu** — unsafe Add buttons disabled, (b) ask Genie for "chicken biryani" — it refuses to add chicken and shows a jain-safe preview with the new allergy list.

## 4. 5 min — the Genie agent (ask vs act, streaming, tool trace)

- `app/agent.py:191-295` `parse_plan`: deterministic, zero-cost intent parser producing `Plan(action=clarify|order|confirm|edit|track|usual|cancel, ...)`. **Ask-vs-act rule:** `clarify` when there is no actionable food cue or on safety/₹2,000 conflict; `order` only previews; `confirm` only on an explicit "yes"; `edit` handles follow-ups like "make it two"; `place_order` is never the first turn.
- `app/agent.py:317-411` `Genie`: `call_tool` (`:332-359`) invokes the **same MCP server** via `MCP_SERVER._tool_manager.call_tool`, unwraps FastMCP's `(content, structured)` tuple, sets the `ContextVar` for that user, and emits `tool_call` / `tool_result` SSE events. `say` (`:378-383`) emits word-level `token` events. `run` (`:385-411`) emits `done` with `tool_calls`, `usage` and `confirmation_id`.
- `app/main.py:306-340` `/api/genie/chat` is the single SSE endpoint; `web/app.js:301-306,460-513` renders the streamed text and the `#trace` tool-call list.
- `app/agent.py:110-128` `SessionState`: in-memory multi-turn state (preferences, cart view, confirmation id). `usual` replays the last safe order; Hinglish normalisation at `app/agent.py:74`.
- **Optional LLM path** (`app/llm.py:50`, `merge_llm_plan` at `app/agent.py:296`): an OpenAI-compatible planner gated by `GENIE_LLM_API_KEY`; even when enabled it only proposes a plan, all side effects still go through guarded MCP tools. Not exercised in the published eval (no key available), so cost is **$0.00**.

**Live 30-second demo:** "order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian" → point at `#trace` (`search_restaurants`, `get_menu`, `add_to_cart`, `preview_order`, `CF_…`) → reply **yes** → `place_order` + live SSE tracking.

## 5. 3 min — evaluation, failures fixed, and trade-offs

- `scripts/eval.py` → 40 intents across success, violations, tool calls, latency and cost; `eval-results.json` has **40/40, 0 violations, 5.03 avg tool calls, 29.9 ms avg / 47.6 ms p95, $0.00**. `scripts/verify_live.py` → **42/42** against the deployed URL. `python -m pytest -q` → **43 passed**.
- **Failure story worth telling:** eval intent 15 ("chicken biryani for two" in Delhi) failed because the cuisine filter `Biryani` returned no matches; fixed with a citywide fallback and dish-name `EXISTS` matching in `commerce.search_restaurants`. Other real fixes: FastMCP `(content, structured)` tuple unwrapping in `Genie.call_tool`, a false-positive eval check after the confirmation turn, and the `/mcp` 421 Host-header fix.
- **Honest trade-offs / not implemented:**
  - Free-tier SQLite is ephemeral (`TWIGGY_DB_PATH=/tmp/twiggy.db` on Render); accounts, carts and in-memory sessions can reset on recycle. Scale-out needs shared state.
  - Order status is simulated on a clock, not a real delivery integration.
  - Single active token per user; logout revokes it.
  - Optional LLM planner path untested (no API key).
  - Split-bill group orders and time/weather suggestions are not modelled; group *sizes* are supported.

## 6. 1 min — submission checklist

- GitHub: `https://github.com/Ovais-Maker/twiggy-genie` — genuine commits on 5 distinct days (21, 22, 23, 24, 25 Dec); no secrets in the repo.
- Live: `https://twiggy-genie-rbmp.onrender.com` — `/` UI, `/mcp`, `/healthz`; keep-alive cron every 10 min; works in incognito (sign up first).
- Docs: `README.md` (setup, `.env.example`, test-login note, feature status, eval metrics, AI usage log), `ARCHITECTURE.md` (Mermaid diagram, data model, trade-offs), `WALKTHROUGH.md` (this guide), exact endpoints & tool names in `README.md`.
