# E-Commerce WhatsApp AI Agent

An autonomous multi-tool WhatsApp commerce agent backed by a transactional FastAPI + SQLAlchemy store API, per-customer session isolation, and automatic LLM model failover.

## Problem Statement

Conversational shopping assistants frequently hallucinate inventory, prices, or order statuses when relying on prompt memory alone, and fail under concurrent checkouts. This system separates conversational reasoning from transactional state: every catalog query, cart mutation, checkout, and cancellation executes through 10 typed backend tools against an ACID SQLite/SQLAlchemy store with atomic stock deduction and per-phone session serialization.

## Architecture

```mermaid
flowchart LR
    A[WhatsApp / CLI Simulator<br/>bot.py / simulate_chat.py] --> B[Reasoner<br/>agent.py - Gemini Tool Calling]
    B --> C[Typed Tool Layer<br/>tools.py - 10 Functions]
    C --> D[Store API<br/>backend/main.py - FastAPI]
    D --> E[(SQLAlchemy / SQLite<br/>Categories, SKUs, Carts, Orders)]
```

- **Backend (`backend/`):** FastAPI + SQLAlchemy transactional API with categories, products, per-customer carts, atomic checkout stock locking, order lifecycle management, and idempotent cancellation stock restoration.
- **Tool Layer (`tools.py`):** 10 typed Python tool wrappers with explicit error normalization so HTTP/validation failures never crash the reasoning loop.
- **Reasoner (`agent.py`):** Per-phone chat session isolation, serialized message locks per customer, multi-tool calling (`max_tool_calls`), rate-limit retry parsing, and automatic 503 failover to fallback models.
- **Ingress (`bot.py` & `simulate_chat.py`):** Neonize WhatsApp client for live QR pairing plus a local CLI simulator for offline testing.
- **Scaled Catalog (`scripts/seed_catalog.py`):** Deterministic generator populating **1,200 SKUs across 12 categories** with realistic pricing and out-of-stock edge cases (~6% zero-stock SKUs).

## Tech Stack

- **Backend & Data:** Python 3.11+, FastAPI, Uvicorn, SQLAlchemy 2.0, Pydantic v2, SQLite
- **AI & Messaging:** Google GenAI SDK (`google-genai`), Neonize (WhatsApp), Requests
- **DevOps & Quality:** Docker, Makefile, pytest, httpx, Ruff, GitHub Actions

## Quickstart

```bash
# 1. Configure environment
cp .env.example .env

# 2. Install dependencies
make install

# 3. Seed 1,200-SKU catalog
make seed

# 4. Start transactional FastAPI backend (port 8000)
make backend

# 5. Run interactive local chat simulator (separate terminal)
make simulate

# 6. Run test suite and linter
make test
make lint
```

### Docker

```bash
docker build -t ecommerce-whatsapp-agent .
docker run -p 8000:8000 --env-file .env ecommerce-whatsapp-agent
```

## Verified Results

- **Catalog Scale:** `python -m scripts.seed_catalog --products 1200 --reset` populates 12 categories and 1,200 SKUs cleanly.
- **Concurrency & Transactional Integrity:** Verified simultaneous checkouts cannot oversell stock and simultaneous cancellations restore stock exactly once.
- **Automated Tests:** `pytest -v --ignore=tests/test_bot_helpers.py` — **35 passed** (backend CRUD, concurrency locks, tool E2E, HTTP encoding, session isolation, 503 failover, catalog seeder).
- **Linter:** `ruff check .` — **0 errors**.
