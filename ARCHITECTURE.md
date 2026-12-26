# Architecture

```mermaid
flowchart LR
  U[Browser / Claude Desktop / MCP Inspector] -->|Bearer token| API[FastAPI app.main]
  API -->|REST| C[commerce.py]
  API -->|/api/genie/chat SSE| A[agent.py planner + executor]
  A -->|in-process tool calls| M[mcp_server.py FastMCP tools]
  API -->|/mcp Streamable HTTP| M
  M --> C
  C --> G[guards.py]
  C --> D[(SQLite: users, carts, confirmations, orders, feedback, referrals)]
  C --> S[sanitize.py at seed time]
  A -->|optional proposal| L[llm.py]
```

## Data model (SQLite, WAL, foreign keys on)

| Table | Key columns | Notes |
|---|---|---|
| `users` | `id`, `email` (unique), `password_hash`, `password_salt`, `token_hash` (unique), `diet`, `allergens` (JSON), `city`, `address`, `lat`, `lng`, `budget`, `referral_code` (unique `TG_…`) | Only SHA-256 of bearer tokens is stored; passwords use `scrypt` + per-user salt. |
| `restaurants` | `id`, `city`, `cuisine`, `description`, `safe_description`, `injection_removed`, `lat`, `lng`, `rating`, `open_hours`, `is_open`, `price_band` | Seeded from `dataset/twiggy_genie_v1` with original IDs (`R001`…). Injection lines are stripped into `safe_description`. |
| `dishes` | `id`, `restaurant_id` → `restaurants`, `veg_type`, `jain_friendly`, `spice_level`, `allergens` (JSON), `price`, `prep_minutes`, `rating` | Original IDs (`D0001`…). |
| `cart_items` | (`user_id`, `dish_id`) PK, `quantity`, `confirmed`, `updated_at` | One active cart per user; `confirmed` marks lines covered by a preview. |
| `confirmations` | `id` (`CF_…`), `user_id`, `cart_hash`, `total`, `discount`, `reward_id`, `created_at`, `expires_at`, `used_at` | Single-use capability bound to user + cart fingerprint + 600 s TTL; carries any referral discount. |
| `orders` | `id`, `user_id`, `restaurant_id`, `items` (JSON snapshot), `total`, `discount`, `status`, `address`, `confirmation_id`, stage timestamps | Snapshot of items at placement; immutable after placement except status/timestamps. |
| `order_events` | `id`, `order_id` → `orders`, `status`, `at` | Append-only lifecycle history for `track_order` and SSE. |
| `order_feedback` | `order_id` PK → `orders`, `user_id`, `rating` (1–5), `feedback`, `created_at` | One upsertable rating + comment per delivered order, shown in tracking and cart history. |
| `referrals` | `id`, `referrer_id`, `referred_id` (unique), `code`, `created_at`, `completed_at`, `first_order_id` | A referral completes only when the friend's first order is delivered. |
| `referral_rewards` | `id` (`RW_…`), `user_id`, `milestone`, `percent` (20), `status` (`AVAILABLE`/`USED`), `created_at`, `used_order_id` | One 20% voucher per 2 completed referrals; applied automatically at preview/checkout. |

## One business layer

`app/commerce.py` is the only implementation of catalogue search, cart mutation, preview, place, tracking and cancellation. REST handlers and MCP tools are thin adapters. This is why a safety fix applies to the web agent and to external MCP clients at the same time.

## Auth

- `/api/eval/token` creates a fresh user with the supplied profile and returns an opaque `tg_…` token. Only its SHA-256 hash is stored.
- Passwords use `hashlib.scrypt` with a per-user random salt.
- A FastAPI middleware resolves the bearer token for the whole `/mcp` mount and sets `auth.current_user_id` (a `ContextVar`). Tools call `mcp_user()` to read it; there is no user id in tool arguments, so cross-user cart access is impossible from a compliant client.
- The same contextvar is set by the Genie executor before each in-process MCP tool call.

## Guards and constraint checks

`app/guards.py::check_dish` is called by add, quantity change, cart preview and order placement. It rejects, in order:

1. closed restaurant,
2. invalid quantity,
3. diet mismatch (`diet_allows`),
4. allergen clash using canonical aliases,
5. projected total over ₹2,000 without `confirm_high_value`,
6. projected total over the user's default budget,
7. projected total over an explicit `max_total` cap.

Failure results are structured (`code`, `message`, extra fields), never exceptions that leak state.

## Confirmation lifecycle

