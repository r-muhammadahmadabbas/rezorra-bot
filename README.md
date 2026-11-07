# Rezorra WhatsApp Bot

A WhatsApp shopping assistant for **Rezorra**, a Pakistani fashion brand. It answers
customer questions, searches the product catalog, guides customers through a
Cash-on-Delivery order, and hands the chat to a human when it should.

Built with **FastAPI** + **WhatsApp Cloud API**, with a full offline mode so the
whole flow can be developed and tested **without a Meta account**.

```text
WhatsApp  ->  FastAPI webhook  ->  state machine  ->  catalog / orders / AI  ->  sender
```

---

## Features

| Area | What it does |
|---|---|
| WhatsApp connectivity | Webhook verification, `X-Hub-Signature-256` check, message de-duplication, fast `200` + background processing |
| Native messages | Tappable lists, reply buttons, product image cards, text — WhatsApp limits enforced locally |
| Conversation engine | Explicit `State` / `Transition` / `Context` state machine with per-user session memory |
| Product discovery | Semantic + fuzzy ranked search, Roman-Urdu normalisation, clothing synonyms, paginated results |
| Category browsing | Tappable category list, paginated to stay inside WhatsApp's 10-row list cap |
| FAQ | Three-layer matcher: exact keywords → sentence embeddings → fuzzy composite |
| AI fallback | Groq LLM answers general questions; no API key means a deterministic keyword classifier |
| Human handoff | Explicit request, sensitive topics, or 3 consecutive misses — with the chat transcript attached |
| Guided COD order | Product → name → address → summary → confirm/cancel, with lenient validation and review flags |
| Durable orders | Postgres/Supabase persistence, idempotent `checkout_key`, graceful DB-failure handling |
| Reminders | 2-hour and 20-hour confirmation reminders, gated by the 24h/72h messaging windows |
| Cost optimisation | Every outbound message is routed/priced by `CostAwareSender`; live report at `/admin/cost-report` |
| Catalog | Loaded from Supabase at startup with an offline seed fallback; `tools/ingest_laam.py` imports live Laam.pk products |
| Admin API | Token-guarded order queries and Google Sheets export retry |

---

## Quick start

**Requirements:** Python 3.12+ (the pinned dependencies are also tested on 3.13).

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # macOS / Linux

pip install -r requirements.txt
copy .env.example .env          # defaults are fine for mock mode
```

Run the server:

```bash
uvicorn app.main:app --reload --port 8000
```

In a second terminal, send fake WhatsApp webhooks:

```bash
python tools/send_fake_webhook.py text "hi"
python tools/send_fake_webhook.py text "blue lawn suit"
python tools/send_fake_webhook.py list recommendation
python tools/send_fake_webhook.py text "delivery charges kitne hain"
python tools/send_fake_webhook.py text "I want an agent"
python tools/send_fake_webhook.py duplicate     # same id twice -> one reply
python tools/send_fake_webhook.py status        # delivery receipt -> ignored
```

Replies print in the **server** terminal in `mock` mode.

Run the tests:

```bash
python -m pytest -q
```

---

## How a message flows

```text
POST /webhook
  └─ verify signature -> parse -> de-duplicate -> return 200 immediately
       └─ handlers_bot.handle(msg, wa)
            ├─ load/create the user's Context
            ├─ global escalation check ("agent", "human", "numainda", ...)
            └─ StateMachineEngine.process_message(text)
                 ├─ current State.handle() reads app.data / product search
                 └─ Transition (next state, reply, interactive payload, order event)
                      ├─ order event persisted (when DATABASE_URL is set)
                      └─ reply sent via CostAwareSender -> Mock or Cloud API
```

### Conversation states

```text
Greeting
  └─ MainMenu
       ├─ Search for Clothes ── ProductDiscovery ── SearchResults (pagination / new search)
       ├─ Browse by Category ── CategoryBrowse ── SearchResults
       ├─ Delivery & COD
       ├─ Place an Order ── OrderProduct ── OrderName ── OrderAddress ── OrderConfirmation
       │                                                               └─ confirm -> Handoff
       │                                                               └─ cancel  -> stay
       ├─ Ask a Question ── FAQ
       └─ Talk to a Human ── Handoff
