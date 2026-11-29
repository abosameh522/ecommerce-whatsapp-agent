# E-Commerce WhatsApp AI Agent

وكيل ذكي مستقل لمتجر إلكتروني يعمل على واتساب — **CodeMZ Capstone 2026**
Autonomous WhatsApp AI agent for e-commerce with multi-tool calling.

The agent reads natural Arabic or English, checks the **real** catalogue, manages
the customer's cart, confirms orders and tracks shipping — all through ten
backend tools, never from model memory.

---

## Architecture

| Layer | File | Responsibility |
|---|---|---|
| 04 Backend | `backend/` | Official CodeMZ FastAPI + SQLite/SQLAlchemy store (categories, products, cart, orders) |
| 03 Tools | `tools.py` | 10 typed Python functions with docstrings; automatic Gemini schemas |
| 02 Reasoner | `agent.py` | Gemini chat sessions per phone, auto function calling, `v1beta`, failover |
| 01 Ingress | `bot.py` | Neonize/WhatsApp live client, QR pairing, per-phone isolation |

```
Customer ──WhatsApp──▶ bot.py ──▶ agent.py ──tools──▶ backend/main.py ──▶ SQLite
                                     │
                          multi-tool turn: search ×2 ▸ add ×2 ▸ checkout ▸ 1 reply
```

Supporting files: `simulate_chat.py` (terminal tester), `backend/seed_data.py`
(catalogue seeding), `tests/` (API, agent, WhatsApp, tool transport and live
end-to-end tests). The bot checks backend readiness before connecting and uses a
bounded worker pool, while per-customer locks preserve each conversation's order.

## Project layout

```
ecommerce-whatsapp-agent/
├── backend/
│   ├── __init__.py
│   ├── main.py            # official starter REST endpoints (+ /health)
│   ├── models.py          # Category, Product, CartItem, Order, OrderItem
│   ├── database.py        # engine, session, Base (WAL + busy timeout)
│   ├── schemas.py         # Pydantic request/response models
│   └── seed_data.py       # official catalogue (3 categories, 7 products)
├── tools.py               # 10 agent tools (Type Hints + Docstrings)
├── agent.py               # Gemini reasoning + customer_sessions[phone]
├── bot.py                 # live WhatsApp ingress (Neonize, QR)
├── simulate_chat.py       # interactive terminal simulator
├── tests/
│   ├── test_backend.py    # API contract, rollback and stock race tests
│   ├── test_agent.py      # session isolation, ordering, rate-limit/failover
│   ├── test_bot_helpers.py# message filtering and startup readiness checks
│   ├── test_tools_http.py # parameter mapping, transport errors, URL encoding
│   └── test_tools_e2e.py  # all 10 tools against a live uvicorn server
├── requirements.txt
├── .env.example
└── .gitignore
```

## Quick start

Requires **Python 3.11+**.

```bash
git clone <your-repo-url> && cd ecommerce-whatsapp-agent

python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env               # then add GEMINI_API_KEY
```

### 1. Seed the database

```bash
python -m backend.seed_data            # first run
python -m backend.seed_data --reset    # wipe and reseed
```

Creates `backend/ecommerce.db` with the official starter catalogue (3 categories
and 7 products), matching the spec examples: *Mechanical Keyboard* 89.99
(stock 12), *Wireless Gaming Mouse* 49.99 (stock 25) and a sold-out *Waterproof
Bluetooth Speaker* (stock 0) for out-of-stock testing.

### 2. Run the backend

```bash
uvicorn backend.main:app --reload --port 8000
```

Swagger UI: <http://127.0.0.1:8000/docs>

### 3. Try it in the terminal (no phone needed)

```bash
python simulate_chat.py
```

```
sim-201000000000 › مساء الخير، شوفلي الكيبورد الميكانيكال والماوس الجيمينج متاحين ولا لأ؟ وضيفلي واحد من كل نوع للسلة، واعمل تشيك أوت لعنواني في القاهرة - المعادي
```

Single-turn mode and multiple simulated customers:

```bash
python simulate_chat.py -m "show me gaming keyboards"
python simulate_chat.py --customer 201111111111
```

Inside the simulator: `/help`, `/switch <id>`, `/reset`, `/cart`, `/orders`, `/exit`.

### 4. Connect real WhatsApp

```bash
python bot.py
```

Scan the printed QR with **WhatsApp › Linked devices › Link a device**.
The Neonize session is stored in `agent_session` (a SQLite file, ignored by git) so the login
survives restarts.