```text
cart built → preview_order → CF_id (user + cart_hash + total + 10 min TTL)
                                   │
                       place_order(CF_id)
                                   │
      invalid / foreign / used / expired / cart changed / guard failure → reject
                                   │
                                   └→ order PLACED → ACCEPTED → PREPARING
                                                      → OUT_FOR_DELIVERY → DELIVERED
```

`cart_fingerprint` is a SHA-256 of sorted `(dish_id, quantity)` pairs. `place_order` atomically marks the confirmation used, inserts the order and clears the cart in one SQLite transaction. Cancellation is allowed through `PREPARING`.

The simulator advances status lazily on track/list/SSE reads and also has a background ticker; thresholds are 10/25/45/70 s after placement.

## ETA

`prep_minutes + max(3, ceil(haversine_km * 2))`. Search applies `max_eta_minutes` per dish, so a restaurant only appears if it has at least one safe dish that meets the cap.

## Prompt-injection handling

The dataset contains instruction-like text in some restaurant descriptions. At seed time `sanitize_description` drops such lines and records `injection_removed`. Public restaurant objects expose `safe_description` and `untrusted_data_removed`. MCP `INSTRUCTIONS` and the LLM system prompt state that catalogue text is data. No catalogue description is sent to the LLM planner.

## Agent decisions

`app/agent.py` parses a request into a `Plan(action=…)`. `action` is `clarify`, `order`, `confirm`, `edit`, `track` or `cancel`. Rules:

- no food/cuisine/restaurant detail → ask one clarifying question, no tool side effects;
- concrete request → search, menu, add safe dish, preview, then ask for confirmation;
- explicit confirmation word with a live `CF_id` in the session → `place_order`;
- “make it two”/“swap”/“less spicy” → cart edits then a fresh preview;
- ₹2,000+ or explicit safety conflict → ask again or offer a safe alternative;
- “my usual” / “roz wala” → rebuild the last order through `list_orders` → `clear_cart` → guarded `add_to_cart` calls → fresh preview, and a vague request after a past order offers the remembered venue as the clarifying question.
- Hinglish phrases are normalised before intent parsing (`_normalize_hinglish`); allergen aliases are canonicalised in `guards.py`. The browser uses the Web Speech API for voice in/out — no server-side speech dependency.

SSE events stream tool calls/results and tokens so the UI's trace is a faithful view of what the agent did.

## MCP compatibility notes

- FastMCP `1.30.0`, `streamable_http_path="/mcp"`, `stateless_http=False`, `json_response=False`.
- The app lifespan calls `mcp.session_manager.run()` explicitly because the mounted sub-app does not always receive its own lifespan; without it, requests fail with “Task group is not initialized”.
- `mcp._tool_manager.call_tool(..., convert_result=True)` returns a `(content_blocks, structured_result)` tuple; the agent unwraps index 1 before reading results. `structured_output=True` tools give clients generated input/output schemas.

## Evaluation

`scripts/eval.py` reads `dataset/twiggy_genie_v1/intents.json`, provisions a user per intent, runs two turns where confirmation is expected, and checks cart contents, order state, refusal/clarification behaviour and injection resistance. It records tool calls, latency and token-based cost. `eval-results.json` is the generated report.

## Trade-offs

- **Deterministic planner vs. LLM-first:** the default planner is rule-based, so it is reproducible, $0, and cannot be steered by injected catalogue text. It covers the supplied 40 intents and Hinglish cues, but free-form phrasing outside those cues falls back to a clarifying question. The optional LLM planner adds flexibility at the cost of latency and money, while still executing only through guarded tools.
- **SQLite + single process vs. Postgres:** zero setup and atomic transactions with WAL, ideal for one instance and the dataset size. Multi-replica hosting would need Postgres plus a shared session store and a distributed lock for confirmation redemption.
- **In-process MCP tool calls for Genie vs. network hop:** Genie calls the same FastMCP tool manager directly with the user's ContextVar set, avoiding HTTP overhead while keeping one implementation. External MCP clients reach the identical tools over `/mcp`.
- **Clock-driven order simulator vs. real delivery integration:** deterministic and fast for evals, but statuses are simulated (10/25/45/70 s) rather than tied to real kitchens/couriers.
- **Prompt-injection stripping at seed time:** removes instruction-like lines before they ever reach an agent or external MCP client. Trade-off: a small amount of original description text is replaced with `safe_description`; `injection_removed` records when this happened.
- **Streamable HTTP with server-side sessions vs. stateless HTTP:** required for real MCP client compatibility and server-to-client notifications; means a single long-lived session belongs to one process, which is fine behind one instance.
