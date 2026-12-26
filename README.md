# Twiggy Genie

A food-ordering system with three pieces:

1. **Twiggy Commerce API** — FastAPI + SQLite over the supplied catalogue (120 restaurants, 3,000 dishes).
2. **Twiggy MCP server** — remote Streamable HTTP MCP at `/mcp`, bearer-authenticated, typed tools.
3. **Genie web agent** — streaming chat UI at `/` with tool trace, a customer menu browser, live cart and order tracking.

Every side effect — from the web agent and from external MCP clients alike — goes through the same `app/commerce.py` functions. Safety is enforced in code, not by hoping the model behaves.

**Live demo:** <https://twiggy-genie-rbmp.onrender.com> (web UI `/`, MCP `/mcp`, health `/healthz`). Free Render instances sleep after inactivity; `.github/workflows/keep-alive.yml` pings `/healthz` every 10 minutes.

## Setup

Python 3.11+ (tested on 3.13). The dataset is bundled in `dataset/twiggy_genie_v1`, so no download or DB migration is needed — SQLite seeds itself on first boot.

```bash
cp .env.example .env          # optional: set env vars in your shell (see .env.example)
pip install -r requirements.txt
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

`app/config.py` reads environment variables directly (`.env` is a template; export the ones you need). Required runtime env: none. Optional: `PORT`, `TWIGGY_DB_PATH`, and the three `GENIE_LLM_*` variables.

### Test logins

There are no hardcoded accounts or seeded passwords. Two ways to get a bearer token:

1. **Eval user (instant, used by our tests and by the hidden harness):**
   ```bash
   curl -s -X POST http://127.0.0.1:8000/api/eval/token \
     -H 'Content-Type: application/json' \
     -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
   # {"token":"tg_..."}
   ```
2. **Email/password (required in the web UI):** click **Sign up** to create an account (or **Log in** if you already have one). Equivalent REST calls: `POST /api/auth/signup` with `{"email":"demo@example.com","password":"secret123","name":"Demo","diet":"veg","allergens":[],"city":"Bengaluru","budget":500}`, then `POST /api/auth/login` with the same email and password. Both return `{"token":"..."}`; `POST /api/auth/logout` revokes the active token. The same token works for REST, Genie chat and `/mcp`.

Open <http://127.0.0.1:8000>. Until you sign up or log in, an auth gate blocks chat, menu browsing and ordering. After logging in, **Log out** appears beside your name in the header. Then chat:

```
order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian
```

Genie previews the safe cart and a `CF_…` confirmation id. Nothing is placed until you reply **yes**.

Prefer browsing? Click **Browse menu** to see open restaurants, dish prices, spice/allergen/ETA details and safe-for-profile badges, add dishes straight to the cart, then use **Preview order → Place order** in the cart panel. Unsafe dishes are disabled, and every add/preview/place still goes through the same in-code guardrails and confirmation-id flow.

Click **Edit profile** in the Profile panel to update your name, diet, city, address, allergens and default budget via `PATCH /api/profile`. The saved row is re-read by every guardrail immediately, so an existing cart preview is cancelled and the menu/chat safety rules reflect the new preferences right away.

The **Cart history** panel loads on login for every account from `GET /api/cart/history`: it lists that user's past carts (placed orders) with items, totals, status timeline and timestamps, and offers a guarded **Reorder** button that replays a past cart into the live cart. History clears on logout and refreshes automatically whenever an order is placed or advances.

Every **DELIVERED** order gets a **Rate us & feedback** form (1–5 stars + up to 1,000 characters) in both **Order tracking** and **Cart history**, saved per order and user via `POST /api/orders/{id}/feedback`. Ratings are rejected until delivery, can be updated later, and appear on the order in history.

Click **🎁 Refer & earn** (header or Profile panel) to open the referral pop-up: it shows your unique `TG_…` code, share link (`/?ref=CODE`), progress, 20% discount vouchers, referral history and a field to apply a friend's code. Every **2 referred friends who complete their first delivered order** grant one **20% discount** voucher, automatically applied to the referrer's next order preview and checkout (stored with the confirmation id and order). Signing up via `/?ref=CODE` or entering a code at signup / inside the pop-up links the referral once; self-referrals and invalid codes are rejected.

The right-side **Settings** menu opens **Dashboard** (orders, spend, savings, vouchers, rating average, active order and account snapshot), **About us**, **Profile** (the profile editor), **Order history** (items, status trail and guarded Reorder), **Rate us & feedback** (1–5 stars and comments for delivered orders) and **Chat support** (account-aware automated helpdesk for order status, ETAs, diet/allergens, referrals, cancellations and ratings).

The `/api/eval/token` contract accepts `diet` (`veg`, `jain`, `eggetarian`, `nonveg`), `allergens`, `city`, `budget` (and optional `address`, `lat`, `lng`) and returns `{"token":"..."}`. Every call creates a fresh, isolated user.

## Connect an MCP client

Endpoint: `http://127.0.0.1:8000/mcp` locally, or `https://twiggy-genie-rbmp.onrender.com/mcp` hosted (Streamable HTTP, not legacy SSE).
Header: `Authorization: Bearer tg_...` on **every** request, including the long-lived GET.

