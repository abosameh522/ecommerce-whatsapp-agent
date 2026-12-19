"""Backend contract and transactional integrity tests for the FastAPI store API."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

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
        electronics = models.Category(
            name="Electronics", description="Gaming accessories and smart devices"
        )
        audio = models.Category(name="Audio", description="Speakers and headphones")
        db.add_all([electronics, audio])
        db.flush()
        db.add_all(
            [
                models.Product(
                    name="Mechanical Keyboard",
                    description="RGB mechanical keyboard with blue switches",
                    price=89.99,
                    stock=3,
                    category_id=electronics.id,
                ),
                models.Product(
                    name="Wireless Gaming Mouse",
                    description="Ergonomic rechargeable mouse",
                    price=49.99,
                    stock=5,
                    category_id=electronics.id,
                ),
                models.Product(
                    name="Waterproof Bluetooth Speaker",
                    description="Sold out speaker",
                    price=59.99,
                    stock=0,
                    category_id=audio.id,
                ),
            ]
        )
        db.commit()

    with TestClient(app) as test_client:
        yield test_client


def _add(client, product_id: int, quantity: int = 1, customer: str = CUSTOMER):
    """Add one product to a customer's cart through the real endpoint."""
    return client.post(
        "/cart/items",
        json={
            "customer_name": customer,
            "product_id": product_id,
            "quantity": quantity,
        },
    )


def test_categories_and_search(client):
    categories = client.get("/categories").json()
    assert [c["name"] for c in categories] == ["Electronics", "Audio"]

    products = client.get("/products", params={"search": "keyboard"}).json()
    assert len(products) == 1
    assert products[0]["name"] == "Mechanical Keyboard"

    in_stock = client.get("/products", params={"in_stock_only": "true"}).json()
    assert len(in_stock) == 2
    assert all(p["stock"] > 0 for p in in_stock)

    pricey = client.get("/products", params={"min_price": 50}).json()
    assert {p["name"] for p in pricey} == {
        "Mechanical Keyboard",
        "Waterproof Bluetooth Speaker",
    }

    page = client.get("/products", params={"skip": 1, "limit": 1}).json()
    assert len(page) == 1 and page[0]["id"] == 2

    details = client.get("/products/2").json()
    assert details["price"] == 49.99


def test_cart_add_merge_and_stock_guard(client):
    empty = client.get(f"/cart/{CUSTOMER}").json()
    assert empty["items"] == []
    assert empty["total_price"] == 0.0 and empty["total_items"] == 0

    first = _add(client, 1)
    assert first.status_code == 201
    assert first.json()["product_name"] == "Mechanical Keyboard"
    assert first.json()["subtotal"] == 89.99

    merged = _add(client, 1)
    assert merged.status_code == 201
    assert merged.json()["quantity"] == 2
    assert merged.json()["subtotal"] == 179.98

    cart = client.get(f"/cart/{CUSTOMER}").json()
    assert cart["total_items"] == 2 and cart["total_price"] == 179.98

    too_many = _add(client, 1, quantity=2)
    assert too_many.status_code == 400  # cart would hold 4 > stock 3

    sold_out = _add(client, 3)
    assert sold_out.status_code == 400

    zero = _add(client, 2, quantity=0)
    assert zero.status_code == 400

    line_id = merged.json()["id"]
    removed = client.delete(f"/cart/items/{line_id}")
    assert removed.status_code == 200
    assert client.get(f"/cart/{CUSTOMER}").json()["items"] == []


def test_update_cart_item_quantity(client):
    line_id = _add(client, 1).json()["id"]

    updated = client.put(f"/cart/items/{line_id}", json={"quantity": 3})
    assert updated.status_code == 200
    assert updated.json()["quantity"] == 3
    assert updated.json()["subtotal"] == pytest.approx(269.97)

    too_many = client.put(f"/cart/items/{line_id}", json={"quantity": 4})
    assert too_many.status_code == 400

    removed = client.put(f"/cart/items/{line_id}", json={"quantity": 0})
    assert removed.status_code == 200
    assert "removed" in removed.json()["detail"].lower()
    assert client.get(f"/cart/{CUSTOMER}").json()["items"] == []


def test_clear_cart_and_isolation_between_customers(client):
    _add(client, 1, customer="A")
    _add(client, 2, customer="A")
    assert client.get("/cart/B").json()["items"] == []

    cleared = client.delete("/cart/A")
    assert cleared.status_code == 200
    assert client.get("/cart/A").json()["total_items"] == 0

    _add(client, 1, customer="C")
    assert client.delete("/cart/clear/C").status_code == 200
    assert client.get("/cart/C").json()["items"] == []


