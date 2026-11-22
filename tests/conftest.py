"""Shared pytest setup: point the backend at a throwaway SQLite file."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

TEST_DB_DIR = Path(tempfile.mkdtemp(prefix="ecommerce-agent-tests-"))
os.environ["ECOMMERCE_DATABASE_URL"] = f"sqlite:///{TEST_DB_DIR / 'test.db'}"