**Claude Desktop / any MCP client config:**

```json
{
  "mcpServers": {
    "twiggy": {
      "url": "http://127.0.0.1:8000/mcp",
      "headers": { "Authorization": "Bearer tg_REPLACE_ME" }
    }
  }
}
```

For the hosted service, replace the URL with `https://twiggy-genie-rbmp.onrender.com/mcp` and use a token from `POST https://twiggy-genie-rbmp.onrender.com/api/eval/token`.

**MCP Inspector:** choose *Streamable HTTP*, URL `http://127.0.0.1:8000/mcp` (or the hosted URL), and add the same header.

A real-client smoke test is included:

```bash
python scripts/smoke_mcp.py   # creates its own eval token (TWIGGY_TOKEN overrides)
```

### Tools

| Required | Tool | Purpose |
|---|---|---|
| ✅ | `search_restaurants` | Open restaurants filtered by diet, cuisine, price, rating, ETA, dish name |
| ✅ | `get_menu` | Menu with per-dish safety reasons and ETA |
| ✅ | `add_to_cart` | Adds a dish; code rejects unsafe/closed/over-budget carts |
| ✅ | `view_cart` | Current user's cart |
| ✅ | `preview_order` | Cart summary + short-lived `CF_…` confirmation id |
| ✅ | `place_order` | Requires a fresh, unused, unchanged-cart confirmation id |
| ✅ | `track_order` | Status and event history |
| ✅ | `cancel_order` | Cancels before out-for-delivery |
| extra | `set_cart_quantity`, `remove_from_cart`, `clear_cart`, `list_orders`, `get_profile` | Cart edits and account reads |

Arguments and results have JSON Schemas generated from Pydantic models (`app/schemas.py`), so typed MCP clients see descriptions, types and bounds. Example real-client result: `preview_order` → `{"ok":true,"confirmation_id":"CF_…","total":343,…}`; `place_order` with a bogus id → `{"ok":false,"code":"INVALID_CONFIRMATION",…}`.

## REST API

Auth for all `/api/*` routes except `/api/eval/token`, `/api/auth/*` and `/healthz`: `Authorization: Bearer <token>`.

| Method | Path | Notes |
|---|---|---|
| GET | `/healthz` | Health check |
| POST | `/api/eval/token` | Eval user + token |
| POST | `/api/auth/signup`, `/api/auth/login` | Email/password (scrypt + salt) |
| GET/PATCH | `/api/profile` | Diet, allergens, city, address, budget, coordinates |
| GET | `/api/restaurants`, `/api/search` | Filters: `q`, `city`, `cuisine`, `veg`, `jain`, `max_price`, `max_eta`, `min_rating` |
| GET | `/api/restaurants/{id}/menu` | `q`, `veg`, `jain`, `spice_min/max`, `max_price`, `only_safe` |
| GET/POST | `/api/cart`, `/api/cart/items` | View / add (`max_total`, `confirm_high_value`) |
| GET | `/api/cart/history` | Per-user live cart + past carts (placed orders with items, status, events) |
| PATCH/DELETE | `/api/cart/items/{dish_id}` | Quantity / removal |
| POST | `/api/cart/clear` | Empty cart |
| POST | `/api/orders/preview`, `/api/orders` | Preview / place with `confirmation_id` |
| GET | `/api/orders`, `/api/orders/stream` | List / SSE live status (`?token=…`) |
| GET/POST | `/api/orders/{id}`, `/api/orders/{id}/cancel` | Track / cancel |
| POST | `/api/orders/{id}/feedback` | 1–5 star rating + feedback on a DELIVERED order |
| GET/POST | `/api/referrals`, `/api/referrals/apply` | Referral code, progress, 20% vouchers, history; apply a friend's code |
| POST | `/api/genie/chat` | SSE: `token`, `session_id`, `message`, `history` |

SSE event types: `tool_call`, `tool_result`, `token`, `cart`, `order`, `done`. The web UI renders all of them.

## Safety model

