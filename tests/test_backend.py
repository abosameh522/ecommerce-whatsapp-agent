"""Backend contract tests: catalogue, cart, checkout and cancellation."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend import models
from backend.database import Base, SessionLocal, engine
from backend.main import app

CUSTOMER = "201000000001@s.whatsapp.net"


@pytest.fixture()
def client():
    """Fresh database with two in-stock products and one sold-out item."""
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)

    with SessionLocal() as db:
        gaming = models.Category(name="Gaming", description="Gaming gear")
        home = models.Category(name="Home", description="Home office")
        db.add_all([gaming, home])
        db.flush()
        db.add_all(
            [
                models.Product(
                    name="Mechanical Keyboard",
                    description="RGB mechanical keyboard",
                    price=89.99,
                    stock=3,
                    category_id=gaming.id,
                ),
                models.Product(
                    name="Wireless Gaming Mouse",
                    description="Lightweight mouse",
                    price=49.99,
                    stock=5,
                    category_id=gaming.id,
                ),
                models.Product(
                    name="Desk Lamp",
                    description="Sold out lamp",
                    price=44.0,
                    stock=0,
                    category_id=home.id,
                ),
            ]
        )
        db.commit()

    with TestClient(app) as test_client:
        yield test_client


def test_categories_and_search(client):
    categories = client.get("/categories/").json()
    assert [c["name"] for c in categories] == ["Gaming", "Home"]

    products = client.get("/products/", params={"keyword": "keyboard"}).json()
    assert len(products) == 1
    assert products[0]["name"] == "Mechanical Keyboard"
    assert products[0]["category_name"] == "Gaming"

    in_stock = client.get(
        "/products/", params={"in_stock_only": "true"}
    ).json()
    assert len(in_stock) == 2
    assert all(p["stock"] > 0 for p in in_stock)

    details = client.get("/products/2/").json()
    assert details["price"] == 49.99


def test_cart_add_merge_and_stock_guard(client):
    empty = client.get(f"/cart/{CUSTOMER}/").json()
    assert empty["items"] == [] and empty["subtotal"] == 0.0

    first = client.post(
        "/cart/items/",
        json={"customer_name": CUSTOMER, "product_id": 1, "quantity": 1},
    ).json()
    assert first["item_count"] == 1 and first["subtotal"] == 89.99

    merged = client.post(
        "/cart/items/",
        json={"customer_name": CUSTOMER, "product_id": 1, "quantity": 1},
    ).json()
    assert merged["items"][0]["quantity"] == 2
    assert merged["subtotal"] == 179.98

    too_many = client.post(
        "/cart/items/",
        json={"customer_name": CUSTOMER, "product_id": 1, "quantity": 2},
    )
    assert too_many.status_code == 409

    sold_out = client.post(
        "/cart/items/",
        json={"customer_name": CUSTOMER, "product_id": 3, "quantity": 1},
    )
    assert sold_out.status_code == 409

    item_id = merged["items"][0]["item_id"]
    removed = client.request("DELETE", f"/cart/items/{item_id}/").json()
    assert removed["items"] == []


def test_isolation_between_customers(client):
    client.post(
        "/cart/items/",
        json={"customer_name": "A", "product_id": 1, "quantity": 1},
    )
    assert client.get("/cart/B/").json()["items"] == []
    assert client.get("/cart/A/").json()["item_count"] == 1


def test_checkout_deducts_stock_and_cancel_restores_it(client):
    client.post(
        "/cart/items/",
        json={"customer_name": CUSTOMER, "product_id": 1, "quantity": 2},
    )
    client.post(
        "/cart/items/",
        json={"customer_name": CUSTOMER, "product_id": 2, "quantity": 1},
    )

    order = client.post(
        "/orders/checkout/",
        json={
            "customer_name": CUSTOMER,
            "shipping_address": "القاهرة - المعادي",
        },
    ).json()
    assert order["id"] == 1
    assert order["status"] == "confirmed"
    assert order["total"] == pytest.approx(229.97)
    assert len(order["items"]) == 2

    # Stock really moved, and the cart was emptied.
    assert client.get("/products/1/").json()["stock"] == 1
    assert client.get("/products/2/").json()["stock"] == 4
    assert client.get(f"/cart/{CUSTOMER}/").json()["items"] == []

    # Tracking returns the same order.
    tracked = client.get("/orders/1/").json()
    assert tracked["shipping_address"] == "القاهرة - المعادي"

    # Cancelling restores stock exactly once.
    cancelled = client.request("PUT", "/orders/1/cancel/").json()
    assert cancelled["status"] == "cancelled"
    assert client.get("/products/1/").json()["stock"] == 3
    assert client.get("/products/2/").json()["stock"] == 5

    again = client.request("PUT", "/orders/1/cancel/")
    assert again.status_code == 409


def test_checkout_empty_cart_is_rejected(client):
    response = client.post(
        "/orders/checkout/",
        json={"customer_name": "nobody", "shipping_address": "Giza"},
    )
    assert response.status_code == 400


def test_missing_entities_return_404(client):
    assert client.get("/products/999/").status_code == 404
    assert client.get("/orders/999/").status_code == 404
    assert client.request("DELETE", "/cart/items/999/").status_code == 404
