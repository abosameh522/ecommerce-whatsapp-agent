#!/usr/bin/env python3
"""Scaled e-commerce catalog seeder (1,200 SKUs across 12 categories).

Preserves the core demo SKUs (Mechanical Keyboard, Wireless Gaming Mouse,
Gaming Monitor 27-inch, USB-C Fast Charging Cable, Aluminum Laptop Stand,
Noise Cancelling Headphones, and sold-out Waterproof Bluetooth Speaker) and
fills the remainder with category-specific, realistically searchable hardware
SKUs so both Arabic-translated and English queries return relevant matches.
"""

from __future__ import annotations

import argparse
import random

from sqlalchemy import delete

from backend import models
from backend.database import SessionLocal, engine

CATEGORIES: tuple[tuple[str, str], ...] = (
    ("Electronics", "Laptops, monitors, keyboards, webcams, and computing hardware."),
    ("Audio", "Headphones, studio monitors, microphones, and wireless speakers."),
    ("Accessories", "USB-C cables, GaN chargers, docks, and ergonomic laptop stands."),
    ("Networking", "Wi-Fi 6E routers, managed switches, and mesh systems."),
    ("Storage", "NVMe SSDs, external drives, and NAS enclosures."),
    ("Smart Home", "Smart plugs, sensors, hubs, and lighting controllers."),
    ("Office Furniture", "Standing desks, monitor arms, and ergonomic task chairs."),
    ("Gaming", "Gaming keyboards, mice, controllers, capture cards, and headsets."),
    ("Wearables", "Fitness trackers, smartwatches, and replacement bands."),
    ("Photography", "Tripods, LED panels, camera bags, and memory cards."),
    ("Power & UPS", "Surge protectors, pure sine-wave UPS units, and power banks."),
    ("Mobile", "MagSafe stands, rugged cases, wireless chargers, and car mounts."),
)