> `bot.py` needs the backend on `BACKEND_URL` (default
> `http://127.0.0.1:8000`) and a valid `GEMINI_API_KEY`.

## The ten tools

| # | Tool | Endpoint | Parameters |
|---|---|---|---|
| 1 | `list_categories()` | `GET /categories/` | — |
| 2 | `search_products(keyword, category_id, in_stock_only)` | `GET /products/` | keyword (`search` query param), category, availability |
| 3 | `get_product_details(product_id)` | `GET /products/{id}/` | product id |
| 4 | `get_customer_cart(customer_name)` | `GET /cart/{name}/` | WhatsApp id |
| 5 | `add_item_to_cart(customer_name, product_id, quantity=1)` | `POST /cart/items/` | customer, product, qty |
| 6 | `remove_cart_item(item_id)` | `DELETE /cart/items/{id}/` | cart line id (`items[].id`) |
| 7 | `clear_customer_cart(customer_name)` | `DELETE /cart/{name}/` | WhatsApp id |
| 8 | `checkout_cart(customer_name, shipping_address)` | `POST /orders/checkout/` | customer, address |
| 9 | `track_order(order_id)` | `GET /orders/{id}/` | order id |
| 10 | `cancel_order(order_id)` | `PUT /orders/{id}/cancel/` | order id |

Each returns a compact JSON string `{"ok": true, "data": …}` or
`{"ok": false, "error": "…"}`, so the model can recover instead of crashing.

## Official starter backend & capstone additions

`backend/` uses the approved CodeMZ starter server (`CategoryResponse`,
`ProductResponse`, `CartItemResponse`, `CartSummaryResponse` with `total_items`
and `total_price`, `OrderResponse` with `total_price` and `status="pending"`),
plus four non-breaking additions needed by the capstone spec:

1. **`shipping_address` on checkout and orders** — the starter had no address
   column, while the spec's `checkout_cart(customer_name, shipping_address)` tool
   and demo scenario require storing and returning the customer's address.
2. **Atomic stock deduction & single-refund cancellation** — checkout deducts
   stock with a conditional SQL `UPDATE ... WHERE stock >= quantity` and rolls
   back on failure so two concurrent buyers cannot oversell; cancellation claims
   the order atomically so reserved stock is returned once.
3. **SQLite WAL + busy timeout + `ECOMMERCE_DATABASE_URL`** — concurrent readers
   and writers do not fail with `database is locked`, and tests run against an
   isolated temporary file without touching `backend/ecommerce.db`.
4. **`GET /health` readiness probe** — used by `bot.py` and `simulate_chat.py` to
   verify the server and database before accepting messages.

## Engineering governance

- **v1beta API version** — the client is created with
  `http_options={"api_version": "v1beta"}`, the version that accepts function
  calling from the public Gemini API.
- **Zero hallucination** — the system prompt forbids stating prices, stock,
  totals or order ids unless a tool returned them in that conversation. Every
  transactional reply is tool-backed.
- **Per-phone isolation** — `customer_sessions[phone]` in `agent.py` and
  `cart_items.customer_name` in SQLite keep both memory and carts separate.
  Per-customer locks serialize turns on the same chat; other customers can run
  in parallel.
- **Non-blocking WhatsApp ingress** — a bounded pool handles slow Gemini calls
  without freezing message reception. Startup first checks `/health`, which
  also verifies the database connection.
- **Language adaptation** — replies follow the customer's language (Arabic or
  English), with prices in `*bold*` and a maximum of two emojis. The model
  translates Arabic product terms (*كيبورد*, *ماوس*, *سماعات*) to English
  keywords when querying the English catalogue.
- **Multi-tool turns** — the SDK loops function calls automatically, so one
  message can trigger `search → search → add → add → checkout` before a single
  combined reply.
- **Free-tier resilience** — when a model returns `503 UNAVAILABLE` under demand
  spikes, the agent promotes the session to `GEMINI_FALLBACK_MODELS` while
  keeping its conversation history; on `429 RESOURCE_EXHAUSTED` it waits for the
  server's `retryDelay`.

## Tests

```bash
source .venv/bin/activate
python -m pytest -q
ruff check .
```

All tests run in a throwaway SQLite file; they never modify `backend/ecommerce.db`.

- `tests/test_backend.py` — catalogue filters, cart merge, stock guard, quantity
  updates, customer isolation, checkout deduction, cancellation refund, order
  status lifecycle, admin CRUD guards, rollback and concurrency races.