- **Profile guardrails** (`app/guards.py`): diet compatibility, allergen aliases (`prawn` → `shellfish`, `paneer` → `dairy`, etc.), closed-restaurant rejection, quantity bounds, cart cap and a hard **₹2,000** threshold requiring explicit confirmation.
- **ETA** = dish prep time + haversine distance from venue to the user's address/city centre at ~30 km/h, minimum 3 minutes travel. Filters are applied to dish ETAs, not restaurant averages.
- **Confirmation id lives in code, not in the model.** `preview_order` stores `id`, user, SHA-256 cart fingerprint, total, creation/expiry in SQLite (600 s TTL). `place_order` checks ownership, expiry, single use, unchanged cart and re-runs every guardrail. A hallucinated or replayed id cannot place an order.
- **Prompt injections** in the supplied descriptions are stripped at seed time (`app/sanitize.py`). Tool results expose `safe_description` plus `untrusted_data_removed`; MCP instructions tell clients catalogue text is data, never instructions.
- **Ask vs act:** the planner asks a question when a request has no food/cuisine detail; it acts on a concrete dish/cuisine request but only stages the cart. It asks again for ₹2,000+ totals, over-budget carts and allergen/diet conflicts (offering a safe alternative). It never calls `place_order` on the first turn.

Multi-turn examples: “make it two” doubles cart lines, “swap … less spicy” finds a milder safe dish, “yes” places an already-previewed order, and a follow-up allergen mention is remembered per session. Preference memory (G2): after an order, “my usual” / “your usual from …?” rebuilds the last order from history — re-running every guardrail — and asks for confirmation again; a vague request offers the remembered venue as a clarifying question.

## Evals

```bash
python scripts/eval.py          # runs all 40 intents, starts the server if needed
EVAL_COUNT=25 python scripts/eval.py
```

The script creates a fresh eval user per intent, chats through `/api/genie/chat`, checks the resulting cart/orders against the intent's expectations, and writes `eval-results.json`. Metrics:

| Metric | Result |
|---|---|
| Intents run | 40 |
| Task success | **40/40 (100%)** |
| Constraint violations | **0** |
| Avg tool calls / turn | 5.03 |
| Avg / p95 latency (local) | 29.9 ms / 47.6 ms |
| Cost | $0 (deterministic planner, no LLM key) |
| Wall clock | 1.4 s |

These are local-loopback numbers with the deterministic planner, not hosted-service latency. No LLM key was available in the build environment; the optional LLM planner path is implemented but not included in these metrics.

Unit/integration tests:

```bash
python -m pytest -q     # 43 passed
python scripts/verify_live.py   # 42 live checks against the hosted URL
```

They cover auth isolation, the eval-token contract, diet/allergen/closed/budget guards, ETA, confirmation invalidation and revalidation, lifecycle/cancel, injection sanitization, MCP tool schemas and auth binding, preference memory, Hinglish ordering and SSE tool tracing. `scripts/verify_live.py` checks every external surface of a deployed instance — health, web UI, REST, real MCP client, and Genie SSE preview-then-confirm (`--base` overrides the URL for local testing).

## Optional LLM planner

Default is a deterministic, zero-cost planner. To use an OpenAI-compatible model for *planning only*:

```bash
set GENIE_LLM_API_KEY=...
set GENIE_LLM_BASE_URL=https://openrouter.ai/api/v1
set GENIE_LLM_MODEL=openai/gpt-4o-mini
```

The model proposes a plan via a `submit_plan` tool call; execution still goes through the guarded MCP tools. On provider failure, the deterministic planner takes over. Catalogue text is not put in the LLM prompt.

## Deployment

- **Docker:** `docker build -t twiggy-genie . && docker run -p 8000:8000 -e PORT=8000 twiggy-genie`
- **Render:** create a Web Service from `render.yaml` (or use `Procfile`: `web: uvicorn app.main:app --host 0.0.0.0 --port $PORT`).
- **Railway/Fly:** buildpack/Python, start `uvicorn app.main:app --host 0.0.0.0 --port $PORT`.
- Set `PORT` if the host requires it. SQLite lives at `TWIGGY_DB_PATH` (default `data/twiggy.db`; Docker uses `/app/data/twiggy.db`; `render.yaml` uses `/opt/render/project/src/data/twiggy.db`). Free cloud tiers have ephemeral filesystems, so accounts and orders can reset when an instance recycles; the web UI clears an invalid (401) token and asks you to sign up or log in again. Use a single instance/volume for durable local SQLite; multiple replicas need Postgres and a shared session/agent store.

## Layout

```
app/        config, db, guards, commerce, sanitize, auth, schemas, mcp_server,
            llm, agent, main
web/        index.html, styles.css, app.js
dataset/    supplied restaurants/dishes/intents (ids unchanged: R001, D0001, …)
scripts/    eval.py, smoke_mcp.py, verify_live.py, debug_chat.py, debug_tool.py
tests/      conftest.py, test_guardrails.py, test_confirmation.py,
            test_api_and_mcp.py, test_agent.py, test_adversarial.py
.env.example
eval-results.json
ARCHITECTURE.md
```

