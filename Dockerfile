FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN pip install --no-cache-dir fastapi uvicorn sqlalchemy pydantic google-genai requests python-dotenv

COPY backend ./backend
COPY scripts ./scripts
COPY agent.py tools.py simulate_chat.py ./

EXPOSE 8000
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