```

- **Stuck ladder:** unrecognised inputs re-prompt with the menu; after
  `STUCK_THRESHOLD = 3` in a row the bot hands off with the transcript.
- **Handoff-only topics** (order tracking, returns, courier, payment) go to a
  human on the **first** mention and are never answered by the FAQ or the LLM.
- **Main Menu** is always one tap away; `RESUME` returns to the last search.

### Guided COD order

1. **Product** — free-text query reuses the search stack, then a native list of
   matching products to tap.
2. **Name / Address** — lenient validation with a small retry ladder. The
   customer is *never blocked*: a questionable value is accepted and flagged in
   `order_needs_review` for the human verifying the COD order.
3. **Confirmation** — full order summary with `Yes, Confirm` / `No, Cancel`.
   Confirmation then hands off to a human; no auto-payment or courier push.

Order events (`confirmation_pending`, `order_confirmed`, `order_cancelled`) are
persisted when a database is configured:

- A failed `confirmation_pending` write is **deferred**, flagged, and retried by
  the scheduler — the customer still sees the summary and buttons.
- A failed terminal write restores the previous order snapshot and hands off.
  The bot never claims an order was confirmed unless it was saved.

---

## Configuration

Copy `.env.example` to `.env`. Everything is optional for local mock mode.

| Variable | Default | Purpose |
|---|---|---|
| `WHATSAPP_MODE` | `mock` | `mock` prints replies; `cloud` sends through Meta |
| `WEBHOOK_VERIFY_TOKEN` | `rezorra_verify_123` | Meta's `GET /webhook` challenge token |
| `WHATSAPP_PHONE_NUMBER_ID` | — | Cloud API phone number id |
| `WHATSAPP_TOKEN` | — | Permanent Meta access token |
| `WHATSAPP_API_VERSION` | `v21.0` | Graph API version |
| `META_APP_SECRET` | — | Enables webhook signature verification (skipped when empty) |
| `DATABASE_URL` | — | Async Postgres/Supabase URL; empty = offline seed mode |
| `ADMIN_API_TOKEN` | — | Required in `X-Admin-Token` for `/admin/orders` |
| `GOOGLE_SERVICE_ACCOUNT_FILE` | — | Path to the Sheets service-account JSON |
| `GOOGLE_SHEET_ID` | — | Target spreadsheet id |
| `GOOGLE_SHEET_WORKSHEET` | `Confirmed Orders` | Worksheet name |
| `GROQ_API_KEY` | — | Enables the LLM fallback; empty = keyword classifier |
| `GROQ_MODEL` | `openai/gpt-oss-120b` | Primary Groq model (fallback chain is built in) |
| `REZORRA_PRODUCT_MIN_SCORE` | `0.30` | Minimum product-match score (`0`–`1`) |
| `WEBHOOK_URL` | `http://localhost:8000/webhook` | Target for `tools/send_fake_webhook.py` |
| `TEST_USER_ID` / `TEST_USER_NAME` | `923001234567` / `Ahmad` | Fake sender identity |

Notes:

- `sentence-transformers` and `rapidfuzz` are optional at runtime. If the
  embedding model is unavailable (first run downloads it), search and FAQ
  matching fall back to the deterministic lexical/fuzzy scorer.
- Credential files (Google JSON, real `.env`) must stay outside the repository.

---

## Going live on WhatsApp

1. Fill in `.env`:
   ```env
   WHATSAPP_MODE=cloud
   WHATSAPP_PHONE_NUMBER_ID=...
   WHATSAPP_TOKEN=...            # permanent token, via a System User
   META_APP_SECRET=...
   ```
2. Expose the local server: `ngrok http 8000`.
3. Meta App Dashboard → WhatsApp → Configuration → Webhook:
   - Callback URL: `https://<ngrok-id>.ngrok-free.app/webhook`
   - Verify token: same value as `WEBHOOK_VERIFY_TOKEN`
   - Subscribe to the **messages** field.
4. Add the team's numbers as test recipients (max 5, each verified by OTP).

No code changes are needed: `get_sender()` selects `CloudAPISender` from
`WHATSAPP_MODE`, wrapped in `CostAwareSender`.

> The free ngrok URL changes on every restart — re-paste it in the dashboard.

---

## HTTP endpoints

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/webhook` | verify token | Meta webhook handshake |
| `POST` | `/webhook` | signature (when secret set) | Incoming messages |
| `GET` | `/health` | — | Mode, catalog source, product/FAQ counts |
| `GET` | `/privacy` | — | Privacy policy page (required by Meta to go Live) |
| `POST` | `/admin/refresh` | — | Reload catalog from the database without restarting |
| `GET` | `/admin/cost-report` | — | Sender ledger: messages, session/template split, estimated USD |
| `GET` | `/admin/orders?status=&limit=&offset=` | `X-Admin-Token` | List orders |
| `GET` | `/admin/orders/{order_id}` | `X-Admin-Token` | Order detail |
| `POST` | `/admin/orders/{order_id}/export` | `X-Admin-Token` | Retry the Google Sheets export |

Example:

```bash
curl -H "X-Admin-Token: $ADMIN_API_TOKEN" \
  "http://localhost:8000/admin/orders?status=pending"
