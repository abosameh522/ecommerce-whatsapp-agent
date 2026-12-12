"""Tests for the scaled 1,200-SKU catalog seeder."""

from __future__ import annotations

from scripts.seed_catalog import seed_scaled_catalog


def test_seed_scaled_catalog_populates_categories_and_skus() -> None:
    cats, prods = seed_scaled_catalog(n_products=120, seed=7, reset=True)
    assert cats == 12
    assert prods == 120