def test_checkout_deducts_stock_and_cancel_restores_it(client):
    _add(client, 1, quantity=2)
    _add(client, 2, quantity=1)

    response = client.post(
        "/orders/checkout",
        json={
            "customer_name": CUSTOMER,
            "customer_phone": "201000000001",
            "shipping_address": "القاهرة - المعادي",
        },
    )
    assert response.status_code == 201
    order = response.json()
    assert order["id"] == 1
    assert order["status"] == "pending"
    assert order["total_price"] == pytest.approx(229.97)
    assert order["shipping_address"] == "القاهرة - المعادي"
    assert order["customer_phone"] == "201000000001"
    assert len(order["items"]) == 2
    assert order["items"][0]["subtotal"] == pytest.approx(179.98)

    # Stock really moved, and the cart was emptied.
    assert client.get("/products/1").json()["stock"] == 1
    assert client.get("/products/2").json()["stock"] == 4
    assert client.get(f"/cart/{CUSTOMER}").json()["items"] == []

    # Tracking returns the same order.
    tracked = client.get("/orders/1").json()
    assert tracked["shipping_address"] == "القاهرة - المعادي"
    assert len(client.get("/orders").json()) == 1

    # Cancelling restores stock exactly once; a second cancel is a safe no-op.
    cancelled = client.put("/orders/1/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert client.get("/products/1").json()["stock"] == 3
    assert client.get("/products/2").json()["stock"] == 5

    again = client.put("/orders/1/cancel")
    assert again.status_code == 200
    assert client.get("/products/1").json()["stock"] == 3
    assert client.get("/products/2").json()["stock"] == 5


def test_checkout_empty_cart_is_rejected(client):
    response = client.post(
        "/orders/checkout",
        json={"customer_name": "nobody", "shipping_address": "Giza"},
    )
    assert response.status_code == 400
    assert "empty" in response.json()["detail"].lower()


def test_failed_checkout_keeps_stock_and_cart_untouched(client):
    _add(client, 1, quantity=1)
    _add(client, 2, quantity=1)
    with SessionLocal() as db:
        db.get(models.Product, 2).stock = 0
        db.commit()

    response = client.post(
        "/orders/checkout",
        json={"customer_name": CUSTOMER, "shipping_address": "Giza"},
    )
    assert response.status_code == 400
    assert client.get("/products/1").json()["stock"] == 3
    assert client.get("/products/2").json()["stock"] == 0
    assert client.get(f"/cart/{CUSTOMER}").json()["total_items"] == 2
    assert client.get("/orders/1").status_code == 404


def test_missing_entities_return_404(client):
    assert client.get("/products/999").status_code == 404
    assert client.get("/orders/999").status_code == 404
    assert client.get("/categories/999").status_code == 404
    assert client.delete("/cart/items/999").status_code == 404


def test_health_and_spec_trailing_slash_paths(client):
    readiness = client.get("/health")
    assert readiness.status_code == 200
    assert readiness.json() == {"status": "ok", "database": "ready"}

    # Trailing-slash routes are registered cleanly alongside canonical routes.
    assert client.get("/categories/", follow_redirects=True).status_code == 200
    assert (
        client.post(
            "/cart/items/",
            json={"customer_name": CUSTOMER, "product_id": 1, "quantity": 1},
            follow_redirects=True,
        ).status_code
        == 201
    )
    checkout = client.post(
        "/orders/checkout/",
        json={"customer_name": CUSTOMER, "shipping_address": "Cairo"},
        follow_redirects=True,
    )
    assert checkout.status_code == 201
    assert (
        client.put("/orders/1/cancel/", follow_redirects=True).status_code == 200
    )


def test_simultaneous_checkouts_cannot_oversell_stock(client):
    # Product 2 has five units; two customers each try to buy four.
    for customer in ("race-a", "race-b"):
        assert _add(client, 2, quantity=4, customer=customer).status_code == 201

    def checkout(customer: str):
        return client.post(
            "/orders/checkout",
            json={"customer_name": customer, "shipping_address": "Cairo"},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(checkout, ("race-a", "race-b")))

    # Exactly one winner; the loser is rejected either by the stock pre-check
    # (400) or by the atomic deduction guard (409) — never oversold.
    statuses = sorted(response.status_code for response in responses)
    assert statuses[0] == 201 and statuses[1] in (400, 409)
    assert client.get("/products/2").json()["stock"] == 1
    assert len(client.get("/orders").json()) == 1

    # The loser keeps its full cart; the winner's cart was emptied.
    carts = {
        customer: client.get(f"/cart/{customer}").json()["total_items"]
        for customer in ("race-a", "race-b")
    }
    assert sorted(carts.values()) == [0, 4]


def test_simultaneous_cancellations_restore_stock_once(client):
    _add(client, 1, quantity=2)
    order_id = client.post(
        "/orders/checkout",
        json={"customer_name": CUSTOMER, "shipping_address": "Cairo"},
    ).json()["id"]
    assert client.get("/products/1").json()["stock"] == 1

    def cancel_order(_):
        return client.put(f"/orders/{order_id}/cancel")

    with ThreadPoolExecutor(max_workers=3) as pool:
        responses = list(pool.map(cancel_order, range(3)))

    # Every cancel succeeds idempotently, and stock is refunded exactly once.
    assert all(response.status_code == 200 for response in responses)
    assert client.get("/products/1").json()["stock"] == 3


def test_order_status_lifecycle(client):
    _add(client, 1)
    client.post(
        "/orders/checkout",
        json={"customer_name": CUSTOMER, "shipping_address": "Cairo"},
    )

    shipped = client.patch("/orders/1/status", json={"status": "shipped"})
    assert shipped.status_code == 200
    assert shipped.json()["status"] == "shipped"
    assert client.get("/products/1").json()["stock"] == 2

    # Cancelling a shipped order still returns the reserved quantities.
    cancelled = client.patch("/orders/1/status", json={"status": "cancelled"})
    assert cancelled.json()["status"] == "cancelled"
    assert client.get("/products/1").json()["stock"] == 3


def test_cancelled_order_cannot_reopen_and_refund_twice(client):
    _add(client, 1)
    order = client.post(
        "/orders/checkout",
        json={"customer_name": CUSTOMER, "shipping_address": "Cairo"},
    ).json()
    order_id = order["id"]
    assert client.put(f"/orders/{order_id}/cancel").status_code == 200
    for status in ("pending", "shipped", "delivered"):
        assert client.patch(
            f"/orders/{order_id}/status", json={"status": status}
        ).status_code == 409
    assert client.put(f"/orders/{order_id}/cancel").status_code == 200
    assert client.get("/products/1").json()["stock"] == 3
    assert client.get(f"/orders/{order_id}").json()["status"] == "cancelled"


def test_unknown_order_status_is_rejected(client):
    _add(client, 1)
    order = client.post(
        "/orders/checkout", json={"customer_name": CUSTOMER}
    ).json()
    assert client.patch(
        f"/orders/{order['id']}/status", json={"status": "unknown"}
    ).status_code == 422
    assert client.get(f"/orders/{order['id']}").json()["status"] == "pending"


@pytest.mark.parametrize("invalid", [{"price": -1}, {"stock": -1}])
def test_negative_product_values_are_rejected(client, invalid):
    payload = {"name": "Invalid", "price": 10, "stock": 1, "category_id": 1}
    payload.update(invalid)
    assert client.post("/products", json=payload).status_code == 422
    assert client.put("/products/1", json=invalid).status_code == 422
    product = client.get("/products/1").json()
    assert product["price"] == 89.99
    assert product["stock"] == 3


def test_admin_crud_and_delete_guard(client):
    category = client.post(
        "/categories", json={"name": "Gaming", "description": "Gaming gear"}
    )
    assert category.status_code == 201
    duplicate = client.post("/categories", json={"name": "Gaming"})
    assert duplicate.status_code == 400

    product = client.post(
        "/products",
        json={
            "name": "Gaming Headset",
            "description": "Surround sound headset",
            "price": 69.5,
            "stock": 2,
            "category_id": category.json()["id"],
        },
    )
    assert product.status_code == 201
    product_id = product.json()["id"]

    updated = client.put(f"/products/{product_id}", json={"stock": 9})
    assert updated.json()["stock"] == 9

    # Once ordered, the product and its category cannot be deleted.
    _add(client, product_id)
    client.post(
        "/orders/checkout",
        json={"customer_name": CUSTOMER, "shipping_address": "Cairo"},
    )
    assert client.delete(f"/products/{product_id}").status_code == 409
    assert client.delete(f"/categories/{category.json()['id']}").status_code == 409

    # A category with no order history deletes cleanly (cascades its products).
    assert client.delete("/categories/2").status_code == 200
    assert client.get("/products/3").status_code == 404


def test_customer_scoped_ownership_enforces_403(client):
    alice = "alice@s.whatsapp.net"
    bob = "bob@s.whatsapp.net"

    line_id = _add(client, 1, quantity=1, customer=alice).json()["id"]

    # Bob cannot update or delete Alice's cart line (query or header).
    assert (
        client.put(
            f"/cart/items/{line_id}",
            json={"quantity": 2},
            params={"customer_name": bob},
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"/cart/items/{line_id}",
            headers={"X-Customer-Name": bob},
        ).status_code
        == 403
    )
    # Conflicting query and header identities are also rejected.
    assert (
        client.put(
            f"/cart/items/{line_id}",
            json={"quantity": 2},
            params={"customer_name": alice},
            headers={"X-Customer-Name": bob},
        ).status_code
        == 403
    )
    # Alice can update her own cart line.
    assert (
        client.put(
            f"/cart/items/{line_id}",
            json={"quantity": 2},
            headers={"X-Customer-Name": alice},
        ).status_code
        == 200
    )

    order_id = client.post(
        "/orders/checkout",
        json={"customer_name": alice, "shipping_address": "Cairo"},
    ).json()["id"]

    # Bob cannot read or cancel Alice's order.
    assert (
        client.get(f"/orders/{order_id}", params={"customer_name": bob}).status_code
        == 403
    )
    assert (
        client.put(
            f"/orders/{order_id}/cancel",
            headers={"X-Customer-Name": bob},
        ).status_code
        == 403
    )
    # Alice can read and cancel her own order.
    assert (
        client.get(
            f"/orders/{order_id}", headers={"X-Customer-Name": alice}
        ).status_code
        == 200
    )
    assert (
        client.put(
            f"/orders/{order_id}/cancel", params={"customer_name": alice}
        ).status_code
        == 200
    )


def test_cart_item_unique_constraint_and_concurrent_upsert(client):
    # Direct duplicate insert violates uq_cart_customer_product at the DB layer.
    with SessionLocal() as db:
        db.add(models.CartItem(customer_name="dup", product_id=1, quantity=1))
        db.commit()
        db.add(models.CartItem(customer_name="dup", product_id=1, quantity=1))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

    # Concurrent POST /cart/items calls for the same customer+product merge cleanly.
    def add_one(_):
        return _add(client, 2, quantity=1, customer="concurrent-cart")

    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(add_one, range(4)))

    assert all(r.status_code == 201 for r in responses)
    cart = client.get("/cart/concurrent-cart").json()
    assert len(cart["items"]) == 1
    assert cart["items"][0]["quantity"] == 4


