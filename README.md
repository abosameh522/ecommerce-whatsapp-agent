# E-Commerce WhatsApp AI Agent

[![CI](https://github.com/abosameh522/ecommerce-whatsapp-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/abosameh522/ecommerce-whatsapp-agent/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688.svg)](https://fastapi.tiangolo.com/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

An autonomous multi-tool WhatsApp commerce agent backed by a transactional FastAPI + SQLAlchemy store API, customer-scoped ownership enforcement, idempotent checkout, bounded LRU/TTL session isolation, and automatic LLM model failover.

## Problem Statement

Conversational shopping assistants frequently hallucinate prices, stock levels, or order statuses when relying on prompt memory alone, leak cross-customer data when authorization is left to prompts, and oversell inventory under concurrent checkouts. This system separates conversational reasoning from transactional state: every catalog query, cart mutation, checkout, and cancellation executes through 10 typed backend tools against an ACID SQLite/SQLAlchemy store with atomic stock deduction, `Idempotency-Key` checkout protection, API-level customer ownership checks (`403`), and bounded per-phone session serialization.

## Architecture

```mermaid
flowchart LR
    A[WhatsApp / CLI Simulator<br/>bot.py / simulate_chat.py] --> B[Reasoner<br/>agent.py - Gemini Tool Calling<br/>LRU/TTL Sessions + Failover]
    B --> C[Typed Tool Layer<br/>tools.py - 10 Functions<br/>X-Customer-Name + Telemetry]
    C --> D[Store API<br/>backend/main.py - FastAPI<br/>Atomic Stock + Idempotency + /metrics]
    D --> E[(SQLAlchemy / SQLite WAL<br/>Categories, SKUs, Carts, Orders)]
```

- **Backend (`backend/`):** FastAPI + SQLAlchemy 2.0 transactional API with categories, products, per-customer carts (enforcing `UNIQUE(customer_name, product_id)` with race-safe upserts), atomic conditional-UPDATE stock deduction, `Idempotency-Key` checkout deduplication, idempotent cancellation stock restoration, customer-scoped `403` ownership checks (`customer_name` query / `X-Customer-Name` header), UTC audit timestamps, `/health`, and `/metrics`.
- **Tool Layer (`tools.py`):** 10 typed Python tool wrappers with pooled HTTP sessions, `X-Customer-Name` and `Idempotency-Key` forwarding, normalized error envelopes, and per-tool call/error/latency telemetry.
- **Reasoner (`agent.py`):** Per-phone chat session isolation with exclusive per-customer locks, bounded LRU + TTL eviction (`AGENT_MAX_SESSIONS`, `AGENT_SESSION_TTL_SECONDS`) with idle-lock cleanup, multi-tool calling (`GEMINI_MAX_TOOL_CALLS`), rate-limit `retryDelay` backoff, automatic 503 failover preserving conversation history, and `get_metrics()`.
- **Ingress (`bot.py` & `simulate_chat.py`):** Neonize WhatsApp client for live QR pairing plus a local CLI simulator for offline testing.
- **Scaled Catalog (`scripts/seed_catalog.py`):** Deterministic generator populating **1,200 realistic SKUs across 12 categories** while preserving the 7 core demo SKUs (`Mechanical Keyboard`, `Wireless Gaming Mouse`, `Gaming Monitor 27-inch`, `USB-C Fast Charging Cable`, `Aluminum Laptop Stand`, `Noise Cancelling Headphones`, and sold-out `Waterproof Bluetooth Speaker`) and ~6% zero-stock SKUs.

## Architectural Trade-offs

| Decision | Trade-off & Rationale |
| :--- | :--- |
| **SQLite WAL + `busy_timeout` + conditional `UPDATE`** | Zero external database ops for local/single-node deployments while preventing overselling (`WHERE stock >= qty`) and double-refunds (`WHERE status != 'cancelled'`). Scales cleanly to PostgreSQL via `ECOMMERCE_DATABASE_URL` with zero ORM changes. |
| **`Idempotency-Key` unique per `(customer_name, idempotency_key)`** | Retried WhatsApp webhooks or network timeouts return the original order instead of double-deducting inventory, while allowing independent customers to generate overlapping keys safely. |
| **API-layer customer ownership (`X-Customer-Name` / `customer_name`)** | Enforces HTTP `403` on cart line mutations, order tracking, and order cancellation when scoped by customer identity, rather than trusting LLM prompt compliance alone. Optional when omitted so admin endpoints remain backward-compatible. |
| **Bounded `OrderedDict` LRU + TTL session store** | Prevents unbounded RAM growth from long-running WhatsApp bots and cleans up idle per-customer locks without interrupting active turns; persistent cart/order state lives in SQLite, so session eviction never loses commerce state. |
| **Optional `neonize` extra (`pip install -e ".[whatsapp]"`)** | Decouples core API, agent, and CI tests from native `whatsmeow` binaries so the full test suite runs anywhere in ~5 seconds. |

## Bilingual Multi-Tool Transcript Demo

### Egyptian Arabic (Multi-Tool Turn)
```text
Customer: عايز كيبورد وماوس وضيفهم للسلة
  -> search_products(keyword="keyboard", in_stock_only=True)
  -> search_products(keyword="mouse", in_stock_only=True)
  -> add_item_to_cart(customer_name="201000000001@s.whatsapp.net", product_id=1, quantity=1)
  -> add_item_to_cart(customer_name="201000000001@s.whatsapp.net", product_id=2, quantity=1)
  -> get_customer_cart(customer_name="201000000001@s.whatsapp.net")

Agent: تمام، ضفتلك المنتجين للسلة:
- *Mechanical Keyboard* — *89.99 ج.م* (الكمية: 1)
- *Wireless Gaming Mouse* — *49.99 ج.م* (الكمية: 1)
الإجمالي: *139.98 ج.م*. تحب نأكد الطلب وتبعتلي عنوان التوصيل؟
```

### English (Checkout & Order Tracking)
```text
Customer: Yes, ship to Cairo - Maadi.
  -> checkout_cart(customer_name="201000000001@s.whatsapp.net", shipping_address="Cairo - Maadi")

Agent: Order *#1* confirmed!
- Status: pending
- Address: Cairo - Maadi
- Total: *EGP 139.98*
```

## Tech Stack

- **Backend & Data:** Python 3.11+, FastAPI, Uvicorn, SQLAlchemy 2.0, Pydantic v2, SQLite (WAL)
- **AI & Messaging:** Google GenAI SDK (`google-genai`), Neonize (optional WhatsApp ingress), Requests
- **DevOps & Quality:** Docker (non-root + `HEALTHCHECK`), Docker Compose, Makefile, pytest, pytest-cov, httpx, Ruff, GitHub Actions

## Quickstart

```bash
# 1. Configure environment
cp .env.example .env

# 2. Install package and dev dependencies
make install

# 3. Seed 1,200-SKU realistic catalog (includes core demo SKUs)
make seed

# 4. Start transactional FastAPI backend (port 8000)
make backend

# 5. Run interactive local chat simulator (separate terminal)
make simulate

# 6. Run full test suite with coverage and linter
make test
make lint
```

### Docker Compose (Auto-Seed + Backend)

```bash
docker compose up --build
# Backend ready at http://127.0.0.1:8000/health and http://127.0.0.1:8000/metrics
```

## Verified Results

- **Catalog Scale & Searchability:** `python -m scripts.seed_catalog --products 1200 --reset` populates 12 categories and 1,200 SKUs, preserving core demo items and realistic hardware keywords (`keyboard`, `mouse`, `monitor`, `headphones`, `speaker`, `cable`, `stand`, `router`, `nvme ssd`, `webcam`).
- **Concurrency & Transactional Integrity:** Verified simultaneous checkouts cannot oversell stock, concurrent cart additions merge cleanly via `uq_cart_customer_product`, `Idempotency-Key` prevents duplicate orders/stock deductions, simultaneous cancellations refund stock once, and cross-customer access returns HTTP `403`.
- **Automated Tests:** `pytest -v --cov=backend --cov=tools --cov=agent` — **64 passed**, **86% coverage** across `backend`, `tools`, and `agent` (including all WhatsApp ingress helper tests with zero native binary dependency).
- **Linter:** `ruff check .` — **0 errors**.

## License

MIT License — see [LICENSE](LICENSE).
