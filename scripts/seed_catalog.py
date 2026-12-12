#!/usr/bin/env python3
"""Scaled e-commerce catalog seeder (1,200 SKUs across 12 categories)."""

from __future__ import annotations

import argparse
import random

from sqlalchemy import delete

from backend import models
from backend.database import SessionLocal, engine

CATEGORIES: tuple[tuple[str, str], ...] = (
    ("Electronics", "Laptops, monitors, keyboards, and computing hardware."),
    ("Audio", "Headphones, studio monitors, microphones, and wireless speakers."),
    ("Accessories", "Cables, GaN chargers, docks, and ergonomic stands."),
    ("Networking", "Wi-Fi 6E routers, managed switches, and mesh systems."),
    ("Storage", "NVMe SSDs, external drives, and NAS enclosures."),
    ("Smart Home", "Smart plugs, sensors, hubs, and lighting controllers."),
    ("Office Furniture", "Standing desks, monitor arms, and task chairs."),
    ("Gaming", "Controllers, capture cards, and high-refresh peripherals."),
    ("Wearables", "Fitness trackers, smartwatches, and replacement bands."),
    ("Photography", "Tripods, LED panels, camera bags, and memory cards."),
    ("Power & UPS", "Surge protectors, pure sine-wave UPS units, and power banks."),
    ("Mobile", "MagSafe stands, rugged cases, and car mounts."),
)

ADJECTIVES = (
    "Pro",
    "Ultra",
    "Compact",
    "Wireless",
    "Ergonomic",
    "Studio",
    "Heavy-Duty",
    "Series X",
)
MATERIALS = ("Aluminum", "Carbon", "Braided", "Matte", "Titanium", "Acoustic", "Thermal", "Modular")
NOUNS = (
    "Dock",
    "Adapter",
    "Controller",
    "Sensor",
    "Hub",
    "Kit",
    "Module",
    "Drive",
    "Stand",
    "Unit",
)


def seed_scaled_catalog(
    n_products: int = 1200, seed: int = 42, reset: bool = False
) -> tuple[int, int]:
    """Populate SQLite store with realistic categories and n_products SKUs."""
    models.Base.metadata.create_all(bind=engine)
    rng = random.Random(seed)
    db = SessionLocal()
    try:
        if reset:
            db.execute(delete(models.OrderItem))
            db.execute(delete(models.Order))
            db.execute(delete(models.CartItem))
            db.execute(delete(models.Product))
            db.execute(delete(models.Category))
            db.commit()

        if db.query(models.Product).count() >= n_products:
            return db.query(models.Category).count(), db.query(models.Product).count()

        existing_cats = {c.name: c for c in db.query(models.Category).all()}
        cat_objects: list[models.Category] = []
        for name, desc in CATEGORIES:
            if name in existing_cats:
                cat_objects.append(existing_cats[name])
            else:
                cat = models.Category(name=name, description=desc)
                db.add(cat)
                cat_objects.append(cat)
        db.commit()

        products: list[models.Product] = []
        for idx in range(1, n_products + 1):
            cat = cat_objects[(idx - 1) % len(cat_objects)]
            adj = rng.choice(ADJECTIVES)
            mat = rng.choice(MATERIALS)
            noun = rng.choice(NOUNS)
            price = round(rng.uniform(12.99, 649.99), 2)
            # ~6% out-of-stock SKUs to test inventory guards realistically
            stock = 0 if rng.random() < 0.06 else rng.randint(1, 150)
            products.append(
                models.Product(
                    name=f"{adj} {mat} {cat.name} {noun} #{idx:04d}",
                    description=(
                        f"{adj} {mat.lower()} {noun.lower()} in {cat.name} catalog "
                        f"(SKU-{idx:04d})."
                    ),
                    price=price,
                    stock=stock,
                    category_id=cat.id,
                )
            )

        db.bulk_save_objects(products)
        db.commit()
        return len(cat_objects), db.query(models.Product).count()
    finally:
        db.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed scaled e-commerce catalog into SQLite.")
    parser.add_argument("--products", type=int, default=1200, help="Number of SKUs to seed.")
    parser.add_argument("--seed", type=int, default=42, help="Deterministic random seed.")
    parser.add_argument("--reset", action="store_true", help="Wipe existing data before seeding.")
    args = parser.parse_args()
    cats, prods = seed_scaled_catalog(n_products=args.products, seed=args.seed, reset=args.reset)
    print(f"Catalog ready: {cats} categories, {prods} products.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