CORE_DEMO_SKUS: tuple[tuple[str, str, str, float, int], ...] = (
    (
        "Electronics",
        "Mechanical Keyboard",
        "RGB mechanical keyboard with tactile switches and aluminum frame",
        89.99,
        12,
    ),
    (
        "Electronics",
        "Wireless Gaming Mouse",
        "Ergonomic rechargeable gaming mouse with 16000 DPI optical sensor",
        49.99,
        25,
    ),
    (
        "Electronics",
        "Gaming Monitor 27-inch",
        "144Hz IPS QHD gaming monitor with 1ms response time",
        279.99,
        4,
    ),
    (
        "Accessories",
        "USB-C Fast Charging Cable",
        "Braided 2-meter 100W Power Delivery USB-C cable",
        14.99,
        50,
    ),
    (
        "Accessories",
        "Aluminum Laptop Stand",
        "Foldable ergonomic anodized aluminum laptop riser stand",
        34.99,
        15,
    ),
    (
        "Audio",
        "Noise Cancelling Headphones",
        "Over-ear wireless headphones with hybrid active noise cancellation",
        149.99,
        8,
    ),
    (
        "Audio",
        "Waterproof Bluetooth Speaker",
        "Portable 20W stereo outdoor IP67 waterproof Bluetooth speaker",
        59.99,
        0,
    ),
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

MATERIALS = (
    "Aluminum",
    "Carbon",
    "Braided",
    "Matte",
    "Titanium",
    "Acoustic",
    "Thermal",
    "Modular",
)

CATEGORY_NOUNS: dict[str, tuple[str, ...]] = {
    "Electronics": (
        "Mechanical Keyboard",
        "Wireless Mouse",
        "4K Monitor",
        "HD Webcam",
        "Mini PC",
        "Docking Station",
        "Ultrabook Laptop",
    ),
    "Audio": (
        "Noise Cancelling Headphones",
        "Bluetooth Speaker",
        "Studio Microphone",
        "Wireless Earbuds",
        "Desktop Soundbar",
        "Audio Interface",
    ),
    "Accessories": (
        "USB-C Cable",
        "GaN Charger",
        "Laptop Stand",
        "USB-C Hub",
        "Desk Mat",
        "Cooling Pad",
    ),
    "Networking": (
        "Wi-Fi 6E Router",
        "Mesh Router System",
        "Gigabit Ethernet Switch",
        "Range Extender",
        "USB Network Adapter",
    ),
    "Storage": (
        "NVMe SSD",
        "External SSD",
        "NAS Enclosure",
        "SD Card Reader",
        "USB-C Flash Drive",
    ),
    "Smart Home": (
        "Smart Plug",
        "Motion Sensor",
        "Smart Home Hub",
        "LED Light Strip",
        "Smart Thermostat",
    ),
    "Office Furniture": (
        "Standing Desk",
        "Monitor Arm",
        "Ergonomic Chair",
        "Desk Footrest",
        "Cable Management Tray",
    ),
    "Gaming": (
        "Gaming Keyboard",
        "Gaming Mouse",
        "Game Controller",
        "4K Capture Card",
        "Gaming Headset",
        "Gaming Monitor",
    ),
    "Wearables": (
        "Smartwatch",
        "Fitness Tracker",
        "Smart Ring",
        "Silicone Watch Band",
        "Watch Charging Dock",
    ),
    "Photography": (
        "Carbon Tripod",
        "LED Light Panel",
        "Camera Backpack",
        "SDXC Memory Card",
        "Gimbal Stabilizer",
    ),
    "Power & UPS": (
        "UPS Battery Backup",
        "Surge Protector",
        "20000mAh Power Bank",
        "Desktop Power Strip",
        "Pure Sine-Wave Inverter",
    ),
    "Mobile": (
        "MagSafe Stand",
        "Rugged Phone Case",
        "Magnetic Car Mount",
        "Tempered Screen Protector",
        "Qi2 Wireless Charger",
    ),
}


def seed_scaled_catalog(
    n_products: int = 1200, seed: int = 42, reset: bool = False
) -> tuple[int, int]:
    """Populate SQLite store with realistic categories and ``n_products`` SKUs."""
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

        cat_by_name = {c.name: c for c in cat_objects}
        existing_names = {
            name for (name,) in db.query(models.Product.name).all()
        }

        products: list[models.Product] = []
        for cat_name, name, desc, price, stock in CORE_DEMO_SKUS:
            if len(products) >= n_products:
                break
            if name in existing_names:
                continue
            products.append(
                models.Product(
                    name=name,
                    description=desc,
                    price=price,
                    stock=stock,
                    category_id=cat_by_name[cat_name].id,
                )
            )
            existing_names.add(name)

        remaining = max(0, n_products - db.query(models.Product).count() - len(products))
        for idx in range(1, remaining + 1):
            cat = cat_objects[(idx - 1) % len(cat_objects)]
            nouns = CATEGORY_NOUNS[cat.name]
            noun = nouns[(idx - 1) // len(cat_objects) % len(nouns)]
            adj = rng.choice(ADJECTIVES)
            mat = rng.choice(MATERIALS)
            price = round(rng.uniform(12.99, 649.99), 2)
            # ~6% out-of-stock SKUs to exercise inventory guards realistically
            stock = 0 if rng.random() < 0.06 else rng.randint(1, 150)
            products.append(
                models.Product(
                    name=f"{adj} {mat} {noun} #{idx:04d}",
                    description=(
                        f"{adj} {mat.lower()} {noun.lower()} in {cat.name} catalog "
                        f"(SKU-{idx:04d})."
                    ),
                    price=price,
                    stock=stock,
                    category_id=cat.id,
                )
            )

        if products:
            db.bulk_save_objects(products)
            db.commit()
        return len(cat_objects), db.query(models.Product).count()
    finally:
        db.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Seed scaled e-commerce catalog into SQLite."
    )
    parser.add_argument(
        "--products", type=int, default=1200, help="Number of SKUs to seed."
    )
    parser.add_argument(
        "--seed", type=int, default=42, help="Deterministic random seed."
    )
    parser.add_argument(
        "--reset", action="store_true", help="Wipe existing data before seeding."
    )
    args = parser.parse_args()
    cats, prods = seed_scaled_catalog(
        n_products=args.products, seed=args.seed, reset=args.reset
    )
    print(f"Catalog ready: {cats} categories, {prods} products.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