def test_checkout_idempotency_key_prevents_double_deduction(client):
    _add(client, 2, quantity=2, customer=CUSTOMER)

    first = client.post(
        "/orders/checkout",
        json={"customer_name": CUSTOMER, "shipping_address": "Maadi"},
        headers={"Idempotency-Key": "chk-001"},
    )
    assert first.status_code == 201
    first_order = first.json()
    assert first_order["idempotency_key"] == "chk-001"
    assert client.get("/products/2").json()["stock"] == 3

    # Retrying with the exact same Idempotency-Key returns the same order
    # even though the cart is now empty, and does not deduct stock again.
    retry = client.post(
        "/orders/checkout",
        json={"customer_name": CUSTOMER, "shipping_address": "Maadi"},
        headers={"Idempotency-Key": "chk-001"},
    )
    assert retry.status_code == 201
    assert retry.json()["id"] == first_order["id"]
    assert client.get("/products/2").json()["stock"] == 3
    assert len(client.get("/orders").json()) == 1

    # Another customer can use the same Idempotency-Key independently.
    _add(client, 2, quantity=1, customer="other@s.whatsapp.net")
    other = client.post(
        "/orders/checkout",
        json={"customer_name": "other@s.whatsapp.net", "shipping_address": "Giza"},
        headers={"Idempotency-Key": "chk-001"},
    )
    assert other.status_code == 201
    assert other.json()["id"] != first_order["id"]
    assert client.get("/products/2").json()["stock"] == 2


def test_cart_and_order_expose_utc_timestamps(client):
    added = _add(client, 1, quantity=1).json()
    assert added["created_at"] is not None
    assert added["updated_at"] is not None

    order = client.post(
        "/orders/checkout",
        json={"customer_name": CUSTOMER, "shipping_address": "Cairo"},
    ).json()
    assert order["created_at"] is not None
    assert order["updated_at"] is not None


def test_metrics_endpoint_reports_telemetry(client):
    client.get("/health")
    client.get("/products/9999")  # triggers a 404 error count

    response = client.get("/metrics")
    assert response.status_code == 200
    payload = response.json()
    assert payload["requests_total"] >= 2
    assert payload["errors_total"] >= 1
    assert payload["avg_latency_ms"] >= 0.0
    assert payload["database"]["products"] == 3
    assert "GET /health" in payload["routes"]
