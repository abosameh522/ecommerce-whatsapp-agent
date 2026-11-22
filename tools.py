"""Ten agent tools that call the real store backend over HTTP.

Every function carries precise type hints and a docstring: the Gemini SDK reads
both to build the function-calling schema, so the wording matters. Tools never
invent data — they always hit the FastAPI backend and return its answer as a
compact JSON string, including readable error messages for the model.
"""

from __future__ import annotations

import json
import os
from typing import Any

import requests

BASE_URL = os.getenv("BACKEND_URL", "http://127.0.0.1:8000").rstrip("/")
TIMEOUT = float(os.getenv("BACKEND_TIMEOUT", "15"))


def _request(method: str, path: str, **kwargs: Any) -> str:
    """Execute an HTTP call against the backend and return a JSON string.

    Args:
        method: HTTP verb such as ``GET``, ``POST``, ``DELETE`` or ``PUT``.
        path: Backend path beginning with ``/`` (trailing slash included).
        **kwargs: Extra keyword arguments forwarded to ``requests.request``.

    Returns:
        A JSON string ``{"ok": true, "data": ...}`` on success or
        ``{"ok": false, "error": "..."}`` when the backend answers with an
        error or cannot be reached.
    """
    try:
        response = requests.request(
            method, f"{BASE_URL}{path}", timeout=TIMEOUT, **kwargs
        )
    except requests.RequestException as exc:  # network down, DNS, timeout...
        return json.dumps(
            {"ok": False, "error": f"Store backend unreachable: {exc}"},
            ensure_ascii=False,
        )

    if response.ok:
        try:
            payload = response.json()
        except ValueError:
            payload = response.text
        return json.dumps({"ok": True, "data": payload}, ensure_ascii=False)

    try:
        detail = response.json().get("detail", response.text)
    except ValueError:
        detail = response.text
    return json.dumps(
        {"ok": False, "status": response.status_code, "error": detail},
        ensure_ascii=False,
    )


def list_categories() -> str:
    """List every product category in the store with its id and description.

    Use this first when the customer asks what the shop sells or wants to browse
    by department. Never guess category ids.

    Returns:
        JSON string with the list of categories under the ``data`` key.
    """
    return _request("GET", "/categories/")


def search_products(
    keyword: str = "",
    category_id: int | None = None,
    in_stock_only: bool = True,
) -> str:
    """Search the catalogue and return matching products with live price and stock.

    Args:
        keyword: Product name or description fragment, in Arabic or English
            (for example ``"keyboard"`` or ``"كيبورد"``). Leave empty to list
            everything in a category.
        category_id: Optional category id obtained from ``list_categories``.
        in_stock_only: When true only products that can be bought right now are
            returned. Set to false only if the customer asks about sold-out items.

    Returns:
        JSON string with a list of products (id, name, price, stock, category).
    """
    params: dict[str, Any] = {"in_stock_only": str(in_stock_only).lower()}
    if keyword and keyword.strip():
        params["keyword"] = keyword.strip()
    if category_id is not None:
        params["category_id"] = category_id
    return _request("GET", "/products/", params=params)


def get_product_details(product_id: int) -> str:
    """Fetch the full description, price and remaining stock of one product.

    Args:
        product_id: Numeric product id returned by ``search_products``.

    Returns:
        JSON string with the product record under ``data``.
    """
    return _request("GET", f"/products/{product_id}/")


def get_customer_cart(customer_name: str) -> str:
    """Show the lines, quantities and total of a customer's cart.

    Args:
        customer_name: The customer's WhatsApp id, exactly as provided by the
            system prompt (for example ``"201012345678@s.whatsapp.net"``).

    Returns:
        JSON string with ``items``, ``item_count`` and ``subtotal``.
    """
    return _request("GET", f"/cart/{customer_name}/")


def add_item_to_cart(customer_name: str, product_id: int, quantity: int = 1) -> str:
    """Add a product to the cart, merging with an existing line for that product.

    Always verify price and stock first with ``search_products`` or
    ``get_product_details`` so the customer is not surprised.

    Args:
        customer_name: The customer's WhatsApp id.
        product_id: Product id to add.
        quantity: Number of units to add (1 or more).

    Returns:
        JSON string with the updated cart, or an error when stock is insufficient.
    """
    return _request(
        "POST",
        "/cart/items/",
        json={
            "customer_name": customer_name,
            "product_id": product_id,
            "quantity": quantity,
        },
    )


def remove_cart_item(item_id: int) -> str:
    """Remove one line from the cart using its cart line id.

    Args:
        item_id: The ``item_id`` field of a line returned by
            ``get_customer_cart``. Do not pass a product id here.

    Returns:
        JSON string with the updated cart, or an error if the line is missing.
    """
    return _request("DELETE", f"/cart/items/{item_id}/")


def clear_customer_cart(customer_name: str) -> str:
    """Empty the customer's cart completely so they can start over.

    Args:
        customer_name: The customer's WhatsApp id.

    Returns:
        JSON string with the now empty cart.
    """
    return _request("DELETE", f"/cart/{customer_name}/")


def checkout_cart(customer_name: str, shipping_address: str) -> str:
    """Confirm the cart: creates the order, deducts real stock and returns an order id.

    Only call this after the customer confirmed the items and gave a shipping
    address. The cart must not be empty.

    Args:
        customer_name: The customer's WhatsApp id.
        shipping_address: Full delivery address in the customer's own words
            (city and area are enough, for example ``"القاهرة - المعادي"``).

    Returns:
        JSON string with the created order (id, total, status, items), or an
        error when the cart is empty or stock changed.
    """
    return _request(
        "POST",
        "/orders/checkout/",
        json={
            "customer_name": customer_name,
            "shipping_address": shipping_address,
        },
    )


def track_order(order_id: int) -> str:
    """Look up one order's status, shipping address, total and line items.

    Args:
        order_id: Numeric order id, for example ``104``.

    Returns:
        JSON string with the order under ``data``, or a not-found error.
    """
    return _request("GET", f"/orders/{order_id}/")


def cancel_order(order_id: int) -> str:
    """Cancel an active order and return its quantities to stock automatically.

    Args:
        order_id: Numeric order id to cancel.

    Returns:
        JSON string with the cancelled order, or an error when it is already
        cancelled or already shipped.
    """
    return _request("PUT", f"/orders/{order_id}/cancel/")


ALL_TOOLS = [
    list_categories,
    search_products,
    get_product_details,
    get_customer_cart,
    add_item_to_cart,
    remove_cart_item,
    clear_customer_cart,
    checkout_cart,
    track_order,
    cancel_order,
]
"""The ten callables handed to the Gemini chat session as tools."""