```

If `ADMIN_API_TOKEN` is unset the admin order endpoints fail closed (`503`).

---

## Database and catalog

The bot runs with or without a database:

- **No `DATABASE_URL`** → offline seed catalog (`app/data.py`), in-memory sessions
  and reminders. Ideal for local development and demos.
- **`DATABASE_URL` set** → catalog, customers, orders, reminders and export
  state come from Supabase/Postgres. If loading fails, the bot logs why and
  keeps the seed catalog instead of crashing.

Apply the migrations in `db/migrations/` in order:

```bash
psql "$DATABASE_URL" -f db/migrations/20260801_product_discovery_fields.sql
psql "$DATABASE_URL" -f db/migrations/20260804_product_discovery_menu_and_columns.sql
psql "$DATABASE_URL" -f db/migrations/20260812_week3_orders.sql
psql "$DATABASE_URL" -f db/migrations/20260817_laam_content.sql
```

Refresh the demo catalog with live brand data:

```bash
python tools/ingest_laam.py                 # scrape laam.com into the DB
python tools/ingest_laam.py --limit 30      # cap products per category
python tools/ingest_laam.py --dry-run       # show what would change
```

Data model highlights:

- `products` + `product_variants` → sizes, colours and stock
- `customers` → per-business WhatsApp identity and 24h window timestamps
- `orders` + `order_items` → COD order snapshot, reminder due/sent timestamps,
  sheet-export state, nullable courier/fulfilment fields
- `faq_entries`, `menu_options`, `escalation_rules`, `categories` → catalog content

Confirmed orders are exported to Google Sheets automatically when the Sheets
variables are set. Export failures are recorded on the order and retried via
`POST /admin/orders/{order_id}/export`.

---

## Reminders and cost control

- `reminder_scheduler` runs every 60 seconds from the app lifespan.
- With a database, the `orders` table is the source of truth; otherwise the
  in-memory `reminder_runner` checks active sessions.
- Reminders fire at **2h** and **20h** after `confirmation_pending_at`, only while
  the **24-hour WhatsApp window** and **72-hour order window** are open.
- `CostRouter` decides whether an outbound message is allowed; `CostAwareSender`
  drops disallowed sends (rather than getting a Meta API error) and records an
  estimated cost per customer (`session` ≈ $0.003, `template` ≈ $0.045).
- Outbound reminders use `confirm_order` / `cancel_order` buttons, so a customer
  can act directly from the reminder.

---

## Project layout

```text
app/
  main.py                 FastAPI app, webhook, health, privacy, admin refresh/cost
  config.py               Environment-backed settings
  schemas.py              IncomingMessage (the normalised message contract)
  normalizer.py           Meta webhook JSON -> IncomingMessage
  router.py               on_message_received / dispatch (handler seam)
  dedupe.py               Drops Meta webhook retries

  handlers_bot.py         Bridge: connectivity <-> state machine <-> data/orders
  conversation/
    engine.py             One-turn state machine engine
    state.py              State ABC
    transition.py         Transition result
    context.py            Per-user memory (profile, search, order, window, history)
    session_store.py      In-memory session store
    validation.py         Lenient name/address checks + failure logging
    cost_router.py        24h/72h window routing decisions
    messaging_window.py   Window/reminder time calculations
    reminder.py           Reminder engine
    reminder_runner.py    In-memory due-reminder checks
    reminder_scheduler.py Continuous scheduler + deferred-order retry
    states/               Greeting, menu, FAQ, category, search, order, handoff

  data.py                 Catalog facade + offline seed + FAQ matching
  catalog.py              Supabase catalog loader (falls back to seed)
  product_search.py       Ranked semantic/fuzzy product index
  llm_fallback.py         Groq fallback + keyword classifier

  order_management.py     Order-event persistence bridge
  admin_orders.py         Token-guarded admin order API
  google_sheets.py        Idempotent confirmed-order export

  db/
    engine.py             Async SQLAlchemy engine (optional)
    models.py             ORM models matching the Supabase schema
    services.py           Catalog + order/customer services

  senders/
    base.py               Sender interface + WhatsApp limit validation
    mock.py               Console sender
    cloud_api.py          Real Graph API sender
    cost_aware.py         Window gating + cost ledger decorator

db/migrations/            SQL schema/content migrations
tools/
  send_fake_webhook.py    Local WhatsApp payload generator
  ingest_laam.py          Live Laam.pk catalog importer
tests/                    Normalizer, interactive flows, search, orders/reminders
```

---

## Tests

```bash
python -m pytest -q
```

Covered:

- normalizer for text, button and list replies, missing ids, status callbacks
- tap routing, unknown taps, unsupported message types
- image-card payloads and graceful text fallback when a product has no image
- product search ranking, Roman-Urdu normalisation, category scoping, pagination
- guided order flow, validation ladders, review flags
- order persistence failure handling (deferred vs terminal)
- reminder windows, duplicate suppression, cost-aware sender gating
- admin token fail-closed behaviour and Google Sheets row/export contracts

`tests/conftest.py` forces the DB factory to `None`, so the suite never contacts
a configured Supabase instance.

---

## Operational notes

- **Sessions are in memory.** A restart clears conversation state; durable
  customers/orders live in the database. This is the seam where a persisted
  session store would plug in.
- **De-duplication is in memory** (5,000 ids). Move to Redis before running
  multiple workers.
- `POST /admin/refresh` and `GET /admin/cost-report` are intentionally open for
  the demo; put them behind the admin token or a private network in production.
- Mock mode still enforces WhatsApp's limits, so a message that works locally
  also works through the Cloud API.

---

## Team history

The project merged three codebases into the layered architecture:
**Dev 1 connectivity → Dev 3 state machine → Dev 2/4 data and product flows.**
See [`INTEGRATION.md`](INTEGRATION.md) for what was reconciled and why.
