"""Idempotent seed script for categories, products and demo data.

Usage (from the repository root)::

    python -m backend.seed_data           # insert missing rows only
    python -m backend.seed_data --reset   # wipe and reseed everything
"""

from __future__ import annotations

import argparse

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from . import models
from .database import SessionLocal, init_db

CATEGORIES: list[dict] = [
    {"name": "Gaming", "description": "Keyboards, mice, headsets and gaming gear"},
    {"name": "Electronics", "description": "Monitors, speakers and smart devices"},
    {"name": "Accessories", "description": "Cables, hubs, stands and everyday add-ons"},
    {"name": "Home", "description": "Desk and home-office essentials"},
]

# (name, description, price, stock, category)
PRODUCTS: list[tuple[str, str, float, int, str]] = [
    (
        "Mechanical Keyboard",
        "RGB mechanical keyboard with hot-swappable blue switches and Arabic/English keycaps.",
        89.99,
        12,
        "Gaming",
    ),
    (
        "Wireless Gaming Mouse",
        "Lightweight 2.4GHz gaming mouse, 16000 DPI sensor and 70-hour battery.",
        49.99,
        25,
        "Gaming",
    ),
    (
        "Gaming Headset",
        "Over-ear headset with surround sound and noise-cancelling boom microphone.",
        69.50,
        8,
        "Gaming",
    ),
    (
        "27-inch IPS Monitor",
        "QHD 165Hz IPS monitor with 1ms response time and height-adjustable stand.",
        329.00,
        5,
        "Electronics",
    ),
    (
        "Bluetooth Speaker",
        "Portable waterproof speaker with 20-hour playtime and deep bass.",
        59.00,
        18,
        "Electronics",
    ),
    (
        "USB-C Hub 7-in-1",
        "Aluminium hub with HDMI 4K, USB 3.0, SD reader and 100W power delivery.",
        39.99,
        30,
        "Accessories",
    ),
    (
        "Laptop Stand",
        "Adjustable aluminium stand that raises your laptop to eye level.",
        34.00,
        14,
        "Accessories",
    ),
    (
        "Braided USB-C Cable 2m",
        "Fast-charging 100W braided cable, 2 metres, reinforced connectors.",
        12.99,
        40,
        "Accessories",
    ),
    (
        "Desk Lamp",
        "Dimmable LED desk lamp with three colour temperatures and USB charging port.",
        44.00,
        0,
        "Home",
    ),
    (
        "ماوس لاسلكي للألعاب",
        "ماوس جيمنج لاسلكي خفيف بدقة 16000 نقطة وبطارية تدوم 70 ساعة.",
        49.99,
        20,
        "Gaming",
    ),
    (
        "كيبورد ميكانيكال",
        "كيبورد ميكانيكال بإضاءة RGB ومفاتيح قابلة للتبديل وحروف عربية وإنجليزية.",
        89.99,
        15,
        "Gaming",
    ),
]


def seed(reset: bool = False) -> None:
    """Create tables and insert demo categories and products."""
    init_db()
    db: Session = SessionLocal()
    try:
        if reset:
            db.execute(delete(models.OrderItem))
            db.execute(delete(models.Order))
            db.execute(delete(models.CartItem))
            db.execute(delete(models.Product))
            db.execute(delete(models.Category))
            db.commit()

        categories: dict[str, models.Category] = {}
        for data in CATEGORIES:
            category = db.scalar(
                select(models.Category).where(models.Category.name == data["name"])
            )
            if category is None:
                category = models.Category(**data)
                db.add(category)
            categories[data["name"]] = category
        db.flush()

        added = 0
        for name, description, price, stock, category_name in PRODUCTS:
            exists = db.scalar(
                select(models.Product).where(models.Product.name == name)
            )
            if exists is None:
                db.add(
                    models.Product(
                        name=name,
                        description=description,
                        price=price,
                        stock=stock,
                        category_id=categories[category_name].id,
                    )
                )
                added += 1
        db.commit()

        total = db.scalar(select(func.count()).select_from(models.Product))
        print(f"Seed complete: {added} product(s) added, {total} product(s) in catalogue.")
    finally:
        db.close()


def main() -> None:
    """Parse CLI flags and run the seeder."""
    parser = argparse.ArgumentParser(description="Seed the store SQLite database.")
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Delete existing catalogue, carts and orders before seeding.",
    )
    args = parser.parse_args()
    seed(reset=args.reset)


if __name__ == "__main__":
    main()
