FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ECOMMERCE_DATABASE_URL=sqlite:////data/ecommerce.db

RUN groupadd --system appuser && useradd --system --gid appuser --create-home appuser \
    && mkdir -p /data && chown -R appuser:appuser /app /data

COPY pyproject.toml README.md ./
COPY backend ./backend
COPY scripts ./scripts
COPY agent.py bot.py simulate_chat.py tools.py ./

RUN pip install --no-cache-dir . && chown -R appuser:appuser /app /data

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)" || exit 1

CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
