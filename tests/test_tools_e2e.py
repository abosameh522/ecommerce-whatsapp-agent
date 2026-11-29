"""End-to-end test of the ten agent tools against a real uvicorn backend."""

from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
import requests

ROOT = Path(__file__).resolve().parents[1]
PORT = 8765
BASE = f"http://127.0.0.1:{PORT}"
CUSTOMER = "201000000009@s.whatsapp.net"


def _wait_until_up(timeout: float = 40.0) -> None:
    """Poll the health endpoint until the backend answers."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if requests.get(f"{BASE}/health/", timeout=1).ok:
                return
        except requests.RequestException:
            pass
        time.sleep(0.4)
    raise RuntimeError("backend did not start in time")


@pytest.fixture(scope="module")
def backend():
    """Seed the test database and serve the API for the duration of the module."""
    env = dict(os.environ)
    subprocess.run(
        [sys.executable, "-m", "backend.seed_data", "--reset"],
        cwd=ROOT,
        env=env,
        check=True,
        capture_output=True,
    )
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "backend.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(PORT),
            "--log-level",
            "warning",
        ],
        cwd=ROOT,
        env=env,
    )
    try:
        _wait_until_up()
        os.environ["BACKEND_URL"] = BASE
        import tools

        importlib.reload(tools)
        yield tools
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:  # pragma: no cover
            process.kill()


def _payload(result: str) -> dict:
    """Parse a tool result JSON string."""
    return json.loads(result)


def test_tools_expose_ten_functions(backend):
    assert len(backend.ALL_TOOLS) == 10
    names = [fn.__name__ for fn in backend.ALL_TOOLS]
    assert names == [
        "list_categories",
        "search_products",
        "get_product_details",
        "get_customer_cart",
        "add_item_to_cart",
        "remove_cart_item",
        "clear_customer_cart",
        "checkout_cart",
        "track_order",
        "cancel_order",
    ]
    for fn in backend.ALL_TOOLS:
        assert fn.__doc__, f"{fn.__name__} is missing a docstring"
        assert fn.__annotations__, f"{fn.__name__} is missing type hints"


def test_full_multi_tool_journey(backend):
    backend.clear_customer_cart(CUSTOMER)

    categories = _payload(backend.list_categories())
    assert categories["ok"] and categories["data"]

    keyboard = _payload(
        backend.search_products(keyword="Mechanical Keyboard", in_stock_only=True)
    )
    mouse = _payload(
        backend.search_products(keyword="Gaming Mouse", in_stock_only=True)
    )
    assert keyboard["ok"] and mouse["ok"]

    keyboard_product = keyboard["data"][0]
    mouse_product = mouse["data"][0]
    stock_before = {
        keyboard_product["id"]: keyboard_product["stock"],
        mouse_product["id"]: mouse_product["stock"],
    }

    assert _payload(backend.add_item_to_cart(CUSTOMER, keyboard_product["id"], 1))["ok"]
    assert _payload(backend.add_item_to_cart(CUSTOMER, mouse_product["id"], 1))["ok"]

    # Add a third line, then remove it again by its cart-line id.
    cable = _payload(backend.search_products(keyword="Cable"))["data"][0]
    added_cable = _payload(backend.add_item_to_cart(CUSTOMER, cable["id"], 2))
    assert added_cable["ok"]
    removed = _payload(backend.remove_cart_item(added_cable["data"]["id"]))
    assert removed["ok"]

    cart = _payload(backend.get_customer_cart(CUSTOMER))
    assert cart["ok"]
    assert cart["data"]["total_items"] == 2
    assert cart["data"]["total_price"] == pytest.approx(
        round(keyboard_product["price"] + mouse_product["price"], 2)
    )

    order = _payload(
        backend.checkout_cart(CUSTOMER, "القاهرة - المعادي")
    )
    assert order["ok"], order
    order_id = order["data"]["id"]
    assert order["data"]["status"] == "pending"
    assert order["data"]["shipping_address"] == "القاهرة - المعادي"
    assert order["data"]["total_price"] == pytest.approx(
        round(keyboard_product["price"] + mouse_product["price"], 2)
    )

    # Real inventory deduction through HTTP.
    for product_id, before in stock_before.items():
        after = _payload(backend.get_product_details(product_id))["data"]["stock"]
        assert after == before - 1

    assert _payload(backend.get_customer_cart(CUSTOMER))["data"]["items"] == []

    tracked = _payload(backend.track_order(order_id))
    assert tracked["ok"] and tracked["data"]["id"] == order_id

    cancelled = _payload(backend.cancel_order(order_id))
    assert cancelled["ok"] and cancelled["data"]["status"] == "cancelled"

    for product_id, before in stock_before.items():
        restored = _payload(backend.get_product_details(product_id))["data"]["stock"]
        assert restored == before


def test_tool_errors_are_readable(backend):
    missing = _payload(backend.get_product_details(9999))
    assert missing["ok"] is False
    assert "not found" in missing["error"].lower()

    empty = _payload(backend.checkout_cart("empty-customer@s.whatsapp.net", "Giza"))
    assert empty["ok"] is False
    assert "empty" in empty["error"].lower()

    unreachable = _payload(backend.track_order(99999))
    assert unreachable["ok"] is False
    assert "not found" in unreachable["error"].lower()
