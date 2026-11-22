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
| 04 Backend | `backend/` | FastAPI + SQLite/SQLAlchemy store: 10 endpoints, real stock movement |
| 03 Tools | `tools.py` | 10 typed Python functions with docstrings; automatic Gemini schemas |
| 02 Reasoner | `agent.py` | Gemini 2.5 chat sessions per phone, auto function calling, `v1beta` |
| 01 Ingress | `bot.py` | Neonize/WhatsApp live client, QR pairing, per-phone isolation |

```
Customer ──WhatsApp──▶ bot.py ──▶ agent.py ──tools──▶ backend/main.py ──▶ SQLite
                                     │
                          multi-tool turn: search ×2 ▸ add ×2 ▸ checkout ▸ 1 reply
```

Supporting files: `simulate_chat.py` (terminal tester), `backend/seed_data.py`
(catalogue seeding), `tests/` (backend + end-to-end tool tests).

## Project layout

```
ecommerce-whatsapp-agent/
├── backend/
│   ├── __init__.py
│   ├── main.py            # the 10 REST endpoints
│   ├── models.py          # Category, Product, CartItem, Order, OrderItem
│   ├── database.py        # engine, session, Base
│   ├── schemas.py         # Pydantic request/response models
│   └── seed_data.py       # catalogue + demo data (idempotent)
├── tools.py               # 10 agent tools (Type Hints + Docstrings)
├── agent.py               # Gemini reasoning + customer_sessions[phone]
├── bot.py                 # live WhatsApp ingress (Neonize, QR)
├── simulate_chat.py       # interactive terminal simulator
├── tests/
│   ├── test_backend.py    # API contract, stock, isolation
│   └── test_tools_e2e.py  # tools against a live uvicorn server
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

Creates `backend/ecommerce.db` with 4 categories and 11 products (including
Arabic-named ones), matching the spec examples: *Mechanical Keyboard* 89.99
(stock 12) and *Wireless Gaming Mouse* 49.99 (stock 25).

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
201000000000 › عايز كيبورد ميكانيكال وماوس جيمينج، ضيفهم للسلة واعمل تشيك أوت لعنواني القاهرة - المعادي
```

Single-turn mode and multiple simulated customers:

```bash
python simulate_chat.py -m "show me gaming keyboards"
python simulate_chat.py --customer 201111111111
```

Inside the simulator: `/help`, `/switch <id>`, `/reset`, `/cart`, `/exit`.

### 4. Connect real WhatsApp

```bash
python bot.py
```

Scan the printed QR with **WhatsApp › Linked devices › Link a device**.
The Neonize session is stored in `agent_session/` (ignored by git) so the login
survives restarts.

> `bot.py` needs the backend on `BACKEND_URL` (default
> `http://127.0.0.1:8000`) and a valid `GEMINI_API_KEY`.

## The ten tools

| # | Tool | Endpoint | Parameters |
|---|---|---|---|
| 1 | `list_categories()` | `GET /categories/` | — |
| 2 | `search_products(keyword, category_id, in_stock_only)` | `GET /products/` | keyword, category, availability |
| 3 | `get_product_details(product_id)` | `GET /products/{id}/` | product id |
| 4 | `get_customer_cart(customer_name)` | `GET /cart/{name}/` | WhatsApp id |
| 5 | `add_item_to_cart(customer_name, product_id, quantity=1)` | `POST /cart/items/` | customer, product, qty |
| 6 | `remove_cart_item(item_id)` | `DELETE /cart/items/{id}/` | cart line id |
| 7 | `clear_customer_cart(customer_name)` | `DELETE /cart/{name}/` | WhatsApp id |
| 8 | `checkout_cart(customer_name, shipping_address)` | `POST /orders/checkout/` | customer, address |
| 9 | `track_order(order_id)` | `GET /orders/{id}/` | order id |
| 10 | `cancel_order(order_id)` | `PUT /orders/{id}/cancel/` | order id |

Each returns a compact JSON string `{"ok": true, "data": …}` or
`{"ok": false, "error": "…"}`, so the model can recover instead of crashing.

## Engineering governance

- **v1beta API version** — the client is created with
  `http_options={"api_version": "v1beta"}`, the version that accepts function
  calling from the public Gemini API.
- **Zero hallucination** — the system prompt forbids stating prices, stock,
  totals or order ids unless a tool returned them in that conversation. Every
  transactional reply is tool-backed.
- **Per-phone isolation** — `customer_sessions[phone]` in `agent.py` and
  `cart_items.customer_name` in SQLite keep both memory and carts separate.
- **Language adaptation** — replies follow the customer's language (Arabic or
  English), with prices in `*bold*` and a maximum of two emojis.
- **Multi-tool turns** — the SDK loops function calls automatically, so one
  message can trigger `search → search → add → add → checkout` before a single
  combined reply.
- **Stock integrity** — checkout re-validates stock inside a transaction,
  deducts it, and cancellation returns the exact quantities once.

## Tests

```bash
pytest -q
```

- `tests/test_backend.py` — catalogue filters, cart merge, stock guard,
  customer isolation, checkout deduction, cancellation refund, 404/400/409 paths.
- `tests/test_tools_e2e.py` — boots uvicorn, seeds a throwaway DB and drives the
  full multi-tool journey through `tools.py`.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `GEMINI_API_KEY` | — | Google AI Studio key (required for agent/bot) |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Reasoning model |
| `BACKEND_URL` | `http://127.0.0.1:8000` | Where the tools call the store |
| `BACKEND_TIMEOUT` | `15` | HTTP timeout in seconds |
| `WHATSAPP_SESSION` | `agent_session` | Neonize credential folder |
| `ECOMMERCE_DATABASE_URL` | `sqlite:///backend/ecommerce.db` | DB override (tests) |

## Troubleshooting

| Symptom | Fix |
|---|---|
| `Store backend unreachable` in a tool result | Start uvicorn; check `BACKEND_URL` |
| `GEMINI_API_KEY is not set` | Fill `.env`, or `export GEMINI_API_KEY=…` |
| Gemini returns 429 / 503 | Free-tier quota or transient load — the agent retries 3× |
| QR expires | Restart `bot.py`; delete `agent_session/` to force re-pairing |
| Empty catalogue | `python -m backend.seed_data --reset` |

## Submission checklist

- [x] Clean modular repository, strict `.gitignore` (no `.env`, no `*.db`)
- [x] Ten docstringed, type-hinted tools
- [x] Multi-tool single-turn execution
- [x] Real stock deduction and refund on cancel
- [x] Live WhatsApp ingress with QR pairing and phone isolation
- [x] Terminal simulator + README
- [ ] 3–5 minute demo video (record backend start, QR scan, multi-tool message, DB update)
