"""Tests for the scaled 1,200-SKU catalog seeder."""

from __future__ import annotations

import pytest

from backend import models
from backend.database import SessionLocal
from scripts.seed_catalog import seed_scaled_catalog


def test_seed_scaled_catalog_populates_categories_and_skus() -> None:
    cats, prods = seed_scaled_catalog(n_products=120, seed=7, reset=True)
    assert cats == 12
    assert prods == 120


def test_seed_scaled_catalog_preserves_core_demo_skus() -> None:
    seed_scaled_catalog(n_products=120, seed=42, reset=True)
    with SessionLocal() as db:
        kb = (
            db.query(models.Product)
            .filter(models.Product.name == "Mechanical Keyboard")
            .first()
        )
        mouse = (
            db.query(models.Product)
            .filter(models.Product.name == "Wireless Gaming Mouse")
            .first()
        )
        speaker = (
            db.query(models.Product)
            .filter(models.Product.name == "Waterproof Bluetooth Speaker")
            .first()
        )

    assert kb is not None and kb.price == 89.99 and kb.stock == 12
    assert mouse is not None and mouse.price == 49.99 and mouse.stock == 25
    assert speaker is not None and speaker.stock == 0


@pytest.mark.parametrize(
    "keyword",
    [
        "keyboard",
        "mouse",
        "monitor",
        "headphones",
        "speaker",
        "cable",
        "stand",
        "router",
        "nvme ssd",
        "webcam",
    ],
)
def test_seed_scaled_catalog_supports_realistic_keyword_search(keyword: str) -> None:
    seed_scaled_catalog(n_products=240, seed=42, reset=True)
    with SessionLocal() as db:
        matches = (
            db.query(models.Product)
            .filter(models.Product.name.ilike(f"%{keyword}%"))
            .all()
        )
    assert len(matches) >= 1, f"Expected catalog matches for keyword {keyword!r}"
