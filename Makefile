.PHONY: install seed backend simulate test lint

install:
	uv venv .venv && uv pip install --python .venv/bin/python -e ".[dev]"

seed:
	.venv/bin/python -m scripts.seed_catalog --products 1200 --reset

backend:
	.venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 8000

simulate:
	.venv/bin/python simulate_chat.py

test:
	.venv/bin/pytest -v --cov=backend --cov=tools --cov=agent --cov-report=term-missing

lint:
	.venv/bin/ruff check .