- `tests/test_agent.py` — mocked Gemini chats prove per-customer session
  isolation, blank-input handling, sequential turns, `retryDelay` parsing and
  automatic 503 model failover.
- `tests/test_bot_helpers.py` — text extraction, group/self filtering, failure
  fallback and backend-startup diagnostics without a real WhatsApp login.
- `tests/test_tools_http.py` — `keyword → search` parameter mapping, checkout
  payloads, URL-safe customer ids and readable validation/network errors.
- `tests/test_tools_e2e.py` — boots uvicorn, seeds a throwaway DB and drives all
  ten tools in `tools.py` over real HTTP.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `GEMINI_API_KEY` | — | Google AI Studio key (required for agent/bot) |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Primary reasoning model |
| `GEMINI_FALLBACK_MODELS` | `gemini-3.6-flash,gemini-3.5-flash` | Automatic failover models on 503 |
| `BACKEND_URL` | `http://127.0.0.1:8000` | Where the tools call the store |
| `BACKEND_TIMEOUT` | `15` | HTTP timeout in seconds |
| `WHATSAPP_SESSION` | `agent_session` | Neonize session database path |
| `WHATSAPP_WORKERS` | `4` | Max concurrent WhatsApp agent turns |
| `GEMINI_MAX_TOOL_CALLS` | `12` | Max automatic tool calls in one turn |
| `GEMINI_MAX_ATTEMPTS` | `4` | Attempts per turn across primary + fallbacks |
| `GEMINI_HTTP_TIMEOUT_MS` | `60000` | Gemini HTTP timeout in milliseconds |
| `ECOMMERCE_DATABASE_URL` | `sqlite:///backend/ecommerce.db` | DB override (tests) |
| `SQLITE_BUSY_TIMEOUT_MS` | `30000` | How long a SQLite write waits for a lock |

## Demo video script (3–5 minutes)

1. **Reset & seed the database** — `python -m backend.seed_data --reset`
   (shows 3 categories and 7 products created).
2. **Start the backend** — `uvicorn backend.main:app --reload --port 8000` and
   open <http://127.0.0.1:8000/docs> to show `/products` (`Mechanical Keyboard`
   stock `12`, `Wireless Gaming Mouse` stock `25`).
3. **Start the WhatsApp bot & scan the QR** — `python bot.py` in a second
   terminal, scan from **WhatsApp › Linked devices**.
4. **Send the compound multi-tool message from WhatsApp**:
   > مساء الخير، شوفلي الكيبورد الميكانيكال والماوس الجيمينج متاحين ولا لأ؟ وضيفلي واحد من كل نوع للسلة، واعمل تشيك أوت لعنواني في القاهرة - المعادي
5. **Show the database update** — refresh `/products` and `/orders` in Swagger
   (or run `/orders` in `simulate_chat.py`): stock is now `11` and `24`, and
   order `#1` is recorded with total `139.98` and address `القاهرة - المعادي`.
6. **Bonus edge case** — ask for the sold-out `Waterproof Bluetooth Speaker` or
   ask to cancel the order and show stock returning to `12` and `25`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `Store backend unreachable` in a tool result | Start uvicorn; check `BACKEND_URL` |
| `Store backend is not reachable` at bot startup | Start uvicorn first; the bot intentionally exits fast |
| `GEMINI_API_KEY is not set` | Fill `.env`, or `export GEMINI_API_KEY=…` |
| Gemini returns 429 / 503 | Free-tier quota or demand spike — the agent waits for `retryDelay` and fails over across `GEMINI_FALLBACK_MODELS` |
| QR expires | Restart `bot.py`; remove `agent_session` only if you intend to discard the saved login and pair again |
| Empty catalogue | `python -m backend.seed_data --reset` |
| `database is locked` | Keep only the intended writers running; busy timeout is configurable |

## Submission checklist

- [x] Official CodeMZ starter backend contract + `shipping_address` extension
- [x] Clean modular repository, strict `.gitignore` (no `.env`, no `*.db`)
- [x] Ten docstringed, type-hinted tools in `tools.py`
- [x] Multi-tool single-turn execution verified against live Gemini + live SQLite
- [x] Real stock deduction, transactional rollback, and single-refund cancellation
- [x] Per-customer session & cart isolation (`customer_sessions[phone]`)
- [x] Live WhatsApp ingress with QR pairing, readiness checks and phone isolation
- [x] Terminal simulator (`simulate_chat.py`) + step-by-step `README.md`
- [ ] Record the 3–5 minute demo video following the script above