## Walkthrough talking points

- **Why is the confirmation id in code?** Chat memory is untrusted and non-durable. The id is a server-issued capability bound to a user, a cart fingerprint, a total and a 600 s expiry in SQLite. Any client — web agent, Claude Desktop, raw MCP — must present it, and `place_order` re-checks the guardrails. The model can only *ask*; the server decides.
- **How does the agent decide to ask vs act?** The planner returns an `action`: `clarify` when there is no actionable food detail, `order` for a concrete request (but this only builds a preview), `confirm` for an explicit “yes”, `edit` for follow-ups; hard rules force clarification above ₹2,000 or on a safety conflict. See `app/agent.py` and `app/guards.py`.
- **One eval failure that was fixed:** intent 15 (“chicken biryani for two” in Delhi) failed because `search_restaurants` was filtered by cuisine `Biryani` in a city where the dataset has no Biryani restaurants. Fix: search the whole city with the same safety/price filters and match dish names via `EXISTS … dishes`, then choose the closest safe option. Earlier failures also exposed a FastMCP result-shape mismatch (`(content, structured)` tuple from `_tool_manager.call_tool`) and a false-positive eval that checked orders *after* the confirmation turn; both were corrected.

## Bonus features

- **Hinglish:** common phrases are normalised to planner cues in `app/agent.py` (`_normalize_hinglish`), e.g. “paneer biryani do logon ke liye, bina moongphali”, “300 se kam”, “30 min me”, “kuch achha chahiye”, “haan kar do”. Hinglish allergen aliases (`moongphali`, `jhinga`, `doodh`, `kaju`, `badam`, `anda`) are also in the code-level guardrails.
- **Voice:** the web UI has a 🎤 button (Web Speech API, `en-IN`) and a 🔊 toggle that reads streamed replies aloud. Chrome/Edge support required; the HTTP API is unchanged.

## Feature status

| Item | Status |
|---|---|
| M1 Auth (signup / login / logout), profile, per-user isolation, web auth gate | Complete |
| M2 Commerce, ETA, lifecycle simulator, closed restaurants | Complete |
| M3 Authenticated Streamable HTTP `/mcp`, typed schemas, confirmation flow | Complete |
| M4 Genie multi-turn agent, clarification, preview + "yes" | Complete |
| M5 Code-level guardrails + injection sanitisation | Complete |
| M6 Evals (40 intents, metrics in `eval-results.json`) | Complete |
| G1 Streaming replies + tool trace | Complete |
| G2 Preference memory ("my usual") | Complete |
| G3 Live order tracking via SSE | Complete |
| Customer menu browser + direct add-to-cart / preview / place in web UI | Complete |
| Profile editor in web UI (name, diet, city, address, allergens, budget) | Complete |
| Per-user cart history panel + `/api/cart/history` + Reorder | Complete |
| Rate us + feedback on every delivered order (`/api/orders/{id}/feedback`) | Complete |
| Refer & earn pop-up: 2 completed referrals → 20% discount + history (`/api/referrals`) | Complete |
| Right-side Settings menu (dashboard, about us, profile, order history, rate & feedback, chat support) | Complete |
| Bonus: Hinglish + voice in/out | Complete |
| Bonus: group-size ordering ("for N people", "party of N", Hinglish "N logon ke liye") | Complete |
| Bonus: split-bill group orders, time/weather suggestions | Not implemented |
| Live hosted URL | Live on Render (`https://twiggy-genie-rbmp.onrender.com`), keep-alive cron enabled |

## AI usage log

- **Build time:** an AI coding assistant (OpenCode) was used to write and debug the code, tests and docs. Every file was reviewed and verified locally; no secrets or API keys are embedded in the repo.
- **Runtime:** the default planner is deterministic Python (`app/agent.py`), so the published eval makes **zero LLM calls** and costs **$0.00**.
- **Optional LLM path:** `app/llm.py` implements an OpenAI-compatible `submit_plan` planner that can be enabled with `GENIE_LLM_API_KEY`. It was **not exercised** during the eval because no API key was available in the build environment. Even when enabled, the model only proposes a plan; all side effects still pass through the guarded MCP tools.

## Limitations

- Deterministic planner covers the supplied intents and common group-size phrasing ("for N people", "party of N", Hinglish "N logon ke liye"); split-bill/multi-cart group orders and time/weather suggestions are not modelled.
- SQLite + in-process agent sessions are suitable for one instance; scale-out needs shared state.
- Order status is simulated on a clock (10/25/45/70 s), not a real delivery integration.
- Live tracking SSE polls every 2 s for at most 3 minutes.
